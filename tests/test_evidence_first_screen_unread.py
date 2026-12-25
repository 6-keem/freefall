"""Evidence the step caused still counts when its first screen could not be
read (requirements.py). All data is made up; no model, no real screen or input."""

from types import SimpleNamespace

from freefall.requirements import Requirements

from test_elements import table
from test_issue_15_supervised import _clean
from test_step_caused_evidence import NOTE, SHOWN
from test_issue_58_requirements import FORM, SAVED

assert _clean  # the autouse fixture of issue 15 applies here too


def _screen(reqs, seq, shown):
    reqs.see(SimpleNamespace(seq=seq, t=float(seq), meta={}), shown and table(*shown, seq=seq), (None, None), 0)


def test_text_an_action_showed_counts_when_the_first_screen_was_not_read():
    reqs = Requirements([SHOWN])
    _screen(reqs, 17, None)  # no table for the step's first screen yet
    assert reqs.view is None
    reqs.acted(None, None)
    _screen(reqs, 18, [*SAVED, NOTE])  # Save showed it
    found = reqs._find(reqs.items[0], "Note saved", str)
    assert isinstance(found, dict)
    assert reqs._caused(reqs.items[0], found, "Note saved", str)


def test_text_there_before_any_action_still_never_counts():
    reqs = Requirements([SHOWN])
    _screen(reqs, 17, [*FORM, NOTE])
    reqs.acted(None, None)
    _screen(reqs, 18, [*SAVED, NOTE])
    found = reqs._find(reqs.items[0], "Note saved", str)
    assert not reqs._caused(reqs.items[0], found, "Note saved", str)
