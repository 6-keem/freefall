"""Issue #18: a click's receipt step says what the repeated-step guard decided,
in counts and fixed words only. Every private string here is invented."""

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

import pytest
from freefall import evidence
from freefall.act.executor import ExecResult
from freefall.brain.click_verdicts import FALLBACKS, KEYS, ROLES
from freefall.brain.ui_rules import KINDS
from freefall.commands import MUTATING
from freefall.elements import ElementStore
from freefall.types import Frame
from test_action_verify import H, W, frame, shot
from test_brain import DISPLAY, _live

SECRET = "Zanzibar-Quokka"
BUTTON = {"n": 7, "role": "AXButton", "title": SECRET, "value": SECRET, "x": 180, "y": 380, "w": 100, "h": 40}
CLICK = "click 236 415\n"


def run(script, tmp_path, *els, after=lambda n, now: [], turns=6, **cfg):
    """The brain and its receipt; `after(n, now)`: frames shown after the n-th action."""
    receipts = str(tmp_path / "receipts")
    brain, *_ = _live(script, max_turns=turns, **{"receipts_dir": receipts, **cfg})
    brain.ring.push(frame(brain, shot()))
    brain.elements = ElementStore()
    table = {"table": "e1", "frame_seq": 0, "frame": [W, H], "elements": list(els or [BUTTON])}
    brain.elements.receive(table)
    n = 0

    async def execute(cmd, f):
        nonlocal n
        if cmd.verb in MUTATING:
            n += 1
            for new in after(n, brain.clock.now()):
                brain.ring.push(new)
        return ExecResult(cmd, posted_t=brain.clock.now())

    brain.executor.execute = execute
    wait = brain.elements.wait_for

    async def fits(seq, *a):
        brain.elements.latest.frame_seq = seq
        return await wait(seq, *a)

    brain.elements.wait_for = fits
    asyncio.run(brain.run("go on"))
    if not brain.receipt_path:
        return brain, None
    return brain, json.loads(Path(brain.receipt_path).read_text(encoding="utf-8"))


def clicks(receipt):
    return [s["click"] for s in receipt["steps"] if s["click"]]


def allowed(click):
    assert set(click) == set(KEYS)
    for key in ("repeat", "same_screen", "same_screen_still", "moving_cells"):
        assert click[key] is None or type(click[key]) is int
    assert click["near_moving"] in (None, True, False)
    assert click["role"] in ROLES | {"other", "none"} and click["ui"] in {*KINDS, "none"}
    assert click["outcome"] in ("sent", "warned", "stopped") and click["fallback"] in FALLBACKS


def test_a_dead_click_is_sent_then_switched_then_stopped(tmp_path):
    _, receipt = run(CLICK, tmp_path)
    got = clicks(receipt)
    for click in got:
        allowed(click)
    assert [c["outcome"] for c in got] == ["sent", "warned", "stopped"]
    assert [c["fallback"] for c in got] == ["not_needed", "switched", "not_needed"]
    assert [(c["repeat"], c["same_screen"]) for c in got] == [(1, None), (2, 1), (3, 2)]
    assert {c["role"] for c in got} == {"button"}


@pytest.mark.parametrize("at, near", [("click 236 415\n", False), ("click 1230 40\n", True)])
def test_a_clock_is_counted_as_moving_and_near_only_beside_the_click(tmp_path, at, near):
    def clock(n, now):
        return [
            Frame(shot(clock=(4 * n + k) % 13), W, H, now + s, display=DISPLAY) for k, s in enumerate((0.3, 1.5, 2.5))
        ]

    brain, receipt = run(at, tmp_path, after=clock, turns=8)
    got = clicks(receipt)
    last = got[-1]
    allowed(last)
    assert last["moving_cells"] > 0 and last["near_moving"] is near
    if near:
        assert last["outcome"] == "warned" and last["same_screen_still"] == 0
    else:
        assert last["outcome"] == "stopped" and last["same_screen_still"] == 4 == last["repeat"] - 1
    assert last["same_screen"] == 0


@pytest.mark.parametrize(
    "els, why",
    [
        ([dict(BUTTON, x=600)], "no_element"),
        ([BUTTON, dict(BUTTON, n=8, x=200)], "several_elements"),
        ([dict(BUTTON, role="AXSlider")], "role"),
        ([dict(BUTTON, role=SECRET)], "role"),
        ([dict(BUTTON, enabled=False)], "disabled"),
        ([BUTTON, dict(BUTTON, n=8, x=700, layer="dialog")], "may_be_covered"),
    ],
)
def test_why_a_dead_click_was_not_switched(tmp_path, els, why):
    _, receipt = run(CLICK, tmp_path, *els, turns=2)
    first, second = clicks(receipt)
    allowed(second)
    assert (first["fallback"], second["fallback"]) == ("not_needed", why)
    if els[0]["role"] == SECRET:
        assert second["role"] == "other"


def test_other_reasons(tmp_path):
    _, receipt = run([CLICK, "click 230 400\n"], tmp_path, turns=2)
    assert clicks(receipt)[1]["fallback"] == "different_click"
    _, receipt = run("click 236 415 right\n", tmp_path, turns=2)
    assert clicks(receipt)[1]["fallback"] == "not_plain_left_click"


def test_nothing_private_is_written(tmp_path):
    ancestor = dict(BUTTON, ancestor=SECRET, label=SECRET, help=SECRET, id=SECRET, window=SECRET, url=SECRET)
    odd = dict(ancestor, n=8, x=600, role=SECRET)
    script = [f'{CLICK}type "{SECRET}"\n', "click 650 400\n", CLICK, CLICK]
    brain, receipt = run(script, tmp_path, ancestor, odd, turns=4)
    got = clicks(receipt)
    assert len(got) == 4 and "other" in {c["role"] for c in got}
    for click in got:
        allowed(click)
    assert SECRET.lower() not in Path(brain.receipt_path).read_text(encoding="utf-8").lower()
    typed = [s for s in receipt["steps"] if s["verb"] == "type"]
    assert typed and all(s["click"] is None for s in typed)


def test_it_follows_the_receipt_setting_and_stays_out_of_the_run_log(tmp_path):
    class Log:
        def __init__(self):
            self.events = []

        def event(self, type_, **fields):
            self.events.append((type_, fields))

    brain, receipt = run(CLICK, tmp_path, receipts_dir="")
    assert receipt is None and not list(tmp_path.iterdir())
    assert all(t.extra["evidence"].click is None for t in brain.timings if "evidence" in t.extra)

    brain, *_ = _live(CLICK, receipts_dir=str(tmp_path / "r"))
    brain.telemetry = log = Log()
    brain.ring.push(frame(brain, shot()))
    asyncio.run(brain.run("go on"))
    assert brain.receipt_path and "same_screen" not in json.dumps(log.events, default=str)


def test_old_and_new_step_records_read_the_same():
    new = evidence.Step(1, 0, "click 1 2", "click", "acked", "changed", click=dict.fromkeys(KEYS))
    old = asdict(new)
    del old["click"]
    old = evidence.Step(**old)
    assert old.click is None and evidence.Step(**asdict(new)) == new
    judged = [evidence.outcome("done", "ok", None, 0.9, [s]) for s in (old, new)]
    assert judged[0] == judged[1]
