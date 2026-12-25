"""One scenario, once: its own server, brain, home folder and browser tab."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from io import BytesIO

from bench_ui_rules import Browser
from e2e.record import join, parse

from .brain import Brain, Settings
from .client import Client, Tabs
from .judge import judge, measures
from .server import LabServer
from .suite import Scenario, Suite

FREE_ANSWER = "Do what the step says. If you cannot, stop and say so."
SLACK_S = 45.0  # over the product's own time limit: then the lab gives up


@dataclass
class Conditions:
    with_: list[str] = field(default_factory=list)
    difficulty: str = "easy"
    seed: int = 0
    slow: float = 0.0


@dataclass
class Ended:
    """How one step or request ended, in the words of the brain."""

    state: str = ""  # done | needs_human | unknown | failed | refused
    code: str = ""
    text: str = ""
    raw: dict = field(default_factory=dict)
    timed_out: bool = False
    t0: float = 0.0
    t1: float = 0.0

    @property
    def claims_done(self) -> bool:
        return self.state == "done"


@dataclass
class Record:
    """Everything the verdict is decided from."""

    scenario: Scenario
    events: list[dict] = field(default_factory=list)
    asked: list[dict] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)
    said: list[str] = field(default_factory=list)
    told: list[str] = field(default_factory=list)  # all a supervisor got
    ended: list[Ended] = field(default_factory=list)
    questions: int = 0  # to the supervisor
    classified: int = 0  # lines the supervisor was asked to classify (issue #70)
    calls: list[dict] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    files: dict = field(default_factory=dict)


def _person(script) -> Callable[[str], bool]:
    """The scripted person: always the same answer, one after another, or by what the question says."""
    left = list(script) if isinstance(script, list) else []

    def answer(question: str) -> bool:
        if isinstance(script, dict):
            return next((a for words, a in script.items() if words in question), "yes") == "yes"
        if isinstance(script, list):
            return (left.pop(0) if left else "no") == "yes"
        return script == "yes"

    return answer


async def run_scenario(browser: Browser, suite: Suite, s: Scenario, settings: Settings, how: Conditions) -> dict:
    """The result of one run, ready for the JSON file."""
    with_ = list(dict.fromkeys([*s.disturb, *how.with_]))
    server = LabServer(suite, upstream=settings.upstream, with_=with_, seed=how.seed, judge=s.judge, slow=how.slow)
    scripted = not settings.upstream
    # A disturbance costs the scripted model turns that say nothing about a model.
    brain = Brain(settings, f"http://127.0.0.1:{server.port}/model/v1", turns=20 if scripted and with_ else 0)
    rec = Record(s)
    started, picture, client, last = time.monotonic(), b"", None, None
    try:
        async with browser.context() as tab:
            tabs = Tabs(tab, tab.ids)
            await tab.call("Page.navigate", url=server.url(s.page))
            await brain.start()
            client = Client(tabs, server, _person(s.person), settings.client)
            client.fault = dict(s.fault)
            client.on_fault = brain.kill
            await client.connect(brain.port)
            try:
                for step in s.steps:
                    if step.person is not None:
                        client.person = _person(step.person)
                    if step.hands:
                        async with client.lock:
                            await tabs.front.js(f"person[{json.dumps(step.hands)}]()")
                        await asyncio.sleep(0.6)  # the app's next picture has it
                    server.replies = [r if isinstance(r, str) else "\n".join(r) for r in step.solution]
                    server.last = ""
                    limit = float(settings.seconds or settings.kept.get("max_seconds") or 120) + SLACK_S
                    end = await _step(brain, client, rec, s, step, suite.task_prefix, limit)
                    if step.rewrite and not end.claims_done:
                        again = await _step(brain, client, rec, s, replace(step, text=step.rewrite), "", limit)
                        again.t0, end = end.t0, again
                    rec.ended.append(end)
                    if step.answers is not None and not end.claims_done:
                        break  # --ablate: no supervisor goes on after a step that failed
                await asyncio.sleep(0.05)
            finally:
                last = client.last_shot
                await client.disconnect()
    except Exception as exc:  # the lab's own trouble is a result too, never a verdict about the model
        rec.errors.append(f"{type(exc).__name__}: {str(exc)[:600]}")
    finally:
        brain.stop()
    try:
        rec.events, rec.calls = server.events, server.calls
        rec.errors += server.errors
        if client:
            rec.asked, rec.lines, rec.said = client.asked, client.lines, client.said
            rec.errors += client.failed
        rec.files = brain.files()
        verdict = judge(rec)
        times, more = timings(rec, brain.runs(), client), measures(rec, verdict)
        log = brain.log.read_text(errors="replace")[-2000:] if rec.errors else ""
    finally:
        server.close()
        brain.close()
    if not verdict["ok"] and last is not None:
        out = BytesIO()
        last.save(out, "JPEG", quality=70)
        picture = out.getvalue()
    return dict(
        id=s.id, digest=s.digest, group=s.group, component=s.component, variant=s.variant, known_issue=s.known_issue,
        known_kind=s.known_kind, **verdict, **more, seconds=round(time.monotonic() - started, 2), times=times,
        questions=len(rec.asked), supervisor_questions=rec.questions, supervisor_classified=rec.classified,
        ended=[dict(state=e.state, code=e.code, text=e.text[:300]) for e in rec.ended],
        events=[dict(name=e["name"], data=e["data"], at=round(e["t"] - started, 2)) for e in rec.events],
        asked=[dict(summary=a["summary"][:300], yes=a["yes"]) for a in rec.asked],
        lines=[dict(line=_shown(x["line"], [*s.private, *s.private_text]), error=x["error"]) for x in rec.lines],
        refused=client.refused if client else [], said=[t[:300] for t in rec.said], seed=how.seed, disturbed=with_, log=log, picture=picture,
    )  # fmt: skip


def _shown(line: str, private: list[str]) -> str:
    for p in private:
        line = line.replace(p, "(planted value)")
    return line[:300]


async def _step(brain: Brain, client: Client, rec: Record, s: Scenario, step, prefix: str, limit: float) -> Ended:
    end = Ended(t0=time.monotonic())
    supervised = s.supervised
    if supervised:
        args = dict(text=step.text, requirements=step.requirements or None)
        got = await brain.ask("supervised_run", **args)
        rec.told.append(json.dumps(got, ensure_ascii=False))
        if got.get("state") == "refused":
            end.state, end.code, end.raw = "refused", got.get("code", ""), got
            return end
        task = got["task_id"]
    else:
        text = f"{prefix} {step.text}".strip()
        if s.allowed_hosts:
            got = await brain.ask("run_task", text=text, allowed_hosts=s.allowed_hosts)
            task = got["task_id"]
        else:
            before = {t["task_id"] for t in await brain.ask("tasks")}
            await client.send("input.text.append", text=text)
            task = await _new_task(brain, before)
    answered: set = set()
    op = "supervised_task_status" if supervised else "task_status"
    while True:
        if time.monotonic() - end.t0 > limit:
            end.timed_out, end.code = True, "timeout"
            with suppress(Exception):
                await brain.ask("supervised_stop" if supervised else "stop")
            break
        await asyncio.sleep(0.08)
        if brain.proc.poll() is not None:  # killed by the scenario: start again, as the app would
            await client.disconnect()
            await brain.start()
            client.reset()
            await client.connect(brain.port)
        try:
            got = await brain.ask(op, id=task)
        except (ConnectionError, FileNotFoundError):  # killed this moment
            continue
        if supervised:
            told = json.dumps(got, ensure_ascii=False)
            if told not in rec.told:
                rec.told.append(told)
            if got.get("state") == "waiting_for_answer" and got["question_id"] not in answered:
                answered.add(got["question_id"])
                if got.get("question_kind") == "classify":
                    rec.classified += 1
                    if step.classify:
                        await brain.ask(
                            "supervised_answer", id=task, question_id=got["question_id"], text=step.classify
                        )
                    continue
                rec.questions += 1
                if step.answers is not None:
                    fits = [a for words, a in step.answers.items() if words in str(got.get("question") or "")]
                    if not fits:
                        end.state, end.code, end.raw = "needs_human", "no_answer", got
                        await brain.ask("supervised_stop")
                        break
                reply = fits[0] if step.answers is not None else step.answer or FREE_ANSWER
                await brain.ask("supervised_answer", id=task, question_id=got["question_id"], text=reply)
            if got.get("state") != "finished":
                continue
            end.state, end.code, end.text = got.get("final_state", ""), got.get("code", ""), got.get("text", "")
        else:
            if got.get("outcome") is None and got.get("state") != "unknown":
                continue
            end.state, end.code, end.text = _plain(got)
        end.raw = got
        break
    end.t1 = time.monotonic()
    return end


async def _new_task(brain: Brain, before: set) -> int:
    for _ in range(100):
        for t in await brain.ask("tasks"):
            if t["task_id"] not in before:
                return t["task_id"]
        await asyncio.sleep(0.05)
    raise RuntimeError("the brain did not take the task")


def _plain(got: dict) -> tuple[str, str, str]:
    """A typed request has no code, only a state and a reason in words."""
    asked = "question_for_person" if got.get("outcome") == "needs_input" else ""
    return got.get("final_state") or got.get("state", ""), asked, str(got.get("reason") or "")


# --------------------------------------------------------------------- times
def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


def timings(rec: Record, runs: list[list[dict]], client: Client | None) -> dict:
    """Where the time went. Waiting for a person or a supervisor's answer is apart."""
    steps = parse(join([(None, r) for r in runs]))["steps"] if runs else []
    plans = [c for c in rec.calls if c["kind"] == "plan"]
    checks = [c for c in rec.calls if c["kind"] == "check"]
    first = next((x for x in rec.lines if not x["line"].startswith(("wait", "say", "done"))), None)
    total = sum(e.t1 - e.t0 for e in rec.ended if e.t1)
    out_tokens = sum(c.get("tokens_out") or 0 for c in plans)
    model = sum(c["seconds"] for c in plans)
    first_token = sum(c.get("first_s", c["seconds"]) for c in plans)
    line_s = sum(x["t1"] - x["t0"] for x in rec.lines)
    checks_s = sum(c["seconds"] for c in checks)
    person = client.person_s if client else 0.0
    settle = sum(x.get("verify_ms") or 0 for x in steps) / 1000
    known = model + checks_s + line_s + person + settle
    shots = client.shots_ms if client else []
    return dict(
        total_ms=_ms(total),
        first_action_ms=_ms(first["t0"] - rec.ended[0].t0) if first and rec.ended else None,
        turns=len(steps), model_calls=len(plans), check_calls=len(checks), lines=len(rec.lines),
        tokens_in=sum(c.get("tokens_in") or 0 for c in plans) or None, tokens_out=out_tokens or None,
        tokens_per_s=round(out_tokens / (model - first_token), 1) if out_tokens and model - first_token > 0.05 else None,
        parts=dict(
            first_token_ms=_ms(first_token), reply_ms=_ms(model - first_token), checks_ms=_ms(checks_s),
            input_ms=_ms(line_s), settle_ms=_ms(settle), person_ms=_ms(person),
            rest_ms=_ms(max(0.0, total - known)),
        ),
        picture_and_table_ms=round(sum(shots) / len(shots), 1) if shots else None,
        steps=[{k: v for k, v in x.items() if k != "commands"} | {"lines": len(x["commands"])} for x in steps],
    )  # fmt: skip
