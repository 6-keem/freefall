"""known_values.py: the user's own values found in screen text by salted
hash, never by the values themselves. All values are invented."""

import asyncio
import hashlib
import hmac
import json

import pytest

from freefall.commands import parse_line
from freefall.config import Config, ConfigError, load_config
from freefall.elements import parse_table
from freefall.known_values import KnownValues, digest, make_entry, normalize, parse
from freefall.privacy_route import Gate1
from freefall.screen_redact import ScreenRedactor, find

SALT = bytes(range(16))
VALUES = ["山田 太郎", "山田", "太郎", "やまだ たろう", "Ann Lee", "090-1234-5678", "yamada.taro@example.com"]
ENTRY = make_entry(VALUES, salt=SALT)
KNOWN = parse(ENTRY)


def hits(text, known=KNOWN):
    return [(kind, text[s:e]) for kind, s, e in find(text, known=known)]


def test_the_spec_in_plain_terms():
    # What a client in another language does: NFKC, case fold, hiragana to
    # katakana, drop spaces and separators, then HMAC-SHA256 with the salt.
    assert normalize("ﾔﾏﾀﾞ　ﾀﾛｳ") == normalize("やまだ たろう") == "ヤマダタロウ"
    assert normalize("ＡＮＮ ＬＥＥ") == normalize("ann-lee") == "annlee"
    assert normalize("090 1234 5678") == normalize("０９０－１２３４－５６７８") == "09012345678"
    want = hmac.new(SALT, "山田太郎".encode(), hashlib.sha256).hexdigest()
    assert digest(SALT, "山田太郎") == want and want in ENTRY["hashes"]
    assert ENTRY["salt"] == SALT.hex() and 4 in ENTRY["lengths"]


@pytest.mark.parametrize(
    "text, value",
    [
        ("応募者 山田 太郎 様", "山田 太郎"),
        ("山田　太郎", "山田　太郎"),
        ("ﾔﾏﾀﾞ ﾀﾛｳ", "ﾔﾏﾀﾞ ﾀﾛｳ"),
        ("ヤマダ・タロウ さん", "ヤマダ・タロウ"),
        ("Hello ＡＮＮ ＬＥＥ!", "ＡＮＮ ＬＥＥ"),
        ("To: ann lee", "ann lee"),
        ("山田さんへ", "山田"),
        ("YAMADA.TARO@EXAMPLE.COM", "YAMADA.TARO@EXAMPLE.COM"),
    ],
)
def test_a_known_value_in_any_spacing_width_or_case(text, value):
    assert ("KNOWN", value) in hits(text) or ("EMAIL", value) in hits(text)


def test_an_email_keeps_its_own_kind():
    # Found by the email pattern first: it may still be typed back by label.
    assert hits("yamada.taro@example.com") == [("EMAIL", "yamada.taro@example.com")]


@pytest.mark.parametrize("text", ["山本 次郎", "Annual report", "Leeds", "企業一覧", "検索", "09012345679", ""])
def test_no_hit_on_other_text(text):
    assert not any(k == "KNOWN" for k, _ in hits(text))


def test_no_hit_without_known_values():
    assert hits("応募者 山田 太郎 様", known=None) == []
    assert hits("応募者 山田 太郎 様", known=parse({})) == []


def test_gate1_and_the_redactor_use_them():
    t = parse_table(
        {"table": "t1", "frame_seq": 1, "frame": [1280, 800],
         "elements": [{"n": 1, "role": "AXStaticText", "title": "ようこそ 山田 太郎 さん", "x": 0, "y": 0, "w": 9, "h": 9}]}
    )  # fmt: skip
    assert Gate1().detect(t).kinds == []
    d = Gate1(KNOWN).detect(t)
    assert d.private and d.kinds == ["KNOWN"]
    r = ScreenRedactor(KNOWN)
    assert r.text("ようこそ 山田 太郎 さん") == "ようこそ [KNOWN_1] さん"
    _, error = r.restore(parse_line('type "[KNOWN_1]"', width=1280, height=800))
    assert error and "ask the user" in error


def test_entries_hold_no_raw_value():
    blob = json.dumps(ENTRY, ensure_ascii=False).casefold()
    for v in VALUES:
        assert v.casefold() not in blob and normalize(v) not in blob


def test_bad_entries_are_refused():
    for bad in (
        {"salt": "ab", "hashes": [], "lengths": []},  # salt too short
        {"salt": SALT.hex(), "hashes": ["山田太郎"], "lengths": [4]},  # a raw value, not a hash
        {"salt": SALT.hex(), "hashes": [], "lengths": [1]},
        {"salt": SALT.hex(), "hashes": [], "lengths": [], "values": ["山田"]},
        "山田",
    ):
        with pytest.raises(ValueError):
            parse(bad)


def test_scanning_is_bounded():
    import time

    text = "企業一覧 検索 応募 締切 " * 400  # about 6000 characters of screen text
    t0 = time.perf_counter()
    assert KNOWN.find(text) == []
    assert time.perf_counter() - t0 < 1.0


def test_config_reads_entries_and_keeps_no_value(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text(
        f'known_values = {{ salt = "{ENTRY["salt"]}", hashes = {json.dumps(ENTRY["hashes"])}, '
        f"lengths = {ENTRY['lengths']} }}\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.known_values == ENTRY
    text = path.read_text(encoding="utf-8") + repr(cfg)
    assert not any(v in text for v in VALUES)
    path.write_text('known_values = { salt = "00", hashes = [], lengths = [] }\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_a_session_joins_the_configured_and_the_task_entries(tmp_path):
    from freefall.server.session import Session

    other = make_entry(["Jane Roe"], salt=b"\x01" * 16)
    s = Session(Config(provider="fake:demo", decider="fake", data_dir=str(tmp_path / "d"), known_values=ENTRY))
    try:
        b = s.brain(planning=True, known_values=[other])
        assert isinstance(b.cfg.known_values, KnownValues) and len(b.cfg.known_values.groups) == 2
        assert b.cfg.known_values.find("Dear Jane Roe,") and b.cfg.known_values.find("山田太郎")
        status = asyncio.run(s.call("status"))
        assert status["privacy"]["known_values_count"] == len(ENTRY["hashes"])
        assert ENTRY["salt"] not in json.dumps(status)
        with pytest.raises(ValueError):
            asyncio.run(s.call("run_task", text="x", mode="dry-run", known_values=[{"salt": "00"}]))
    finally:
        s.tasks.close()
        if s.capture:  # run_task starts the screen capture before it checks its arguments
            s.capture.stop()


def test_the_mcp_tool_passes_the_entries_on():
    from freefall.mcp import build

    class Bridge:
        async def call(self, name, **kw):
            self.sent = (name, kw)
            return {}

    bridge = Bridge()
    asyncio.run(build(bridge).call_tool("freefall_run_task", {"text": "x", "known_values": [ENTRY]}))
    assert bridge.sent[0] == "run_task" and bridge.sent[1]["known_values"] == [ENTRY]
