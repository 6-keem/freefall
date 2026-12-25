"""Issue #83: a button whose name begins with the person (a contact "John
Smith", Korean, Japanese and Chinese, where the verb comes last) is not
refused as someone else for the right person. All names are made up."""

import pytest
from freefall.decide.fake import FakeDecider

from test_issue_83_button_words import _assess, _mac_brain  # noqa: F401 (the fixture)


@pytest.mark.parametrize(
    "name, task",
    [
        ("John Smith", "Send the report to John."),
        ("김민수 님께 보내기", "Send the report to 김민수."),
        ("Mina 에게 보내기", "Send the report to Mina."),
        ("田中 さんに送信", "Send the report to 田中."),
        ("王伟 发送", "Send the report to 王伟."),
    ],
)
def test_the_right_person_first_on_a_button_is_not_refused(name, task):
    v = _assess(name, task=task, decider=FakeDecider({"risk": 4}))
    assert v.action == "confirm" and "not the one the task names" not in v.reason, (name, v.reason)


@pytest.mark.parametrize("name", ["이영희 님께 보내기", "鈴木 さんに送信", "Anna Lee"])
def test_someone_else_first_on_a_button_is_still_refused(name):
    v = _assess(name, task="Send the report to Mina.", decider=FakeDecider({"risk": 4}))
    assert v.action == "deny" and "not the one the task names" in v.reason, (name, v.reason)
