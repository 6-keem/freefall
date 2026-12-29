"""A box that came up between a frame and the element table read for it
(issue #90): it is in the table only, so the press that closes it changes no
picture. The next table, without the box, shows the press worked. A screen
that did not change keeps the element and is still no change. No model, no
network, no OS input."""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.act.executor import ExecResult
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from freefall.types import Frame
from test_brain import DISPLAY, make

W, H = 1280, 831
NAME = {"n": 1, "role": "AXTextField", "title": "Name", "x": 40, "y": 120, "w": 600, "h": 40}
ORDER = {"n": 2, "role": "AXButton", "title": "Order", "x": 660, "y": 120, "w": 120, "h": 40}
CLOSE = {"n": 3, "role": "AXButton", "title": "Close offer", "x": 400, "y": 300, "w": 30, "h": 30}


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def table(name, seq, *els):
    return {"table": name, "frame_seq": seq, "frame": [W, H], "elements": [dict(e) for e in els]}


def run(after, script=("press #3\n", 'done "ordered"\n'), seen=None):
    """`press #3` on the box, then done. `after(brain)`: what the client sends
    once the press ran: a heartbeat frame (the same picture) and its table."""
    brain, *_ = make(
        list(script),
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        dry_run=False,
        app_response_timeout_s=0.05,
        early_done_threshold=None,
    )
    brain.elements = ElementStore()
    brain.elements.receive(table("e1", brain.ring.newest().seq, NAME, ORDER, CLOSE))
    execute = brain.executor.execute

    async def press(cmd, frame):
        if cmd.verb != "el_press":
            return await execute(cmd, frame)
        seq = brain.ring.seq + 1
        brain.ring.push(Frame(b"\xff\xd8jpeg", W, H, brain.clock.now(), display=DISPLAY, changed=False), seq=seq)
        brain.elements.receive(after(seq))
        return ExecResult(cmd)  # the client pressed it

    brain.executor.execute = press
    if seen:
        seen(brain)
    result = asyncio.run(brain.run("Order the chairs."))
    return brain.outcome, result


def test_the_box_gone_from_the_next_table_counts_as_a_change():
    out, _ = run(lambda seq: table("e2", seq, NAME, ORDER))
    assert (out.state, out.code) == ("done", "done")


def test_an_unchanged_table_is_still_no_change():
    out, _ = run(lambda seq: {"table": "e1", "frame_seq": seq, "frame": [W, H], "unchanged": True})
    assert out.code == "no_effect"  # upstream: done again with no change since


def test_a_new_table_that_still_has_the_element_is_still_no_change():
    out, _ = run(lambda seq: table("e2", seq, NAME, ORDER, dict(CLOSE, n=7)))
    assert out.code == "no_effect"  # upstream: done again with no change since


def test_a_cut_table_without_the_element_is_still_no_change():
    out, _ = run(lambda seq: dict(table("e2", seq, NAME, ORDER), truncated=True))
    assert out.code == "no_effect"  # upstream: done again with no change since


def test_a_done_after_the_press_in_the_same_reply_is_taken():
    out, result = run(lambda seq: table("e2", seq, NAME, ORDER), script=['press #3\ndone "closed"\n', 'done "again"\n'])
    assert result.summary == "closed" and out.code == "done"


def test_a_press_that_did_nothing_keeps_its_verdict_when_a_later_one_changes_the_table():
    """The step verdict is judged on the table before the next line, not on the run's last table."""
    tables = iter(
        [
            lambda seq: {"table": "e1", "frame_seq": seq, "frame": [W, H], "unchanged": True},  # press #3: nothing
            lambda seq: table("e3", seq, dict(NAME, title="Thanks")),  # press #2: the next page, all new
        ]
    )
    brain = {}

    def after(seq):
        return next(tables)(seq)

    def keep(b):
        brain["b"] = b

    run(after, script=("press #3\n", "press #2\n", 'done "ordered"\n'), seen=keep)
    verdicts = [t.extra["evidence"].verify for t in brain["b"].timings if "evidence" in t.extra]
    assert verdicts == ["no_change", "changed"]
