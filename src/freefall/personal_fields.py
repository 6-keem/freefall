"""Text fields for personal information (mask_personal_fields, on by default).

A field whose name (title, label, placeholder, id, help) holds one of
PERSONAL_WORDS, or one of PERSONAL_TERMS as a whole word, is treated like a
password field: the macOS client blacks it out of frames and never reports
its value (FreefallCore ElementContext), and
the brain drops any value a client still sends for one before a model reads
the element table. The word lists match the Swift ones.
"""

from __future__ import annotations

import re
from dataclasses import replace

from .elements import ElementTable

PERSONAL_WORDS = (
    # Japanese
    "氏名", "名前", "フリガナ", "ふりがな", "姓", "住所", "帰省先", "郵便番号", "電話", "携帯", "連絡先", "メール",
    "生年月日", "性別", "国籍", "学校", "大学", "学籍番号", "マイナンバー", "個人番号", "運転免許", "パスポート", "旅券",
    "口座",
    # English
    "name", "address", "street", "phone", "mobile", "email", "e-mail", "birth", "gender", "nationality", "zip",
    "postal", "postcode", "post code", "social security", "passport", "driver", "account number", "account no",
    "student", "school", "university",
    # Korean
    "성명", "성함", "이름", "생년월일", "생일", "성별", "주소", "우편번호", "전화", "휴대폰", "핸드폰", "연락처", "이메일",
    "주민등록", "외국인등록", "여권", "운전면허", "계좌", "학교", "학번", "국적",
)  # fmt: skip
# Words too short to match inside others ("dob" in "adobe", "city" in
# "capacity", 성 in 완성, 名 in 会社名, メイ in メイン): whole words only, with no letter
# right before or after them.
PERSONAL_TERMS = ("dob", "sex", "city", "state", "cell", "ssn", "acct", "성", "名", "セイ", "メイ")  # fmt: skip
_TERMS = re.compile("|".join(rf"(?<![^\W\d_]){re.escape(t)}(?![^\W\d_])" for t in PERSONAL_TERMS))
PERSONAL_ROLES = frozenset({"AXTextField", "AXTextArea", "AXComboBox", "Edit", "Document", "ComboBox", "text", "entry"})
# `check fields` (issue #35): what a client may answer, per kind of field.
FIELD_KINDS = ("name", "kana", "phone", "email", "postal", "address", "birth")
FIELD_RESULTS = ("match", "mismatch", "empty", "unverified")
NAME_KEYS = ("title", "label", "placeholder", "id", "help")


def words_in(text: str) -> bool:
    low = text.lower()
    return any(w in low for w in PERSONAL_WORDS) or bool(_TERMS.search(low))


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
