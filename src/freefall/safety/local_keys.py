"""local_only_keys: key combos that run only on a local planner turn.

A combo such as cmd+shift+y may start something on this computer that
handles personal information (a browser extension that fills the personal
fields of a form, say). Such a key is pressed only when the turn's planner
runs here: the privacy route sent the turn to the local planner (gate 1),
or the whole run is `local_only`. A hosted planner's press of it is
refused, never sent, and recorded as a refused step.

The hints that say what each key does reach the planner on local turns
only; a hosted planner is never told of them, and lines from earlier
turns that pressed one reach it as a placeholder.

A combo is compared as a set of canonical key names (cmd = command = meta,
option = alt, right-side modifiers = left, any case or order). Keys held
down by earlier `hold` lines count, so `hold cmd`, `hold shift`,
`press y` is the same combo; so is a `type` of its letter while its
modifiers are held. A line whose keys include a listed combo (with extra
modifiers, say) is refused too.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..act.keys import MODIFIERS, normalize_key, parse_combo

MAX_KEYS = 16
MAX_HINT = 300
PLACEHOLDER = "press (a key for local turns only)"
_LEFT = {"rightcmd": "cmd", "rightshift": "shift", "rightoption": "option", "rightcontrol": "control"}


@dataclass(frozen=True)
class LocalKey:
    keys: frozenset[str]
    hint: str = ""

    @property
    def combo(self) -> str:
        mods = sorted(k for k in self.keys if k in MODIFIERS)
        return "+".join(mods + sorted(self.keys - set(mods)))


def canon(keys: Iterable[str]) -> frozenset[str]:
    return frozenset(_LEFT.get(k, k) for k in keys)


def parse(entries: Any) -> list[LocalKey]:
    """Config or MCP entries: {keys = "cmd+shift+y", hint = "..."} or a bare
    combo string. Raises ValueError for anything else."""
    if entries is None:
        return []
    if not isinstance(entries, list) or len(entries) > MAX_KEYS:
        raise ValueError(f"local_only_keys must be a list of at most {MAX_KEYS} entries")
    out = []
    for e in entries:
        if isinstance(e, LocalKey):
            out.append(e)
            continue
        if isinstance(e, str):
            e = {"keys": e}
        if not isinstance(e, dict) or set(e) - {"keys", "hint"}:
            raise ValueError("local_only_keys entries are {keys, hint}")
        keys, hint = e.get("keys"), e.get("hint", "")
        if not isinstance(keys, str) or not isinstance(hint, str) or len(hint) > MAX_HINT:
            raise ValueError("local_only_keys: keys must be a combo string, hint a short string")
        combo = parse_combo(keys)
        if combo is None:
            raise ValueError(f"local_only_keys: unknown key in {keys!r}")
        out.append(LocalKey(canon(combo), " ".join(hint.split())))
    return out


def line_keys(cmd: Any, held: Iterable[str]) -> list[frozenset[str]]:
    """The key sets a line sends, with the keys already held down."""
    down = {k for k in held if k != "mouse"}
    a = cmd.args
    if cmd.verb == "press":
        return [canon(down | set(a["keys"]))]
    if cmd.verb == "hold" and a.get("key") != "mouse":
        return [canon(down | {a["key"]})]
    if cmd.verb in ("type", "el_type") and down:
        chars = {normalize_key(c.lower()) for c in a.get("text", "")}
        return [canon(down | {c}) for c in chars if c]
    return []


def match(cmd: Any, held: Iterable[str], entries: list[LocalKey]) -> LocalKey | None:
    sent = line_keys(cmd, held)
    return next((e for e in entries for s in sent if e.keys <= s), None)


def refusal(cmd: Any, held: Iterable[str], entries: list[LocalKey], local_turn: bool) -> str | None:
    if local_turn or not entries or (e := match(cmd, held, entries)) is None:
        return None
    return f"{e.combo} runs only when the planner is local (this turn is not)"


def hint(entries: list[LocalKey]) -> str | None:
    """The planner hint for a local turn."""
    if not entries:
        return None
    lines = [f"- press {e.combo}" + (f": {e.hint}" if e.hint else "") for e in entries]
    return "Keys available on this computer (press them when they fit the task):\n" + "\n".join(lines)


_COMBO = re.compile(r"[^\s+()\"':,]+(?:\s*\+\s*[^\s+()\"':,]+)+")
_PRESS = re.compile(r"^\s*(?:press|key|hotkey|keypress|hold)\s+(\S+)", re.IGNORECASE)


def _mentions(line: str, entries: list[LocalKey]) -> bool:
    found = [m.group(0) for m in _COMBO.finditer(line)]
    if m := _PRESS.match(line):
        found.append(m.group(1))
    for text in found:
        combo = parse_combo(text)
        if combo is not None and any(e.keys <= canon(combo) for e in entries):
            return True
    return False


def scrub(lines: list[str], entries: list[LocalKey]) -> list[str]:
    """Earlier lines or feedback as a hosted planner may read them: one that
    names a listed combo becomes a placeholder."""
    if not entries:
        return lines
    return [PLACEHOLDER if _mentions(line, entries) else line for line in lines]
