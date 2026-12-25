"""What the repeated-step guard decided for each click, for the run receipt
(evidence.py `Step.click`), so its thresholds can be checked later. Only the
keys of `KEYS`, holding counts, true/false and the fixed words below: no
picture, position, name or text. It reads what the guard worked out and
decides nothing."""

from __future__ import annotations

from ..clock import ActionTiming
from ..commands import Command, element_role
from .same_screen import near_cell

# Any other role is "other": a web page can name its own.
ROLES = frozenset(
    "button link checkbox radiobutton radio tab menuitem menubutton popupbutton disclosuretriangle textfield "
    "textarea searchfield combobox slider image statictext group row cell".split()
)
# Why the element fallback did or did not turn the click into `press #N`.
FALLBACKS = frozenset(
    "not_needed switched different_click already_tried not_plain_left_click input_held screen_changed no_table "
    "no_element several_elements role disabled may_be_covered".split()
)
KEYS = {
    "repeat": "which turn with these same actions this is, 1 for the first (of the turns the guard remembers)",
    "same_screen": "how many of the earlier ones started from the same screen",
    "same_screen_still": "the same without self-moving areas; null when not compared, as same_screen already matched",
    "moving_cells": "self-moving squares, with the ones next to them",
    "near_moving": "the click was near one, so a change there counts as its effect",
    "role": "the element's role, one of ROLES, else other; none when no element is known there",
    "ui": "the kind of UI on screen, the first of ui_rules.KINDS found there, else none",
    "outcome": "sent, warned (sent, then the model was told it repeats itself) or stopped (not sent)",
    "fallback": "one of FALLBACKS",
}


def click_point(cmd: Command) -> tuple[float, float]:
    e = cmd.args.get("element")
    return (e["x"] + e["w"] / 2, e["y"] + e["h"] / 2) if e else (cmd.args["x"], cmd.args["y"])


class ClickVerdicts:
    def __init__(self) -> None:
        self._all: dict[int, dict] = {}  # by id of the line's timing, which the brain keeps
        self._turn: list[tuple[dict, tuple[float, float]]] = []
        self._now: dict | None = None  # the click being dispatched

    def new_turn(self) -> None:
        self._turn, self._now = [], None

    def line(self, timing: ActionTiming, point: tuple[float, float] | None, el: dict | None, ui: str = "none") -> None:
        """A line is about to be checked; `point` is None when it is no click."""
        self._now = None
        self._all.pop(id(timing), None)  # an id can be reused
        if point is None:
            return
        role = element_role(el) if el else "none"
        self._now = dict.fromkeys(KEYS)
        self._now.update(
            role=role if role in ROLES | {"none"} else "other", ui=ui, outcome="sent", fallback="not_needed"
        )
        self._all[id(timing)] = self._now
        self._turn.append((self._now, point))

    def stopped(self) -> None:
        if self._now is not None:
            self._now["outcome"] = "stopped"

    def fallback(self, code: str) -> Command | None:
        """Note why. Always None: no element press, for the caller to return."""
        if self._now is not None:
            self._now["fallback"] = code
        return None

    def compared(self, earlier: int, same: int, still: int | None, moving: frozenset[tuple[int, int]]) -> None:
        """The guard's comparison of this turn with the `earlier` same ones."""
        for click, point in self._turn:
            click["repeat"] = earlier + 1
            if earlier:
                click.update(same_screen=same, same_screen_still=still, moving_cells=len(moving))
                click["near_moving"] = any(near_cell(c, point) for c in moving)

    def warned(self) -> None:
        for click, _ in self._turn:
            if click["outcome"] == "sent":
                click["outcome"] = "warned"

    def of(self, timing: ActionTiming) -> dict | None:
        """The record of a click that was sent or that the guard stopped."""
        click = self._all.get(id(timing))
        step = timing.extra.get("evidence")
        sent = step is not None and step.ack in ("acked", "unknown")
        return click if sent or timing.extra.get("repeat_skipped") else None
