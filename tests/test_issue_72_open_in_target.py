"""Issue #72: with a target app only that app opens, so "Open the tab Courses."
is planned by the model instead of ending at once as `open "tab Courses"`."""

from functools import partial
from types import SimpleNamespace

import pytest

from freefall.server.session import Session


def intent(text, target="Google Chrome"):
    s = SimpleNamespace(state={}, target_app=target, mode="background", last_scroll=None, clock=SimpleNamespace(now=lambda: 0.0),
                        platform="macos")  # fmt: skip
    s._opens_here = partial(Session._opens_here, s)
    return Session.instant_intent(s, text)


@pytest.mark.parametrize(
    "text", ["Open the tab Courses.", "open Settings", "open Notes", "open ~/Projects", "open Go", "open me"]
)
def test_another_name_goes_to_the_model_with_a_target_app(text):
    assert intent(text) is None


@pytest.mark.parametrize(
    "text, line",
    [("open example.com", "https://example.com"), ("open Chrome", "Chrome"), ("open Google Chrome", "Google Chrome")],
)
def test_a_link_or_the_target_itself_stays_instant(text, line):
    got = intent(text)
    assert got is not None and got.kind == "open" and got.text == line


def test_without_a_target_app_nothing_changes():
    got = intent("Open the tab Courses.", target=None)
    assert got is not None and got.kind == "open"
    assert intent("scroll down").kind == "scroll"


def test_guide_keeps_open_instant_so_it_is_refused_at_once():
    s = SimpleNamespace(state={}, target_app="Google Chrome", mode="guide", last_scroll=None,
                        clock=SimpleNamespace(now=lambda: 0.0), platform="macos")  # fmt: skip
    s._opens_here = partial(Session._opens_here, s)
    assert Session.instant_intent(s, "open Safari").kind == "open"
    assert Session.instant_intent(s, "open Safari", "background") is None
