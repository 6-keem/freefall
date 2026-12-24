"""Loops seen on a real Mac: the same click, or two clicks in turn, on a screen
that keeps coming back; a scroll that moves nothing; a slow app pressed twice."""

import asyncio
from io import BytesIO

from freefall.types import Frame
from PIL import Image, ImageDraw
from test_brain import DISPLAY, _clicks, _live

W, H = 1280, 831
SAME = "on a screen that looks the same"


def shot(text="", *, menu=False, clock=None):
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((180, 380, 280, 420), outline="black")
    d.text((600, 400), text, fill="black")
    if menu:
        d.rectangle((400, 100, 900, 600), fill="gray")
    if clock is not None:
        d.rectangle((1200, 5, 1210 + clock * 5, 20), fill="black")
    out = BytesIO()
    im.save(out, "JPEG", quality=85)
    return out.getvalue()


def frame(brain, jpeg, rect=None):
    meta = {} if rect is None else {"changed_rect": rect}
    return Frame(jpeg, W, H, brain.clock.now(), display=DISPLAY, meta=meta)


def screens(brain, first, after):
    """Show `first`, then after the n-th action each picture of after(n)."""
    run, count = brain.executor.execute, iter(range(1000))
    brain.ring.push(frame(brain, first))

    async def execute(cmd, f):
        res = await run(cmd, f)
        for jpeg in after(next(count)):
            brain.ring.push(frame(brain, jpeg))
        return res

    brain.executor.execute = execute


def text_of(call):
    return call["messages"][1].content


def test_a_click_that_only_flashes_is_stopped():
    """The button animates and the page is as it was: a changed frame, no progress."""
    brain, provider, backend, _ = _live("click 236 415\n", max_turns=8)
    screens(brain, shot(), lambda n: [shot("flash"), shot()])
    result = asyncio.run(brain.run("open the first result"))
    assert result.status == "stuck" and _clicks(backend) == 2, result
    assert SAME in text_of(provider.calls[2])


def test_two_clicks_in_turn_that_undo_each_other_are_stopped():
    script = ["click 201 403\n", "click 385 446\n"] * 4
    brain, provider, backend, _ = _live(script, max_turns=8)
    screens(brain, shot(), lambda n: [shot(menu=n % 2 == 0)])
    result = asyncio.run(brain.run("pick the option"))
    assert result.status == "stuck" and _clicks(backend) == 4, result
    assert any(SAME in text_of(c) for c in provider.calls)


def test_a_clock_elsewhere_does_not_hide_the_loop():
    brain, _, backend, _ = _live("click 236 415\n", max_turns=8)
    brain._changing_areas = [[1195, 0, 80, 25]]  # seen ticking on its own (_replan_watch)
    screens(brain, shot(clock=0), lambda n: [shot(clock=n + 1)])
    result = asyncio.run(brain.run("open the first result"))
    assert result.status == "stuck" and _clicks(backend) == 2, result


def test_a_counter_or_a_next_page_is_progress():
    for page in (lambda n: shot(f"Step {n + 1} of 9"), lambda n: shot(str(n + 1))):
        brain, _, backend, _ = _live("click 236 415\n", max_turns=6)
        screens(brain, shot("0"), lambda n, page=page: [page(n)])
        result = asyncio.run(brain.run("add nine of them"))
        assert result.status == "max_turns" and _clicks(backend) == 6, result


def test_a_change_next_to_the_click_counts_even_in_a_moving_area():
    brain, _, backend, _ = _live("click 1230 40\n", max_turns=5)
    brain._changing_areas = [[1195, 0, 80, 25]]
    screens(brain, shot(clock=0), lambda n: [shot(clock=n + 1)])
    result = asyncio.run(brain.run("press plus"))
    assert result.status == "max_turns" and _clicks(backend) == 5, result


def test_keys_alone_may_leave_no_trace():
    """Volume up or next song: the screen comes back as it was, and that is fine."""
    brain, _, _, _ = _live("press volumeup\n", max_turns=5)
    screens(brain, shot(), lambda n: [shot("volume"), shot()])
    result = asyncio.run(brain.run("turn it up"))
    assert result.status == "max_turns", result


def test_many_same_clicks_on_a_moving_screen_are_questioned_not_stopped():
    brain, provider, backend, _ = _live("click 236 415\n", max_turns=5)
    screens(brain, shot("0"), lambda n: [shot(f"page {n + 1}")])
    result = asyncio.run(brain.run("go on"))
    assert result.status == "max_turns" and _clicks(backend) == 5
    assert not any("times in a row" in text_of(c) for c in provider.calls[:3])
    assert "3 times in a row" in text_of(provider.calls[3])


def test_a_scroll_that_moves_nothing_is_reported_and_not_done():
    brain, provider, _, _ = _live(['scroll 640 400 0 500\ndone "scrolled"\n', 'say "stuck?"\n'], max_turns=2)
    brain.ring.push(frame(brain, shot()))
    result = asyncio.run(brain.run("scroll down"))
    assert result.status != "done"
    assert "No visible screen change after scroll 640 400 0 500" in text_of(provider.calls[1])


def test_a_late_answer_drops_the_second_press():
    """The app needs longer than the check: the second Send must not go out."""
    brain, provider, backend, _ = _live(["click 236 415\n", "click 236 415\n", 'say "Sent?"\n'], max_turns=3)
    brain.cfg.app_response_timeout_s = 0.2
    brain.ring.push(frame(brain, shot()))
    run = brain.executor.execute

    async def execute(cmd, f):
        res = await run(cmd, f)
        asyncio.get_running_loop().call_later(0.45, lambda: brain.ring.push(frame(brain, shot("sent"))))
        return res

    brain.executor.execute = execute
    asyncio.run(brain.run("send it"))
    assert _clicks(backend) == 1
    assert "did not run: the screen changed after your last screenshot" in text_of(provider.calls[2])


def test_a_dead_button_is_pressed_again_after_the_wait_and_a_stop_ends_it():
    brain, _, backend, _ = _live(["click 236 415\n", "click 236 415\n", 'say "Dead"\n'], max_turns=3)
    brain.ring.push(frame(brain, shot()))
    asyncio.run(brain.run("press it"))
    assert _clicks(backend) == 2

    brain, _, backend, _ = _live("click 236 415\n", max_turns=3)
    brain.cfg.app_response_timeout_s = 0.3
    brain.ring.push(frame(brain, shot()))

    async def stopped():
        asyncio.get_running_loop().call_later(0.6, lambda: brain.killswitch.trigger("esc"))
        return await asyncio.wait_for(brain.run("press it"), 5)

    assert asyncio.run(stopped()).status == "stopped" and _clicks(backend) == 1
