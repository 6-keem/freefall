"""Issue #68: the test lab's pages for the input options are made up and stay on this computer."""

import re
from pathlib import Path

PAGES = Path(__file__).parent / "fixtures" / "input_pages"


def test_the_input_pages_are_alone_and_report_their_state():
    pages = sorted(PAGES.glob("*.html"))
    assert {p.stem for p in pages} == {"autocomplete_keys", "hover_menu"}
    for page in pages:
        html = page.read_text(encoding="utf-8")
        assert "window.state=" in html
        assert not re.search(r"https?://|src=|<link|@import|fetch\(", html)
