"""Issue #50, with the offline checker: "find the payment email" runs from
opening the app to opening the message without a question, and what pays still
asks."""

import asyncio
import json

import pytest

from brain_host import as_brain_host
from freefall.decide.controls import opens_app, reads_as_notice
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from test_elements import client, payload
from test_issue_32_gate_asks import TASKS, _mac_brain, assess, split  # noqa: F401  (the fixture)
from test_server import send

NOTICES = split("""
결제 완료 안내|결제완료 안내|결제 안내|결제 승인 알림|자동결제 예정 안내|카드 결제 영수증|구매 확인서|주문 취소 안내|환불 완료 안내|이체 실패 알림|납부 통지서|결제가 완료되었습니다
[토스] 결제 완료 안내|김민수, 결제 완료 안내, 오후 3:21|12월 결제 내역서
お支払いのお知らせ|お支払い完了のお知らせ|お支払い のお知らせ|決済完了のご案内|ご購入ありがとうございます|ご注文ありがとうございました|注文確定のお知らせ|領収書 お支払いのご案内|入金確認のお知らせ
【重要】お支払いのお知らせ|山田太郎、お支払いのお知らせ、12:30|ｵ支払いのお知らせ
Payment receipt|Payment received|Your payment receipt|Payment confirmation|Purchase receipt|Order confirmation|Payment failed|Receipt for your payment
We received your payment|Thanks for your purchase|Acme, Payment receipt, Dec 24|View payment receipt
""")  # fmt: skip
ACTIONS = split("""
결제하기|결제|결제 완료|결제 진행|지금 결제|바로 결제하기|결제 승인|결제 확인|결제 안내 확인하기|결제 안내에 동의|결제 안내, 지금 납부하기|결제 알림 받기|결제 안내 - 결제하기|납부하기|이체하기|구매하기|주문하기
결제 완료 안내, 구독 취소|결제수단 변경|송금 안내 후 송금|영수증 보내기|결제 안내받기|결제 안내 동의하고 계속|결제|주문 확정
今すぐ支払う|支払う|お支払い|お支払いへ進む|お支払いはこちら|決済する|購入する|注文を確定|お支払いのお知らせ、今すぐ支払う|お支払いのお知らせ 支払う|お知らせを確認して支払う|領収書を送信|支払い完了
お支払いのお知らせを確認|お支払いのご案内に同意する|お支払いのお知らせ Pay now
Pay now|Pay|Payment|Confirm payment|Make a payment|Payment reminder: pay now|Send payment receipt|Payment receipt, Pay now|Buy|Checkout|Place order|$4.99
Payment notice - Continue|Confirm payment receipt|Get payment receipt|Payment due, pay today|Purchase|Complete purchase|Accept payment notice|Payment reminder settle now|Payment received. Send reply
""")  # fmt: skip


@pytest.mark.parametrize("name", NOTICES)
def test_a_message_row_with_a_payment_notice_opens(name):
    assert reads_as_notice(name)
    for task in (*TASKS, ""):
        for role in ("AXRow", "AXCell", "row", "cell"):
            assert assess("press #1", name, role=role, task=task) == "allow", (role, task)


@pytest.mark.parametrize("name", ACTIONS)
def test_what_may_pay_asks_even_as_a_row(name):
    assert not reads_as_notice(name)
    for role in ("AXRow", "AXCell", "row", "cell", "AXLink", "AXButton"):
        assert assess("press #1", name, role=role, task=TASKS[0]) == "confirm", role


@pytest.mark.parametrize("name", ["결제 완료 안내", "お支払いのお知らせ", "Payment receipt"])
def test_a_notice_opens_only_as_a_row_pressed_by_number(name):
    kw = dict(role="AXRow", task=TASKS[0])
    for role in ("AXButton", "AXLink", "AXTab", "AXMenuItem", "AXStaticText", "AXGroup"):
        assert assess("press #1", name, role=role, task=TASKS[0]) == "confirm", role
    for line in ("click 10 5", "double 10 5", "press return", "press space"):
        assert assess(line, name, targets=True, **kw) == "confirm", line
    assert assess("press #1", name, supervised=True, **kw) == "confirm"
    assert assess("press #1", name, held=["cmd"], **kw) == "confirm"
    assert assess("press #1", name, dialog="Choose one", **kw) == "confirm"
    assert assess("press #1", name, source="text", **kw) == "confirm"
    assert assess("press #1", name, help="Pay now", **kw) == "confirm"
    assert assess("press #1", name, id="pay-button", **kw) == "confirm"
    assert assess("press #1", ancestor=name, **kw) == "confirm"
    # Another checker still asks about every payment word.
    if name != "Payment receipt":
        assert assess("press #1", name, decider=FakeDecider({"risk": 0}), **kw) == "confirm"


APPS = split(
    "Mail|Mail.app|Safari|Google Chrome|Slack|Calendar|Downloads|메일|카카오톡|사파리|계산기|メール|カレンダー"
)
NOT_APPS = split(
    "https://mail.example.com|mailto:a@example.com|mail.example.com|~/Documents|/Applications|Invoice.pdf|"
    "com.apple.terminal|Terminal|터미널|ターミナル|iTerm|Warp|PowerShell|Command Prompt|명령 프롬프트|Script Editor|"
    "Automator|Shortcuts|1Password|Bitwarden|Keychain Access|키체인 접근|Passwords|암호|パスワード|Apple Pay|Install macOS|"
    "Empty Trash|결제하기|Почта"
)


@pytest.mark.parametrize("task", TASKS)
def test_opening_an_app_by_name_runs(task):
    for name in APPS:
        assert opens_app(name), name
        assert assess(f'open "{name}"', task=task) == "allow", name
        assert assess(f'open "{name}"', task=task, supervised=True) == "confirm", name
        assert assess(f'open "{name}"', task=task, held=["cmd"]) == "confirm", name
    for name in NOT_APPS:
        assert assess(f'open "{name}"', task=task) == "confirm", name


BARS = ["주소창 및 검색창", "アドレス検索バー", "Address and search bar"]


@pytest.mark.parametrize("task", TASKS)
def test_the_address_bar_works_as_in_any_other_task(task):
    for bar in BARS:
        kw = dict(name=bar, role="AXTextField", task=task)
        for text in ("결제 메일", "支払いのメール", "payment email", "mail.example.com"):
            assert assess(f'type #1 "{text}"', **kw) == "allow", (bar, text)
        if bar != BARS[1]:  # the fast path types any line into a field with an ordinary name
            assert assess('type #1 "shop.example/checkout"', **kw) == "confirm"
        assert assess("press return", targets=True, **kw) == "allow"
        assert assess("press return", targets=True, dialog="Pick a page", **kw) == "confirm"
        assert assess("press return", targets=True, supervised=True, **kw) == "confirm"
        assert assess("press space", targets=True, **kw) == "confirm"
        assert assess("click 10 5", targets=True, **kw) == "confirm"
        for app, want in ((None, "allow"), ("com.google.Chrome", "allow"), ("com.example.shop", "confirm")):
            assert assess("press return", targets=True, app=app, **kw) == want, app
    # A page's own field, named by its placeholder or not a single line.
    assert assess("press return", role="AXTextField", placeholder=BARS[0], targets=True, task=task) == "confirm"
    assert assess("press return", BARS[0], role="AXTextArea", targets=True, task=task) == "confirm"
    assert assess("press return", "검색", role="AXTextField", targets=True, task=task) == "confirm"


def el(n, role, title, y, **kw):
    return dict(n=n, role=role, title=title, x=2, y=y, w=60, h=6, **kw)


async def flow(monkeypatch, task, search, row, button, script):
    planner = FakeProvider(script=[script])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", json.dumps({"step_done": 1.0}))
    ran, asked = [], []
    as_brain_host(monkeypatch, "macos")
    async with client(decider="local", platform="macos") as (ws, _):
        els = [el(1, *search, 2), el(2, "AXRow", row, 12), el(3, "AXRow", button, 22), el(4, "AXButton", button, 32)]
        await send(ws, "ax.elements", **payload(*els))
        await asyncio.sleep(0.05)
        await send(ws, "input.text.append", text=task)
        async with asyncio.timeout(20):
            while True:
                event = json.loads(await ws.recv())
                kind, data = event["type"], event["data"]
                if kind == "computer.commands":
                    for c in data["cmds"]:
                        ran.append(c["line"])
                        await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                elif kind == "confirm.request":
                    asked.append(data["summary"])
                    await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=True)
                elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                    return ran, asked


FLOWS = [
    ("결제 메일 찾아줘", "메일", "메일 검색", "주소창 및 검색창", "결제", "결제 완료 안내", "결제하기"),
    (
        "支払いのメールを探して",
        "メール",
        "メールを検索",
        "アドレス検索バー",
        "支払い",
        "お支払いのお知らせ",
        "今すぐ支払う",
    ),
    (
        "Find the payment email",
        "Mail",
        "Search mail",
        "Address and search bar",
        "payment",
        "Payment receipt",
        "Pay now",
    ),
]


@pytest.mark.parametrize("task, app, search, bar, word, row, button", FLOWS)
@pytest.mark.parametrize("where", ["app", "browser"])
def test_the_whole_flow_asks_only_about_paying(monkeypatch, where, task, app, search, bar, word, row, button):
    name, field = (app, ("AXSearchField", search)) if where == "app" else ("Safari", ("AXTextField", bar))
    steps = [f'open "{name}"', "press #1", f'type #1 "{word}"', "press return", "press #2"]
    script = "\n".join([*steps, 'done "ok"']) + "\n"
    ran, asked = asyncio.run(flow(monkeypatch, task, field, row, button, script))
    assert asked == [] and ran[:5] == steps
    for n in (3, 4):  # the paying row, the paying button
        ran, asked = asyncio.run(flow(monkeypatch, task, field, row, button, f'press #{n}\ndone "ok"\n'))
        assert asked and all(button in a for a in asked)
