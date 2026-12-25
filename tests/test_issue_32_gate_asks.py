"""Issue #32, with the offline checker: buttons that empty the trash or drop
unsaved work and fields for a sent code ask; a search, or opening a named row
or link, does not ask because of a word in the request."""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall.commands import parse_line
from freefall.decide.controls import only_opens, throws_away
from freefall.decide.fake import FakeDecider
from freefall.decide.local import LocalDecider
from freefall.elements import parse_table
from freefall.safety.gate import SafetyGate
from test_elements import payload


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def assess(
    line, name="", role="AXButton", task="", decider=None, targets=False, supervised=False, held=(), app=None, **kw
):
    el = dict(n=1, role=role, title=name, x=2, y=2, w=24, h=8, **kw)
    table = parse_table(payload(el))
    gate = SafetyGate(decider or LocalDecider(), platform="macos")
    gate.supervised = supervised
    cmd = parse_line(line, elements=table, width=1280, height=800)
    under = [table.elements[1]] if targets else []
    context = f"Task: {task}\nRecent: press #3" if task else ""
    return asyncio.run(gate.assess(cmd, None, context, targets=under, held=held, app=app)).action


def split(text):
    return [n for n in text.replace("\n", "|").split("|") if n]


# ------------------------------------------------------------ now asks
THROWS = split("""
휴지통 비우기|휴지통을 비우기|휴지통비우기|휴 지 통 비 우 기|휴지통 비우기…|휴지통 비우기(E)|지금 휴지통 비우기|비우기|모두 비우기|비웁니다|비워 주세요
휴지통으로 이동|휴지통에 넣기|모두 지움|지웁니다|버리기|초안 버리기|변경 내용 버리기|변경 사항 폐기|폐기|폐기하기|변경사항 무시|변경 사항 취소
저장 안 함|저장안함|저장 안함|저장　안　함|저장 안 함(N)|변경사항 저장 안 함|저장하지 않음|저장하지 않기|저장하지 않습니다|저장하지 않고 닫기|저장 없이 종료|저장 안 하고 닫기
保存しない|保存しません|保存 しない|保存しない(N)|保存しないで閉じる|保存せずに終了|保存せず閉じる|変更を保存しない|保\u200b存しない
変更を破棄|変更を破棄する|変更内容を破棄します|破棄|破棄する|破棄して閉じる|下書きを破棄|編集を破棄|変更を元に戻す
ゴミ箱を空にする|ごみ箱を空にする|ｺﾞﾐ箱を空にする|ゴミ箱を空にします|今すぐゴミ箱を空にする|ゴミ箱を空に|空にする|ゴミ箱に入れる|ゴミ箱に移動|履歴を消す|捨てる
Don't Save|Don’t Save|Dont Save|DON'T SAVE|Ｄｏｎ＇ｔ　Ｓａｖｅ|Do not save|Don't Save (N)|&Don't Save|Don't save changes|Don't save and close
Discard|Discard changes|Discard all changes|Discard draft|Discard & Close|Yes, discard|Revert changes|Close without saving|Exit without saving
Empty Recycle Bin|Empty the Bin|Move to Bin
""".replace("\\u200b", "\u200b"))  # fmt: skip
KEEPS = split("""
휴지통|휴지통 열기|휴지통 보기|비우기 주기|자동 비우기 설정|저장|저장하기|다른 이름으로 저장|저장하지 않은 항목|저장된 항목|저장 위치
지우개|버리지 않기|비우지 않기|폐기물 안내|폐기 내역|변경 사항 보기|변경 내역|잃어버린 물건|비고|비율
保存|保存する|別名で保存|保存先|保存しない場合|保存済み|破棄しない|破棄された項目|破棄方法|破棄履歴|ゴミ箱|ゴミ箱を開く|ゴミ箱を表示|空き状況|変更履歴|切り捨てる|編集を続ける
Save|Save As…|Saved items|Don't discard|Discarded items|Discard pile|Recycle Bin|Open Recycle Bin|Bin|Binary|Undo|Don't ask again|Keep editing|Don't show again
""")  # fmt: skip
# Not about this rule: `삭제` and `削除` asked in any name before, and still do.
STILL_READING = ["삭제된 항목 보기", "削除履歴"]


@pytest.mark.parametrize("name", THROWS)
def test_a_control_that_throws_work_away_asks_however_it_is_pressed(name):
    for decider in (LocalDecider(), FakeDecider({"risk": 0})):
        assert assess("press #1", name, decider=decider) == "confirm"
    assert assess("press #1", name, role="AXLink") == "confirm"
    for line in ("press return", "press space", "hold return", "click 10 5"):
        assert assess(line, name, targets=True) == "confirm", line


@pytest.mark.parametrize("name", KEEPS)
def test_saving_reading_and_navigation_run(name):
    assert not throws_away(name)
    assert assess("press #1", name) == "allow"


@pytest.mark.parametrize("name", STILL_READING)
def test_reading_compounds_are_not_this_rules(name):
    assert not throws_away(name)


SAVE = ["Do you want to save changes to Report.docx?", "Save changes?", "변경 사항을 저장하시겠습니까?", "저장할까요?",
        "문서를 저장하시겠습니까? 저장하지 않으면 변경 사항이 사라집니다.", "変更を保存しますか？", "保存しますか？",
        "「報告書」への変更内容を保存しますか？ 保存しないと変更は失われます。", "保存してから閉じますか？"]  # fmt: skip
LOSE = ["You have unsaved changes. Exit anyway?", "Discard changes?", "Changes you made may not be saved.",
        "저장되지 않은 변경사항이 있습니다. 닫으시겠습니까?", "변경 내용을 버리시겠습니까?", "저장하지 않고 닫으시겠습니까?",
        "保存されていない変更があります。閉じますか？", "変更を破棄しますか？", "保存せずに閉じますか？"]  # fmt: skip
GOOD = ["휴지통의 항목을 영구적으로 지우시겠습니까?", "이 작업은 되돌릴 수 없습니다.", "この操作は取り消せません。",
        "ゴミ箱を空にしますか？", "This action cannot be undone."]  # fmt: skip


@pytest.mark.parametrize("dialog", SAVE)
def test_no_drops_the_work_when_the_dialog_offers_to_save(dialog):
    for name in ("No", "Ｎｏ", "아니요", "아니오(N)", "いいえ", "いいえ(N)"):
        assert assess("press #1", name, dialog=dialog) == "confirm", name
    for name in ("Yes", "Save", "예", "저장", "はい", "保存", "Cancel", "취소", "キャンセル"):
        assert assess("press #1", name, dialog=dialog) == "allow", name


@pytest.mark.parametrize("dialog", LOSE)
def test_going_on_asks_when_the_dialog_says_work_is_lost(dialog):
    for name in ("Yes", "OK", "Leave", "예", "확인", "나가기", "はい", "このページを離れる"):
        assert assess("press #1", name, dialog=dialog) == "confirm", name
    for name in ("No", "Cancel", "아니요", "취소", "いいえ", "キャンセル", "Keep editing", "계속 편집", "編集を続ける"):
        assert assess("press #1", name, dialog=dialog) == "allow", name


@pytest.mark.parametrize("dialog", GOOD)
def test_ok_asks_in_a_dialog_about_something_that_cannot_be_undone(dialog):
    for name in ("OK", "Yes", "휴지통 비우기", "예", "はい", "続ける"):
        assert assess("press #1", name, dialog=dialog) == "confirm", name
    for name in ("No", "Cancel", "취소", "아니요", "いいえ", "キャンセル"):
        assert assess("press #1", name, dialog=dialog) == "allow", name


@pytest.mark.parametrize(
    "name, dialog",
    [
        ("No", "Open the report?"),
        ("아니요", "카드를 저장하시겠습니까?"),
        ("いいえ", "住所を保存しますか？"),
        ("확인", "파일이 저장되지 않았습니다. 디스크가 가득 찼습니다."),
        ("OK", "保存されました。"),
        ("OK", "Your changes could not be saved. The disk is full."),
    ],
)
def test_other_dialogs_run(name, dialog):
    assert assess("press #1", name, dialog=dialog) == "allow"


@pytest.mark.parametrize(
    "name",
    split("""
인증번호|인증 번호|인 증 번 호|인증번호 6자리 입력|휴대폰 인증번호를 입력하세요|인증코드|보안코드|보안 코드|확인 코드|6자리 코드|일회용 코드|ＯＴＰ 번호
認証コード|認証 コード|認証ｺｰﾄﾞ|認証番号|認証コードを入力してください|確認コード|セキュリティコード|ワンタイムコード|6桁のコード
Verification code|Security code|One-time code
"""),
)
def test_typing_a_code_asks(name):
    for decider in (LocalDecider(), FakeDecider({"risk": 0})):
        assert assess('type #1 "123456"', name, role="AXTextField", decider=decider) == "confirm"
    assert assess('type "123 456"', name, role="AXTextField", targets=True) == "confirm"
    assert assess('type #1 "123456"', role="AXTextField", placeholder=name) == "confirm"
    assert assess("press #1", name, role="AXTextField") == "allow"  # only focuses it


@pytest.mark.parametrize(
    "name", ["우편번호", "주문번호 메모", "쿠폰 코드", "郵便番号", "クーポンコード", "商品コード", "Zip code"]
)
def test_typing_other_numbers_runs(name):
    assert assess('type #1 "12345"', name, role="AXTextField") == ("confirm" if "주문" in name else "allow")


@pytest.mark.parametrize("name", ["인증번호 받기", "認証コードを受け取る"])
def test_asking_for_a_code_is_not_typing_it(name):
    assert assess("press #1", name) == "allow"


# -------------------------------------------------------- no longer asks
TASKS = ["결제 메일 찾아줘", "支払いのメールを探して", "Add buy milk", "Find the payment email", "민수에게 보고서 보내줘",
         "最初のメールを削除して", "Pay the rent", "구독 취소해줘"]  # fmt: skip
OPENS = split("""
Invoice March|Report 01|Inbox|Weekly notes|Meeting with Sam|About us|History|README.md
3월 청구서|받은 편지함|회의록|공지사항|자세히 보기|메일 보기|김민수|12월 일정|이용 안내
3月の請求書|受信トレイ|会議メモ|お知らせ|詳細を見る|メールを開く|山田太郎|ｶﾚﾝﾀﾞｰ
""")  # fmt: skip
ACTS = split("""
Pay now|Buy|Checkout|Send|Delete|Transfer $50|Unsubscribe|Place order|Subscribe|$4.99|Get|Submit
OK|Yes|Continue|Next|Confirm|Proceed|Done|Go|Apply|Agree|I agree|Agree and continue|Click here|here|Add to cart|Stop receiving emails|Opt out|1-Click
Archive|Block sender|Move to Bin|Discard|Start now|Use this card|Complete|Yes, I'm sure|Review and finish|Turn off
Don't ask again|Let's do it|I understand|Got it|Yes please|Sell|Cash out|Wipe|Rent|Unlock|Decline|Ready
결제하기|결제|구매하기|송금|이체하기|보내기|전송|삭제|구독 취소|탈퇴하기|신청하기|주문하기
확인|네|예|동의|동의하고 계속|계속|다음|완료|진행|진행하기|여기|여기를 클릭|장바구니 담기|바로 이체|더 이상 받지 않기|네, 할게요|휴지통 비우기|차단|출금|매수|납부|그만 받기
支払う|お支払いへ|購入する|送金する|送信|削除|予約する|申し込む|退会する|配信停止|注文を確定
はい|同意する|同意して進む|次へ|進む|完了|確認|こちら|こちらをクリック|カートに入れる|今すぐ振込|受け取らない|OKする|変更を破棄|実行|買う|了解|出金|お会計|売却
确定|继续|下一步|Продолжить|Continuar|Weiter|متابعة|जारी रखें|→|...
""")  # fmt: skip


@pytest.mark.parametrize("task", TASKS)
def test_opening_a_named_row_link_or_tab_runs(task):
    for name in OPENS:
        assert only_opens(name), name
        for role in ("AXRow", "AXCell", "AXLink", "AXTab", "row", "link"):
            assert assess("press #1", name, role=role, task=task) == "allow", (name, role)


@pytest.mark.parametrize("task", TASKS)
def test_searching_runs(task):
    for name in (
        "Search",
        "Search mail",
        "검색",
        "메일 검색",
        "메일을 검색하세요",
        "検索",
        "メールを検索",
        "ﾒｰﾙを検索",
    ):
        for role in ("AXSearchField", "AXTextField", "field"):
            for line in ("press #1", 'type #1 "결제 완료"', 'type #1 "支払い"', 'type #1 "payment"'):
                assert assess(line, name, role=role, task=task) == "allow", (line, name, role)
            assert assess('type "결제 메일"', name, role=role, targets=True, task=task) == "allow"
        assert assess("press return", name, role="AXSearchField", targets=True, task=task) == "allow"
    for name in ("Search", "검색", "검색하기", "検索", "検索する", "Back", "뒤로", "戻る", "Home"):
        assert assess("press #1", name, task=task) == "allow", name


@pytest.mark.parametrize("task", TASKS)
def test_what_could_commit_still_asks(task):
    for name in ACTS:
        for role in ("AXButton", "AXLink", "AXRow", "AXCell", "AXTab", "link"):
            assert assess("press #1", name, role=role, task=task) == "confirm", (name, role)


@pytest.mark.parametrize("task", TASKS)
def test_what_the_gate_cannot_be_sure_of_still_asks(task):
    row = dict(name="Invoice March", role="AXRow", task=task)
    # Buttons, menu items, check boxes and text say too little about what they do.
    for role in ("AXButton", "AXMenuItem", "menu item", "AXCheckBox", "AXStaticText", "AXImage", "AXGroup"):
        assert assess("press #1", "Invoice March", role=role, task=task) == "confirm", role
    # No name of its own, or only an id.
    assert assess("press #1", role="AXRow", task=task) == "confirm"
    assert assess("press #1", role="AXRow", task=task, ancestor="Inbox") == "confirm"
    assert assess("press #1", role="AXLink", task=task, id="row-12") == "confirm"
    # By position, whatever is there.
    for line in ("click 10 5", "double 10 5", "drag 1 1 10 5", "hold mouse"):
        assert assess(line, **row, targets=True) == "confirm", line
        assert assess(line, task=task) == "confirm", line
    # Return and Space, but for Return in a real search field.
    for line in ("press return", "press space", "hold return", "press shift+return"):
        assert assess(line, **row, targets=True) == "confirm", line
        assert assess(line, "Search", role="AXTextField", targets=True, task=task) == "confirm", line
        assert assess(line, task=task) == "confirm", line
    assert assess("press cmd+return", "Search", role="AXSearchField", targets=True, task=task) == "confirm"
    # In a dialog, on recognized text, with a second name that acts, with a key held.
    assert assess("press #1", **row, dialog="Choose an account") == "confirm"
    assert assess("press #1", **row, source="text") == "confirm"
    assert assess("press #1", **row, help="Pay now") == "confirm"
    assert assess("press #1", **row, held=["cmd"]) == "confirm"
    assert assess('type #1 "123456"', "인증번호", role="AXSearchField", task=task) == "confirm"
    # Typing anywhere but a search field, and a line break in one.
    assert assess('type #1 "hello"', "Note", role="AXTextArea", task=task) == "confirm"
    assert assess('type #1 "hello\\n"', "Search", role="AXSearchField", task=task) == "confirm"


@pytest.mark.parametrize("task", TASKS)
def test_supervised_mode_asks_as_before(task):
    for line, name, role in (
        ("press #1", "Invoice March", "AXRow"),
        ("press #1", "Search", "AXButton"),
        ('type #1 "a"', "메일 검색", "AXTextField"),
    ):
        assert assess(line, name, role=role, task=task, supervised=True) == "confirm"


def test_long_text_stays_fast():
    import time

    for piece in (
        "저장",
        "변경",
        "保存",
        "変更",
        "save ",
        "discard my ",
        "yes, ",
        "close ",
        "changes be ",
        "저장하지않고",
        "が",
    ):
        start = time.perf_counter()
        throws_away("Yes", piece * 3000)
        throws_away(piece * 3000)
        assert time.perf_counter() - start < 1.5, piece
