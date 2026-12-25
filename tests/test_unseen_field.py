"""Typing into a field of which nothing is drawn asks the person first
(unseen_field.py, issue #96). All data is made up; synthetic frames, a
loopback client, no real screen or input."""

import asyncio
from io import BytesIO
from types import SimpleNamespace

from PIL import Image, ImageDraw

from freefall.commands import parse_line
from freefall.elements import parse_table
from freefall.server.session import HEADER
from freefall.unseen_field import REASON, applies, blank

from test_elements import H, W, payload
from test_secure_field_retry import _client, _one_loop_per_test, _recv_until, run
from test_server import ack, send

NOTE = dict(n=1, role="AXTextField", label="Note", x=4, y=10, w=60, h=16)
EXTRA = dict(n=2, role="AXTextField", label="Extra", x=4, y=60, w=60, h=16)
SAVE = dict(n=3, role="AXButton", title="Save", x=80, y=10, w=40, h=16)


def jpeg(drawn=(NOTE, SAVE), faint=(), size=(W, H)) -> bytes:
    """White, with a border for each of `drawn`; `faint` at 1% of it, as CSS opacity 0.01 shows it."""
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    for el, grey in [*((e, 118) for e in drawn), *((e, 254) for e in faint)]:
        d.rectangle((el["x"], el["y"], el["x"] + el["w"] - 1, el["y"] + el["h"] - 1), outline=(grey,) * 3)
    out = BytesIO()
    im.save(out, "JPEG", quality=70)
    return out.getvalue()


def frame(data: bytes, seq=17, size=(W, H)):
    return SimpleNamespace(jpeg=data, seq=seq, width=size[0], height=size[1])


TABLE = parse_table(payload(NOTE, EXTRA, SAVE))
assert _one_loop_per_test  # its autouse fixture applies here too


def test_a_field_that_is_drawn_is_not_blank_and_one_that_is_not_is():
    shot = frame(jpeg(faint=(EXTRA,)))
    assert not blank(shot, TABLE, NOTE) and not blank(shot, TABLE, SAVE)
    assert blank(shot, TABLE, EXTRA)
    assert blank(frame(jpeg()), TABLE, EXTRA)  # not there at all


def test_what_the_frame_cannot_show_is_not_called_blank():
    shot = frame(jpeg())
    assert not blank(shot, TABLE, {**EXTRA, "label": "Full name"})  # a personal field: the client blacks it out
    assert not blank(shot, TABLE, {**EXTRA, "role": "AXSecureTextField"})
    assert not blank(frame(jpeg(), seq=18), TABLE, EXTRA)  # the table was read for another frame
    assert not blank(frame(jpeg(drawn=())), TABLE, EXTRA)  # nothing is drawn anywhere: it says nothing
    assert not blank(shot, TABLE, {**EXTRA, "y": 400})  # off the frame: the client's own checks
    assert not blank(None, TABLE, EXTRA) and not blank(shot, None, EXTRA)


def test_lines_that_type_or_focus_for_typing():
    def line(text):
        return parse_line(text, elements=TABLE)

    assert applies(line('type #2 "Sam"')) and applies(line("focus #2")) and applies(line("press #2"))
    assert not applies(line("press #3")) and not applies(line('type "Sam"')) and not applies(line("click 10 10"))


def test_typing_into_a_field_nobody_can_see_asks_and_a_no_sends_nothing(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')

    async def go():
        async with _client("macos", monkeypatch) as (ws, s):
            await ws.send(HEADER.pack(1, 0.6, 18) + jpeg(faint=(EXTRA,)))
            await send(ws, "media.frame.meta", seq=18, display=7)
            await send(ws, "ax.elements", **payload(NOTE, EXTRA, SAVE, seq=18))
            await asyncio.sleep(0.1)
            seen: list[dict] = []
            work = asyncio.create_task(s.call("act", lines=['type #2 "Sam Sample"']))
            q = await _recv_until(ws, "confirm.request", seen)
            assert REASON in q["summary"]
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            got = await work
            assert not [e for e in seen if e["type"] == "computer.commands"], got
            assert "(denied: " in got[0]

            # A field that is drawn goes as before, without a question.
            work = asyncio.create_task(s.call("act", lines=['type #1 "Tea at noon"']))
            c = (await _recv_until(ws, "computer.commands", seen))["cmds"][0]
            assert c["line"] == 'type #1 "Tea at noon"'
            assert sum(e["type"] == "confirm.request" for e in seen) == 1
            await ack(ws, c)
            assert (await work) == ['type #1 "Tea at noon" (ok)']

    run(go())
