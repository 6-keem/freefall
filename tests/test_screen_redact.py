"""Labels for private values in the accessibility text (screen_redact.py):
detectors, one label per value, what may be typed back, the config rule and
the brain's hook points. All values are invented."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image

from freefall.act.executor import ExecResult, Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.config import ConfigError, load_config
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore, parse_table
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.screen_redact import ScreenRedactor, find, iban_ok, luhn, mynumber_ok
from freefall.types import Frame

EMAIL = "marta.okafor@example.com"
CARD = "4242 4242 4242 4242"
AWS_ID = "AKIAIOSFODNN7EXAMPLE"
TOKEN = "ghp_FAKEfake0123456789FAKEfake0123456789"  # gitleaks:allow (made-up token for the redaction test)


def kinds(text):
    return [(kind, text[start:end]) for kind, start, end in find(text)]


def type_line(text):
    return parse_line(f'type "{text}"', width=1280, height=800)


def test_checksums():
    assert luhn("4242424242424242") and not luhn("4242424242424241")
    assert iban_ok("GB82WEST12345698765432") and not iban_ok("GB00TEST12345678901234")


def test_finds_each_kind():
    assert kinds(f"write to {EMAIL} or call +1 (202) 555-0143") == [("EMAIL", EMAIL), ("PHONE", "+1 (202) 555-0143")]
    assert kinds(f"card {CARD} exp 12/29") == [("CARD", CARD)]
    assert kinds("IBAN GB82 WEST 1234 5698 7654 32 please") == [("IBAN", "GB82 WEST 1234 5698 7654 32")]
    assert kinds("IBAN GB00 TEST 1234 5678 9012 34") == [("IBAN", "GB00 TEST 1234 5678 9012 34")]  # bad checksum
    assert kinds("key sk-proj-FAKEfakeFAKEfake0123456789abcdEXAMPLE") == [
        ("KEY", "sk-proj-FAKEfakeFAKEfake0123456789abcdEXAMPLE")
    ]
    assert kinds(f"{AWS_ID} and {TOKEN}") == [("KEY", AWS_ID), ("KEY", TOKEN)]
    # redact._PATTERNS with a group: the scheme stays, the token is the value.
    assert kinds("Authorization: Bearer FAKEtoken0123456789") == [("KEY", "FAKEtoken0123456789")]


@pytest.mark.parametrize(
    "text, want",
    [
        ("携帯 090-1234-5678", [("PHONE", "090-1234-5678")]),
        ("連絡先 09012345678", [("PHONE", "09012345678")]),
        ("TEL 03-1234-5678", [("PHONE", "03-1234-5678")]),
        ("電話番号：0312345678", [("PHONE", "0312345678")]),
        ("+81 90-1234-5678", [("PHONE", "+81 90-1234-5678")]),
        ("+81-3-1234-5678", [("PHONE", "+81-3-1234-5678")]),
        ("〒100-0001 東京都千代田区", [("POSTAL", "100-0001")]),
        ("郵便番号 1000001", [("POSTAL", "1000001")]),
        ("生年月日 1999年1月2日", [("DOB", "1999年1月2日")]),
        ("生年月日：平成11年1月2日", [("DOB", "平成11年1月2日")]),
        ("Date of birth: 1999/01/02", [("DOB", "1999/01/02")]),
        ("생년월일 1999년 1월 2일", [("DOB", "1999년 1월 2일")]),
    ],
)
def test_finds_japanese_forms(text, want):
    assert kinds(text) == want


@pytest.mark.parametrize("text", ["選考日 2026/12/16", "2026年12月16日 面接", "社員数 0120-123-456", "0312345678"])
def test_japanese_dates_and_numbers_without_a_cue_are_left_alone(text):
    assert kinds(text) == []


@pytest.mark.parametrize(
    "text, want",
    [
        ("주민등록번호 900101-1234567", [("ID", "900101-1234567")]),
        ("외국인등록번호: 900101 - 5234567", [("ID", "900101 - 5234567")]),
        ("주민번호 9001011234567", [("ID", "9001011234567")]),
        ("900101-1******", [("ID", "900101-1******")]),
        ("휴대폰 010-1234-5678", [("PHONE", "010-1234-5678")]),
        ("01012345678", [("PHONE", "01012345678")]),
        ("02-123-4567", [("PHONE", "02-123-4567")]),
        ("031-123-4567", [("PHONE", "031-123-4567")]),
        ("연락처 0212345678", [("PHONE", "0212345678")]),
        ("+82 10-1234-5678", [("PHONE", "+82 10-1234-5678")]),
        ("+821012345678", [("PHONE", "+821012345678")]),
        ("우편번호 06236", [("POSTAL", "06236")]),
        ("여권번호 M12345678", [("ID", "M12345678")]),
        ("여권 M123A4567", [("ID", "M123A4567")]),
        ("운전면허번호 11-23-456789-01", [("ID", "11-23-456789-01")]),
        ("계좌번호 110-123-456789", [("ACCOUNT", "110-123-456789")]),
        ("국민은행 123456-01-234567", [("ACCOUNT", "123456-01-234567")]),
        ("사업자등록번호 123-45-67890", [("ID", "123-45-67890")]),
        ("학번 2021123456", [("ID", "2021123456")]),
    ],
)
def test_finds_korean_forms(text, want):
    assert kinds(text) == want


@pytest.mark.parametrize(
    "text, want",
    [
        ("SSN 123-45-6789", [("ID", "123-45-6789")]),
        ("Social Security number: 123 45 6789", [("ID", "123 45 6789")]),
        ("(202) 555-0143", [("PHONE", "(202) 555-0143")]),
        ("202-555-0143", [("PHONE", "202-555-0143")]),
        ("+1 202 555 0143", [("PHONE", "+1 202 555 0143")]),
        ("+447911123456", [("PHONE", "+447911123456")]),
        ("Phone 2025550143", [("PHONE", "2025550143")]),
        ("ZIP 94105", [("POSTAL", "94105")]),
        ("Zip code: 94105-1234", [("POSTAL", "94105-1234")]),
        ("Passport No. 123456789", [("ID", "123456789")]),
        ("Driver's license D1234567", [("ID", "D1234567")]),
        ("Student ID 20231234", [("ID", "20231234")]),
        ("Account number 000123456789", [("ACCOUNT", "000123456789")]),
        ("Date of birth: 01/02/1990", [("DOB", "01/02/1990")]),
        ("DOB 12-31-1990", [("DOB", "12-31-1990")]),
        ("Born January 2, 1990", [("DOB", "January 2, 1990")]),
        ("Birthday: 2 Jan 1990", [("DOB", "2 Jan 1990")]),
    ],
)
def test_finds_english_forms(text, want):
    assert kinds(text) == want


@pytest.mark.parametrize(
    "text, want",
    [
        ("マイナンバー 1234 5678 9018", [("ID", "1234 5678 9018")]),
        ("個人番号：123456789010", [("ID", "123456789010")]),  # wrong check digit, after a cue
        ("1234-5678-9018", [("ID", "1234-5678-9018")]),  # 4-4-4 and a valid check digit
        ("運転免許証番号 123456789012", [("ID", "123456789012")]),
        ("パスポート番号 TK1234567", [("ID", "TK1234567")]),
        ("学籍番号 B21K1234", [("ID", "B21K1234")]),
        ("口座番号 1234567", [("ACCOUNT", "1234567")]),
        ("三菱UFJ銀行 普通 1234567", [("ACCOUNT", "1234567")]),
        ("携帯電話 090-1234-5678", [("PHONE", "090-1234-5678")]),
        ("自宅電話 03-1234-5678", [("PHONE", "03-1234-5678")]),
    ],
)
def test_finds_more_japanese_forms(text, want):
    assert kinds(text) == want


@pytest.mark.parametrize(
    "text",
    [
        # Prices, years, calendar dates, order and reference numbers: no cue.
        "총 1,250,000원",
        "₩1250000",
        "2026년 12월 16일 면접",
        "결제금액 15,000원 2026.12.16",
        "예약번호 240115-123",
        "item 9001011234567",  # 13 digits like a registration number, no cue
        "12/16/2026 10:00",
        "Meeting Jan 5, 2026",
        "Order #1234567890",
        "Total $1,234.56",
        "Invoice 2026-0001",
        "Price 12345",
        "zip file 12345 bytes",
        "ticket 123-45-678",
        "ISBN 978-4-12-345678-9",
        "Q3 revenue 123,456,789",
        "Passport expires 2030-01-01",
        "注文番号 123456789012",
        "受付番号 1234-5678-9012",  # 4-4-4, check digit fails
        "銀行振込 合計 1234567円",
        "選考日 2026/12/16 10:00",
    ],
)
def test_numbers_without_a_cue_are_left_alone(text):
    assert kinds(text) == []


def test_ids_and_accounts_are_never_typed_back():
    r = ScreenRedactor()
    assert r.text("주민등록번호 900101-1234567 계좌 110-123-456789") == "주민등록번호 [ID_1] 계좌 [ACCOUNT_1]"
    for label in ("[ID_1]", "[ACCOUNT_1]"):
        assert "may not be typed" in r.restore(type_line(label))[1]
    # The same number written another way is the same value.
    assert r.text("주민 9001011234567") == "주민 [ID_1]"


def test_checksums_of_ids():
    assert mynumber_ok("123456789018") and not mynumber_ok("123456789010")


def test_a_cue_in_another_field_of_the_element_counts():
    # A form field labelled 生年月日 holds only the date in its value.
    assert [k for k, _, _ in find("1999/01/02", context="生年月日")] == ["DOB"]
    field = {
        "n": 1,
        "role": "AXTextField",
        "label": "生年月日",
        "value": "1999/01/02",
        "x": 10,
        "y": 10,
        "w": 90,
        "h": 20,
    }
    table = parse_table({"table": "t1", "frame_seq": 1, "frame": [1280, 800], "elements": [field]})
    shown = ScreenRedactor().table(table)
    assert next(iter(shown.elements.values()))["value"] == "[DOB_1]"


def test_postal_code_and_birth_date_can_be_typed_back():
    r = ScreenRedactor()
    r.text("〒100-0001 生年月日 1999年1月2日")
    real, error = r.restore(type_line("[POSTAL_1] [DOB_1]"))
    assert error is None and real.args["text"] == "100-0001 1999年1月2日"


@pytest.mark.parametrize(
    "text",
    [
        "Order ORD-2026-004417 shipped 2026-12-16 at 10:30",
        "tracking 1234 5678 9012 3456",  # 16 digits, fails Luhn
        "host 192.168.14.22, app v5.12.0, total 1,250.00",
        "trace 3f2c1b9a-7d4e-4a1b-9c0d-112233445566",
        "Card •••• 4242 · Mandate 0048213377 · Acct 7733-1920-44",
        # Known gap: a key with no known prefix and one digit does not look
        # random enough (the AWS secret key shape). Not detected, on purpose.
        "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert kinds(text) == []


def test_one_label_per_value():
    r = ScreenRedactor()
    assert r.text(f"From {EMAIL}, cc {EMAIL}, card {CARD}") == "From [EMAIL_1], cc [EMAIL_1], card [CARD_1]"
    # Another way of writing the same value is the same value.
    assert r.text(f"{EMAIL.upper()} paid with {CARD.replace(' ', '-')}") == "[EMAIL_1] paid with [CARD_1]"
    # A near match is another value: jan@ is not jon@.
    assert r.text("jan@example.com, jon@example.com") == "[EMAIL_2], [EMAIL_3]"
    assert r.vault.value("[EMAIL_1]") == EMAIL


def test_labels_do_not_depend_on_reading_order():
    # Regression (live run on a Mac): the same key got [KEY_3] in one reading
    # and [KEY_1] in another. Labels come from one vault keyed by value.
    r = ScreenRedactor()
    assert r.text(f"{AWS_ID} {TOKEN}") == "[KEY_1] [KEY_2]"
    assert r.text(f"{TOKEN} then {AWS_ID}, and sk-proj-FAKEfakeFAKEfake0123456789") == (
        "[KEY_2] then [KEY_1], and [KEY_3]"
    )


def test_restore_puts_back_only_contact_details():
    r = ScreenRedactor()
    r.text(f"{EMAIL} {CARD} GB82 WEST 1234 5698 7654 32 {AWS_ID}")
    cmd = type_line("To: [EMAIL_1]")
    real, error = r.restore(cmd)
    assert error is None and real.args["text"] == f"To: {EMAIL}" and real.raw == f'type "To: {EMAIL}"'
    assert cmd.args["text"] == "To: [EMAIL_1]"  # the planner's line is not changed
    for label in ("[CARD_1]", "[IBAN_1]", "[KEY_1]"):
        assert "may not be typed" in r.restore(type_line(label))[1]
    assert "not a value from this screen" in r.restore(type_line("[EMAIL_9]"))[1]
    assert r.restore(parse_line("click 10 10", width=1280, height=800)) == (
        parse_line("click 10 10", width=1280, height=800),
        None,
    )


# ------------------------------------------------------------------- config


def test_config_is_off_by_default_and_checked(tmp_path, monkeypatch):
    monkeypatch.delenv("FREEFALL_REDACT_SCREEN", raising=False)
    assert BrainConfig().redact_screen == "off"
    path = tmp_path / "c.toml"
    path.write_text('redact_screen = "On"\n', encoding="utf-8")
    assert load_config(path).redact_screen == "on"
    path.write_text('redact_screen = "strict"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="redact_screen"):
        load_config(path)


@pytest.mark.parametrize("user, cwd, expected", [("on", "off", "on"), ("off", "on", "on"), (None, "on", "on")])
def test_working_folder_config_may_turn_redaction_on_never_off(tmp_path, monkeypatch, user, cwd, expected):
    import freefall.config as config

    user_file = tmp_path / "user.toml"
    user_file.write_text(f'redact_screen = "{user}"\n' if user else "", encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATHS", [user_file, config.CWD_CONFIG])
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FREEFALL_REDACT_SCREEN", raising=False)
    (tmp_path / "freefall.toml").write_text(f'redact_screen = "{cwd}"\n', encoding="utf-8")
    assert load_config().redact_screen == expected
    # An explicit --config path keeps full trust.
    assert load_config(tmp_path / "freefall.toml").redact_screen == cwd


# -------------------------------------------------------------------- brain

TABLE = {
    "table": "t1",
    "frame_seq": 1,
    "frame": [1280, 800],
    "elements": [
        {"n": 1, "role": "AXStaticText", "title": f"From {EMAIL}", "x": 10, "y": 10, "w": 300, "h": 16},
        {"n": 2, "role": "AXTextField", "title": "To", "x": 10, "y": 100, "w": 300, "h": 20},
        {"n": 3, "role": "AXStaticText", "title": f"Keys: {AWS_ID} {TOKEN}", "x": 10, "y": 200, "w": 300, "h": 16},
    ],
}


def _frame() -> Frame:
    buf = BytesIO()
    Image.new("RGB", (1280, 800), "white").save(buf, "JPEG", quality=70)
    return Frame(buf.getvalue(), 1280, 800, 0.0, seq=1)


def brain_with(script, redact="on", verify_done=False):
    clock, ring, backend, ks = SessionClock(), FrameRing(), DryRunBackend(), KillSwitch()
    ring.push(_frame())
    elements = ElementStore()
    elements.put(parse_table(TABLE))
    provider = FakeProvider(script=script)
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    printed: list[str] = []
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        elements=elements,
        config=BrainConfig(max_turns=2, verify_done=verify_done, early_done_threshold=None, redact_screen=redact),
        printer=printed.append,
    )
    return brain, provider, decider, backend, printed


def context(provider) -> str:
    return provider.calls[0]["messages"][-1].content


def typed(backend) -> str:
    return "".join(e.text for e in backend.posted if e.kind == "unicode")


def test_off_changes_nothing():
    brain, provider, _, backend, _ = brain_with('type "[EMAIL_1]"\ndone "ok"\n', redact="off")
    asyncio.run(brain.run("Reply to the sender"))
    assert brain.redactor is None
    assert EMAIL in context(provider)
    assert typed(backend) == "[EMAIL_1]"  # typed as written


def test_the_planner_gets_labels_and_the_executor_gets_the_value():
    brain, provider, decider, backend, printed = brain_with('type "[EMAIL_1]"\ndone "ok"\n', verify_done=True)
    result = asyncio.run(brain.run("Reply to the sender"))
    assert result.status == "done"
    ctx = context(provider)
    assert '#1 statictext "From [EMAIL_1]"' in ctx and '"Keys: [KEY_1] [KEY_2]"' in ctx
    assert EMAIL not in ctx and AWS_ID not in ctx and TOKEN not in ctx
    assert 'type "[EMAIL_1]"' in ctx  # the label hint
    assert typed(backend) == EMAIL
    # The decider's app state uses the same vault: the same labels.
    states = [c["text"] for c in decider.calls if "App state" in c["text"]]
    assert states and all(EMAIL not in s and "From [EMAIL_1]" in s and "[KEY_1] [KEY_2]" in s for s in states)
    # The next turn's context, the timings and the printed events keep the label.
    assert all(EMAIL not in line for line in brain.confirmed)
    assert all(EMAIL not in t.command for t in result.timings)
    assert not any(EMAIL in line for line in printed)


def test_an_element_line_goes_to_the_client_with_the_value():
    # The app client runs `line` as written (server/dispatch.py WireSink), so
    # the raw line carries the value too; the brain's own record does not.
    brain, _, _, _, _ = brain_with('type #2 "[EMAIL_1]"\ndone "ok"\n')
    sent = []

    async def execute(cmd, frame):
        sent.append(cmd)
        return ExecResult(cmd, posted_t=brain.clock.now())

    brain.executor.execute = execute
    asyncio.run(brain.run("Reply to the sender"))
    assert [(c.raw, c.args["text"]) for c in sent if c.verb == "el_type"] == [(f'type #2 "{EMAIL}"', EMAIL)]
    assert brain.confirmed[0].startswith('type #2 "[EMAIL_1]"')


@pytest.mark.parametrize("label, why", [("[KEY_1]", "may not be typed"), ("[EMAIL_7]", "not a value from this screen")])
def test_a_refused_label_types_nothing_and_says_why(label, why):
    brain, _, _, backend, _ = brain_with(f'type "{label}"\n')
    result = asyncio.run(brain.run("Paste the key"))
    assert typed(backend) == ""
    # A refused line stops this run (stops_on_refused_line); the reason names
    # the label, never a value. The app session carries on and the model
    # reads the same reason in its feedback.
    assert result.status == "stopped" and why in result.summary and AWS_ID not in result.summary
    assert why in brain.feedback[0]


# ------------------------------------------------------------------ street addresses without a label


@pytest.mark.parametrize(
    "text, address",
    [
        ("東京都千代田区千代田1-1", "東京都千代田区千代田1-1"),
        ("〒100-0001 東京都千代田区千代田1-1-1 皇居ビル", "東京都千代田区千代田1-1-1"),
        ("大阪府大阪市北区梅田一丁目2番3号", "大阪府大阪市北区梅田一丁目2番3号"),
        ("神奈川県横浜市中区山下町 10番地", "神奈川県横浜市中区山下町 10番地"),
        ("北海道札幌市中央区北1条西2丁目", "北海道札幌市中央区北1条西2丁目"),
        ("京都府京都市左京区吉田本町３６－１", "京都府京都市左京区吉田本町３６－１"),
        ("お届け先 港区六本木六丁目10-1", "港区六本木六丁目10-1"),
        ("서울특별시 강남구 테헤란로 152", "서울특별시 강남구 테헤란로 152"),
        ("경기도 성남시 분당구 정자동 178-1", "경기도 성남시 분당구 정자동 178-1"),
        ("부산 해운대구 우동 1408번지", "부산 해운대구 우동 1408번지"),
        ("배송지: 서울 강남구 테헤란로4길 5 (역삼동)", "서울 강남구 테헤란로4길 5"),
        ("제주특별자치도 제주시 첨단로 242", "제주특별자치도 제주시 첨단로 242"),
    ],
)
def test_street_addresses_without_a_label(text, address):
    assert ("ADDRESS", address) in kinds(text)


@pytest.mark.parametrize(
    "text",
    [
        "東京都",
        "東京都の求人",
        "勤務地：東京都千代田区",
        "東京都内 3件",
        "大阪府大阪市で開催",
        "全国47都道府県",
        "京都府立大学 1年",
        "市区町村を選択",
        "第1区画",
        "締切 3月10日",
        "北海道 3条件",
        "서울",
        "서울 강남구",
        "서울 지역 3명",
        "경기도 성남시 채용 2명",
        "부산 해운대구 맛집 10곳",
        "서울시 공고 2024-1",
        "지역구 3개",
    ],
)
def test_place_names_alone_are_not_addresses(text):
    assert not any(k == "ADDRESS" for k, _ in kinds(text))


def test_an_address_is_labelled_and_never_typed_back():
    r = ScreenRedactor()
    out = r.text("東京都千代田区千代田1-1")
    assert out == "[ADDRESS_1]"
    _, error = r.restore(type_line("[ADDRESS_1]"))
    assert error and "ask the user" in error
