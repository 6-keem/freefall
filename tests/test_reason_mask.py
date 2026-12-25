"""What past lines quote from the screen (a refusal reason, an error, typed
words, a note) reaches a model, the run log and a receipt masked, and a hosted
planner or checker gets no words of a turn that was kept on this computer. The
gate and the person still see the real text. All values are invented."""

import asyncio
import json
import re
from dataclasses import asdict
from pathlib import Path

import pytest
from freefall.act.executor import ExecResult, Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.brain.loop import RunResult
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import MUTATING
from freefall.decide.fake import FakeDecider
from freefall.decide.local import LocalDecider
from freefall.elements import ElementStore
from freefall.privacy_route import LEFT_OUT, PrivacyRouter, Route, local_line
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.telemetry import Telemetry
from test_brain import DISPLAY
from freefall.types import Frame

# A name no pattern finds, next to a number one does.
PEOPLE = [("김하늘", "010-9876-5432"), ("山田花子", "090-1111-2222"), ("Harriet Vane", "harriet@example.com")]
TASK = "Send the report to Anna Smith"
NEXT = {"role": "AXButton", "title": "Next"}
PRIVATE_FIELD = {"role": "AXTextField", "label": "氏名", "value": "x"}


class Recorder(FakeDecider):
    name = "hosted:test"

    def __init__(self):
        super().__init__({"risk": 0, "step_done": 0.9, "target_matches": 0.0})
        self.read = []

    async def decide(self, questions, text="", images=(), **kw):
        self.read.append(json.dumps([text, kw], ensure_ascii=False))
        return await super().decide(questions, text=text, images=images, **kw)


def build(cloud, local, tables, tmp_path, *, error=None, confirm=None, decider=None, **cfg):
    clock, ring, ks = SessionClock(), FrameRing(), KillSwitch()
    decider = decider or Recorder()
    hosted, near = FakeProvider(script=cloud, chunk=5), FakeProvider(script=local or [""], chunk=5)
    log = Telemetry(tmp_path / "runs", clock)
    brain = Brain(
        provider=hosted,
        decider=decider,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, ks),
        gate=SafetyGate(decider, live=True, confirm=confirm),
        clock=clock,
        killswitch=ks,
        telemetry=log,
        printer=lambda msg: None,
        elements=ElementStore(),
        config=BrainConfig(
            dry_run=False,
            max_turns=len(tables),
            verify_done=False,
            early_done_threshold=None,
            replan_check=False,
            app_response_timeout_s=0.01,
            receipts_dir=str(tmp_path / "receipts"),
            **cfg,
        ),
        router=PrivacyRouter(Route("local", near, FakeDecider({"risk": 0, "target_matches": 0.0})))
        if local is not None
        else None,
    )
    brain.stops_on_refused_line = False
    left = list(tables)

    def show():
        frame = Frame(b"\xff\xd8" + bytes([len(left)]), 1280, 831, clock.now(), display=DISPLAY)
        seq = ring.push(frame).seq
        els = [{"n": i + 1, "x": 10, "y": 10 + 40 * i, "w": 300, "h": 30, **e} for i, e in enumerate(left.pop(0))]
        brain.elements.receive({"table": f"t{seq}", "frame_seq": seq, "frame": [1280, 831], "elements": els})

    turn = brain._turn

    async def one(n):
        show()
        return await turn(n)

    async def execute(cmd, frame):
        fails = cmd.verb in MUTATING and brain.router is not None and brain.router.last == "local"
        return ExecResult(cmd, posted_t=clock.now(), error=error if fails else None)

    ring.push(Frame(b"\xff\xd8first", 1280, 831, clock.now(), display=DISPLAY))
    brain._turn, brain.executor.execute = one, execute
    return brain, hosted, near, decider


def go(brain, tmp_path, task=TASK):
    asyncio.run(brain.run(task))
    kept = [p.read_text(encoding="utf-8") for d in ("runs", "receipts") for p in Path(tmp_path / d).glob("*.json*")]
    assert len(kept) == 2
    return "".join(json.dumps(json.loads(line), ensure_ascii=False) for line in kept[0].splitlines()) + kept[1]


def told(provider):
    return [m.content for c in provider.calls for m in c["messages"]]


@pytest.mark.parametrize("name, number", PEOPLE)
def test_a_reason_reaches_a_hosted_planner_with_labels(tmp_path, name, number):
    async def no(cmd, verdict):
        return False

    delete = {"role": "AXButton", "title": f"Delete {name} {number}"}
    brain, hosted, _, decider = build(
        ["press #1\n", 'done "ok"\n'], None, [[delete], [NEXT]], tmp_path, confirm=no, redact_screen="on"
    )
    kept = go(brain, tmp_path)
    pieces = re.findall(r"\w+", number)
    reason = brain.confirmed[0]  # what the gate judged: "the screen shows 010, 5432, ..."
    assert "(denied: the screen shows" in reason and any(p in reason for p in pieces)
    assert "(denied: the screen shows [private]" in told(hosted)[-1]
    line = next(line for line in told(hosted)[-1].splitlines() if line.startswith("Confirmed")).split(": ", 1)[1]
    assert not any(p in line for p in pieces)
    for text in [*told(hosted), *decider.read, kept, json.dumps(asdict(brain.outcome), ensure_ascii=False)]:
        assert number not in text


@pytest.mark.parametrize("name, number", PEOPLE)
def test_a_hosted_turn_gets_no_words_of_a_local_one(tmp_path, name, number):
    send = {"role": "AXButton", "title": f"Send to {name} {number}"}
    lines = f'note "met {name}"\ntask add "call {name}"\npress #1\ntype #2 "{name}"\n'
    brain, hosted, near, decider = build(
        ["press #1\n", 'done "ok"\n'],
        [lines, f'inspect 1 1 90 90\nscroll 5 5 0 9\ntype {name}\npress "{name}"\n'],
        [[send, PRIVATE_FIELD], [send, PRIVATE_FIELD], [NEXT], [NEXT]],
        tmp_path,
        error=f'no field near "{name}" {number}',
    )
    go(brain, tmp_path)
    assert len(near.calls) == 2 and len(hosted.calls) == 2
    assert name in told(near)[-1]  # the planner here still reads its own words
    assert number not in "".join(told(near)[1:2])
    for text in [*told(hosted), *decider.read]:
        assert name not in text and number not in text
    first = told(hosted)[1]
    assert "press #1 (denied)" in first and "type #2 (error)" in first and LEFT_OUT in first
    assert "Recent:" in "".join(decider.read)
    assert hosted.calls[0]["images"] == 1  # no zoom into the private screen


@pytest.mark.parametrize("name, number", PEOPLE)
def test_the_person_is_asked_with_the_real_text(tmp_path, name, number):
    asked = []

    async def confirm(cmd, verdict):
        asked.append(f"{cmd.args['element']['title']} | {verdict.reason}")
        return True

    delete = {"role": "AXButton", "title": f"Delete {name} {number}"}
    brain, _, _, decider = build(
        ["press #1\n", 'done "ok"\n'], None, [[delete], [NEXT]], tmp_path, confirm=confirm, redact_screen="on"
    )
    go(brain, tmp_path, "tidy up")
    assert len(asked) == 1 and asked[0].count(number) == 2 and name in asked[0]
    assert decider.read and not any(number in text for text in decider.read)


def test_the_offline_checker_reads_the_real_text(tmp_path):
    offline = LocalDecider()
    brain, *_ = build([""], [], [[NEXT]], tmp_path, decider=offline)
    assert brain.cloud.decider.inner is offline
    brain, *_ = build([""], None, [[NEXT]], tmp_path / "b", decider=offline, redact_screen="on")
    assert brain.decider is offline and brain.gate.decider is offline


@pytest.mark.parametrize(
    "line, kept",
    [
        ("press #3 (ok)", "press #3 (ok)"),
        ("press cmd+s (ok, would ask user)", "press cmd+s (ok)"),
        ('press #3 (denied: the screen shows button "Kim (ok)", not Lee)', "press #3 (denied)"),
        ("click 10 20 left (error: near Kim (ok))", "click 10 20 left (error)"),
        ('type #4 "Kim (ok) x" (error: no field)', "type #4 (error)"),
        ("type Kim Lee (ok)", "type (ok)"),
        ("wait 5 kim (ok)", "wait (ok)"),
        ("scroll 1 2 3 4 kim (ok)", "scroll (ok)"),
        ('open "Kim" (refused: Kim is not allowed)', "open (refused)"),
        ("김하늘 (ok)", LEFT_OUT),
    ],
)
def test_a_local_line_keeps_the_action_and_a_fixed_word(line, kept):
    assert local_line(line) == kept


def test_the_closing_text_of_a_local_turn_stays_out_of_later_tasks(tmp_path):
    brain, *_ = build([""], [""], [[NEXT]], tmp_path)
    ended = RunResult(status="done", summary="Saved 김하늘 010-9876-5432")
    brain.router.last = "cloud"
    assert brain.closing_text(ended.summary, ended) == "Saved 김하늘 [PHONE_1]"
    brain.router.last = "local"
    assert "김하늘" not in brain.closing_text(ended.summary, ended)
