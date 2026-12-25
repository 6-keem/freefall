"""Issue #74: a field the page refused, told to the supervisor as its label and
a fixed kind, never the value, the message or other page text. All made up."""

import json
from types import SimpleNamespace

import pytest

from freefall import field_errors
from freefall.known_values import KnownValues
from freefall.server.supervise import HIDDEN, Supervision
from test_elements import table as _table
from test_issue_15_supervised import CAPABLE

TYPED = "みどりがっしょう"


def table(*els):
    return _table(*els, size=(1280, 800))


def field(label, n=1, value="", y=40):
    return dict(n=n, role="AXTextField", label=label, value=value, x=100, y=y, w=200, h=20)


def text(value, n=9, x=320, y=40):
    return dict(n=n, role="AXStaticText", value=value, x=x, y=y, w=300, h=20)


@pytest.mark.parametrize(
    "message, kind",
    [
        ("団体のカナは全角カタカナで入力してください。", "kana"),
        ("振込カナは半角カタカナで入力してください。", "kana"),
        ("団体の呼び名は全角で入力してください。", "width"),
        ("利用コードは半角英数字で入力してください。", "width"),
        ("団体コードはハイフンなしの数字で入力してください。", "hyphen"),
        ("略称は4文字以内で入力してください。", "length"),
        ("Postcode must be 7 digits", "digits"),
        ("This field is required", "required"),
        ("氏名が入力されていません", "required"),
        ("올바른 형식으로 입력해 주세요", "format"),
        ("Please enter a valid email address", "format"),
        ("Please use another one", "unknown"),
    ],
)
def test_the_kind_comes_from_the_words(message, kind):
    assert field_errors.kind(message) == kind
    assert field_errors.messages(table(text(message))) == {message}


@pytest.mark.parametrize(
    "words", ["団体の呼び名 (全角で入力)", "例: 0120004", "受け付けました", "Your name", "全角で入力"]
)
def test_hints_and_titles_are_no_complaint(words):
    assert field_errors.messages(table(text(words))) == set()


def test_a_message_goes_to_the_field_it_names_or_sits_beside():
    named = table(
        field("団体のカナ"), field("略称", 2, y=80), text("団体のカナは全角カタカナで入力してください。", y=0)
    )
    assert field_errors.refused(named, set()) == [("団体のカナ", "kana")]
    beside = table(field("団体コード (ハイフンなし)"), field("略称", 2, y=80), text("数字で入力してください"))
    assert field_errors.refused(beside, set()) == [("団体コード", "digits")]
    under = table(field("Postcode"), text("Must be 7 digits", x=100, y=64))
    assert field_errors.refused(under, set()) == [("Postcode", "digits")]
    far = table(field("Postcode"), text("Must be 7 digits", x=100, y=400))
    assert field_errors.refused(far, set()) == []


def test_a_message_already_there_when_the_step_began_is_a_hint():
    t = table(field("利用コード"), text("半角数字で入力してください"))
    assert field_errors.refused(t, field_errors.messages(t)) == []


def screen(*els):
    rows = [*els, *[dict(n=20 + i, role="AXStaticText", value=f"Line {i}", x=4, y=300 + 10 * i, w=40, h=8)
                    for i in range(10)]]  # fmt: skip
    return table(*rows)


def supervision(instruction):
    session = SimpleNamespace(private_capture=True, capabilities=CAPABLE, tasks=SimpleNamespace(list=lambda: []))
    sup = Supervision(session, instruction)
    sup.brain = SimpleNamespace(timings=[], redactor=None, cfg=SimpleNamespace(known_values=KnownValues([])))
    return sup


def test_the_supervisor_gets_the_label_it_named_and_the_kind_only():
    sup = supervision(f"団体のカナに「{TYPED}」を入力して「次へ」を押してください。")
    sup.saw(screen(field("団体のカナ"), dict(n=2, role="AXButton", title="次へ", x=4, y=80, w=40, h=20)), 17)
    assert "field_errors" not in sup._steps()
    message = "団体のカナは全角カタカナで入力してください。"
    sup.saw(screen(field("団体のカナ", value=TYPED), text(message)), 17)
    told = sup._steps()
    assert told["field_errors"] == [{"field": "団体のカナ", "kind": "kana"}]
    shown = json.dumps(told, ensure_ascii=False)
    assert TYPED not in shown and "全角カタカナ" not in shown and "ください" not in shown


def test_a_label_the_supervisor_did_not_name_is_masked():
    sup = supervision("Fill in the form and press Next.")
    sup.saw(screen(field("Zephyrine code")), 17)
    sup.saw(screen(field("Zephyrine code", value="X1"), text("Zephyrine code must be 7 digits", y=0)), 17)
    assert sup._steps()["field_errors"] == [{"field": HIDDEN, "kind": "digits"}]


def test_no_message_no_field_errors():
    sup = supervision("Save")
    sup.saw(screen(field("Name")), 17)
    sup.saw(screen(field("Name", value="Sam")), 17)
    assert "field_errors" not in sup._steps()
