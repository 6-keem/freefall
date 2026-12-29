"""Issue #3: a coordinate click that did nothing is repeated once as an element
press, only when one control is under the point and never after a late answer."""

import asyncio

import pytest
from freefall.act.executor import ExecResult
from freefall.commands import MUTATING
from freefall.elements import ElementStore
from test_action_verify import frame, shot, text_of
from test_brain import _live

BUTTON = {"n": 7, "role": "AXButton", "title": "Next", "x": 180, "y": 380, "w": 100, "h": 40}
CLICK = "click 236 415\n"


def setup(script, *els, turns=2, **cfg):
    """A brain whose client sent `els`; returns the lines that went out."""
    brain, provider, _, _ = _live(script, max_turns=turns, **cfg)
    brain.ring.push(frame(brain, shot()))
    brain.elements = ElementStore()
    brain.elements.receive(
        {"table": "e1", "frame_seq": brain.ring.seq, "frame": [1280, 831], "elements": list(els or [BUTTON])}
    )
    sent = []

    async def execute(cmd, f):
        if cmd.verb in MUTATING:
            sent.append(cmd.raw)
        return ExecResult(cmd, posted_t=brain.clock.now())

    brain.executor.execute = execute
    return brain, provider, sent


def run(brain):
    return asyncio.run(brain.run("go on"))


def test_a_dead_click_is_repeated_as_an_element_press():
    brain, provider, sent = setup([CLICK, CLICK, 'say "Dead"\n'], turns=3)
    result = run(brain)
    assert sent == ["click 236 415", "press #7"]
    assert [t.command for t in result.timings][:2] == sent
    assert "turned into press #7" in text_of(provider.calls[2])


def test_it_is_tried_once_and_the_loop_guard_still_counts_the_click():
    brain, _, sent = setup(CLICK, turns=6)
    assert run(brain).status == "stuck" and sent == ["click 236 415", "press #7"]

    # Another screen resets the guard; the press is still not repeated.
    brain, _, sent = setup([CLICK, CLICK, "click 900 700\n", CLICK, CLICK], turns=5)
    execute = brain.executor.execute

    async def moves(cmd, f):
        res = await execute(cmd, f)
        if cmd.raw == "click 900 700":
            brain.ring.push(frame(brain, shot("page 2")))
            brain.elements.latest.frame_seq = brain.ring.seq
        return res

    brain.executor.execute = moves
    run(brain)
    # Upstream then skips the second identical dead click (recover_skipped).
    assert sent == ["click 236 415", "press #7", "click 900 700", "click 236 415"]


@pytest.mark.parametrize(
    "els",
    [
        [dict(BUTTON, x=600)],  # nothing under the point
        [BUTTON, dict(BUTTON, n=8, role="AXLink", x=200)],  # two controls
        [BUTTON, dict(BUTTON, n=8, role="AXRow", x=0, w=900)],  # a row around it
        [dict(BUTTON, role="AXSlider")],  # where it is pressed matters
        [dict(BUTTON, enabled=False)],
        [dict(BUTTON, source="text")],  # recognized text only
        [BUTTON, dict(BUTTON, n=8, title="OK", x=700, layer="dialog")],  # behind a dialog
    ],
)
def test_an_unclear_target_keeps_the_click(els):
    brain, _, sent = setup([CLICK, CLICK], *els)
    run(brain)
    assert sent == ["click 236 415"] * 2


@pytest.mark.parametrize("line", ["click 236 415 right\n", "click 236 415 x2\n", "double 236 415\n"])
def test_other_clicks_are_not_turned_into_a_press(line):
    brain, _, sent = setup([line, line])
    run(brain)
    assert sent == [line.strip()] * 2


def test_a_different_click_is_not_a_retry():
    brain, _, sent = setup([CLICK, "click 230 400\n"])
    run(brain)
    assert sent == ["click 236 415", "click 230 400"]


def test_a_late_answer_during_the_wait_sends_nothing_more():
    brain, _, sent = setup([CLICK, CLICK, 'say "Moved"\n'], turns=3)
    brain.cfg.app_response_timeout_s = 0.2
    execute = brain.executor.execute

    async def slow(cmd, f):
        asyncio.get_running_loop().call_later(0.45, lambda: brain.ring.push(frame(brain, shot("next"))))
        return await execute(cmd, f)

    brain.executor.execute = slow
    run(brain)
    assert sent == ["click 236 415"]


def gate_seen(brain, answer, before=lambda: None):
    """Record what the gate is asked about; `answer` to every element press."""
    asked, assess = [], brain.gate.assess

    async def spy(cmd, *a, **k):
        v = await assess(cmd, *a, **k)
        if cmd.verb == "el_press":
            asked.append(cmd.raw)
            before()
            v.action = answer
        return v

    brain.gate.assess = spy
    return asked


def test_a_late_answer_while_the_gate_checks_sends_nothing_more():
    brain, provider, sent = setup([CLICK, CLICK, 'say "Moved"\n'], turns=3)
    asked = gate_seen(brain, "allow", lambda: brain.ring.push(frame(brain, shot("next"))))
    run(brain)
    assert asked == ["press #7"] and sent == ["click 236 415"]
    assert "did not run: the screen changed" in text_of(provider.calls[2])


def test_a_press_the_gate_denies_is_not_sent():
    brain, _, sent = setup([CLICK, CLICK])
    asked = gate_seen(brain, "deny")
    run(brain)
    assert asked == ["press #7"] and sent == ["click 236 415"]


@pytest.mark.parametrize("yes", [True, False])
def test_a_risky_button_asks_again_for_the_press(yes):
    brain, _, sent = setup([CLICK, CLICK], dict(BUTTON, title="Delete"))
    asked = []

    async def confirm(cmd, verdict):
        asked.append(cmd.raw)
        return yes or cmd.verb == "click"

    brain.gate.live, brain.gate.confirm = True, confirm
    run(brain)
    assert asked == ["click 236 415", "press #7"]
    assert sent == asked[: 2 if yes else 1]
