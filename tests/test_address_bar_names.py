"""Return in a browser's address bar named in Japanese or Korean runs without
asking; a page field that borrows the name does not get that."""

import pytest

from freefall.safety.gate import return_may_send
from test_planner_chat_return import el, verdict

NAMES = [
    "アドレス検索バー",
    "アドレスと検索バー",
    "スマート検索フィールド",
    "주소창 및 검색창",
    "주소 및 검색 창",
    "스마트 검색 필드",
]


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("role", ["AXTextField", "field", "AXComboBox"])
def test_a_localized_address_bar_is_one(monkeypatch, name, role):
    field = el(1, role, name, 0, 0)
    assert not return_may_send(field)
    assert verdict(monkeypatch, "press return", field).action == "allow"
    assert not return_may_send(el(1, role, None, 0, 0, label=name))


def test_full_width_and_spaces_read_the_same():
    assert not return_may_send(el(1, "AXTextField", "ア ド レ ス 検 索 バ ー", 0, 0))
    assert not return_may_send(el(1, "AXTextField", "주소창 및\u3000검색창", 0, 0))


@pytest.mark.parametrize(
    "field",
    [
        el(1, "AXTextField", None, 0, 0, placeholder="アドレス検索バー"),  # what a page sets
        el(1, "AXTextField", None, 0, 0, id="アドレス検索バー"),
        el(1, "AXTextField", "アドレス検索バー", 0, 0, dialog="お問い合わせを送信しますか"),
        el(1, "AXTextField", "アドレス検索バー、送信", 0, 0),  # not the exact name
        el(1, "AXTextField", "検索バー", 0, 0),
        el(1, "AXTextArea", "아드레스창 및 검색창", 0, 0),
        el(1, "AXTextArea", "주소창 및 검색창", 0, 0),  # a text area is never one
        el(1, "AXTextField", "주소", 0, 0),
    ],
)
def test_a_field_that_only_resembles_one_asks(monkeypatch, field):
    assert return_may_send(field)
    assert verdict(monkeypatch, "press return", field).action == "confirm"
