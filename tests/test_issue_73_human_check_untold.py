"""Issue #73: a planner whose line on a check for a person was refused, and
that then never tells the person, still ends the run on that check: the run
asks the person itself, with the code human_check. All pages are made up."""

import asyncio

import pytest
from test_brain import make
from test_elements import table
from test_issue_31_small_model import screen
from test_issue_73_human_check import box, words

from freefall.brain import human_check


def run(els, replies):
    brain, *_ = make(replies)
    screen(brain, els)
    return brain, asyncio.run(brain.run("Get me a ticket."))


def test_a_planner_that_presses_and_never_says_ends_on_a_question_for_the_person():
    brain, result = run([box("I am not a robot")], ["press #1\n"] * 3)
    assert result.status == "asked" and result.summary == human_check.ASK
    assert brain.outcome.state == "needs_human" and brain.outcome.code == "human_check"


def test_a_page_that_checks_the_browser_by_itself_is_not_turned_into_a_question():
    brain, result = run([words("Checking your browser.")], ["press cmd+r\n"] * 3)
    assert result.status != "asked" and brain.outcome.code != "human_check"


# Page text that names a check without asking for one: every press and every
# typed line on such a page must still run.
QUIET = [
    [words("This site is protected by reCAPTCHA and the Privacy Policy and Terms of Service apply.")],
    [dict(n=1, role="AXGroup", id="g-recaptcha-response", x=2, y=2, w=2, h=2)],
    [words("Rate limits: each key may send 60 requests a minute.")],
    [words("Turn on one-time passwords for your account.")],
    [words("ワンタイムパスワードの設定")],
    [words("일회용 비밀번호 사용 안내")],
    [words("Why unusual traffic matters for your shop")],
]


@pytest.mark.parametrize("els", QUIET)
def test_words_about_a_check_are_no_check(els):
    assert human_check.find(table(*els)) is None


@pytest.mark.parametrize(
    "text, kind",
    [
        ("Please complete the CAPTCHA to go on.", "robot"),
        ("We sent you a verification code.", "code"),
        ("Enter your one-time code", "code"),
        ("認証コードを入力してください", "code"),
        ("인증번호를 입력하세요", "code"),
        ("Our systems have detected unusual traffic from your computer network.", "limit"),
        ("Rate limit exceeded. Try again later.", "limit"),
    ],
)
def test_a_page_that_asks_is_still_found(text, kind):
    assert human_check.find(table(words(text))) == kind
