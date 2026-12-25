"""Issue #97: on a "too many requests" page a try goes out only once the waits
there add up to the time the page names, and after a few tries the run stops
and tells the person. "Checking your browser" stays wait-only. All pages are
made up; no model, no network, no OS input."""

import asyncio

import pytest

from freefall.brain import human_check
from freefall.elements import ElementTable
from test_brain import make
from test_issue_31_small_model import screen, text
from test_issue_73_human_check import words

TRY = dict(n=3, role="AXButton", title="Try again", x=2, y=40, w=40, h=8)


def run(page, replies, max_turns=4):
    brain, provider, _, _ = make(replies, max_turns=max_turns)
    screen(brain, [words(page), TRY])
    sent = []
    execute = brain.executor.execute

    async def spy(cmd, frame):
        sent.append(cmd.verb)
        if cmd.verb == "wait":
            await asyncio.sleep(cmd.args["ms"] / 1000)  # the client waits, then answers
        return await execute(cmd, frame)

    brain.executor.execute = spy
    result = asyncio.run(brain.run("Get me a ticket."))
    return brain, provider, sent, result


def test_a_short_wait_does_not_unlock_a_try():
    _, provider, sent, _ = run("Too many requests. Please wait 1 second.", ["wait 10\npress #3\n", 'done "no"\n'])
    assert "el_press" not in sent
    assert "1 s in all" in text(provider.calls[1])


def test_waits_that_add_up_to_the_named_time_unlock_one_try():
    _, _, sent, _ = run(
        "Too many requests. Please wait 1 second.",
        ["wait 600\npress #3\n", "wait 600\npress #3\npress #3\n", 'done "ticket"\n'],
    )
    assert sent.count("el_press") == 1, sent
    assert sent.index("el_press") > [i for i, v in enumerate(sent) if v == "wait"][1]


def test_after_the_last_try_the_run_stops_and_tells_the_person():
    # Not the same line each turn: the guard against a repeated turn would stop that one first.
    replies = ["wait 250\npress #3\n", "wait 250\nclick 22 44\n"] * 3 + ['done "ticket"\n']
    brain, _, sent, result = run("Too many requests. Please wait 0.2 seconds.", replies, max_turns=7)
    assert sent.count("el_press") + sent.count("click") == human_check.MAX_TRIES, sent
    assert (result.status, result.summary) == ("asked", human_check.GAVE_UP)
    assert brain.outcome.code == "human_check"
    assert sent.count("wait") == human_check.MAX_TRIES + 1  # it stopped on the turn after the last try


def test_checking_the_browser_stays_wait_only():
    _, _, sent, _ = run("Checking your browser. This takes a few seconds.", ["wait 100\npress #3\n", 'done "no"\n'])
    assert "el_press" not in sent


def page(value):
    return ElementTable("t1", 1, 1280, 831, {2: words(value)})


@pytest.mark.parametrize(
    "value, seconds",
    [
        ("Too many requests. Please wait 3 seconds before you try again.", 3),
        ("Too many requests. Try again in 2 minutes.", 120),
        ("Too many requests. Please wait a minute.", 60),
        ("Rate limit exceeded. Retry in 1.5s.", 1.5),
        ("Too many requests. Try again in an hour.", 3600),
        ("リクエストが多すぎます。30秒後にもう一度お試しください。", 30),
        ("アクセスが集中しています。５分ほどお待ちください。", 300),
        ("요청이 너무 많습니다. 10초 후 다시 시도하세요.", 10),
        ("요청이 너무 많습니다. 1시간 뒤에 다시 시도하세요.", 3600),
        ("Too many requests. Please wait 10 seconds or 1 minute.", 60),  # the longest it names
    ],
)
def test_the_named_time(value, seconds):
    assert human_check.named_wait(page(value)) == seconds


@pytest.mark.parametrize(
    "value",
    [
        "Too many requests. Please try again later.",
        "요청이 너무 많습니다. 잠시 후 다시 시도하세요.",
        "リクエストが多すぎます。しばらくしてからお試しください。",
        "Too many requests. You have 3 items in your basket.",
    ],
)
def test_no_named_time_means_the_minimum(value):
    assert human_check.named_wait(page(value)) == human_check.UNKNOWN_WAIT_S
