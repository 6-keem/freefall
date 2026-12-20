"""Text fields for personal information (mask_personal_fields, on by default).

A field whose name (title, label, placeholder, id, help) holds one of
PERSONAL_WORDS is treated like a password field: the macOS client blacks it
out of frames and never reports its value (FreefallCore ElementContext), and
the brain drops any value a client still sends for one before a model reads
the element table. The word list matches the Swift one.
"""

from __future__ import annotations

from dataclasses import replace

from .elements import ElementTable

PERSONAL_WORDS = (
    # Japanese
    "氏名", "名前", "フリガナ", "ふりがな", "住所", "郵便番号", "電話", "携帯", "メール", "生年月日", "学校", "大学",
    # English
    "name", "address", "phone", "email", "e-mail", "birth", "zip", "postal",
    # Korean
    "이름", "주소", "전화", "이메일", "생년월일",
)  # fmt: skip
PERSONAL_ROLES = frozenset({"AXTextField", "AXTextArea", "AXComboBox", "Edit", "Document", "ComboBox", "text", "entry"})
NAME_KEYS = ("title", "label", "placeholder", "id", "help")


def words_in(text: str) -> bool:
    low = text.lower()
    return any(w in low for w in PERSONAL_WORDS)


def is_personal(el: dict) -> bool:
    """A text field named for personal information. Search fields never are."""
    if el.get("role") not in PERSONAL_ROLES:
        return False
    return words_in(" ".join(v for k in NAME_KEYS if isinstance(v := el.get(k), str)))


def table(t: ElementTable) -> ElementTable:
    """A copy of `t` without the values of personal fields. `t` is unchanged:
    the safety gate and the client keep the real one."""
    if not any(is_personal(el) and "value" in el for el in t.elements.values()):
        return t
    kept = {
        n: ({k: v for k, v in el.items() if k != "value"} if is_personal(el) else el) for n, el in t.elements.items()
    }
    return replace(t, elements=kept)
