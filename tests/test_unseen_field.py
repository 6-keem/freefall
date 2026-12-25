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
from freefall.unseen_field import REASON, blank, field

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
    assert not blank(frame(jpeg(), seq=18), TABLE, EXTRA)  # the table was read for another frame
    assert not blank(shot, TABLE, {**EXTRA, "y": 400})  # off the frame: the client's own checks
    assert not blank(None, TABLE, EXTRA) and not blank(shot, None, EXTRA)
    assert not blank(frame(jpeg(drawn=())), TABLE, EXTRA)  # nothing is drawn anywhere: it says nothing


def test_a_blacked_out_field_asks_when_the_client_saw_nothing_under_it():
    # A personal or password field: a black box hides what is under it, so it says nothing,
    # unless the client names it in the frame's `undrawn`. One nobody blacked out is seen as it is.
    name, password = {**EXTRA, "label": "Full name"}, {**EXTRA, "role": "AXSecureTextField"}
    im = Image.open(BytesIO(jpeg(faint=(EXTRA,)))).convert("RGB")
    x, y, w, h = EXTRA["x"], EXTRA["y"], EXTRA["w"], EXTRA["h"]
    ImageDraw.Draw(im).rectangle((x - 2, y - 2, x + w + 1, y + h + 1), fill="black")
    out = BytesIO()
    im.save(out, "JPEG", quality=70)
    black = frame(out.getvalue())
    for el in (name, password):
        assert not blank(black, TABLE, el)
        black.meta = {"undrawn": [[x - 2, y - 2, w + 4, h + 4]]}
        assert blank(black, TABLE, el)
        black.meta = {"undrawn": [[x, 10, w, h]]}  # another box
        assert not blank(black, TABLE, el)
        black.meta = {}
        assert blank(frame(jpeg(faint=(EXTRA,))), TABLE, el)  # not blacked out at all
        assert not blank(frame(jpeg(drawn=(NOTE, SAVE, EXTRA))), TABLE, el)


def test_lines_that_type_or_focus_for_typing():
    def line(text):
        return parse_line(text, elements=TABLE)

    assert field(line('type #2 "Sam"'))["label"] == "Extra" and field(line("focus #2")) and field(line("press #2"))
    assert field(line("press #3")) is None and field(line("click 10 10")) is None
    # A plain `type` goes to the text field that has focus, as after a click by its coordinates.
    assert field(line('type "Sam"')) is None and field(line('type "Sam"'), [SAVE]) is None
    assert field(line('type "Sam"'), [SAVE, EXTRA]) is EXTRA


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


def test_typing_after_a_click_by_coordinates_into_a_field_nobody_can_see_asks(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')

    async def go():
        async with _client("macos", monkeypatch) as (ws, s):
            await ws.send(HEADER.pack(1, 0.6, 18) + jpeg(faint=(EXTRA,)))
            await send(ws, "media.frame.meta", seq=18, display=7)
            await send(ws, "ax.elements", **payload(NOTE, EXTRA, SAVE, seq=18))
            await asyncio.sleep(0.1)
            seen: list[dict] = []
            work = asyncio.create_task(s.call("act", lines=["click 34 68", 'type "Sam Sample"']))
            c = (await _recv_until(ws, "computer.commands", seen))["cmds"][0]
            assert c["line"] == "click 34 68"
            await ack(ws, c)
            q = await _recv_until(ws, "confirm.request", seen)
            assert REASON in q["summary"]
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            got = await work
            assert sum(e["type"] == "computer.commands" for e in seen) == 1 and "(denied: " in got[1], got

    run(go())


def test_the_client_names_a_blacked_out_field_with_nothing_under_it(monkeypatch):
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", '{"risk": 0, "step_done": 1.0}')
    name = {**EXTRA, "label": "Full name"}
    im = Image.open(BytesIO(jpeg())).convert("RGB")
    ImageDraw.Draw(im).rectangle((2, 58, 65, 77), fill="black")  # the client's box, 2 pixels past the field
    out = BytesIO()
    im.save(out, "JPEG", quality=70)

    async def go():
        async with _client("macos", monkeypatch) as (ws, s):
            await ws.send(HEADER.pack(1, 0.6, 18) + out.getvalue())
            await send(ws, "media.frame.meta", seq=18, display=7, undrawn=[[2, 58, 64, 20], "bad"])
            await send(ws, "ax.elements", **payload(NOTE, name, SAVE, seq=18))
            await asyncio.sleep(0.1)
            seen: list[dict] = []
            work = asyncio.create_task(s.call("act", lines=['type #2 "Sam Sample"']))
            q = await _recv_until(ws, "confirm.request", seen)
            assert REASON in q["summary"]
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "(denied: " in (await work)[0]

    run(go())
