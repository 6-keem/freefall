"""Plain words with a space, typed right after a click into a field the element
table does not list (a Safari web field), go in without asking; commands, key
presses and terminals still ask."""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import SafetyGate, plain_words


@pytest.fixture(autouse=True)
def _mac(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def verdict(line, after_click=True, app="com.apple.Safari", **kw):
    g = SafetyGate(decider=FakeDecider({"risk": 0.0}), threshold=0.6, platform="macos")
    return asyncio.run(g.assess(parse_line(line), app=app, after_click=after_click, **kw)).action


@pytest.mark.parametrize(
    "text", ["山田 太郎", "two words", "Mary-Ann O'Brien", "東京都 渋谷区 1-2-3", "홍 길동", "a.b@c.com x"[:6], "Jean-Luc Picard"]
)
def test_names_and_addresses_go_in(text):
    assert verdict(f'type "{text}"') == "allow"


@pytest.mark.parametrize(
    "line",
    [
        'type "cat /etc/passwd"',
        'type "ls | grep x"',
        'type "echo hi > f"',
        'type "a; b"',
        'type "$HOME dir"',
        'type "two words "',  # a trailing space
        'type " two words"',
        'type "two  words"',  # a double space
        'type "two\\nwords"',
        'type "' + "word " * 40 + 'x"',
        "press space",
        "press return",
    ],
)
def test_other_text_and_keys_still_ask(line):
    assert verdict(line) == "confirm"


def test_a_denied_command_stays_denied():
    assert verdict('type "ls -la x"') == "deny"
    assert verdict('type "sudo rm -rf x"') == "deny"
    # Only an option-like word keeps a terminal command from the waiver.
    assert not plain_words("ls -la") and not plain_words("-v x")


def test_it_needs_a_click_and_a_known_app():
    assert verdict('type "two words"', after_click=False) == "confirm"
    assert verdict('type "two words"', app=None) == "confirm"
    assert verdict('type "two words"', app="com.apple.Terminal") == "confirm"
    assert verdict('type "two words"', app="com.googlecode.iterm2") == "confirm"


def test_a_known_target_is_checked_as_before():
    from test_planner_chat_return import el

    button = el(1, "AXButton", "Delete", 0, 0)
    assert verdict('type "two words"', targets=[button]) == "confirm"


def test_plain_words():
    assert plain_words("a b") and not plain_words("ab") and not plain_words("")


def plan_after(*lines, elements=None):
    from test_brain import make
    from test_elements import payload
    from test_gate_round3 import DELETE
    from freefall.elements import parse_table

    brain, _, _, _ = make('done "x"\n', platform="macos")
    brain.table = parse_table(payload(elements or DELETE))
    out = None
    for line in lines:
        out = brain._plan(parse_line(line, elements=brain.table))
    return out


def test_the_brain_marks_typing_right_after_a_click_on_nothing_the_table_names():
    assert plan_after("click 100 5", 'type "a b"').get("after_click") is True
    assert plan_after("click 100 5", 'type "a"', 'type "a b"').get("after_click") is True
    assert plan_after('type "a b"').get("after_click") is None
    assert plan_after("click 100 5", "press tab", 'type "a b"').get("after_click") is None
    assert plan_after("click 100 5", 'type "x\\ty"', 'type "a b"').get("after_click") is None
    assert plan_after("click 100 5", "move 100 5", 'type "a b"').get("after_click") is None


def test_a_click_on_a_named_control_is_not_a_blind_click():
    from test_gate_round3 import DELETE

    x, y = DELETE["x"] + 2, DELETE["y"] + 2
    assert plan_after(f"click {x} {y}", 'type "a b"').get("after_click") is None


def test_a_failed_focus_read_keeps_the_exception_for_plain_words_only():
    blind = "the focused element is unknown"
    assert verdict('type "Ada Lovelace"', blind=blind) == "allow"
    assert verdict('type "Ada Lovelace"', blind=blind, after_click=False) == "confirm"
    assert verdict('type "ls -la x"', blind=blind) == "confirm"
    assert verdict("press space", blind=blind) == "confirm"
