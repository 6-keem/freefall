"""Issue #71: Japanese and Chinese are written without spaces, so a whole
step is one token. That token was read as a bare name ("the one the task
names"), and a line that needs a confirmation was then refused because the
screen did not show that "name". It is asked now, as with a space in it."""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.decide.local import LocalDecider, recipients_in, target_verdict
from freefall.safety.gate import SafetyGate
from freefall.elements import parse_table
from test_elements import payload


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


STEPS = [
    "音楽室の空き状況を開いてください。",
    "この内容で予約を確定してください",
    "田中さんにメッセージを送信して",
    "预订音乐室",
    "ส่งข้อความถึงสมชาย",
]


@pytest.mark.parametrize("step", STEPS)
def test_a_step_without_spaces_names_no_one(step):
    assert recipients_in(step) == set()
    assert target_verdict(step, 'link "施設予約"') == (0.5, "")


def _assess(task, name, role="AXLink", supervised=True):
    table = parse_table(payload(dict(n=1, role=role, title=name, x=2, y=2, w=24, h=8)))
    gate = SafetyGate(LocalDecider(), platform="macos")
    gate.supervised = supervised
    cmd = parse_line("press #1", elements=table, width=1280, height=800)
    return asyncio.run(gate.assess(cmd, None, f"Task: {task}", task=task))


@pytest.mark.parametrize("supervised", [True, False])
def test_a_line_that_needs_a_yes_is_asked_not_refused(supervised):
    for task in ("音楽室の空き状況を開いてください。", "この内容で予約を確定してください"):
        for name, role in (("施設予約", "AXLink"), ("予約を確定する", "AXButton"), ("送信", "AXButton")):
            v = _assess(task, name, role, supervised)
            assert v.action == "confirm", (task, name, v.reason)
            assert "not the one the task names" not in v.reason


def test_names_still_count():
    # A bare Latin or Korean name, a quoted name in any script, and a name after a cue.
    assert recipients_in("Anna") == {"anna"}
    assert recipients_in("Anna Muller") == {"anna", "muller"}
    assert recipients_in("김민수") == {"김민수"}
    assert recipients_in("tell Priya I'm late") == {"priya"}
    assert target_verdict('tell "安娜"', "聊天 - 安娜")[0] == 1.0
    # And a send into another person's chat is still refused for them.
    for task, chat in (("Anna", 'group "Chat with Priya"'), ("김민수", 'group "Chat with 이영희"')):
        gate = SafetyGate(FakeDecider({"risk": 4}), platform="macos")
        v = asyncio.run(gate.assess(parse_line("press return"), None, f"Task: {task}", task=task, under=chat))
        assert v.action == "deny" and "not the one the task names" in v.reason, task
