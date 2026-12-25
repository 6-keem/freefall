"""Review of issues #73 and #97: look-alike spellings of a check, a time in two
parts, and a later question that is no check. All pages are made up."""

import asyncio

import pytest

from freefall.brain import human_check
from freefall.elements import ElementTable
from test_brain import make
from test_elements import table
from test_issue_31_small_model import screen
from test_issue_73_human_check import words

TRY = dict(n=3, role="AXButton", title="Try again", x=2, y=40, w=40, h=8)


@pytest.mark.parametrize(
    "text, kind",
    [
        ("Verify you’re human to go on.", "robot"),  # a curly apostrophe
        ("Please prove you’re a human.", "robot"),
        ("I'm\u00a0not a robot", "robot"),  # a no-break space
        ("ＴＯＯ ＭＡＮＹ ＲＥＱＵＥＳＴＳ", "limit"),  # full-width letters
    ],
)
def test_other_spellings_of_a_check_are_found(text, kind):
    assert human_check.find(table(words(text))) == kind


def page(value):
    return ElementTable("t1", 1, 1280, 831, {2: words(value)})


@pytest.mark.parametrize(
    "value, seconds",
    [
        ("リクエストが多すぎます。1分30秒後にもう一度お試しください。", 90),
        ("요청이 너무 많습니다. 1분 30초 후 다시 시도하세요.", 90),
        ("Too many requests. Try again in 1 minute and 30 seconds.", 90),
        ("Too many requests. Try again in 1 minute, 30 seconds.", 90),
        ("Too many requests. Retry in 1h.", 3600),
        ("Too many requests. Please wait 10 seconds or 1 minute.", 60),  # two times, not one: still the longest
    ],
)
def test_a_time_in_two_parts_is_added_up(value, seconds):
    assert human_check.named_wait(page(value)) == seconds


def test_a_later_question_on_a_page_without_a_check_is_no_human_check():
    brain, *_ = make(["press #3\nwait 300\nclick 22 44\n", 'say "Which date do you want?"\n'])
    screen(brain, [words("Too many requests. Please wait 0.2 seconds."), TRY], [words("Pick a date")])
    execute = brain.executor.execute

    async def spy(cmd, frame):
        if cmd.verb == "wait":
            await asyncio.sleep(cmd.args["ms"] / 1000)
        return await execute(cmd, frame)

    brain.executor.execute = spy
    result = asyncio.run(brain.run("Get me a ticket."))
    assert result.status == "asked"
    assert brain.outcome.code == "question_for_person"
