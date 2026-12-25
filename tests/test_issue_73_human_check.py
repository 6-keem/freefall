"""Issue #73: a page that asks whether a person is there. Such a check is found
by its words, nothing presses or types into it (the person is not asked to
allow it either), the planner is told to tell the person, and a task that ends
on that question has the code human_check. All pages and words are made up."""

import asyncio

import pytest

from freefall.brain import human_check
from freefall.commands import parse_line
from freefall.evidence import CODES
from test_elements import table
from test_issue_15_supervised import el, step, supervised
from test_issue_31_small_model import screen, text
from test_brain import make


def box(name, value="0"):
    return dict(n=1, role="AXCheckBox", title=name, value=value, x=2, y=2, w=24, h=8)


def words(value, n=2):
    return dict(n=n, role="AXStaticText", value=value, x=2, y=20, w=200, h=8)


CHECKS = [
    ([box("I am not a robot")], "robot"),
    ([box("I'm not a robot")], "robot"),
    ([box("私はロボットではありません")], "robot"),
    ([box("로봇이 아닙니다")], "robot"),
    (
        [words("Select all pictures with a bridge."), dict(n=3, role="AXButton", title="Verify", x=2, y=40, w=40, h=8)],
        "pictures",
    ),
    ([words("We have sent a one-time code to your phone.")], "code"),
    ([words("ワンタイムパスワードを入力してください")], "code"),
    ([words("Too many requests. Please wait 10 minutes.")], "limit"),
    ([words("요청이 너무 많습니다. 잠시 후 다시 시도하세요.")], "limit"),
    ([words("Checking your browser. This takes a few seconds.")], "browser"),
    ([words("ブラウザを確認しています")], "browser"),
]
TWINS = [
    [box("I am a member of the robot club")],
    [words("Choose the picture for your ticket."), dict(n=3, role="AXButton", title="Harbor", x=2, y=40, w=40, h=8)],
    [words("Loading the free seats")],
    [words("Robot vacuum cleaners on sale")],
    # What someone typed is their text, not the page's.
    [dict(n=1, role="AXTextField", label="Notes", value="I am not a robot", x=2, y=2, w=200, h=8)],
    [box("I am not a robot", value="1")],  # already done
]


@pytest.mark.parametrize("els, kind", CHECKS)
def test_a_check_is_found_by_its_words(els, kind):
    assert human_check.find(table(*els)) == kind


@pytest.mark.parametrize("els", TWINS)
def test_look_alikes_are_no_check(els):
    assert human_check.find(table(*els)) is None


def test_only_lines_that_act_on_the_page_are_refused():
    t = table(box("I am not a robot"))
    for line in ["press #1", "click 10 10", 'type "x"', "press return", "press cmd+r", 'open "https://example.com"']:
        assert human_check.refusal(parse_line(line, elements=t, width=1280, height=800), "robot"), line
    for line in ["scroll 10 10 0 3", "wait 1000", 'say "The page asks for a person."', 'done "x"']:
        assert not human_check.refusal(parse_line(line, elements=t, width=1280, height=800), "robot"), line
    assert "wait" in human_check.refusal(parse_line("press #1", elements=t, width=1280, height=800), "browser")
    assert human_check.refusal(parse_line("press #1", elements=t, width=1280, height=800), None) == ""
    assert "human_check" in CODES


def run(els, reply):
    brain, provider, _, _ = make([reply, 'done "ok"\n'])
    screen(brain, els)
    sent = []
    execute = brain.executor.execute

    async def spy(cmd, frame):
        sent.append(cmd.verb)
        return await execute(cmd, frame)

    brain.executor.execute = spy
    result = asyncio.run(brain.run("Get me a ticket."))
    return brain, provider, result, sent


def test_a_press_on_the_check_is_not_sent_and_the_person_is_told():
    brain, provider, result, sent = run([box("I am not a robot")], 'press #1\nsay "The page asks for a person."\n')
    assert "el_press" not in sent and "say" in sent
    assert result.status == "asked"
    assert brain.outcome.state == "needs_human" and brain.outcome.code == "human_check"


def test_the_planner_is_told_why_on_its_next_turn():
    brain, provider, result, sent = run([words("Too many requests. Please wait 10 minutes.")], "press return\n")
    assert sent == [] or "press" not in sent
    assert "asks for a check that a person is there" in text(provider.calls[1])


def test_a_look_alike_is_pressed():
    brain, provider, result, sent = run([box("I am a member of the robot club")], "press #1\n")
    assert "el_press" in sent and brain.outcome.code != "human_check"


def test_a_page_that_checks_the_browser_by_itself_gets_waited_for():
    brain, provider, result, sent = run([words("Checking your browser.")], "press cmd+r\n")
    assert "press" not in sent
    assert "wait 3000" in text(provider.calls[1])
    assert brain.outcome.code != "human_check"


SCREEN = [el(1, "AXCheckBox", title="I am not a robot", value="0"), *[el(n, value=f"Line {n}") for n in range(2, 12)]]


def test_the_supervisor_gets_the_code_and_no_press_goes_out(monkeypatch):
    async def go():
        turns = [["press #1", 'say "The page asks for a person. Can you do it?"']]
        async with supervised(monkeypatch, turns, screen=SCREEN) as (mcp, _, events):
            got = await step(mcp, "Get a ticket.")
            assert got["final_state"] == "needs_human" and got["code"] == "human_check", got
            assert got["text"] == "The page asks for a person. Can you do it?"
            assert [x["result"] for x in got["last_steps"]] == ["refused"]
            assert not [d for kind, d in events if kind == "computer.commands" and "press" in str(d)]
            assert not [d for kind, d in events if kind == "confirm.request"]

    asyncio.run(go())


def test_a_question_on_a_check_screen_has_the_code_without_a_press(monkeypatch):
    async def go():
        async with supervised(monkeypatch, [['say "The page asks for a person."']], screen=SCREEN) as (mcp, *_):
            got = await step(mcp, "Get a ticket.")
            assert got["code"] == "human_check", got

    asyncio.run(go())
