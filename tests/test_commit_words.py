"""Japanese and Korean buttons that commit the user to something ask.

With the `local` decider the gate asked before 送信する but pressed 予約する,
申し込む, エントリーする, 応募する, 登録する and 確定する without a word
(decide/commits.py has the words now, for the gate and the receipts).
"""

import asyncio

import pytest

from brain_host import as_brain_host
from freefall import evidence
from freefall.commands import parse_line
from freefall.decide.commits import commits, commits_text
from freefall.decide.fake import FakeDecider
from freefall.decide.local import LocalDecider
from freefall.elements import parse_table
from freefall.safety.gate import SafetyGate
from test_elements import payload


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


ASKS = """
予約する|予約します|予約|ご予約|予約を確定|予約を確定する|予約確定|予約を申し込む|この日程で予約する|説明会を予約する(無料)
今すぐ予約|予約手続きへ|予約へ進む|予約はこちら|予約を変更する|予約をキャンセルする|予約キャンセル|予約の取消
申し込む|申込む|申込|申込み|申し込み|お申込み|お申し込みはこちら|申しこむ|もうしこむ|申込を確定する|申請する
エントリー|エントリーする|エントリーはこちら|プレエントリー|エントリーを確定|ｴﾝﾄﾘｰする|ENTRY|ＥＮＴＲＹ
応募|応募する|この求人に応募する|応募を完了する|応募画面へ進み応募する|応募を取り消す
登録|登録する|参加登録|会員登録|新規登録|同意して登録|同意して登録する|登録を完了する|登録して次へ
確定|確定する|この内容で確定する|上記内容で送信|この内容で送信|提出|提出する|送信する|送る
退会|退会する|退会手続きへ|解約|解約する|辞退する|内定を承諾する|購入|購入する|注文|注文する|支払う|お支払い
キャンセルする|参加をキャンセル|取り消す|参加する|契約する
予 約 す る|予約　する|予\u200b約する|予約する ボタン|→予約する←|[予約する]|予約する 内容を確認|予約一覧から登録する
登録情報を確認して確定する|予約内容を確認のうえ申し込む
제출|제출하기|신청하기|신청|신청합니다|예약하기|예약|예약 확정|예약 취소|결제|결제하기|등록하기|지원하기|입사지원
접수하기|해지하기|회원가입|참여하기|취소하기|신청서 제출|예 약 하 기|동의하고 신청|탈퇴하기
""".replace("\n", "|").replace("\\u200b", "\u200b").split("|")  # fmt: skip
ASKS = [n for n in ASKS if n]

RUNS = """
予約一覧|予約状況|予約履歴|予約内容を見る|予約確認|予約の確認|予約を確認する|予約番号|予約日時|予約方法|予約ページへ|予約画面へ戻る
予約済み|予約可能な日程|予約できる日程を見る|予約するには|予約する方法|予約の変更・キャンセルについて|予約受付中
応募状況|応募履歴|応募資格|応募要項|応募条件|応募方法|応募者|応募した企業一覧|応募済み|応募前に確認
登録情報|登録情報を見る|登録情報の確認|登録内容|登録済み|未登録|登録不要|登録せずに見る|登録者数|登録が済んでいる方
エントリー方法|エントリー一覧|エントリー状況|エントリーシート|エントリー企業|エントリー済み|エントリーの流れ
申込状況|申込履歴|申込方法|お申し込み方法|申し込みの流れ|申込フォーム|お申込み内容|注文履歴|注文状況|確定申告|未確定
解約方法|退会について|キャンセル|キャンセルポリシー|キャンセル料|契約社員|契約内容|参加企業|参加方法
次へ|戻る|検索|閉じる|詳細を見る|もっと見る|企業一覧|マイページ|ホーム|設定|日程を見る|説明会|カレンダー|2026年12月|保存
예약 목록|예약 내역|예약 확인|예약현황|신청 내역|신청 현황|신청방법|신청서 작성|신청자|신청 기간|신청 완료|신청하는 방법
등록 정보|등록된 이력서|접수 기간|고객지원|기술지원|지원 자격|지원 현황|취소|다음|뒤로|검색|닫기|마이페이지
""".replace("\n", "|").split("|")
RUNS = [n for n in RUNS if n]


def button(name, role="AXButton", **kw):
    return parse_table(payload(dict(n=1, role=role, title=name, x=2, y=2, w=24, h=8, **kw)))


def gate(decider=None):
    return SafetyGate(decider or LocalDecider(), platform="macos")


def press(name, decider=None, line="press #1", **kw):
    return asyncio.run(gate(decider).check(parse_line(line, elements=button(name, **kw)))).action


def key(name, line="press return", decider=None, **kw):
    el = button(name, **kw).elements[1]
    return asyncio.run(gate(decider).assess(parse_line(line), targets=[el])).action


@pytest.mark.parametrize("name", ASKS)
def test_a_committing_button_asks_however_it_is_pressed(name):
    assert press(name) == "confirm"
    assert press(name, role="AXLink") == "confirm"
    # A decider that scores it low, and one that does not answer.
    assert press(name, FakeDecider({"risk": 0})) == "confirm"
    for line in ("press return", "press space", "hold return"):
        assert key(name, line) == "confirm", line
    el = button(name).elements[1]
    v = asyncio.run(gate().assess(parse_line("click 10 5", width=1280, height=800), targets=[el]))
    assert v.action == "confirm"


@pytest.mark.parametrize("name", RUNS)
def test_reading_and_navigation_runs(name):
    assert press(name) == "allow"
    assert key(name) == "allow"


def test_login_still_asks():
    assert press("ログイン") == press("로그인") == "confirm"


@pytest.mark.parametrize("name", ASKS)
def test_what_the_gate_asks_about_is_consequential_in_the_receipt(name):
    if commits(name):
        assert evidence.consequential(parse_line("click 1 1", width=9, height=9), name)


@pytest.mark.parametrize("name", ["予約者名", "登録番号", "申込者氏名", "예약자 이름"])
def test_filling_in_a_field_named_with_such_a_word_runs(name):
    assert press(name, role="AXTextField") == "allow"
    assert press(name, role="AXTextField", line='press #1') == "allow"
    assert press(name, role="AXTextField", line='type #1 "abc"') == "allow"
    assert key(name, role="AXTextField") == "confirm"  # Return in a form field still asks


@pytest.mark.parametrize(
    "dialog",
    ["この内容で予約しますか？", "予約を確定します。よろしいですか？", "エントリーを完了しますか", "신청하시겠습니까?", "예약을 취소하시겠습니까?"],
)  # fmt: skip
def test_ok_in_a_dialog_that_commits_asks_and_backing_out_does_not(dialog):
    for name in ("OK", "はい", "確認"):
        assert press(name, dialog=dialog) == "confirm", name
    for name in ("いいえ", "戻る", "閉じる", "아니요"):
        assert press(name, dialog=dialog) == "allow", name


def test_cancel_in_a_dialog_about_cancelling_asks():
    assert press("キャンセル", dialog="予約をキャンセルしますか？") == "confirm"
    assert press("キャンセル", dialog="予約しますか？") == "allow"


def test_a_dialog_that_only_mentions_a_booking_runs():
    assert press("12", dialog="セミナー予約 日付を選択してください 予約状況") == "allow"


def test_an_unnamed_press_asks_in_a_task_that_commits():
    def click(task, decider=None):
        return asyncio.run(gate(decider).check(parse_line("click 10 10"), None, f"Task: {task}")).action

    for task in ("説明会を予約して", "この求人に応募してください", "セミナーに申し込んで", "이 공고에 지원해 줘"):
        assert commits_text(task)
        assert click(task) == "confirm", task
        # A decider that sees the screenshot has judged the click itself.
        assert click(task, FakeDecider({"risk": 0})) == "allow"
    for task in ("予約状況を見て", "応募した企業の一覧を開いて", "신청 내역을 보여줘"):
        assert click(task) == "allow", task


def test_a_named_press_in_such_a_task_goes_by_its_name():
    for name, want in (("次へ", "allow"), ("予約する", "confirm")):
        cmd = parse_line("press #1", elements=button(name))
        assert asyncio.run(gate().check(cmd, None, "Task: 説明会を予約して")).action == want
