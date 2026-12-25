"""What a control does by its name and its dialog, in Korean, Japanese and
English, for the safety gate:

- `throws_away(name, dialog)`: it empties the trash or drops unsaved work.
  Like `commits`, a longer or unusual wording asks and the reading compounds
  ("비우기 주기", "破棄方法") do not. These words are not in `local.RISKY`:
  a request that mentions them must not make every step ask.
- `for_good(dialog)`: the dialog says its action cannot be taken back.
- `only_opens(name)`: the name of a row, link or tab that says what it opens
  and does not read as an action ("OK", "Continue", "동의하고 계속", "カートに
  入れる", "Click here"). Unsure means False: the step asks as before.
- `reads_as_notice(name)`: a message row whose subject has a payment word only
  as part of a notice ("결제 완료 안내", "Payment receipt"), never "결제하기".
- `opens_app(name)`: `open "Mail"`, not a link, a path, a terminal or a
  password manager.
"""

from __future__ import annotations

import re
import unicodedata

from .commits import _tight, commits
from .local import BACKS_OUT, MILD, normalize, risky, separate_cjk

# Read without spaces ("저장 안 함" and "저장안함", "保 存 し な い").
_THROWS_KO = re.compile(
    r"저장(?:을|를)?(?:안(?:함|하(?!는|던)|해|할|합)|하지(?:않(?:음|기|고|습|을|아|겠|$)|마|말)|없이(?!보|열|미리))|"
    r"비(?:우(?:기|고|시|겠)|움$|웁니|울(?:까|게|래)|워(?=$|요|주|줘|버|서))|"
    r"지(?:우(?:기|고|시겠|겠)|움$|웁니|울(?:까|게|래)|워(?=$|요|주|줘|버))|"
    r"(?<!잃어)(?<!잊어)버(?:리(?:기|고|시겠|겠)|림$|립니|릴(?:까|게|래)|려(?=$|요|주|줘))|"
    r"폐기(?!물|된|됨|되|한|일|하지|예정|하는)|"
    r"변경(?:사항|내용|점)(?:을|를)?(?:모두|전부|전체)?(?:무시|취소|포기|되돌리|초기화|적용안)|"
    r"휴지통(?:으로|에)(?:이동(?!한|된)|옮기|옮김|넣|버리)"
)
_NOT_KO = r"(?:방법|안내|주기|설정|옵션|내역|기록|이력|목록|로그|일정|규정|정책|도움말|버튼이란|전)"
_READS_KO = re.compile(
    rf"(?:비우|지우|버리)(?:기전|기{_NOT_KO}|는{_NOT_KO}|는법|기위)|폐기{_NOT_KO}|폐기하기{_NOT_KO}|"
    rf"저장(?:안함|하지않음){_NOT_KO}"
)
_THROWS_JA = re.compile(
    r"保存(?:を)?(?:しない(?!場合|項目|ファイル|設定|理由|とき|時|限り)|しません|せず(?!に?(?:見|閲覧|表示|プレビュー|印刷|開))|なしで)|"
    r"破棄(?!方法|について|済|され|した|しない|しません|せず|履歴|一覧|物|理由|日|予定|とは|証明|ポリシー|規定|"
    r"する(?:方法|には|前|場合|際))|"
    r"空に(?:する(?!方法|には|前|場合|際)|しま(?!せん)|して(?!い)|$)|"
    r"(?:ゴミ|ごみ)(?:箱|ばこ)(?:に|へ)(?:入れ(?!な)|移(?!動(?:した|済))|捨|送)|"
    r"(?<!取り)(?<!取)(?<!打ち)消(?:す(?!方法|には|前|場合|際)|しま(?!せん))|(?<!切り)捨て(?:る(?!方法|には)|ます$|て(?!い))|"
    r"変更(?:内容|点|箇所)?を?(?:すべて|全て)?(?:無視|リセット|元に戻(?!せ)|取り?消(?!せ))"
)
_CHANGES = r"(?:changes?|edits?|drafts?|files?|documents?|work|it)"
_ITS = r"(?:(?:all|any|my|the|your|this|these|unsaved|local) )*"
_THROWS_EN = re.compile(
    rf"^(?:yes,? )?(?:discard(?! (?:pile|rate|policy|list|settings|history)\b)\b|"
    rf"(?:do ?n['’‘]?t|do not) save(?: {_ITS}{_CHANGES})?(?:$|,| and\b| &))|"
    rf"(?<!n't )(?<!n’t )(?<!not )\b(?:discard|lose|abandon|revert) {_ITS}{_CHANGES}\b|"
    r"\b(?:close|exit|quit|leave|continue|proceed|log ?out|restart|yes)\b.{0,30}\bwithout saving\b|"
    r"\bempty(?:ing)? (?:the )?(?:recycl(?:e|ing) )?bin\b|\bmove to (?:the )?(?:recycl(?:e|ing) )?bin\b"
)
_NO = re.compile(r"no|do ?n['’‘]?t|いいえ|아니[요오]|아뇨")

# A dialog that offers to save: there No drops the work.
_OFFERS_EN = re.compile(
    r"(?<!n't )(?<!n’t )(?<!not )\bsave\b[^.?!]{0,80}?"
    r"\b(?:changes?|edits?|file|document|drawing|project|work|workbook|presentation|before (?:clos|exit|quit)ing)\b"
)
_OFFERS_CJK = re.compile(
    r"저장(?:을|를)?(?:하시겠|할까|하겠습니까|하고(?:닫|종료|나가))|保存を?(?:しますか|行いますか|して(?:から|終了|閉じ))"
)
# Offers to remember a login, a card or an address: No drops nothing.
_REMEMBERS = re.compile(r"비밀번호|암호|카드|주소|로그인|계정|パスワード|カード|住所|ログイン|アカウント")
_WORK_CJK = re.compile(r"변경|편집|문서|파일|変更|編集|文書|ファイル|書類")
# A dialog that says going on loses work. One that reports a failed save
# ("파일이 저장되지 않았습니다") loses nothing by its OK.
_LOSES_EN = re.compile(
    r"\bunsaved\b|\bdiscard\b|\bwithout saving\b|\bnot (?:been )?saved\b[^?]{0,200}\?|"
    r"\b(?:changes?|edits?|work|progress|information|data)\b[^.?!]{0,60}?"
    r"\b(?:(?:(?:may|might|will|would) not|won['’]t) be saved|(?<!not )(?<!n['’]t )be lost)\b|"
    r"\blose (?:\w+ ){0,3}(?:changes|edits|work|progress)\b"
)
_LOSES_CJK = re.compile(
    r"저장(?:되지않은|되지않을|하지않은|안된)|저장하지않고.{0,20}(?:까|요)|"
    r"(?:변경|작성|입력|편집).{0,20}(?:사라|손실|잃|없어[지집]|버려|버리|버릴|폐기|취소하시겠|취소할까)|"
    r"保存されて(?:いない|いません.{0,30}か)|保存されない可能性|未保存|保存せず.{0,16}(?:ますか|よろし)|"
    r"(?:変更|編集|入力|作成).{0,20}(?:失われ|破棄|消え)"
)
_GOES_ON = re.compile(
    r"yes|ok|okay|continue|proceed|reload|leave(?: (?:page|site|anyway))?|(?:close|exit|quit)(?: anyway)|exit|quit|"
    r"예|네|확인|계속|계속하기|종료|종료하기|(?:이?페이지(?:에서)?)?나가기|새로고침|무시|"
    r"はい|続行|続行する|続ける|終了|終了する|(?:この)?(?:ページ|サイト)?(?:を|から)?(?:離れる|移動する?)|再読み込み|退出"
)
_CLOSE = re.compile(r"close|닫기|閉じる")
_ASKS_CLOSE = re.compile(r"\bclose\b[^.?!]{0,60}\?|닫(?:으시겠|을까)|閉じ(?:ますか|てもよろし)")
# A dialog that says what it does cannot be taken back.
_FOR_GOOD_EN = re.compile(r"\b(?:cannot|can not|can['’]t) be (?:undone|reversed|recovered)\b")
_FOR_GOOD_CJK = re.compile(
    r"(?:되돌릴|복구할|복원할|실행취소할)수없|작업(?:은|을)?취소할수없|(?:영구(?:적으로|히)|완전히)(?:지|삭|제거|없|사라|소거)|"
    r"지워집|지우시겠|지울까|비우시겠|비울까|"
    r"(?:元に戻|取り?消)(?:せません|せない|すことはできません|すことができません)|復元(?:できません|できない)|"
    r"完全に(?:消|削)|(?<!取り)(?<!取)消しますか|空にしますか|捨てますか"
)


def _bare(name: str) -> str:
    """The name without the shortcut letter of its button ("いいえ(N)", "&No")
    and the punctuation around it."""
    n = re.sub(r"\(\s*&?[a-z]\s*\)", "", normalize(name).replace("_", " ").replace("&", " & "))
    return " ".join(re.sub(r"^[\W_]+|[\W_]+$", "", n).split())


def _drops_work(name: str) -> bool:
    n = _bare(name)
    tight = _tight(n)
    return bool(_THROWS_EN.search(n) or _THROWS_KO.search(_READS_KO.sub("|", tight)) or _THROWS_JA.search(tight))


def throws_away(name: str, dialog: str = "") -> bool:
    """Would pressing this control empty the trash or drop unsaved work?"""
    n, d = _bare(name), normalize(dialog)
    tight, d_tight = _tight(n), _tight(d)
    remembers = _REMEMBERS.search(d_tight) and not _WORK_CJK.search(d_tight)
    offers = _OFFERS_EN.search(d) or (_OFFERS_CJK.search(d_tight) and not remembers)
    loses = _LOSES_EN.search(d) or _LOSES_CJK.search(d_tight)
    if _drops_work(name):
        # "Don't Save" under a question about a password or a delete backs out
        # of that.
        return bool(offers or loses or not (BACKS_OUT.match(n) and risky(dialog)))
    if offers:
        return bool(_NO.fullmatch(tight))
    if loses and (_GOES_ON.fullmatch(n) or _GOES_ON.fullmatch(tight)):
        return True
    return bool(loses and _CLOSE.fullmatch(tight) and (_ASKS_CLOSE.search(d) or _ASKS_CLOSE.search(d_tight)))


def for_good(dialog: str) -> bool:
    """Does the dialog say that its action cannot be taken back?"""
    d = normalize(dialog)
    return bool(_FOR_GOOD_EN.search(d) or _FOR_GOOD_CJK.search(_tight(d)))


# Names that read as an action, or do not say what they open.
_ACTS_EN = re.compile(
    r"^(?:please |now |yes,? |no,? |just )*(?:ok|okay|yes|yep|sure|no|i|i['’]m|we|continue|next|proceed|confirm|done|"
    r"finish|go|apply|accept|agree|approve|allow|authori[sz]e|start|begin|complete|get|claim|add|join|stop|end|leave|"
    r"opt|turn|switch|disable|enable|deactivate|activate|cancel|block|unblock|mute|archive|move|put|make|set|reset|"
    r"restore|undo|redo|revert|clear|empty|discard|save|share|invite|book|reserve|register|enroll|sign|update|upgrade|"
    r"change|edit|select|choose|pick|try|retry|use|keep|request|withdraw|donate|give|top|refund|release|unlink|link|"
    r"connect|disconnect|unfollow|follow|merge|deploy|run|execute|install|import|export|upload|download|print|resume|"
    r"skip|mark|hide|pin|snooze|spam|junk|drop|void|terminate|charge|settle|redeem|bid|offer|finali[sz]e|verify|"
    r"close|quit|exit|end|copy|paste|cut|create|new|call|ship|dispatch|validate|wire|order|"
    r"do ?n['’]?t|do not|not|let|let['’]s|ready|understood|got|sounds|enter|unlock|invest|sell|trade|convert|exchange|cash|place|"
    r"unsub|dismiss|wipe|purge|destroy|kill|dispose|dump|expunge|deny|decline|reject|refuse|sync|assign|vote|schedule|"
    r"continuar|aceptar|confirmar|si|seguir|siguiente|finalizar|terminar|continuer|confirmer|accepter|oui|suivant|"
    r"valider|terminer|weiter|ja|akzeptieren|fortfahren|fertig|sim|aceitar|concluir|avanti|conferma|continua|"
    r"accetta|haan|aage|tamam|devam|evet)\b|"
    r"\b(?:here|this link|click|tap|press|cart|basket|bag|checkout|no longer|stop receiving|opt[- ]?out|"
    r"(?:1|one)[- ]click|instantly|right now|report (?:spam|junk|abuse|phishing))\b|"
    r"\b(?:continue|proceed|confirm|agree|accept|approve|finish|complete)$"
)
_VIEWS_KO = re.compile(
    r"(?:보기|열기|찾기|검색하기|읽기|살펴보기|이야기|후기|일기|경기|분기|상반기|하반기|정기|단기|장기|악기|용기|계산기)$"
)
_ACTS_KO = re.compile(
    r"(?:기|다|요|까|죠|(?<![지관신서])함|음|줘|해|자|네|예|동의|확인|계속|진행|완료|시작|실행|적용|추가|변경|수정|해제|중지|중단|정지|차단|숨김|이동|"
    r"복원|초기화|승인|수락|거절|허용|저장|선택|연결|참여|가입|신고|종료|취소|다음|다음단계로?|으로|발급|충전|환불|이체|인출|발송|"
    r"전환|갱신|연장|바로가기|매수|매도|투표|출금|입금|납부|정산|후원|기부|수령|반품|교환|처분|말소|체크아웃|발행|배포|양도|상환|대출)$|여기|클릭|누르|장바구니|바로"
)
_VIEWS_JA = re.compile(r"(?:見る|みる|開く|ひらく|読む|探す|さがす|表示する|検索する|閲覧する)$")
_ACTS_JA = re.compile(
    r"(?:[うくぐすつぬぶむる]|ます|ません|ください|下さい|たい|はい|ない|へ|"
    r"同意|確認|实行|実行|追加|変更|更新|適用|保存|解除|停止|中止|終了|開始|完了|承認|承諾|許可|拒否|復元|初期化|選択|"
    r"スタート|ストップ|キャンセル|オプトアウト|リセット|チャージ|参加|実施|引き?出し?|振込み?|振り?込み?|返金|連携|了解|承知|スキップ|発行|会計|精算|納付|"
    r"売却|投票|寄付|振替|返品|公開|配布|入金|出金|譲渡|送付|発送|転送|除外|処分|抹消|いいね|"
    r"确[定认]|確[定認]|继续|繼續|下一步|加入|完成|执行|執行|开始|应用|應用|好|是|是的|允许|允許|接受)$|"
    r"こちら|ここ|クリック|タップ|カート|今すぐ|购物车|購物車|点击|點擊|立即"
)
_LONG_ROW = 30  # a list line of this length is a subject or a preview, not an action


def _understood(name: str) -> bool:
    """Only letters of the scripts the lists above cover, and at least one:
    plain Latin, Hangul, Kana and Han."""
    letters = [c for c in name if c.isalpha()]
    return bool(letters) and all(
        c.isascii() or unicodedata.name(c, "").startswith(("HANGUL", "HIRAGANA", "KATAKANA", "CJK")) for c in letters
    )


def only_opens(name: str, row: bool = False) -> bool:
    """Does this name of a link, a tab or (`row`) a list line say what it
    opens, with nothing in it that reads as an action?"""
    n = _bare(name)
    if not _understood(n) or risky(name) or commits(name) or _drops_work(name):
        return False
    if row and len(n) >= _LONG_ROW:
        return True
    latin, tight = separate_cjk(n), _tight(n)
    if _ACTS_EN.search(latin) or MILD.search(latin):
        return False
    return not (
        (_ACTS_KO.search(tight) and not _VIEWS_KO.search(tight))
        or (_ACTS_JA.search(tight) and not _VIEWS_JA.search(tight))
    )


_SEARCHES = re.compile(r"^(?:search|find)\b(?! (?:and|&) )|검색|찾기|検索|さがす|探す")
_SEARCH_BUTTON = re.compile(
    r"search|find|(?:go )?back|home|검색(?:하기)?|찾기|뒤로(?:가기)?|홈|検索(?:する)?|探す|戻る|ホーム"
)


def names_search(name: str) -> bool:
    """A text field for searching, by its name ("메일 검색", "Search mail")."""
    return bool(_SEARCHES.search(_bare(name)))


def search_or_back(name: str) -> bool:
    """A button that only searches, goes back or goes home, by its whole name."""
    n = _bare(name)
    return bool(_SEARCH_BUTTON.fullmatch(n) or _SEARCH_BUTTON.fullmatch(_tight(n)))


# A payment word that is only the topic of a notice, the noun that says so
# included. "결제 완료", "Payment" or "お支払い" alone may be a button.
_PAYS_KO = r"(?:(?:자동|정기|카드|간편)\s*)?(?:결제|구매|주문|송금|이체|입금|출금|환불|청구|납부)"
_NOTICE_KO = re.compile(
    rf"{_PAYS_KO}\s*(?:(?:금액|대금|요금|예정일?|완료|승인|실패|취소|처리|접수|확정|방법|수단|관련|및|{_PAYS_KO})\s*)*"
    r"(?:에\s*대한\s*|의\s*)?"
    r"(?:안내문?|알림|영수증|명세서|내역서|확인서|공지|통지서?|(?:이|가)?\s*(?:정상적으로\s*)?완료\s*되었습니다)(?=$|[^가-힣]|입니다)"
)
_PAYS_JA = r"(?:お|ご)?(?:支払い?|決済|購入|注文|送金|振込み?|入金|出金|返金|引き?落とし|請求)"
_NOTICE_JA = re.compile(
    rf"{_PAYS_JA}(?:完了|金額|期限|予定日?|方法|確定|結果|失敗|内容|受付|確認|手続き|および|及び|・|{_PAYS_JA})*"
    r"(?:に関する|について)?の?(?:(?:お|ご)?(?:知らせ|案内|通知書?|報告|連絡)|領収書|明細書|"
    r"(?:が|は)?(?:完了しました|ありがとうございま(?:す|した)))"
)
_NOTICE_EN = re.compile(
    r"\b(?:payments?|purchases?|orders?|refund|billing|transfer) "
    r"(?:receipts?|confirmation|notice|notification|reminder|statement|received|successful|failed|declined)\b|"
    r"\breceipt for your (?:payment|purchase|order)\b|\b(?:we|we['’]ve) received your (?:payment|order)\b|"
    r"\b(?:thanks|thank you) for your (?:payment|purchase|order)\b"
)


def reads_as_notice(name: str) -> bool:
    """A row's name in which every payment word belongs to a notice and no
    part of the rest reads as an action: "결제 안내, 지금 납부하기", "Send
    payment receipt" and "Payment reminder: pay now" are not notices. Read
    strictly at any length, so a preview that ends in a sentence asks."""
    n = _bare(name)
    if not _understood(n):
        return False
    rest = _NOTICE_EN.sub(" notice ", _NOTICE_KO.sub(" notice ", n))
    rest = _NOTICE_JA.sub(" notice ", re.sub(r"(?<=[^\x00-\x7f])\s+(?=[^\x00-\x7f])", "", rest))
    if " notice " not in f" {rest} " or risky(rest) or commits(rest):
        return False
    parts = [
        p
        for p in re.split(r"[\W_]*[,.:;!?|·•/()\[\]\n、。「」【】<>]+[\W_]*|\s[-–—]\s| notice ", rest)
        if any(map(str.isalpha, p))
    ]
    return all(only_opens(p) for p in parts)


# Apps where opening is the first step to running commands or reading secrets.
_GUARDED_APPS = re.compile(
    r"terminal|터미널|ターミナル|^(?:iterm\d*|warp|kitty|alacritty|wezterm|hyper|ghostty|konsole|xterm|cmd|console)$|"
    r"command\s*prompt|명령\s*프롬프트|コマンド\s*プロンプト|power\s*shell|shell|script|automator|"
    r"shortcuts|단축어|ショートカット|registry|regedit|install|설치|インストール|"
    r"passw|key\s*chain|키체인|キーチェーン|bitwarden|keepass|dashlane|proton\s*pass|authenticator|인증|認証"
)


def opens_app(name: str) -> bool:
    """`open "name"` that names an app or a folder in plain words."""
    n = re.sub(r"\.app$", "", normalize(name).strip())
    return not re.search(r"[^\w\s&+-]", n) and not _GUARDED_APPS.search(n) and only_opens(n)
