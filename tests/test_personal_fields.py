"""mask_personal_fields: values of text fields named for personal information
never reach a model (personal_fields.py). All values are invented."""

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
