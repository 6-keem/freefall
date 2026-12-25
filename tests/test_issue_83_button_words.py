"""Issue #83: the words on a button say what it does, not who gets the
message. "Check the message" was read as the name Check, and with the task
"Send this message to Mina." the press was refused without asking. It is
asked now; a control that does name someone else is still refused."""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.decide.local import LocalDecider
from freefall.elements import parse_table
from freefall.safety.gate import SafetyGate
from test_elements import payload

TASK = "Send this message to Mina."


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def _assess(name, role="AXButton", task=TASK, decider=None, **kw):
    table = parse_table(payload(dict(n=1, role=role, title=name, x=2, y=2, w=24, h=8, **kw)))
    gate = SafetyGate(decider or LocalDecider(), platform="macos")
    cmd = parse_line("press #1", elements=table, width=1280, height=800)
    return asyncio.run(gate.assess(cmd, None, f"Task: {task}", task=task))


@pytest.mark.parametrize("name", ["Check the message", "Review Draft", "Preview", "Send", "Send it now"])
@pytest.mark.parametrize("decider", [None, FakeDecider({"risk": 4})])
def test_a_buttons_words_are_not_a_recipient(name, decider):
    v = _assess(name, decider=decider)
    assert v.action == "confirm", (name, v.reason)
    assert "not the one the task names" not in v.reason


def test_a_control_that_names_someone_else_is_still_refused():
    for name, role, kw in (
        ("Send to Priya", "AXButton", {}),
        ("Reply to Priya", "AXButton", {}),
        ("Call 010-1234-5678", "AXButton", {}),
        ("Send to sam@example.com", "AXButton", {}),
        ("Send", "AXButton", {"dialog": "Send to Priya?"}),
        ("Priya", "AXRow", {}),
        ("Chat with Priya", "AXGroup", {}),
    ):
        v = _assess(name, role, decider=FakeDecider({"risk": 4}), **kw)
        assert v.action == "deny" and "not the one the task names" in v.reason, (name, role, v.reason)


def test_a_payment_to_someone_else_asks_and_says_so():
    # A payment always asks; the person reads why to doubt it.
    v = _assess("Pay Priya", decider=FakeDecider({"risk": 4}))
    assert v.action == "confirm" and v.force and "Priya, not the one the task names" in v.reason


def test_the_right_name_on_a_button_still_matches():
    v = _assess("Send to Mina", decider=FakeDecider({"risk": 4}))
    assert v.action == "confirm" and "the target matches" in v.reason
