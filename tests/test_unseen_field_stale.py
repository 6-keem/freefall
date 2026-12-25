"""The frame check of issue #96 reads a field's box only in the table it
belongs to (unseen_field.py). All data is made up; synthetic frames."""

from freefall.elements import parse_table
from freefall.unseen_field import blank

from test_elements import payload
from test_unseen_field import EXTRA, NOTE, SAVE, frame, jpeg


def test_a_field_from_an_earlier_table_is_not_judged_at_its_old_place():
    # Clicked by its coordinates in the first table; the page then scrolled and the
    # client read a new table, where the field is drawn lower. Its old box is empty.
    moved = {**NOTE, "y": 60}
    before = parse_table(payload(NOTE, SAVE, seq=17))
    after = parse_table(payload(moved, SAVE, table="t2", seq=18))
    shot = frame(jpeg(drawn=(moved, SAVE)), seq=18)
    assert not blank(shot, after, before.get(1))
    assert not blank(shot, after, after.get(1))
    # A field of the current table that is not drawn still counts as blank.
    faint = parse_table(payload(NOTE, EXTRA, SAVE, table="t3", seq=19))
    assert blank(frame(jpeg(), seq=19), faint, faint.get(2))
