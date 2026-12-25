"""Typing into a field the person cannot see asks first (issue #96).

The clients refuse to type into, or focus for typing, a field their
accessibility tree shows is not shown: hidden, too small, off screen, outside
its window, scrolled or clipped out of view, covered by another element
(`field_not_shown`). What the tree cannot tell, a web page's CSS opacity, a
colour equal to the background, a clip path, the frame can: when not one pixel
of the field's box (and a 2 pixel border around it) stands out from the rest,
the field is not drawn. Then `type #N`, and `focus #N` or `press #N` on a text
field, ask the person, whatever the confirmations setting.

Not seen here: a field the client blacks out of frames (a password or personal
field: only the client's checks apply), a field on a frame its table was not
read for, a frame with nothing drawn on it at all, a click on the field by its coordinates followed by `type`, and a
field the page draws but makes unreadable in other ways (text in the page's
colour once typed). An empty field without a border on a plain background
looks the same as a hidden one and asks too.
"""

from __future__ import annotations

from io import BytesIO

from PIL import Image

from .commands import command_element, element_role
from .elements import SECURE_ROLES
from .personal_fields import is_personal

REASON = "always asks: nothing of this field is drawn on the screen, so the person cannot see what goes into it"
BLANK_RANGE = 12  # grey levels: the spread a field's border or text has at the least, above JPEG noise
PAD = 2
TEXT_ROLES = frozenset({"textfield", "textarea", "searchfield", "combobox", "field", "document"})  # element_role


def applies(cmd) -> bool:
    """A line that types into an element, or focuses a text field for typing."""
    el = command_element(cmd)
    if not isinstance(el, dict) or el.get("source") == "text":
        return False
    return cmd.verb == "el_type" or (cmd.verb in ("el_focus", "el_press") and element_role(el) in TEXT_ROLES)


def blank(frame, table, el: dict) -> bool:
    """Nothing of `el` is drawn on `frame`. False whenever that cannot be told."""
    if frame is None or table is None or el.get("role") in SECURE_ROLES or is_personal(el):
        return False  # the client blacks these out: the frame cannot show them
    if table.frame_seq != frame.seq or not table.fits(frame.width, frame.height):
        return False
    try:
        x, y, w, h = (int(el[k]) for k in ("x", "y", "w", "h"))
        with Image.open(BytesIO(frame.jpeg)) as im:
            box = (max(0, x - PAD), max(0, y - PAD), min(im.width, x + w + PAD), min(im.height, y + h + PAD))
            if box[2] <= box[0] or box[3] <= box[1]:
                return False  # off the frame: the client's checks say so
            grey = im.convert("L")
            low, high = grey.crop(box).getextrema()
            whole = grey.getextrema()
    except (KeyError, TypeError, ValueError, OSError):
        return False
    return high - low < BLANK_RANGE <= whole[1] - whole[0]  # a frame with nothing drawn on it says nothing
