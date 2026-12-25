"""Short rules per kind of UI for the planner (issue #36).

A kind is read from the roles and positions in the element table, and whether
a pop-up button has a value, never from what the page says. A rule is a fixed
text of this module and enters the context only while its kind is on screen.
The gate, the confirmations and the supervisor never see one.

`RULES` holds only rules that scripts/bench_ui_rules.py showed to help a
local model. It is empty: none is measured yet. The ones to try are in that
script.
"""

from __future__ import annotations

from ..commands import element_role, is_ocr
from ..elements import ElementTable

# In order: the first one on screen is the one a click's record names.
KINDS = ("calendar", "autocomplete", "dropdown", "form")
RULES: dict[str, str] = {}
MAX_RULES = 2  # per turn
MAX_CHARS = 240  # per rule

_FIELDS = frozenset("textfield textarea combobox popupbutton checkbox radiobutton field radio".split())
_FORM_FIELDS = 3  # a browser lists its address bar too


def _calendar(rows: list[tuple[str, dict]]) -> bool:
    """A month: seven columns of four to six buttons or cells, 28 or more in all."""
    for wanted in ("button", "cell"):
        columns: list[list[int]] = []
        for x in sorted(el["x"] + el["w"] // 2 for role, el in rows if role == wanted):
            if columns and x - columns[-1][-1] <= 3:  # days of one and two digits can differ in width
                columns[-1].append(x)
            else:
                columns.append([x])
        weeks = [len(column) for column in columns if len(column) >= 4]
        if len(weeks) == 7 and 28 <= sum(weeks) <= 44:  # with the buttons above and below
            return True
    return False


def kinds_on(table: ElementTable | None) -> tuple[str, ...]:
    """The kinds of UI in this table, in the order of KINDS."""
    rows = [(element_role(el), el) for el in table.elements.values() if not is_ocr(el)] if table else []
    found = {
        "calendar": _calendar(rows),
        "autocomplete": any(role == "combobox" for role, _ in rows),
        # A pop-up button with no value is a menu, such as a browser's own.
        "dropdown": any(role == "popupbutton" and el.get("value") for role, el in rows),
        "form": sum(role in _FIELDS for role, _ in rows) >= _FORM_FIELDS,
    }
    return tuple(kind for kind in KINDS if found[kind])


def for_kinds(kinds: tuple[str, ...], rules: dict[str, str]) -> list[str]:
    """The rules for `kinds`, at most MAX_RULES of MAX_CHARS on one line each."""
    return [" ".join(rules[kind].split())[:MAX_CHARS] for kind in kinds if rules.get(kind)][:MAX_RULES]
