"""The same clicks with no progress while a part of the screen never stands
still: stopped after a few times. Steps that do change something go on."""

import asyncio

import pytest
from freefall.brain.same_screen import moving_cells
from freefall.types import Frame
from test_action_verify import SAME, H, W, shot, text_of
from test_brain import DISPLAY, _clicks, _live


def drifting(
    script, text=lambda n: "", *, tick=lambda n, k: 4 * n + k, idle=(0.3, 1.5, 2.5), turns=10, menu=False, watch=False
):
    """After the n-th action the page says text(n); the bar at the top right
    is redrawn at each `idle` second after it, whatever was clicked. `watch`:
    _replan_watch looks at those frames too, while the planner writes."""
    brain, provider, backend, decider = _live(script, max_turns=turns, replan_check=watch)
    if watch:
        provider.delay_s = 0.1
    run, n = brain.executor.execute, 0

    def show(k, t):
        jpeg = shot(text(n), clock=tick(n, k) % 13, menu=menu and n % 2 == 1)
        brain.ring.push(Frame(jpeg, W, H, t, display=DISPLAY, meta={"changed_rect": [1195, 0, 80, 25]}))

    async def execute(cmd, f):
        nonlocal n
        res = await run(cmd, f)
        n += 1
        for k, s in enumerate(idle):
            show(k, brain.clock.now() + s)
        return res

    brain.executor.execute = execute
    show(0, brain.clock.now())
    result = asyncio.run(brain.run("go on"))
    assert not any("needs_replan" in call["questions"] for call in decider.calls)
    return result, provider, _clicks(backend)


@pytest.mark.parametrize("watch", [False, True])
def test_a_click_that_does_nothing_beside_a_running_clock_is_stopped(watch):
    result, provider, clicks = drifting("click 236 415\n", watch=watch)
    assert result.status == "stuck" and clicks == 4, result
    assert any(SAME in text_of(c) for c in provider.calls)


def test_two_clicks_in_turn_beside_a_running_clock_are_stopped():
    script = ["click 201 403\n", "click 385 446\n"] * 6
    result, provider, clicks = drifting(script, turns=12, menu=True)
    assert result.status == "stuck" and clicks == 8, result
    assert any(SAME in text_of(c) for c in provider.calls)


@pytest.mark.parametrize("text", [lambda n: str(n), lambda n: f"Page {n} of 90", lambda n: "row " * (12 - n)])
def test_a_counter_a_next_page_or_a_shrinking_list_beside_a_clock_goes_on(text):
    result, _, clicks = drifting("click 236 415\n", text)
    assert result.status == "max_turns" and clicks == 10, result


@pytest.mark.parametrize("watch", [False, True])
def test_a_change_near_the_click_goes_on_even_where_the_screen_moves(watch):
    result, _, clicks = drifting("click 1230 40\n", watch=watch)
    assert result.status == "max_turns" and clicks == 10, result


def test_an_app_that_answers_late_each_time_goes_on():
    """One change per click, seconds after it, is the click's effect."""
    result, _, clicks = drifting("click 236 415\n", tick=lambda n, k: n - (k == 0), idle=(0.3, 2.5))
    assert result.status == "max_turns" and clicks == 10, result


def frames(*pictures):
    return [Frame(p, W, H, t) for t, p in pictures]


def test_moving_cells():
    clock = [(t, shot(clock=t)) for t in range(4)]
    assert moving_cells(frames(*clock), None)
    assert not moving_cells(frames(*clock), 2.5)  # all may be the action's effect
    assert not moving_cells(frames((0, shot()), (2, shot("a")), (3, shot("a"))), 0.0)  # changed once
    assert not moving_cells([Frame(b"no picture", W, H, t) for t in range(4)], None)
    # Most of the screen plays: what is left tells too little.
    video = [(t, shot(menu=t % 2 == 0)) for t in range(4)]
    assert not moving_cells(frames(*video), None)
