"""Review of issue #74: a message goes to the field it names as a word, and a
label with a mark in brackets before it is still a label. All made up."""

from freefall import field_errors
from test_elements import table as _table


def table(*els):
    return _table(*els, size=(1280, 800))


def field(label, n=1, y=40):
    return dict(n=n, role="AXTextField", label=label, value="", x=100, y=y, w=200, h=20)


def text(value, n=9, x=100, y=0):
    return dict(n=n, role="AXStaticText", value=value, x=x, y=y, w=300, h=20)


def test_a_label_inside_another_word_is_not_named():
    t = table(field("Age", y=400), field("Comment", 2), text("Please enter a message", y=64))
    assert field_errors.refused(t, set()) == [("Comment", "unknown")]


def test_a_mark_in_brackets_before_the_label_is_left_out():
    assert field_errors.label(field("(必須) 氏名")) == "氏名"
    assert field_errors.label(field("【必須】氏名")) == "氏名"
    assert field_errors.label(field("氏名【必須】")) == "氏名"
