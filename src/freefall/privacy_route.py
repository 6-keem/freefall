"""Privacy routing: a step that shows personal information is planned by a
model on this computer or its network; every other step by the usual one.

Two gates, each on its own:

- Gate 1 (detect) runs before every planner turn, on this computer, without
  a model: the accessibility text and field names of the frame's element
  table are checked for personal information (screen_redact.find: emails,
  phone numbers, postal codes, dates of birth, ID and account numbers, card
  numbers, IBANs, keys in Japanese, Korean and English forms; Japanese and
  Korean street addresses; the user's own values given as salted hashes,
  known_values.py;
  personal_fields: fields named 氏名, Email, 생년월일, 주민등록번호 ...). It takes about a
  millisecond and is cached per unchanged table. A hit, or no table at all
  (nothing to check: fail closed), sends the step to `privacy_route` (a
  local planner) and its safety checks to the local decider. An optional
  local model check (`privacy_check_model`, off by default: it is slow) can
  flag a screen the patterns found clean.
- Gate 2 (mask) applies to everything sent to a model that is not on this
  computer, whatever gate 1 said: personal fields lose their values and
  private values become labels in the element text (mask_personal_fields
  and redact_screen are forced on), and the frames are blacked out over
  personal fields and over every element whose text holds a private value
  (`mask_frame`). The macOS client also blacks these fields out of the
  frames themselves.

The context of every turn is rebuilt from the task, notes and feedback, so a
step planned by one model continues what the other started. Switches are
logged with the kinds found, never the values.

Limits: frames with no element table cannot be checked by gate 1 (they go
local) and cannot be masked by gate 2 beyond the client's own masks; text
drawn as pixels only (an image of a form, a PDF without a text layer) is not
seen by either. Live mode is not routed: its models are hosted, so a screen
gate 1 flags is never sent to them at all (live/agent.py).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field, replace
from io import BytesIO
from typing import Any, Callable

from . import personal_fields
from .commands import is_ocr
from .decide.base import Question
from .elements import TEXT_KEYS, ElementTable
from .known_values import KnownValues
from .known_values import parse as parse_known
from .screen_redact import find
from .types import Frame

CHECK_QUESTION = Question(
    name="personal_information",
    kind="predicate",
    instructions=(
        "Does this screen show personal information about a person: a name together with an address, phone "
        "number, email, date of birth, school, ID or account number?"
    ),
)


@dataclass
class Detection:
    private: bool
    kinds: list[str] = field(default_factory=list)  # what was found: EMAIL, PHONE, field ... never a value
    ms: float = 0.0
    cached: bool = False
    reason: str = ""


def _key(table: ElementTable) -> tuple:
    return tuple((n, el.get("role"), *(el.get(k) for k in TEXT_KEYS)) for n, el in sorted(table.elements.items()))


def scan(table: ElementTable, known: KnownValues | None = None) -> tuple[list[str], list[int]]:
    """(kinds found, element numbers that hold them). `known`: the user's own
    values as salted hashes (known_values.py)."""
    kinds: list[str] = []
    hits: list[int] = []
    for n, el in table.elements.items():
        found = []
        if personal_fields.is_personal(el):
            found.append("FIELD")
        texts = {k: el[k] for k in TEXT_KEYS if isinstance(el.get(k), str)}
        for k, text in texts.items():
            context = " ".join(v for kk, v in texts.items() if kk != k)
            found += [kind for kind, _, _ in find(text, context, known)]
        if found:
            hits.append(n)
            kinds += [k for k in found if k not in kinds]
    return kinds, hits


class Gate1:
    """Pattern check of the element table, cached per unchanged table."""

    def __init__(self, known: KnownValues | None = None) -> None:
        self._last: tuple[tuple, Detection] | None = None
        self.known = known

    def detect(self, table: ElementTable | None) -> Detection:
        t0 = time.perf_counter()
        # Text read from the picture alone (source "text") can miss some of it.
        if table is None or all(is_ocr(el) for el in table.elements.values()):
            return Detection(True, ["NO_TEXT"], (time.perf_counter() - t0) * 1000, reason="no accessibility text")
        key = _key(table)
        if self._last and self._last[0] == key:
            d = self._last[1]
            return replace(d, ms=(time.perf_counter() - t0) * 1000, cached=True)
        kinds, _ = scan(table, self.known)
        d = Detection(
            bool(kinds), kinds, (time.perf_counter() - t0) * 1000, reason="personal information" if kinds else ""
        )
        self._last = (key, d)
        return d


def mask_rects(
    table: ElementTable | None, width: int, height: int, known: KnownValues | None = None
) -> list[tuple[int, int, int, int]]:
    """Rects in a `width` x `height` frame to black out: personal fields and
    elements whose text holds a private value."""
    if table is None:
        return []
    _, hits = scan(table, known)
    sx, sy = width / max(1, table.width), height / max(1, table.height)
    out = []
    for n in hits:
        el = table.elements[n]
        x0, y0 = int(el["x"] * sx), int(el["y"] * sy)
        x1, y1 = int((el["x"] + el["w"]) * sx + 0.999), int((el["y"] + el["h"]) * sy + 0.999)
        out.append((max(0, x0), max(0, y0), min(width, x1), min(height, y1)))
    return [r for r in out if r[2] > r[0] and r[3] > r[1]]


def mask_frame(frame: Frame, table: ElementTable | None, known: KnownValues | None = None) -> Frame:
    """`frame` with `mask_rects` painted black (a new Frame; the ring's frame
    is unchanged). Without rects the same frame comes back."""
    rects = mask_rects(table, frame.width, frame.height, known)
    if not rects:
        return frame
    from PIL import Image, ImageDraw

    img = Image.open(BytesIO(frame.jpeg)).convert("RGB")
    sx, sy = img.width / max(1, frame.width), img.height / max(1, frame.height)
    draw = ImageDraw.Draw(img)
    for x0, y0, x1, y1 in rects:
        draw.rectangle((int(x0 * sx), int(y0 * sy), int(x1 * sx + 0.999) - 1, int(y1 * sy + 0.999) - 1), fill="black")
    buf = BytesIO()
    img.save(buf, "JPEG", quality=80)
    return replace(frame, jpeg=buf.getvalue(), meta={**frame.meta, "masked": len(rects)})


TableFor = Callable[[], ElementTable | None]


class MaskingProvider:
    """Gate 2 for a planner that is not on this computer: every image it gets
    is masked with the current element table first."""

    def __init__(self, inner: Any, table_for: TableFor, known: KnownValues | None = None) -> None:
        self.inner, self.table_for, self.known = inner, table_for, known
        self.masked_frames = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def _mask(self, images):
        table = self.table_for()
        out = []
        for im in images or []:
            m = mask_frame(im, table, self.known) if isinstance(im, Frame) else im
            self.masked_frames += m is not im
            out.append(m)
        return out

    def stream(self, messages, images=None, **kw):
        return self.inner.stream(messages, images=self._mask(images), **kw)


class MaskingDecider(MaskingProvider):
    """Gate 2 for a safety checker that is not on this computer."""

    async def decide(self, questions, text: str = "", images=None, **kw):
        return await self.inner.decide(questions, text=text, images=self._mask(images), **kw)


class LabellingDecider:
    """A safety checker whose questions pass `text_for` first: they quote
    element names, dialog text and earlier lines, which the gate itself needs
    as they are."""

    def __init__(self, inner: Any, text_for: Callable[[str], str]) -> None:
        self.inner, self.text_for = inner, text_for

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    async def decide(self, questions, text: str = "", images=(), **kw):
        if isinstance(state := kw.get("state"), dict):
            kw["state"] = {k: self.text_for(v) if isinstance(v, str) else v for k, v in state.items()}
        return await self.inner.decide(questions, text=self.text_for(text), images=images, **kw)


# A line of numbers, element numbers and keys is kept; of any other the verb.
_PLAIN_LINE = (
    r"(?:click|double|drag|scroll|move|focus)(?: (?:[#\d.,x-]+|left|right|middle))*"
    r"|(?:press|hold|release) [#\w+-]+(?: (?:left|right|middle))?"
)
_STATUS = r"\((ok|denied|error|refused|skipped|not drawn|sent)\b"
_LOCAL_LINE = re.compile(rf"({_PLAIN_LINE}) {_STATUS}|([a-z]+)( #\d+)?\b.* {_STATUS}", re.A | re.S)
LEFT_OUT = "(left out: it was about a private screen)"


def local_line(line: str) -> str:
    """A past line of a turn planned on this computer, as a hosted model may
    read it: the action and a fixed word for how it ended. What it typed or
    said, and why it was refused, can hold a name no pattern finds."""
    m = _LOCAL_LINE.match(line)
    if m is None:
        return LEFT_OUT
    return f"{m[1]} ({m[2]})" if m[1] else f"{m[3]}{m[4] or ''} ({m[5]})"


@dataclass
class Route:
    name: str  # "local" | "cloud"
    provider: Any
    decider: Any


class PrivacyRouter:
    """Picks the planner and decider for each turn (gate 1) and wraps the
    hosted ones in gate 2. `check` is an optional local decider asked when
    the patterns found nothing."""

    def __init__(
        self, local: Route, check: Any = None, check_threshold: float = 0.5, known: KnownValues | None = None
    ) -> None:
        self.local, self.check, self.check_threshold = local, check, check_threshold
        self.gate1 = Gate1(known)
        self._checked: tuple[int, bool] | None = None
        self.last: str | None = None
        self.switches = 0

    async def detect(self, table: ElementTable | None, frame: Frame | None = None) -> Detection:
        d = self.gate1.detect(table)
        if d.private or self.check is None or frame is None:
            return d
        if self._checked and self._checked[0] == frame.seq:
            flagged = self._checked[1]
        else:
            t0 = time.perf_counter()
            try:
                answers = await self.check.decide([CHECK_QUESTION], images=[frame])
                flagged = (answers[0].probability or 0.0) >= self.check_threshold
            except Exception:
                flagged = True  # the check could not answer: fail closed
            d.ms += (time.perf_counter() - t0) * 1000
            self._checked = (frame.seq, flagged)
        if flagged:
            return replace(d, private=True, kinds=["MODEL_CHECK"], reason="local model check")
        return d

    def note(self, route: str) -> bool:
        """True when `route` differs from the last turn's."""
        changed = self.last is not None and self.last != route
        self.switches += changed
        self.last = route
        return changed


def make_router(spec: str, cfg: Any, known: KnownValues | None = None) -> PrivacyRouter | None:
    """The router for `privacy_route` = `spec` (a planner on this computer or
    its network), or None when `spec` is empty. Every model it builds must be
    local: a hosted one is refused (safety/egress.LocalOnlyError). `known`:
    the user's own values, else those of `cfg.known_values`."""
    if not spec or not spec.strip():
        return None
    from .decide import get_decider
    from .providers import get_provider

    strict = replace(cfg, local_only=True)
    local = Route(
        "local",
        get_provider(spec.strip(), strict),
        get_decider(getattr(cfg, "privacy_route_decider", "") or "local", strict),
    )
    check_spec = getattr(cfg, "privacy_check_model", "")
    check = get_decider(check_spec, strict) if check_spec else None
    if known is None:
        known = parse_known(getattr(cfg, "known_values", None))
    return PrivacyRouter(local, check=check, known=known)
