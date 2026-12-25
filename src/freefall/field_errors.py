"""Fields a page refused, and why, as fixed words (issue #74).

A message that came up during a step ("団体のカナは全角カタカナで入力してください",
"Postcode must be 7 digits", "올바른 형식으로 입력해 주세요") is matched to the
field it names, or else to the field just left of or above it, and its words
give one kind of KINDS. Supervised mode tells the supervisor the field's label
and that kind; the message, the value and the page never leave this computer.
Everything is read from the element table, so it works with every client.

Not found: a message only in a picture or a popup the table does not list, one
that came up before the step began, and one worded without any of the cues.
"""

from __future__ import annotations

import re
import unicodedata

from .commands import element_name
from .elements import ElementTable

KINDS = ("required", "width", "kana", "digits", "hyphen", "length", "format", "unknown")
MAX_FIELDS = 5
FIELD_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "field"}
TEXT_ROLES = {"AXStaticText", "text", "label"}
# Words that make a text a complaint about a value, not a hint or a title.
_ERROR = re.compile(
    r"\b(?:is|are) (?:required|invalid|not valid)|\bmust (?:be|contain|have|not|include)\b|\bplease (?:enter|use|fill)"
    r"|\benter a valid\b|\bnot a valid\b|\binvalid\b|\bonly (?:digits|numbers|letters)\b|\btoo (?:long|short)\b"
    r"|\bcan(?:not|'t) be (?:empty|blank)\b"
    r"|(?:して|入力して|にして|を使って)ください|正しくありません|正しく入力|誤りがあります|入力されていません|必須(?:項目)?です"
    r"|使用できません|入力できません"
    r"|(?:입력|사용)해\s?주세요|입력하세요|입력하십시오|올바르지 않|올바른 .{0,12}아닙니다|필수 (?:항목|입력)|입력되지 않았",
    re.I,
)
# In this order: "全角カタカナ" is kana, "ハイフンなしの数字" a hyphen, "半角英数字" a width.
_KIND = (
    ("required", r"\brequired\b|\bcan(?:not|'t) be (?:empty|blank)\b|必須|入力されていません|필수|입력되지 않았"),
    ("kana", r"カナ|カタカナ|ひらがな|ふりがな|\bkana\b|katakana|hiragana"),
    ("hyphen", r"ハイフン|\bhyphens?\b|\bdash(?:es)?\b|하이픈"),
    ("width", r"全角|半角|full[- ]?width|half[- ]?width|전각|반각"),
    ("length", r"文字(?:以内|以上|まで)|桁|\bcharacters?\b|\btoo (?:long|short)\b|자\s?(?:이내|이상)|글자"),
    ("digits", r"数字|数値|\bdigits?\b|\bnumbers?\b|\bnumeric\b|숫자"),
    ("format", r"形式|正しく|有効な|\binvalid\b|\bvalid\b|\bformat\b|형식|올바른|올바르지"),
)


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def label(el: dict) -> str:
    """The field's name without a hint in brackets after it: 団体の呼び名 (全角で入力) -> 団体の呼び名,
    or a mark in brackets before it: 【必須】氏名 -> 氏名."""
    name = re.sub(r"^\s*[(（\[［【][^)）\]］】]*[)）\]］】]", "", element_name(el))
    return re.sub(r"\s*[(（\[［【].*$", "", name).strip()


def kind(message: str) -> str:
    text = _norm(message)
    return next((k for k, words in _KIND if re.search(words, text, re.I)), "unknown")


def _complaints(table: ElementTable):
    """(element, text) of each text on this screen that complains about a value."""
    for el in table.elements.values():
        for key in ("value", "help") if el.get("role") in TEXT_ROLES else ("help",):
            if isinstance(text := el.get(key), str) and _ERROR.search(_norm(text)):
                yield el, text


def messages(table: ElementTable | None) -> set[str]:
    """The texts on this screen that complain about a value."""
    return {text for _, text in _complaints(table)} if table is not None else set()


def _names(name: str, text: str) -> bool:
    """`text` has `name`, not inside a longer Latin word: "Age" is not in "message"."""
    return re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", text) is not None


def _near(text_el: dict, fields: list[dict]) -> dict | None:
    """The field this message sits beside (same row, to its right) or under."""
    tx, ty, th = text_el["x"], text_el["y"], text_el["h"]
    best = None
    for f in fields:
        row = abs((ty + th / 2) - (f["y"] + f["h"] / 2)) <= max(f["h"], th) and tx >= f["x"]
        under = 0 <= ty - (f["y"] + f["h"]) <= 2 * f["h"] and tx < f["x"] + f["w"] and tx + text_el["w"] > f["x"]
        if row or under:
            d = abs(tx - f["x"]) + abs(ty - f["y"])
            if best is None or d < best[0]:
                best = (d, f)
    return best[1] if best else None


def refused(table: ElementTable | None, before: set[str]) -> list[tuple[str, str]]:
    """(label, kind) of each field a message on this screen complains about,
    leaving out messages in `before` (already there when the step began)."""
    if table is None:
        return []
    fields = [el for el in table.elements.values() if el.get("role") in FIELD_ROLES and label(el)]
    out: dict[str, str] = {}
    for el, text in _complaints(table):
        if text in before:
            continue
        if el in fields:
            field = el  # its own help text
        else:
            named = [f for f in fields if len(label(f)) >= 2 and _names(_norm(label(f)), _norm(text))]
            field = max(named, key=lambda f: len(label(f))) if named else _near(el, fields)
        if field is not None:
            out.setdefault(label(field), kind(text))
    return list(out.items())[:MAX_FIELDS]
