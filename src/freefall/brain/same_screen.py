"""Does the screen look as it did before? For the repeated-step guard: a
changed frame alone is no progress when the screen then comes back as it was."""

from __future__ import annotations

from io import BytesIO

from PIL import Image, ImageChops, ImageDraw

from ..types import Frame

# Per-channel difference that counts as changed: above JPEG noise, below text.
CHANGE_LEVEL = 24
# Own changes are kept as squares of this many pixels.
CELL = 32
# Right after an action a change may be its effect. Later, an area that changes
# more than once, this far apart, moves on its own; one late answer does not.
ANSWER_S, OWN_CHANGE_S = 1.0, 0.5
# With more of the screen than this moving, what is left tells too little.
MOVING_MAX = 0.25
# How near a click an area that keeps changing on its own still counts as that
# click's effect.
NEAR_CLICK_PX = 48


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


def moving_cells(frames: list[Frame], acted_t: float | None) -> frozenset[tuple[int, int]]:
    """The CELL squares (column, row), and those next to them, that kept
    changing in `frames` while nothing was done since `acted_t`: a clock, a
    caret, a banner. Empty when it cannot tell or when too much moves."""
    if acted_t is not None:
        start = max((i for i, f in enumerate(frames) if f.t <= acted_t + ANSWER_S), default=0)
        frames = frames[start:]
    if len(frames) < 3 or len({(f.width, f.height) for f in frames}) > 1:
        return frozenset()
    first: dict[tuple[int, int], float] = {}
    moving = set()
    try:
        images = [Image.open(BytesIO(f.jpeg)).convert("RGB") for f in frames]
        for before, after, f in zip(images, images[1:], frames[1:], strict=False):
            r, g, b = ImageChops.difference(before, after).split()
            high = ImageChops.lighter(ImageChops.lighter(r, g), b)
            small = high.point(lambda v: 255 if v > CHANGE_LEVEL else 0).reduce(CELL)
            for i, v in enumerate(small.tobytes()):
                if v:
                    cell = (i % small.width, i // small.width)
                    if f.t - first.setdefault(cell, f.t) >= OWN_CHANGE_S:
                        moving.add(cell)
    except Exception:  # a frame that does not decode
        return frozenset()
    grown = frozenset((x + dx, y + dy) for x, y in moving for dx in (-1, 0, 1) for dy in (-1, 0, 1))
    return grown if few_cells(grown, frames[0]) else frozenset()


def near_cell(cell: tuple[int, int], point: tuple[float, float]) -> bool:
    x, y, near = cell[0] * CELL, cell[1] * CELL, NEAR_CLICK_PX
    return x - near <= point[0] <= x + CELL + near and y - near <= point[1] <= y + CELL + near


def few_cells(cells: frozenset[tuple[int, int]], f: Frame) -> bool:
    return len(cells) * CELL * CELL <= MOVING_MAX * f.width * f.height
