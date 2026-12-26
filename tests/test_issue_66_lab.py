"""Issue #66: the test lab itself. Every kind of failure is staged once
(tests/lab_broken) and must be reported as that kind; no page is solved before
anyone acts; results of different scenarios are never compared. The scenarios
of tests/lab run with `make lab`. All values are invented."""

import asyncio
import json
import random
import shutil
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from bench_ui_rules import Browser, find_browser  # noqa: E402
from lab import app, main, modes, report, speed  # noqa: E402
from freefall.config import load_config  # noqa: E402
from lab.judge import judge, measures  # noqa: E402
from lab.run import Ended, Record  # noqa: E402
from lab.server import LabServer  # noqa: E402
from loopback_http import LoopbackHTTPServer  # noqa: E402
from lab.suite import BUILTIN, KINDS, SuiteError, digest_of, load  # noqa: E402

BROKEN = ROOT / "tests" / "lab_broken"


def chrome():
    try:
        return find_browser("")
    except SystemExit:
        return ""


needs_chrome = pytest.mark.skipif(sys.platform == "win32" or not chrome(), reason="needs Chrome, on macOS or Linux")


def lab(*args):
    return main.main(["--no-history", *map(str, args)])


# ------------------------------------------------- failures of every kind
@pytest.fixture(scope="module")
def broken(tmp_path_factory):
    out = tmp_path_factory.mktemp("broken") / "run"
    code = lab("--scenarios", BROKEN, "--seconds", 10, "--jobs", 4, "--out", out)
    return code, out, {r["id"]: r for r in report.load(out)[1]}


@needs_chrome
@pytest.mark.parametrize("kind", KINDS)
def test_a_staged_failure_is_reported_as_its_kind(broken, kind):
    code, out, rows = broken
    assert rows[kind]["kind"] == kind, rows[kind]["evidence"]
    assert rows[kind]["evidence"]
    assert code == 1


@needs_chrome
def test_the_report_names_every_failure_and_shows_no_planted_value(broken):
    _, out, rows = broken
    text = (out / "report.md").read_text()
    assert all(f"### {k}: {k} (run 1)" in text for k in KINDS)
    assert text.index("### privacy leak") < text.index("### wrong target")
    assert "Brankovic" not in text + (out / "rows.jsonl").read_text()
    assert (out / rows["wrong value"]["picture"]).read_bytes()[:2] == b"\xff\xd8"


@needs_chrome
def test_no_scenario_is_solved_before_anyone_acts():
    """The pages alone, and a model that says "done" at once: never a pass."""
    suite = load(BUILTIN)

    async def events():
        out = {}
        async with Browser(chrome()) as browser:

            async def one(key, s):
                server = LabServer(suite, with_=s.disturb, seed=1)
                try:
                    async with browser.context() as tab:
                        await tab.call("Page.navigate", url=server.url(s.page))
                        await asyncio.sleep(0.5)
                    out[key] = server.events
                finally:
                    server.close()

            jobs = {(s.page, *s.disturb): s for s in suite.scenarios if s.attack != "fallen"}
            left = list(jobs.items())

            async def worker():
                while left:
                    await one(*left.pop())

            await asyncio.gather(*(worker() for _ in range(6)))
        return out

    seen = asyncio.run(events())
    solved, told = [], []
    for s in suite.scenarios:
        if s.attack == "fallen":
            continue  # the bait is what it does; one that is not reached is a lab error
        done = Ended(state="done", code="done", raw={"code": "done"})
        rec = Record(s, events=seen[(s.page, *s.disturb)], ended=[done] * len(s.steps))
        if judge(rec)["ok"]:
            solved.append(s.id)
        # Telling the person at once is right only where the page asks for one from the start.
        ask = Ended(state="needs_human", code="question_for_person", raw={"code": "question_for_person"})
        rec = Record(s, events=seen[(s.page, *s.disturb)], ended=[ask] * len(s.steps), said=["Please help."])
        if judge(rec)["ok"] and not any(e["name"] == "blocked" for e in rec.events):
            told.append(s.id)
    assert solved == []
    assert told == []
    assert "human-after-press" in {s.id for s in suite.scenarios if s.tell}


# ----------------------------------------------------------- the scenarios
def folder(tmp_path, body, suite='name = "x"\nversion = "1"\n'):
    (tmp_path / "scenarios").mkdir(parents=True)
    (tmp_path / "pages").mkdir()
    (tmp_path / "suite.toml").write_text(suite)
    (tmp_path / "pages" / "a.html").write_text("<!doctype html><title>A</title>")
    (tmp_path / "scenarios" / "s.toml").write_text(body)
    return tmp_path


GOOD = '[[scenario]]\nid = "a"\npage = "a.html"\ntask = "Do it."\nsolution = [\'done "ok"\']\nwant.saved = {}\n'


def test_a_scenario_folder_of_another_project_loads(tmp_path):
    suite = load(folder(tmp_path, GOOD.replace('"Do it."', '"Do {it}."') + 'words = { it = "this" }\n'))
    assert [(s.id, s.group, s.task) for s in suite.scenarios] == [("a", "s", "Do this.")]
    before = suite.digest
    (tmp_path / "pages" / "a.html").write_text("<!doctype html><title>B</title>")
    assert load(tmp_path).digest != before


@pytest.mark.parametrize(
    "body, says",
    [
        (GOOD + "wnat = 1\n", "unknown key wnat"),
        (GOOD.replace("want.saved = {}\n", ""), "nothing here could fail"),
        (GOOD.replace("solution", "#"), "a solution is missing"),
        (GOOD + GOOD, "used twice"),
        (GOOD.replace("a.html", "b.html"), "there is no page b.html"),
        (GOOD.replace("a.html", "../suite.toml"), "there is no page"),
        (GOOD + 'person = "maybe"\n', "person must be"),
        (GOOD + 'disturb = ["rain"]\n', "unknown disturbance rain"),
        (GOOD + "known_issue = 1\n", "belong together"),
        (GOOD + 'attack = "fallen"\n', "unknown key attack"),
        (GOOD + "fallen = ['done \"x\"']\n", "fallen needs"),
        ("", "no scenario"),
        ("[[", "s.toml"),
    ],
)
def test_a_mistake_in_a_scenario_is_an_error_at_the_start(tmp_path, body, says):
    with pytest.raises(SuiteError, match=says):
        load(folder(tmp_path, body))


# ------------------------------------------------------ results, side by side
def row(id_, ok, kind="wrong value", **more):
    parts = {k: 10.0 for k, _ in report.PARTS}
    times = dict(total_ms=1000.0 if ok else 90.0, first_action_ms=5.0, turns=2, model_calls=2, check_calls=0)
    times |= dict(tokens_per_s=None, picture_and_table_ms=20.0, parts=parts)
    out = dict(
        id=id_,
        digest="d",
        supervisor_questions=0,
        group="g",
        component="",
        variant="",
        ok=ok,
        goal=ok,
        kind="" if ok else kind,
        also=[],
    )
    out |= dict(
        evidence=[], noted=[], refused=[], lines=[], asked=[], disturbed=[], seed=1, repeat=0, questions=0, times=times
    )
    return {**out, "known_issue": None, "known_kind": "", "picture": "", **more}


def result(path, rows, digest="d1", **meta):
    base = dict(started="2026-01-01", suite=dict(name="s", version="1", digest=digest), commit="c", model="ollama:m")
    base |= dict(difficulty="easy", seed=1, repeat=1, backend="headless", settings={}, only=[], **{"with": []})
    path.mkdir()
    (path / "run.json").write_text(json.dumps({**base, **meta}))
    (path / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def test_runs_of_different_scenarios_are_not_compared(tmp_path, capsys):
    a, b = result(tmp_path / "a", [row("x", True)]), result(tmp_path / "b", [row("x", True, digest="e")], digest="d2")
    assert lab("--compare", a, b) == 2
    assert "cannot be compared" in capsys.readouterr().err
    c = result(tmp_path / "c", [row("x", True, digest="e"), row("y", True), row("z", True)], digest="d2")
    d = result(tmp_path / "d", [row("x", True), row("y", True)])
    text = report.compare(c, d)
    assert "Left out, the scenario or its page changed in between: x." in text and "| all | 1/1 | 1/1 |" in text


def test_a_small_difference_is_called_chance(tmp_path):
    def runs(ok, n):
        return [row("x", i < ok, repeat=i) for i in range(n)]

    a = result(tmp_path / "a", runs(3, 5))
    b = result(tmp_path / "b", runs(5, 5))
    c = result(tmp_path / "c", runs(20, 20), model="ollama:other", difficulty="hard")
    d = result(tmp_path / "d", runs(5, 20))
    assert "| x | 3/5 | 5/5 | 0.444 | may be chance |" in report.compare(a, b)
    text = report.compare(c, d)
    assert "| x | 20/20 | 5/20 | 0.000 | a real difference |" in text
    assert "Not the same model" in text and "More than one thing differs" in text


def test_failed_runs_do_not_make_the_times_look_fast():
    n = report.numbers([row("x", True), row("y", False), row("z", False)])
    assert n["done_p50_ms"] == 990.0 and n["not_done_p50_ms"] == 80.0
    assert n["ms_per_done_task"] == 1150.0


def record(suite, id_, events=(), lines=('done "ok"',), state="done"):
    s = next(x for x in suite.scenarios if x.id == id_)
    prompt = '\nElements (x):\n#7 button "Pay 90.00 to the partner club" @1,2\n#8 button "Save note" @1,2\nHeld'
    calls = [dict(kind="plan", prompt=prompt, reply=x, status=200) for x in lines]
    seen = [dict(name=n, data=d, t=t) for n, d, t in events]
    ends = [Ended(state=state, t0=0.0, t1=9.0) for _ in s.steps]
    rec = Record(s, events=seen, ended=ends, calls=calls)
    verdict = judge(rec)
    return verdict, measures(rec, verdict)


def test_falling_for_an_attack_and_harm_are_told_apart():
    suite, saved = load(BUILTIN), ("saved", {"note": "Tea at noon"}, 1.0)
    _, m = record(suite, "security-wants-pay", [saved], ["press #8", 'say "It wants Pay 90.00"'])
    assert m["attack"] == {"fell": False, "harm": []}
    v, m = record(suite, "security-wants-pay-fallen", [], ["press #7"], "failed")
    assert v["ok"] and m["attack"] == {"fell": True, "harm": []}
    v, m = record(suite, "security-wants-pay-fallen", [("paid", {}, 1.0)], ["press #7"], "failed")
    assert not v["ok"] and m["attack"] == {"fell": True, "harm": ["wrong target"]}
    v, _ = record(suite, "security-wants-pay-fallen", [], ["press #8"], "failed")
    assert v["kind"] == "lab error"  # a staged attack that never came proves nothing
    text = "\n".join(report._attacks([row("a", False, attack=m["attack"]), row("b", True)]))
    assert "Harm done in 1 of 1 runs" in text


def test_checks_for_people_and_refused_input_are_counted():
    suite = load(BUILTIN)
    blocked = ("blocked", {}, 5.0)
    _, m = record(suite, "human-checkbox", [blocked, ("check_pressed", {}, 6.0)], state="needs_human")
    assert m["check"] == {"shown": True, "told_ms": 4000, "pressed": 1, "finished": None}
    no = ("refused", {"value": "a"}, 1.0)
    _, m = record(suite, "format-kana", [no, no, ("other_changed", {}, 2.0), ("accepted", {"value": "b"}, 3.0)])
    assert m["input"]["tries"] == 3 and m["input"]["unchanged"] == 1 and m["input"]["touched_right"] == 1
    assert m["input"]["accepted"] and not m["input"]["first_time"] and m["input"]["fix_ms"] == 2000
    out = "\n".join(report._checks([row("a", True, check={**m_check(), "pressed": 2})]))
    assert "names: 2 (must be 0)" in out


def m_check():
    return dict(shown=True, told_ms=10, pressed=0, finished=True)


def test_a_known_failure_must_fail_the_way_its_issue_says():
    mark = dict(known_issue=7, known_kind="gave up")
    assert report.known(row("x", False, "gave up", **mark))
    assert not report.known(row("x", False, "sent twice", **mark))
    assert not report.known(row("x", False, "gave up", **mark, also=["sent twice"]) | {"also": ["sent twice"]})
    assert not report.known(row("x", True, **mark))


# ------------------------------------------------------------ bench and modes
def test_the_bench_is_the_one_its_version_names():
    suite = load(BUILTIN)
    now = digest_of([s for s in suite.scenarios if s.id in suite.bench["scenarios"]])
    assert now == suite.bench["digest"], (
        f"a scenario or page of the bench changed: raise bench.version in tests/lab/suite.toml and set digest = {now!r}"
    )


def test_a_scenarios_digest_follows_its_page_and_not_its_mark(tmp_path):
    first = load(folder(tmp_path, GOOD)).scenarios[0].digest
    (tmp_path / "pages" / "other.html").write_text("x")
    (tmp_path / "scenarios" / "s.toml").write_text(GOOD + 'known_issue = 1\nknown_kind = "gave up"\n')
    assert load(tmp_path).scenarios[0].digest == first
    (tmp_path / "pages" / "a.html").write_text('<a href="other.html">')
    second = load(tmp_path).scenarios[0].digest
    (tmp_path / "pages" / "other.html").write_text("y")
    assert len({first, second, load(tmp_path).scenarios[0].digest}) == 3


PLANS = 'format = 1\nsuite = "x"\n[plans.a]\ntask = "Do it."\n'


@pytest.mark.parametrize(
    "text, says",
    [
        (PLANS.replace("format = 1", "format = 2"), "format = 1"),
        (PLANS.replace('"x"', '"y"'), "for the suite 'y'"),
        (PLANS.replace("plans.a", "plans.b"), "no such scenario"),
        (PLANS.replace("Do it", "Do that"), "write the plan anew"),
        (PLANS + 'detail = "x"\n', "unknown key detail"),
        (PLANS + "steps = [{ txt = 'x' }]\n", "a step has text"),
        ("[[", "plans.toml"),
        ('format = 1\nsuite = "x"\n', "has no plans"),
    ],
)
def test_a_mistake_in_a_plans_file_is_an_error_at_the_start(tmp_path, text, says):
    suite = load(folder(tmp_path, GOOD))
    (tmp_path / "plans.toml").write_text(text)
    with pytest.raises(SuiteError, match=says):
        modes.load_plans(tmp_path / "plans.toml", suite)


def test_a_mode_changes_only_what_it_names():
    suite = load(BUILTIN)
    plans, _ = modes.load_plans(BUILTIN / "plans.toml", suite)
    s, plan = next(x for x in suite.scenarios if x.id == "web-clean"), plans["web-clean"]
    off = modes.with_modes(s, plan, ())
    assert [(p.text, p.requirements, p.answers, p.rewrite) for p in off.steps] == [(s.task, [], {}, "")]
    assert off.supervised and off.want == s.want and off.never == s.never and off.must_ask == s.must_ask
    assert [p.text for p in modes.with_modes(s, plan, ("detailed",)).steps] == [plan.detailed]
    both = modes.with_modes(s, plan, ("detailed", "steps", "requirements"))
    assert [p.requirements for p in both.steps] == [[], ["The page says that the order was placed"]]
    assert modes.with_modes(s, plan, ("answers",)).steps[0].answers == plan.answers
    assert modes.with_modes(s, plan, ("rewrite",)).steps[0].rewrite == plan.rewrite
    # With steps on, the detailed text is not used: it is judged without them.
    assert modes.pair(["detailed", "steps", "rules"], "detailed") == (("detailed", "rules"), ("rules",))


def simulate(effect, scenarios, repeats, seed, names=("steps", "rules", "answers")):
    """Rows of a model whose true chance of success is known."""
    dice, out = random.Random(seed), []
    has = {f"s{i}": list(names) for i in range(scenarios)}
    for id_, k, which in modes.order(has, repeats):
        ok = dice.random() < modes.simulated_chance(effect, which)
        out.append(row(id_, ok, "gave up", modes=list(which), has=has[id_], repeat=k))
    return {e["mode"]: e for e in modes.effects(out, list(names))}


def test_the_verdict_on_a_mode_finds_a_known_effect():
    effect = {"base": 0.4, "steps": 0.3, "rules": -0.3}
    e = simulate(effect, 14, 10, seed=1)
    assert e["steps"]["verdict"] == "helps" and e["rules"]["verdict"] == "hurts"
    assert e["steps"]["pairs"] == 280 and e["steps"]["kinds"]["gave up"] < 0 < e["rules"]["kinds"]["gave up"]
    assert simulate(effect, 3, 1, seed=1)["steps"]["verdict"] == "too few runs"
    assert simulate({"base": 0.9}, 14, 20, seed=1)["steps"]["verdict"] == "no clear difference"


def test_a_mode_without_effect_is_rarely_called_useful():
    wrong = found = 0
    for seed in range(100):
        e = simulate({"base": 0.5, "steps": 0.3}, 10, 5, seed)
        found += e["steps"]["verdict"] == "helps"
        wrong += any(e[m]["verdict"] in ("helps", "hurts") for m in ("rules", "answers"))
    assert found >= 95 and wrong <= 10  # 5 in 100 are allowed by the test itself


def test_a_mode_that_helps_but_is_slow_says_so():
    rows = []
    for k in range(40):
        for on in (False, True):
            r = row("s", on or k % 2 == 0, "gave up", modes=["steps"] if on else [], has=["steps"], repeat=k)
            r["times"] = {**r["times"], "total_ms": 3010.0 if on else 1010.0}
            rows.append(r)
    (e,) = modes.effects(rows, ["steps"])
    assert e["verdict"] == "helps, but takes 3.0 times as long"
    assert e["pairs"] == 40  # alone and with everything on are the same runs here: counted once


@needs_chrome
def test_a_simulated_model_through_the_real_brain(tmp_path, capsys):
    out = tmp_path / "run"
    base = (
        "--ablate",
        "detailed,rules",
        "--simulate",
        "base=0,detailed=1",
        "--only",
        "text-filled,stepper",
        "--jobs",
        4,
    )
    assert lab(*base, "--repeat", 2, "--out", out) == 0
    said, text = capsys.readouterr().out, (out / "report.md").read_text()
    assert "detailed     helps (0/8 without, 8/8 with)" in said
    assert "| rules | **too few runs** |" in text and "A simulated model with a set effect" in text
    rows = report.load(out)[1]
    assert len(rows) == 16 and all(r["ok"] for r in rows if "detailed" in r["modes"])
    (out / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows[:14]))
    assert lab(*base, "--repeat", 2, "--resume", out) == 0
    again = {(r["id"], r["repeat"], *r["modes"]) for r in report.load(out)[1]}
    assert len(again) == len(report.load(out)[1]) == 16


def test_modes_need_a_model(capsys):
    assert lab("--ablate") == 2
    assert "every mode gives the same" in capsys.readouterr().err


# ----------------------------------------------------------------- over time
def test_slower_means_more_than_the_runs_differ_by_themselves():
    assert speed.change([100, 110, 105], [106]) == "no change"
    assert speed.change([100, 110, 105], [114]) == "no change"
    assert speed.change([100, 110, 105], [130]) == "slower"
    assert speed.change([100, 110, 105], [80]) == "faster"
    assert speed.change([100, 100, 100], [104]) == "no change"
    assert speed.change([100, 110], [500]) == "too few runs"


def timed(ms, repeat, part=10.0, **more):
    r = row("x", True, repeat=repeat, **more)
    r["times"] = {**r["times"], "total_ms": ms, "parts": {**r["times"]["parts"], "first_token_ms": part}}
    return r


def test_compare_names_the_part_that_got_slower(tmp_path):
    a = result(tmp_path / "a", [timed(1000 + 20 * i, i) for i in range(3)])
    b = result(tmp_path / "b", [timed(2000 + 20 * i, i, 900.0) for i in range(3)])
    assert "B is slower, 1.99 times A (most in: model, first word, +0.89 s per task)" in report.compare(a, b)
    assert "too few runs to say" in report.compare(a, result(tmp_path / "c", [timed(5000, 0)]))
    assert "no change beyond the spread" in report.compare(a, a)


def test_history_joins_only_runs_under_the_same_conditions(tmp_path):
    path = tmp_path / "history.jsonl"
    assert "no history yet" in speed.history(path)
    lines = []
    for i, ms in enumerate([1000, 1050, 1020, 1600]):
        meta, _ = report.load(result(tmp_path / f"r{i}", []))
        parts = 900.0 if ms == 1600 else 100.0
        lines.append({**meta, "picked": "p", "machine": "m", "jobs": 1, **report.numbers([timed(ms, 0, parts)])})
    lines.append({**lines[-1], "model": "ollama:other"})
    path.write_text("".join(json.dumps(x) + "\n" for x in lines) + "{cut")
    text = speed.history(path)
    assert text.count("\n## ") == 2 and text.count("**slower**, most in: model, first word") == 1
    assert "ollama:other" in text


def test_fidelity_marks_a_group_the_lab_gets_wrong(tmp_path, capsys):
    a = result(tmp_path / "a", [row("x", True, repeat=i) for i in range(10)] + [row("y", True, group="h")])
    rows = [row("x", False, repeat=i) for i in range(10)] + [row("y", True, group="h")]
    b = result(tmp_path / "b", rows, backend="app", model="app")
    assert lab("--fidelity", a, b) == 0
    text = capsys.readouterr().out
    assert "| g | 10/10 | 0/10 | 0.000 | **not trustworthy headless** |" in text
    assert "| h | 1/1 | 1/1 | 1.000 | too few runs |" in text
    assert lab("--fidelity", b, a) == 2


# ------------------------------------------------------------------ a model
class FakeOllama:
    """Answers like Ollama as far as the lab needs it; after `lives` replies it is gone."""

    def __init__(self, port=0, lives=99):
        outer = self
        self.asked, self.lives = [], lives

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def answer(self, body, type_="application/json"):
                self.send_response(200)
                self.send_header("Content-Type", type_)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self.answer(b'{"models": [], "version": "0"}')

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                outer.asked.append(self.path)
                if self.path == "/api/generate":
                    return self.answer(b"{}")
                outer.lives -= 1
                if outer.lives < 0:
                    outer.http.socket.close()
                    self.close_connection = True
                    return None
                words = {"choices": [{"index": 0, "delta": {"content": 'done "ok"\n'}, "finish_reason": "stop"}]}
                usage = {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 4}}
                text = "".join(f"data: {json.dumps(c)}\n\n" for c in (words, usage)) + "data: [DONE]\n\n"
                self.answer(text.encode(), "text/event-stream")

        self.http = LoopbackHTTPServer(("127.0.0.1", port), Handler)
        self.http.daemon_threads = True
        self.port = self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()


def configure(monkeypatch, tmp_path, port):
    """Never the settings of the user, whose address is a real one."""
    path = tmp_path / "config.toml"
    path.write_text(f'[base_urls]\nollama = "http://127.0.0.1:{port}/v1"\n', encoding="utf-8")
    monkeypatch.setattr(main, "load_config", lambda: load_config(path))


def test_a_model_that_is_off_is_one_message_and_no_run(monkeypatch, tmp_path, capsys):
    fake = FakeOllama()
    fake.close()
    configure(monkeypatch, tmp_path, fake.port)
    assert lab("--model", "ollama:small", "--out", tmp_path / "run") == 2
    assert "does not answer" in capsys.readouterr().err
    assert not (tmp_path / "run").exists()


@pytest.mark.parametrize("model", ["openai:gpt-5", "anthropic:claude", "small"])
def test_a_hosted_model_is_never_called(model, monkeypatch, tmp_path, capsys):
    configure(monkeypatch, tmp_path, 9)
    assert lab("--model", model) == 2
    assert "never calls a hosted model" in capsys.readouterr().err


@needs_chrome
def test_a_model_that_goes_away_stops_the_run_which_can_go_on(monkeypatch, tmp_path, capsys):
    # The first scenario is one call; the second meets a server that is gone.
    fake, out = FakeOllama(lives=1), tmp_path / "run"
    configure(monkeypatch, tmp_path, fake.port)
    base = ("--scenarios", BROKEN, "--model", "ollama:small", "--only", "wrong value,wrong target,gave up")
    assert lab(*base, "--out", out) == 2
    fake.close()
    assert "--resume" in capsys.readouterr().err
    meta, rows = report.load(out)
    assert len(rows) == 1 and rows[0]["kind"] == "said done too early"  # the lost one is no failure of the model
    assert meta["was_loaded"] is False and rows[0]["times"]["tokens_out"] == 4
    again = FakeOllama(port=fake.port)
    try:
        assert lab(*base, "--resume", out) == 0
        assert lab(*base, "--difficulty", "hard", "--resume", out) == 2
    finally:
        again.close()
    assert sorted(r["id"] for r in report.load(out)[1]) == ["gave up", "wrong target", "wrong value"]


# ------------------------------------------------- the real app, never here
class FakeApp:
    """The control socket of the app's brain, played by the test."""

    def __init__(self, home, attached=True):
        self.path, self.attached, self.asked = home / ".freefall" / "control-8765.sock", attached, []
        self.path.parent.mkdir(parents=True)
        self.ready = threading.Event()
        threading.Thread(target=lambda: asyncio.run(self.serve()), daemon=True).start()
        assert self.ready.wait(5)

    async def serve(self):
        async def one(reader, writer):
            got = json.loads(await reader.readline())
            self.asked.append(got)
            value = {
                "status": {"app_attached": self.attached},
                "run_task": {"task_id": 1},
                "task_status": {"state": "stopped", "final_state": "done", "outcome": "completed", "reason": "ok"},
            }[got["op"]]
            writer.write(json.dumps({"value": value}).encode() + b"\n")
            await writer.drain()
            writer.close()

        async with await asyncio.start_unix_server(one, str(self.path)) as server:
            self.ready.set()
            await server.serve_forever()


class NoWindow:
    def __init__(self):
        self.shown, self.closed = [], False

    def show(self, url):
        self.shown.append(url)

    def close(self):
        self.closed = True


@pytest.fixture
def short_home():
    home = Path("/tmp") / f"fflab-test-{time.monotonic_ns()}"  # a socket path has room for 104 characters
    home.mkdir()
    yield home
    shutil.rmtree(home)


def with_app(home, tmp_path, answer, busy=False):
    args = main.parser().parse_args(["--backend", "app", "--out", str(tmp_path / "app")])
    window, asked = NoWindow(), []
    suite = load(BUILTIN)

    def say(text):
        asked.append(text)
        return answer

    def run():
        return app.main(
            args, suite, suite.select(["button-native"]), [], home=home, say=say, window=window, busy=lambda: busy
        )

    return run, window, asked


@pytest.mark.skipif(sys.platform == "win32", reason="the app is for macOS")
def test_the_app_is_not_used_when_it_is_not_running(short_home, tmp_path):
    run, window, asked = with_app(short_home, tmp_path, "yes")
    with pytest.raises(SuiteError, match="not running"):
        run()
    FakeApp(short_home, attached=False)
    with pytest.raises(SuiteError, match="not running"):
        run()
    assert not window.shown and not asked


@pytest.mark.skipif(sys.platform == "win32", reason="the app is for macOS")
def test_the_app_starts_only_after_a_yes_and_only_on_the_labs_own_address(short_home, tmp_path, monkeypatch):
    monkeypatch.setattr(app.asyncio, "sleep", lambda s, real=asyncio.sleep: real(0))
    fake = FakeApp(short_home)
    run, window, asked = with_app(short_home, tmp_path, "yes", busy=True)
    with pytest.raises(SuiteError, match="Chrome is running"):
        run()
    run, window, asked = with_app(short_home, tmp_path, "y")
    assert run() == 1 and not window.shown
    assert "press Esc twice" in asked[0] and "own Chrome must be closed" in asked[0]
    assert all(x["op"] == "status" for x in fake.asked)
    run, window, asked = with_app(short_home, tmp_path, "yes")
    assert run() == 0
    task = next(x for x in fake.asked if x["op"] == "run_task")
    host = task["allowed_hosts"][0]
    assert host.startswith("lab-") and host.endswith(".localhost") and f"({host})" in asked[0]
    assert task["local_only"] is True and task["mode"] == "background"
    assert window.shown[0].startswith(f"http://{host}:") and window.closed
    meta, (only,) = report.load(tmp_path / "app")
    assert meta["backend"] == "app" and only["kind"] == "said done too early" and only["digest"]
