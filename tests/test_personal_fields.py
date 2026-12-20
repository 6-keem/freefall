"""mask_personal_fields: values of text fields named for personal information
never reach a model (personal_fields.py). All values are invented."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall import personal_fields
from freefall.brain import Brain, BrainConfig
from freefall.config import Config
from freefall.elements import parse_table
from freefall.screen_redact import ScreenRedactor


def table(*elements):
    els = [{"n": i + 1, "x": 10, "y": 10 + 30 * i, "w": 200, "h": 20, **e} for i, e in enumerate(elements)]
    return parse_table({"table": "t1", "frame_seq": 1, "frame": [1280, 800], "elements": els})


@pytest.mark.parametrize(
    "el",
    [
        {"role": "AXTextField", "label": "氏名"},
        {"role": "AXTextField", "placeholder": "メールアドレス"},
        {"role": "AXTextField", "id": "user_phone"},
        {"role": "AXTextArea", "title": "住所"},
        {"role": "AXComboBox", "label": "Date of birth"},
        {"role": "AXTextField", "label": "생년월일"},
    ],
)
def test_personal_fields(el):
    assert personal_fields.is_personal(el)


@pytest.mark.parametrize(
    "el",
    [
        {"role": "AXTextField", "label": "志望動機"},
        {"role": "AXButton", "title": "Email"},
        {"role": "AXSearchField", "label": "Search by name"},
        {"role": "AXTextField"},
    ],
)
def test_other_fields(el):
    assert not personal_fields.is_personal(el)


KOREAN = ["성명", "이름", "성", "생년월일", "생일", "성별", "주소", "상세주소", "우편번호", "전화", "전화번호", "휴대폰",
          "핸드폰", "연락처", "이메일", "주민등록번호", "외국인등록번호", "여권번호", "운전면허번호", "계좌번호", "학교",
          "대학교", "학번", "국적"]  # fmt: skip
ENGLISH = ["Full name", "First name", "Last name", "Given name", "Family name", "Surname", "Middle name",
           "Date of birth", "DOB", "Gender", "Sex", "Nationality", "Street", "City", "State", "ZIP", "Postcode",
           "Mobile", "Cell", "Telephone", "SSN", "Social security number", "Passport number", "Driver's license",
           "Account number", "Student ID", "School", "University", "user_dob", "billing-city"]  # fmt: skip
JAPANESE = ["マイナンバー", "個人番号", "運転免許証番号", "パスポート番号", "口座番号", "学籍番号", "性別", "国籍",
            "携帯電話", "自宅電話", "現住所", "帰省先住所", "帰省先", "緊急連絡先", "セイ", "メイ", "フリガナ（セイ）", "姓",
            "名"]  # fmt: skip


@pytest.mark.parametrize("label", KOREAN + ENGLISH + JAPANESE)
def test_personal_field_labels_in_three_languages(label):
    assert personal_fields.is_personal({"role": "AXTextField", "label": label})


@pytest.mark.parametrize(
    "label",
    # Short words inside other words are not those words.
    [
        "Adobe ID",
        "Capacity",
        "Statement",
        "Cancel reason",
        "완성도",
        "성공 사례",
        "メインテーマ",
        "会社名",
        "Excellence",
    ],
)
def test_short_words_count_only_as_whole_words(label):
    assert not personal_fields.is_personal({"role": "AXTextField", "label": label})


def _swift_list(source: str, name: str) -> list[str]:
    body = re.search(rf"static let {name}: \[String\] = \[(.*?)\]\n", source, re.S)
    assert body, name
    return re.findall(r'"((?:[^"\\]|\\.)*)"', body.group(1))


def test_swift_and_python_lists_are_the_same():
    swift = (Path(__file__).parents[1] / "app/Sources/FreefallCore/ElementContext.swift").read_text(encoding="utf-8")
    assert _swift_list(swift, "personalWords") == list(personal_fields.PERSONAL_WORDS)
    assert _swift_list(swift, "personalTerms") == list(personal_fields.PERSONAL_TERMS)


def test_values_are_dropped_and_the_table_is_unchanged():
    t = table(
        {"role": "AXTextField", "label": "氏名", "value": "山田 太郎"},
        {"role": "AXTextField", "label": "件名", "value": "面接日程"},
    )
    shown = personal_fields.table(t)
    assert "value" not in shown.elements[1] and shown.elements[2]["value"] == "面接日程"
    assert t.elements[1]["value"] == "山田 太郎"
    assert "山田" not in "\n".join(shown.lines()) and "面接日程" in "\n".join(shown.lines())


def test_brain_reads_the_masked_table_and_redaction_still_applies():
    t = table(
        {"role": "AXTextField", "label": "氏名", "value": "山田 太郎"},
        {"role": "AXStaticText", "title": "連絡先 090-1234-5678"},
    )
    brain = SimpleNamespace(cfg=BrainConfig(), redactor=ScreenRedactor())
    lines = "\n".join(Brain._for_models(brain, t).lines())
    assert "山田" not in lines and "090-1234-5678" not in lines and "[PHONE_1]" in lines
    off = SimpleNamespace(cfg=BrainConfig(mask_personal_fields=False), redactor=None)
    assert "山田" in "\n".join(Brain._for_models(off, t).lines())


def test_on_by_default():
    assert Config().mask_personal_fields is True and BrainConfig().mask_personal_fields is True
