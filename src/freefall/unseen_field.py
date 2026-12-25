"""Typing into a field the person cannot see asks first (issue #96).

The clients refuse to type into, or focus for typing, a field their
accessibility tree shows is not shown: hidden, too small, off screen, outside
its window, scrolled or clipped out of view, covered by another element
(`field_not_shown`). What the tree cannot tell, a web page's CSS opacity, a
colour equal to the background, a clip path, the frame can: when not one pixel
of the field's box (and a 2 pixel border around it) stands out from the rest,
the field is not drawn. Then `type #N`, `focus #N` or `press #N` on a text
field, and a plain `type` into a text field the brain knows has focus (one
clicked by its coordinates), ask the person, whatever the confirmations
setting.

A field the client blacks out of frames (a password or personal field)
cannot be judged from the frame. The macOS app looks under the black box
before it paints it and names, in the frame's `undrawn`, the boxes with
nothing drawn under them (Capture.swift); a field there asks too. Without
that (older clients, Windows, Linux), a black box over such a field is left
to the client's own checks.

Not seen here: a field on a frame its table was not read for, a field whose
box is not in the current table (focus planned before the page moved), a frame with
nothing drawn on it at all (a page that shows nothing, full screen), a field
over other drawn content (text, a picture, a patterned background), and a
field the page draws but makes unreadable in other ways (text in the page's
colour once typed). An empty field without a border on a plain background looks the
same as a hidden one and asks too.
"""

from __future__ import annotations

from io import BytesIO

from PIL import Image

from .commands import command_element, element_role
from .elements import SECURE_ROLES
from .personal_fields import is_personal

REASON = "always asks: nothing of this field is drawn on the screen, so the person cannot see what goes into it"
BLANK_RANGE = 12  # grey levels: the spread a field's border or text has at the least, above JPEG noise
MASK_BLACK = 24  # grey levels: a blacked-out box at most, after JPEG
PAD = 2
TEXT_ROLES = frozenset({"textfield", "textarea", "searchfield", "combobox", "field", "document"})  # element_role


def field(cmd, focused=()) -> dict | None:
    """The field a line types into, or focuses for typing, or None. For a
    plain `type`: the text field that has focus as the brain planned it."""
    if cmd.verb == "type":
        el = next((f for f in focused if isinstance(f, dict) and element_role(f) in TEXT_ROLES), None)
    else:
        el = command_element(cmd)
        if not (cmd.verb == "el_type" or (cmd.verb in ("el_focus", "el_press") and element_role(el) in TEXT_ROLES)):
            return None
    return el if isinstance(el, dict) and el.get("source") != "text" else None


def blank(frame, table, el: dict) -> bool:
    """Nothing of `el` is drawn on `frame`. False whenever that cannot be told."""
    if frame is None or table is None:
        return False
    if not table.read_seq <= frame.seq <= table.frame_seq or not table.fits(frame.width, frame.height):
        return False
    try:
        x, y, w, h = (int(el[k]) for k in ("x", "y", "w", "h"))
        if not any((e.get("x"), e.get("y"), e.get("w"), e.get("h")) == (x, y, w, h) for e in table.elements.values()):
            return False  # a box of an earlier table (focus from a click before the page moved)
        masked = el.get("role") in SECURE_ROLES or is_personal(el)  # the client may black it out
        cx, cy = x + w // 2, y + h // 2
        undrawn = (getattr(frame, "meta", None) or {}).get("undrawn") or ()
        if masked and any(a <= cx < a + c and b <= cy < b + d for a, b, c, d in undrawn):
            return True  # the client saw nothing drawn under its black box
        with Image.open(BytesIO(frame.jpeg)) as im:
            box = (max(0, x - PAD), max(0, y - PAD), min(im.width, x + w + PAD), min(im.height, y + h + PAD))
            if box[2] <= box[0] or box[3] <= box[1]:
                return False  # off the frame: the client's checks say so
            grey = im.convert("L")
            low, high = grey.crop(box).getextrema()
            whole = grey.getextrema()
    except (KeyError, TypeError, ValueError, OSError):
        return False
    if masked and high < MASK_BLACK:
        return False  # a black box: what is under it is not known here
    return high - low < BLANK_RANGE <= whole[1] - whole[0]  # a frame with nothing drawn on it says nothing
