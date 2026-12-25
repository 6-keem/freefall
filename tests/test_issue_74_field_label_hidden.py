"""Issue #74: a field's label reaches the supervisor only when its own step
named it; any other label, however plain, is [HIDDEN]. A field with no label
of its own is named by its tooltip, which can be the page's message."""

from freefall.server.supervise import HIDDEN
from test_issue_74_field_errors import field, screen, supervision, text


def test_a_plain_label_the_step_did_not_name_is_hidden():
    sup = supervision("Fill in the form and press Next.")
    sup.saw(screen(field("Email")), 17)
    sup.saw(screen(field("Email", value="x"), text("Please enter a valid email address")), 17)
    assert sup._steps()["field_errors"] == [{"field": HIDDEN, "kind": "format"}]


def test_a_tooltip_that_names_the_field_is_hidden():
    sup = supervision("Fill in the form and press Next.")
    tip = dict(n=1, role="AXTextField", help="Mr Okonkwo, this code is invalid", x=100, y=40, w=200, h=20)
    sup.saw(screen(dict(tip, help="Code")), 17)
    sup.saw(screen(tip), 17)
    assert sup._steps()["field_errors"] == [{"field": HIDDEN, "kind": "format"}]
