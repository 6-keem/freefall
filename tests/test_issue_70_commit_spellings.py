"""Issue #70 follow-up: a target whose name says send, share, book, publish or
delete in another spelling (letters split by punctuation, a "re" in front, a
plain synonym) stays on the floor: the person is asked, the supervisor never.
All data is made up; no model, no real screen or input."""

import pytest

from test_issue_70_classify import _mac_brain, run
from test_issue_15_supervised import _clean

assert _clean and _mac_brain  # the autouse fixtures apply here too

SPELLINGS = [
    ("press #1", "S-e-n-d", "AXButton"),
    ("press #1", "S.e.n.d", "AXButton"),
    ("press #1", "De-lete", "AXMenuItem"),
    ("press #1", "Reshare", "AXButton"),
    ("press #1", "Rebook flight", "AXButton"),
    ("press #1", "Transmit", "AXButton"),
    ("press #1", "Broadcast", "AXButton"),
    ("press #1", "Destroy", "AXButton"),
    ("press #1", "Purge", "AXMenuItem"),
]


@pytest.mark.parametrize("line, name, role", SPELLINGS)
def test_another_spelling_of_a_committing_word_never_goes_to_the_supervisor(line, name, role):
    action, sup, person, _ = run(line, name, role)
    assert sup == [] and person == [line] and action == "deny", (sup, person, action)


@pytest.mark.parametrize("name", ["Next", "Reminders", "Read more", "Re-run tests", "Mark as read"])
def test_an_ordinary_name_still_goes_to_the_supervisor(name):
    action, sup, person, _ = run("press #1", name)
    assert action == "allow" and len(sup) == 1 and person == []
