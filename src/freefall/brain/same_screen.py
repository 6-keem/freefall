"""Does the screen look as it did before? For the repeated-step guard: a
changed frame alone is no progress when the screen then comes back as it was."""

from __future__ import annotations

from io import BytesIO

from PIL import Image, ImageChops, ImageDraw

from ..types import Frame

# Per-channel difference that counts as changed: above JPEG noise, below text.
CHANGE_LEVEL = 24


def same_screen(a: Frame, b: Frame, ignore: list[list[int]]) -> bool:
    """True when nothing visible differs outside the `ignore` areas (x, y, w,
    h in frame pixels). False whenever it cannot tell."""
    if (a.width, a.height, a.display) != (b.width, b.height, b.display):
        return False
    if any(a.meta.get(k) != b.meta.get(k) for k in ("display", "scale", "region", "windows")):
        return False
    if a.jpeg == b.jpeg:
        return True
    try:
        with Image.open(BytesIO(a.jpeg)) as x, Image.open(BytesIO(b.jpeg)) as y:
            diff = ImageChops.difference(x.convert("RGB"), y.convert("RGB"))
    except Exception:  # a frame that does not decode
        return False
    draw = ImageDraw.Draw(diff)
    for left, top, w, h in ignore:
        draw.rectangle((left - 8, top - 8, left + w + 8, top + h + 8), fill=(0, 0, 0))
    return max(high for _, high in diff.getextrema()) <= CHANGE_LEVEL
