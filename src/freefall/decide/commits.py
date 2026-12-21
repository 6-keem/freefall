"""Japanese and Korean words that commit the user to something: booking,
applying, entering, registering, confirming, withdrawing, cancelling.

One source for the safety gate's name floor (safety/gate.py) and the
receipts (evidence.py), so a press the gate asks about is also recorded as
consequential. `decide/local.py` holds the words that ask in any text
(send, submit, delete, buy, pay, credentials); the words here are also
ordinary nouns ("予約一覧", "登録情報", "応募状況"), so they count by how they
are used:

- `commits(name)`, for the name of a control: asks by default. The reading
  and navigation compounds in `_READS` are taken out first; a committing
  word left over asks. A new or unusual button wording therefore asks, and a
  missing reading compound costs a confirmation, never a silent commit.
  Openers that may commit or may only open a form ("エントリーはこちら",
  "予約へ進む", "会員登録") ask: the name does not tell which. Names that say
  they open a page or form ("申込フォーム", "予約ページへ") do not.
- `commits_text(text)`, for prose (a dialog's text, the user's task): only an
  action ("予約を確定しますか", "신청하시겠습니까"), not a noun in passing.
"""

from __future__ import annotations

import re

from .local import normalize

_JA = (
    r"(?:予約|申し?込(?:み|む|ん|め|ま)?|申しこ[みむんめま]|もうしこ[みむんめま]|申請|応募|エントリー?|登録|確定|"
    r"提出|送信|購入|注文|決済|発注|支払い?|解約|退会|入会|辞退|承諾)"
)
_KO = r"(?:신청|예약|응모|접수|등록|확정|해지|해약|(?:입사|즉시|바로|간편|온라인)\s*지원)"

# Said about an entry, a booking or a registration, not doing it.
_JA_NOUNS = (
    r"(?:一覧|状況|状態|情報|内容|方法|履歴|番号|日時|日程|日(?!程)|時間|期間|期限|締め?切り?|〆切|受付|資格|要項|要件|"
    r"条件|規約|規定|詳細|概要|案内|管理|確認|検索|結果|実績|種別|区分|項目|人数|件数|者|数|名(?!簿?に)|枠|"
    r"画面|ページ|フォーム|サイト|シート|コース|ガイド|マニュアル|書類?|メール|メモ|商標|会社|企業|求人|可能|不可|"
    r"不要|必要|なし|無し|待ち|料|ポリシー|について|とは|の?流れ|の?手順|の?仕方|中(?!止)|前|後|"
    r"済み?|(?:が|は)?お?済み?|(?:が|は)?未完了|(?:に|へ)戻る|"
    r"できます|できません|できない|できる|された|されて|されました|されます|した(?!い)|しました|している|しています|"
    r"していない|しない|しません|せず|"
    r"する(?:方法|には|前|際|場合|とき|時|理由|日時?|日程|メリット)|"
    r"むには|む前|む際|む場合|む方法|"
    r"の?(?:変更|キャンセル|取り?消し?)(?:[・や/](?:変更|キャンセル|取り?消し?))*(?:について|方法|料|ポリシー|規定|待ち))"
)
_READS_JA = re.compile(
    r"(?:未|不|要)確定|(?:未|要)(?:予約|登録|提出|応募|申込)|確定(?:申告|拠出)|"
    rf"{_JA}(?:に関する|に対する|の|を)?(?:お|ご)?{_JA_NOUNS}"
)
_READS_KO = re.compile(
    rf"{_KO}(?:\s*(?:목록|내역|현황|상태|정보|조회|결과|방법|안내|번호|일시|일정|날짜|기간|기한|마감|자격|조건|절차|"
    r"이력|기록|페이지|화면|양식|폼|메일|문의|관리|완료|가능|불가|대기|취소\s*(?:안내|방법|규정|수수료))|"
    r"(?:서|자|인|일|중|률|함)(?![가-힣])|(?:서|자|인)(?=\s*(?:[은는이가를의]|작성|양식|정보|목록|명단))|"
    r"된|됨|되었|됐|한(?=\s)|하는\s*(?:방법|법)|하려면|하기\s*(?:전|위)|하지\s*않)|예약\s*확인"
)
# Committing without one of the nouns above, or only as a verb.
_ALSO = re.compile(
    r"^entry$|^参加$|参加(?:する|します|登録|表明)(?!方法|には|前|際|場合)|契約(?:する|します|を)(?!方法|には|確認|見)|"
    r"(?:キャンセル|取り?消し?|中止)(?:する|します|を(?:確定|実行))(?!方法|には|前|際|場合)|取り?消(?:す|します)(?!方法|には|前|際|場合)|"
    r"(?:参加|面接|出席|受講|参加予定|日程)の?を?(?:キャンセル|取り?消)(?!料|ポリシー|について|方法|待ち|規定)|"
    r"送(?:る|ります)(?!方法|には|前|際|場合)|"
    r"(?<!고객)(?<!기술)지원(?:하기|합니다|할게|하겠)|^지원$|(?:참가|참여)(?:하기|합니다|하겠)|(?:회원)?가입(?:하기|합니다|하겠)|"
    r"^(?:회원)?가입$|취소(?:하기|합니다|하겠)"
)

_DO_JA = r"(?:する|します|して(?!い|お|あ|る)|したい|しよう|させ|お願い|手続)"
_ACTS_JA = re.compile(
    rf"{_JA}(?:{_DO_JA}|(?:手続き?)?を?(?:確定|完了|実行|送信|行[いうっ]|おこな|入れ|取[るりっ]|キャンセル|取り?消|変更し|変更す))|"
    r"申し?込(?:む|みます|んで|みた)|申しこ(?:む|みます|んで|みた)|"
    rf"{_JA}.{{0,12}}よろし|(?:参加|契約|キャンセル|取り?消し?){_DO_JA}|取り?消(?:す|します|して)"
)
_ACTS_KO = re.compile(
    rf"(?:{_KO}|지원|참가|참여|가입|취소)(?:을|를)?\s*(?:하기|합니다|하시겠|하겠|할까|할게|해|하고|하세요|확정|취소)"
)
_CANCELS = re.compile(r"(?:キャンセル|取り?消し?)(?:しま|する|して)|取り?消しま|취소(?:하시겠|할까|합니다)")
_CANCEL = re.compile(r"^(?:キャンセル|取り?消し?|취소)$")


def _tight(text: str) -> str:
    """Without spaces: "予 約 す る" and "予約　する" read as one word."""
    return "".join(text.split())


def commits(name: str) -> bool:
    """Would pressing a control with this name commit the user to something?
    Only a name whose committing words are all in reading or navigation
    compounds passes."""
    n = normalize(name).replace("_", " ")
    ja = _READS_JA.sub("|", _tight(n))
    ko = _tight(_READS_KO.sub("|", n))
    return bool(re.search(_JA, ja) or re.search(_KO, ko) or _ALSO.search(ja) or _ALSO.search(ko))


def commits_text(text: str) -> bool:
    """Does this prose ask for, or ask about, committing to something?"""
    n = normalize(text)
    return bool(_ACTS_JA.search(_READS_JA.sub("|", _tight(n))) or _ACTS_KO.search(_READS_KO.sub("|", n)))


def confirms_cancel(name: str, dialog: str) -> bool:
    """The キャンセル button of "予約をキャンセルしますか？" may be the one that
    cancels the booking, so there it does not count as backing out."""
    return bool(_CANCEL.match(_tight(normalize(name))) and _CANCELS.search(_tight(normalize(dialog))))
