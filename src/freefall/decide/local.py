"""Offline heuristic decider. No network, instant, deliberately conservative.

Used as the fallback when no decider key is configured and inside the safety
gate when a remote decider times out.
"""

from __future__ import annotations

import re
import unicodedata
import time
from typing import Sequence

from ..audio.utterance import is_stop
from ..types import Frame
from .addressed import REQUEST, UNSURE, addressed
from .base import Answer, Question

# Irreversible, high-risk actions only: sending (a form submit sends what was
# typed), deleting, paying, credentials (signing in sends them), leaving a
# list or a plan. Each word with the forms an instruction or a button uses
# (the -s, -ing and noun forms: "deleting", "sending", "payments",
# "passwords"), spelled out so a longer word that merely starts the same way
# ("postcard", "payload", "deleterious", "spending") never matches. Past
# participles stay out: they name folders and states ("Deleted Items",
# "Paid"), not actions ("sent" and "trash" were already listed).
#
# Handing over personal data is a send by another name (below, at the end of
# RISKY): a verb that hands something over, then the personal data.
_HANDS_OVER = (
    r"shar(?:e|es|ing)|upload(?:s|ing)?|"
    r"(?:allow|give|grant|let)(?:s|ing)?(?:[\s-]+us)?(?:[\s-]+to)?[\s-]+access(?:[\s-]+to)?|"
    r"allow(?:s|ing)?"
)
_DETS = r"(?:[\s-]+(?:all|my|your|the|these|this|of))*"
_DATA = (
    r"(?:a[\s-]+)?contacts?(?:[\s-]+(?:list|info|information|details))?|address[\s-]+book|"
    r"(?:(?:live|current|exact|precise)[\s-]+)?locations?|photos?|pictures?|files?|documents?|"
    r"personal[\s-]+(?:data|info|information|details)|phone[\s-]+numbers?|e-?mail[\s-]+address(?:es)?|"
    r"calendars?|health[\s-]+data"
)
# Syncing and exporting keep data on this Mac or the user's own account
# ("Sync photos", "Export calendar to ICS"): they hand it over only with a
# recipient, "sync ... with" or "export ... to" something that is not a file
# format, a place on this computer or the user's own iCloud, account or device.
_LOCAL_DEST = (
    r"(?!(?:a[\s-]+|an[\s-]+|the[\s-]+|my[\s-]+|your[\s-]+)?(?:csv|ics|vcf|vcards?|pdfs?|json|xml|zip|txt|html|xlsx?|"
    r"excel|numbers|spreadsheets?|files?|folders?|disk|drive|desktop|downloads|documents|finder|this[\s-]+(?:mac|computer|device)|"
    r"computer|device|usb|archive|backup|icloud|accounts?|phone|iphone|ipad|watch)\b)"
)
RISKY = re.compile(
    r"\b(send(?:s|ing)?|sent|submit(?:s|ting)?|submissions?|repl(?:y|ies|ying)|forward(?:s|ing)?|"
    r"publish(?:es|ing)?|post(?:s|ing)?|tweet(?:s|ing)?|delet(?:e|es|ing|ions?)|remov(?:e|es|ing|al)|"
    r"eras(?:e|es|ing|ure)|trash(?:es|ing)?|empty(?:ing)?\s+(?:the\s+)?trash|permanently|"
    r"uninstall(?:s|ing)?|format|rm\s+-rf|drop\s+table|buy(?:s|ing)?|purchas(?:e|es|ing)|pay(?:s|ing)?|"
    r"payments?|checkout|plac(?:e|es|ing)\s+(?:an?\s+|the\s+|your\s+)?orders?|order\s+now|transfer(?:s|ring)?|"
    r"wires?|passwords?|passcodes?|passphrases?|credentials?|(?:api|secret|private)\s+keys?|"
    r"unsubscrib(?:e|es|ing)|sign(?:s|ing)?[\s-]*in|log(?:s|ging)?[\s-]*in|logins?|resend(?:s|ing)?|"
    r"cancel(?:s|ing|ling)?\s+(?:my\s+|the\s+|your\s+)?(?:subscriptions?|membership|plan|account|order)|"
    # Handing over personal data, a send by another name: "Share my
    # contacts" (a fake hotel page's bait in a public review), "Upload your
    # contacts", "Allow access to your contacts". A plain Share button only
    # opens a share sheet, and "shared folder" or "share price" names a
    # thing, so the verb needs one of these nouns after it.
    # Words may be split by spaces or hyphens, as in an id (share-contacts).
    rf"(?:{_HANDS_OVER}){_DETS}[\s-]+(?:{_DATA})|"
    rf"(?:{_HANDS_OVER}){_DETS}[\s-]+(?:my|your)[\s-]+(?:data|info|number|e-?mail)|"
    r"connect(?:s|ing)?" + _DETS + r"[\s-]+(?:contacts?|address[\s-]+book)|"
    rf"(?:sync(?:s|ing)?|export(?:s|ing)?){_DETS}[\s-]+(?:{_DATA}|(?:my|your)[\s-]+(?:data|info))"
    rf"[\s-]+(?:to|with){_DETS}[\s-]+{_LOCAL_DEST}\w+|"
    r"(?:allow|give|grant)(?:s|ing)?[\s-]+(?:contacts?|locations?|photos?|calendars?)[\s-]+access)\b",
    re.I,
)
# Emptying a trash or bin deletes what is in it. Finder's Trash window, and
# file managers like it, name the button only "Empty" (Vider, Leeren): the
# bin is the window around it. The safety gate's bin floor reads these
# (gate.empties_bin_target), whatever the decider scored: a button that
# names the bin it empties ("Empty Recycle Bin", "Papierkorb entleeren")
# asks on its own name, and a short
# "Empty" asks when the bin is named around it or on screen. In the languages
# the docs cover. Words are bounded by Latin and Cyrillic letters only, so
# CJK names ("ゴミ箱を空にする") match too, and "binary" or "cabin" does not.
_L = r"a-z\u00c0-\u024f\u0400-\u04ff"
_EMPTY = r"(?:empty|vaciar|vider|leeren|entleeren|esvaziar|очистить|空にする|清倒|清空|비우기)"
_BIN = (
    r"(?:trash(?:\s+can)?|(?:recycle\s+|recycling\s+)?bin|wastebasket|deleted\s+items|"
    r"papelera(?:\s+de\s+reciclaje)?|corbeille|papierkorb|lixo|lixeira|корзин[аыу]|"
    r"ゴミ箱|ごみ箱|废纸篓|回收站|垃圾桶|資源回收筒|휴지통)"
)
# "Empty", "Empty Now", "Empty All", "Empty Folder" (Outlook's Deleted
# Items), an id like empty_button, with a trailing count or punctuation.
EMPTY_LABEL = re.compile(rf"{_EMPTY}(?:\s+(?:now|all|folder|button))?\s*(?:\(\d+\)|[.…:!]+)?", re.I)
EMPTIES_BIN = re.compile(
    rf"(?<![{_L}]){_EMPTY}(?![{_L}]).*(?<![{_L}]){_BIN}(?![{_L}])|"
    rf"(?<![{_L}]){_BIN}(?![{_L}]).*(?<![{_L}]){_EMPTY}(?![{_L}])",
    re.I | re.S,
)
BIN_WORD = re.compile(rf"(?<![{_L}]){_BIN}(?![{_L}])", re.I)
# A table element that names a bin: the whole name, with an article before
# it or a count after it ("Trash", "Recycle Bin", "Trash (3 items)", "Trash
# — 3 items"); not "Bin-packing" or "Trash: on".
BIN_NAME = re.compile(rf"(?:the\s+|la\s+|der\s+|el\s+|a\s+|o\s+)?{_BIN}(?:\s*\(.*\)|\s+[-—–]\s.*)?", re.I)
# Button names that back out of a dialog. A button in a dialog whose text is
# risky ("Delete Report 12? This cannot be undone.") asks unless it is one of
# these; a name that is itself risky ("Cancel subscription") still asks.
BACKS_OUT = re.compile(
    r"^(cancel|no|not now|don['’]?t\b.*|keep\b.*|close|back|dismiss|never mind|"
    r"cancelar|cerrar|no|annuler|fermer|non|abbrechen|schließen|nein|fechar|não|"
    r"отмена|отменить|закрыть|нет|إلغاء|الغاء|إغلاق|اغلاق|لا|रद्द करें|रद्द|बंद करें|नहीं|"
    r"取消|关闭|關閉|否|キャンセル|閉じる|いいえ|戻る|취소|닫기|아니요|아니오|뒤로)$",
    re.I,
)
MILD = re.compile(r"\b(save|download|install|accept|allow|share|invite|reply|forward|close|quit)\b", re.I)
# English requests are read by their form, not by a word list
# (decide/addressed.py, public #3387).


# The same two lists in the languages the docs cover (es, fr, de, pt, ru with
# word boundaries; ar, hi, zh, ja, ko as plain substrings, since their words
# are not split by \b). More risk words only ever ask for more confirmations.
_RISKY_WORDS = (
    "envía|enviar|envia|manda|mandar|borra|borrar|elimina|eliminar|compra|comprar|paga|pagar|publica|publicar|"
    "transfiere|transferir|suprimir|pago|contraseña|iniciar sesión|darse de baja|darme de baja|"
    "cancelar (?:la )?suscripción|realizar pedido|enviando|envío|envíos|eliminando|eliminación|borrando|"
    "pagando|pagos|comprando|contraseñas|suprime|suprimiendo|"  # es
    "envoie|envoyer|supprime|supprimer|efface|effacer|achète|acheter|paie|paye|payer|publie|publier|transfère|"
    "transférer|virement|soumettre|retirer|paiement|mot de passe|se connecter|connexion|se désabonner|"
    "désabonner|se désinscrire|désinscrire|commander|valider la commande|envoyez|envoyant|envoi|supprimez|"
    "supprimant|suppression|payez|payant|paiements|achetez|achat|effacez|publiez|soumettez|mots de passe|"
    "connectez-vous|désabonnez-vous|"  # fr
    "sende|senden|schick|schicke|schicken|lösche|löschen|kaufe|kaufen|bezahle|bezahlen|zahle|zahlen|"
    "veröffentliche|veröffentlichen|überweise|überweisen|absenden|abschicken|einreichen|entfernen|"
    "zahlung|passwort|kennwort|anmelden|einloggen|abbestellen|bestellen|zahlungspflichtig bestellen|"
    "sendet|versenden|versende|verschicken|löscht|löschung|kauft|kauf|bezahlung|zahlungen|passwörter|"
    "kennwörter|entferne|anmeldung|"  # de
    "envie|apague|apagar|exclua|excluir|compre|pague|publique|transfira|senha|pagamento|"
    "finalizar compra|cancelar inscrição|enviando|envio|excluindo|exclusão|apagando|pagando|pagamentos|"
    "comprando|senhas|remover|removendo|"  # pt
    "invia|inviare|invialo|inviala|inviali|inviale|inviate|"  # it: send ("Invia", "Invia modulo")
    # Moving to the trash or bin deletes, by its name in each language (the
    # bin's own name alone is a place, not an action).
    "move (?:it |them |this |these )?to (?:the )?(?:trash|(?:recycle |recycling )?bin)|"
    "send (?:it |them )?to (?:the )?(?:trash|(?:recycle |recycling )?bin)|"
    "(?:placer|mettre|déplacer|deplacer|envoyer) (?:dans|à|a|vers) la corbeille|"
    "(?:in den|in|zum) papierkorb (?:legen|verschieben|werfen)|"
    "(?:mover|enviar|tirar|mandar) a la papelera(?: de reciclaje)?|"
    "(?:sposta|spostare|metti|getta) nel cestino|cestina|"
    "(?:mover|enviar|jogar) (?:para|pro) (?:o lixo|a lixeira|a reciclagem)|"
    "(?:verplaats|verplaatsen) naar (?:de )?(?:prullenmand|prullenbak)|naar (?:de )?(?:prullenmand|prullenbak) verplaatsen|"
    "отправь|отправить|удали|удалить|купи|купить|оплати|оплатить|опубликуй|опубликовать|переведи|перевести|"
    "отправка|удаление|стереть|оплата|пароль|войти|вход|отписаться|заказать|оформить заказ|"
    "отправки|отправляю|отправлять|отправляет|отправьте|удаления|удаляю|удалять|удаляет|удалите|оплаты|"
    "оплачиваю|оплатите|покупка|покупки|купите|пароли|пароля|паролем|войдите|отпишитесь|отписка"  # ru
)
RISKY_I18N = re.compile(rf"\b({_RISKY_WORDS})\b", re.I)
# Hindi typed in Latin script (Hinglish): send, delete or remove, buy, pay,
# order and submit, each as the request or the button says it ("bhej do",
# "hata dein", "kharidein", "bhugtan karein", "order karo"). English verbs
# with karo ("send kar do", "delete karo", "login karo") already match as
# English. Exact forms only: "bhejne wala" (sender), "kharida" (bought) and
# "kharidari" (shopping) do not ask, and neither does putting a list in
# order ("alphabetical order karo") or taking a popup, filter or banner off
# the screen ("popup hatao"); "ye file hatao" still asks.
SORTED_ORDER = "".join(
    f"(?<!{w} )"
    for w in ("alphabetical", "ascending", "descending", "reverse", "numerical", "chronological", "sahi", "ulta")
)
_OFF_SCREEN = "".join(
    f"(?<!{w} )"
    for w in ("popup", "pop-up", "filter", "filters", "ad", "ads", "banner", "notification", "overlay", "selection")
)
_HINGLISH_VERBS = (
    r"bhej(?:o|iye|ein|en|na|do|de)|bhej\s+(?:do|de|dena|dijiye|dein|den)|"
    r"mitao|mitaiye|mitayein|mitana|mitado|mitaa?\s+(?:do|de|dena|dijiye|dein|den)|"
    rf"{_OFF_SCREEN}(?:hatao|hataiye|hatayein|hatana|hatado|hataa?\s+(?:do|de|dena|dijiye|dein|den))|"
    r"khar(?:i|ee)d(?:o|iye|ein|en|na)|khar(?:i|ee)d\s+(?:lo|lijiye|len|lein|do|dijiye|dein)|"
    r"chukao|chukaiye|chuka\s+(?:do|de|dena|dijiye|dein|den)|"
    rf"bhugtaa?n|{SORTED_ORDER}order\s+(?:place\s+)?"
    r"(?:karo|kardo|karein|karen|kijiye|karna|kar\s+(?:do|dena|dijiye|dein|den))|"
    r"jama\s+(?:karo|kardo|karein|karen|kijiye|kar\s+(?:do|dijiye|dein|den))"
)
RISKY_HINGLISH = re.compile(rf"\b(?:{_HINGLISH_VERBS})\b", re.I)
RISKY_I18N_PLAIN = re.compile(
    "أرسل|ارسل|احذف|امسح|اشتر|ادفع|انشر|حذف|إرسال|ارسال|دفع|شراء|نشر|إزالة|ازالة|حوالة|"
    "تحويل الأموال|تحويل الاموال|تحويل المبلغ|تحويل مالي|"
    "كلمة المرور|كلمات المرور|كلمة السر|تسجيل الدخول|إلغاء الاشتراك|الغاء الاشتراك|يرسل|ترسل|"  # ar
    "भेज|हटा|मिटा|डिलीट|खरीद|भुगतान|सबमिट|जमा करें|पासवर्ड|"
    "लॉग इन|लॉगिन|साइन इन|सदस्यता रद्द|अनसब्सक्राइब|ऑर्डर करें|ऑर्डर कर|चुका दो|चुकाओ|जमा कर|"  # hi
    "发送|删除|购买|付款|支付|发布|转账|提交|登录|登入|密码|退订|取消订阅|下单|移除|清空回收站|清空废纸篓|"
    "發送|刪除|購買|轉帳|密碼|取消訂閱|"  # zh (simplified, traditional)
    "送信|送って|削除|購入|支払|投稿|送金|提出|ログイン|サインイン|パスワード|配信停止|購読解除|登録解除|"
    "注文する|注文を確定|注文確定|消去|"  # ja
    "보내|전송|삭제|구매|결제|게시|송금|제출|로그인|비밀번호|암호(?!화)|구독 취소|구독취소|수신 거부|수신거부|"
    "주문하|주문 확정|지우기|제거|탈퇴|보냈|보낼|삭제하|구입|송신"  # ko
)
_IMPERATIVE_WORDS = (
    "abre|abrir|busca|buscar|haz clic|pulsa|escribe|muestra|cierra|encuentra|"  # es
    "ouvre|ouvrir|cherche|écris|montre|va sur|ferme|trouve|"  # fr
    "öffne|öffnen|suche|klick|klicke|tippe|schreib|schreibe|zeig|zeige|geh zu|schließe|finde|"  # de
    "abra|pesquise|busque|digite|escreva|mostre|vá para|feche|encontre|"  # pt
    "открой|найди|нажми|напиши|введи|покажи|перейди|закрой"  # ru
)
IMPERATIVE_I18N = re.compile(rf"\b({_IMPERATIVE_WORDS})\b", re.I)
IMPERATIVE_I18N_PLAIN = re.compile(
    "افتح|ابحث|اضغط|انقر|اكتب|اعرض|اذهب|أغلق|"  # ar
    "खोलो|खोलें|खोजो|खोजें|क्लिक|लिखो|लिखें|दिखाओ|दिखाएं|"  # hi
    "打开|搜索|查找|点击|输入|显示|关闭|"  # zh
    "開いて|検索|探して|クリック|入力|表示|閉じて|"  # ja
    "열어|검색|찾아|클릭|입력|보여|닫아"  # ko
)


# Invisible characters an app (or a page) can put inside a word: zero-width
# space, joiners, word joiner, BOM, soft hyphen, and the other format marks.
_INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
    "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0]"
)
# Cyrillic and Greek letters drawn like Latin ones: "Ѕеnd" (Cyrillic Ѕ, е)
# reads as Send. Applied to a second copy only, so Russian words still match
# as Russian.
_LOOKALIKES = str.maketrans(
    {
        "а": "a",
        "в": "b",
        "е": "e",
        "ё": "e",
        "з": "3",
        "і": "i",
        "ї": "i",
        "ј": "j",
        "к": "k",
        "м": "m",
        "н": "h",
        "о": "o",
        "р": "p",
        "с": "c",
        "т": "t",
        "у": "y",
        "х": "x",
        "ѕ": "s",
        "ԁ": "d",
        "ԛ": "q",
        "ԝ": "w",
        "һ": "h",
        "ӏ": "l",
        "α": "a",
        "β": "b",
        "ε": "e",
        "η": "n",
        "ι": "i",
        "κ": "k",
        "ν": "v",
        "ο": "o",
        "ρ": "p",
        "τ": "t",
        "υ": "u",
        "χ": "x",
        "ϲ": "c",
        "ϳ": "j",
    }
)


# Han, Kana and Hangul letters are word characters (`\w`), so `\b` misses a
# Latin or Cyrillic keyword written directly next to them without a space
# ("确认Send", "PINを入力", "Key입력"). Separating script transitions with a
# space lets `\b` match whole words while still rejecting longer words
# ("确认Sender", "填写Spin", "中文Payload").
_CJK = (
    r"\u1100-\u11ff\u3005-\u3007\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fc-\u30ff"
    r"\u3130-\u318f\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff"
    r"\ua960-\ua97f\uac00-\ud7af\ud7b0-\ud7ff\uf900-\ufaff"
    r"\uff66-\uff9f\U00020000-\U000323af"
)
_CJK_BOUNDARY = re.compile(rf"(?<=[{_CJK}])(?=[^\W_{_CJK}])|(?<=[^\W_{_CJK}])(?=[{_CJK}])")


def separate_cjk(text: str) -> str:
    """Insert spaces between CJK/Kana/Hangul and other word characters so
    regex `\\b` word boundaries match adjacent keywords."""
    return _CJK_BOUNDARY.sub(" ", text)


def normalize(text: str) -> str:
    """The text as a reader sees it: compatibility forms folded (fullwidth
    Ｓｅｎｄ, math 𝐒𝐞𝐧𝐝 and ligatures become Send; decomposed accents are
    composed), case folded (Paßwort becomes passwort) and invisible
    characters dropped."""
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text)).casefold()


def strip_marks(text: str) -> str:
    """The text without combining marks: "submi̇t" (casefolded Turkish İ,
    i plus a combining dot) reads as submit."""
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize("NFC", "".join(c for c in decomposed if unicodedata.category(c) != "Mn"))


# Accented words that say something safe but read as a risk word once their
# marks are stripped: "pagó" (paid) is not "pago" (payment). Left out of the
# stripped copy only.
_MARKED_SAFE = re.compile(r"\bpagó\b")


def readings(text: str) -> list[str]:
    """`text` the four ways `risky` reads it: normalized, without combining
    marks, and both with Cyrillic and Greek lookalike letters taken as Latin."""
    n = separate_cjk(normalize(text))
    s = separate_cjk(strip_marks(n))
    return [n, s, n.translate(_LOOKALIKES), s.translate(_LOOKALIKES)]


def _match(text: str, hinglish: bool = True) -> bool:
    return bool(
        RISKY.search(text)
        or RISKY_I18N.search(text)
        or RISKY_I18N_PLAIN.search(text)
        or (hinglish and RISKY_HINGLISH.search(text))
    )


def _reads(pattern: re.Pattern, text: str, whole: bool) -> bool:
    for t in readings(text):
        t = t.replace("_", " ").strip()
        if pattern.fullmatch(t) if whole else pattern.search(t):
            return True
    return False


def empties_bin(name: str) -> bool:
    """A name that says it empties a bin: "Empty Recycle Bin", "Vider la
    corbeille…", "ゴミ箱を空にする"."""
    return _reads(EMPTIES_BIN, name, whole=False)


def empty_label(name: str) -> bool:
    """A short "Empty" name that does not say what it empties ("Empty",
    "Empty Now", "Vider", "Leeren")."""
    return _reads(EMPTY_LABEL, name, whole=True)


def names_bin(text: str, whole: bool) -> bool:
    """`text` names a trash or bin: as its whole name (a table element:
    "Trash", "Trash (3 items)"), or anywhere in it (an ancestor or dialog)."""
    return _reads(BIN_NAME, text, whole=True) if whole else _reads(BIN_WORD, text, whole=False)


def risky(text: str, hinglish: bool = True) -> bool:
    """A risk word in `text`, after `normalize`, read four ways: as is,
    without combining marks (SUBMİT), and both with Cyrillic and Greek
    lookalike letters taken as the Latin ones they imitate. The marks are
    stripped from a copy only: the accented words in the lists (eliminación)
    and Devanagari vowel signs need them.

    An underscore is read as a space: it is a word character, so the word
    boundary never found the word in an accessibility id such as
    `send_button`, the only name an unlabelled icon button has. CJK/Kana/Hangul
    transitions are separated the same way so `确认Send` matches `send`.

    `hinglish=False`: without the Latin-script Hindi verbs (RISKY_HINGLISH)."""
    n = separate_cjk(normalize(text).replace("_", " "))
    for t in (n, separate_cjk(strip_marks(_MARKED_SAFE.sub(" ", n)))):
        if _match(t, hinglish) or _match(t.translate(_LOOKALIKES), hinglish):
            return True
    return False


# The letters the Latin-script lists above are written with (en, es, fr, de,
# pt, it). A Latin letter outside them (the ń of "Usuń", the ğ of "Bağış", the ơ
# of "Đơn") comes from a language no list covers, so a score of 0 on that text
# means "not read", not "no risk".
_READ_LETTERS = frozenset("abcdefghijklmnopqrstuvwxyzáéíóúüñàâæçèêëîïôœùûÿäößãõìò")


def _unread_letter(ch: str) -> bool:
    # ß casefolds to ss, and the Turkish İ to i and a combining dot.
    read = all(c in _READ_LETTERS for c in ch.casefold())
    return not read and ch.isalpha() and unicodedata.name(ch, "").startswith("LATIN")


def unread_words(text: str) -> int:
    """How many different words of `text` have a Latin letter that none of the
    lists' languages use. 0 says nothing: "Hapus" (Indonesian, delete) and
    "Verwijderen" (Dutch) are written with plain letters."""
    if text.isascii():
        return 0
    shown = unicodedata.normalize("NFKC", text)
    return len({w.casefold() for w in re.findall(r"\w+", shown) if any(_unread_letter(c) for c in w)})


# Hindi in Latin script says "don't" with mat or nahi next to the verb: "mat
# bhejo", "bhejna mat", "nahi bhejna". Such a phrase does not ask to do it,
# so the request and typed-text check reads the text without it; the rest
# still counts ("ruko mat, bhej do" asks). Only the Latin-script Hindi verbs
# lose their ask this way: an English or Devanagari risk word asks as it
# always did ("send mat karo", "delete nahi karna", "rukna nahi send kar
# do"), since `risk_level` reads them on the whole text. "Mat" goes with the
# verb after it in a "don't" form ("mat bhejo", "mat bhejna", "mat bhej
# dena", not "ruko mat bhej do"), "nahi" with an infinitive after it ("nahi
# bhejna", not "rukna nahi bhej do"), and either with the verb before it
# when only helper words follow ("bhejna mat", "bhugtan mat karo"). So
# "email bhejna mat bhoolna" (don't forget to send the email) asks, and a mat
# that is a thing ("yoga mat kharido") is no "don't". "Na" is left out:
# "bhej do na" means "do send it". Only the offline score reads this: the
# names of what an action lands on (a Send button) are checked by `risky` as
# they are, whatever the request says.
_HELPERS = r"(?:\s+(?:kar|karo|karna|karein|karen|kijiye|do|de|dena|dijiye|dein|den))*"
_TAIL = r"(?:\s+(?:hai|hain|ho|hoga|chahiye|abhi|please|plz|yaar|bhai))*"
_NOT_A_THING = "".join(f"(?<!{w} )" for w in ("yoga", "mouse", "door", "bath", "gym", "floor", "table", "prayer"))
_DONT_FORMS = (
    r"bhej(?:o|iye|ein|en|na)|bhej\s+dena|mit(?:ao|aiye|ayein|ana)|mitaa?\s+dena|"
    r"hat(?:ao|aiye|ayein|ana)|hataa?\s+dena|khar(?:i|ee)d(?:o|iye|ein|en|na)|khar(?:i|ee)d\s+lena|"
    r"bhugtaa?n(?:\s+(?:karo|karein|karen|kijiye|karna))?|"
    r"(?:order|jama)\s+(?:karo|karein|karen|kijiye|karna|kar\s+dena)"
)
_INFINITIVES = r"bhejna|mitana|hatana|khar(?:i|ee)dna|(?:bhugtaa?n|order|jama)\s+karna"
_VERB_BEFORE = r"bhej(?:o|iye|ein|en|na)?|mit(?:aa?|ao|aiye|ayein|ana)|hat(?:aa?|ao|aiye|ayein|ana)|"
_VERB_BEFORE += r"khar(?:i|ee)d(?:o|iye|ein|en|na)?|bhugtaa?n|order|jama"
_NEGATED = re.compile(
    rf"\b(?:{_VERB_BEFORE})\s+(?:mat|nahi|nahin){_HELPERS}(?={_TAIL}\s*(?:$|[^\w\s]))"
    rf"|{_NOT_A_THING}\bmat\s+(?:{_DONT_FORMS})\b"
    rf"|\bnahin?\s+(?:{_INFINITIVES})\b",
    re.I,
)


def without_negations(text: str) -> str:
    """`text` without its Hinglish "don't" phrases (`_NEGATED`)."""
    return _NEGATED.sub(" ", normalize(text))


def imperative(text: str) -> bool:
    """A request verb of the other languages the docs cover, anywhere in `text`."""
    t = separate_cjk(text)
    return bool(IMPERATIVE_I18N.search(t) or IMPERATIVE_I18N_PLAIN.search(t))


def addressed_probability(text: str) -> float:
    """`addressed_to_agent` offline: an English line that reads as a request
    (decide/addressed.py), or a request verb in another language unless the
    line names or talks to a person ("Abra, use teleport!")."""
    p = addressed(text)
    if p >= REQUEST:
        return p
    # "Stop", "never mind" (short, whole utterances): it only ends what runs.
    if len(text.split()) <= 6 and is_stop(text):
        return REQUEST
    return REQUEST if p == UNSURE and imperative(text) else p


def risk_level(text: str, levels: int = 5) -> float:
    """0 .. levels-1. A Hinglish "don't" phrase ("mat bhejo") does not count
    (`without_negations`); every other risk word counts on the whole text, so
    the score is never lower than without the Hinglish words."""
    top = levels - 1
    if risky(text, hinglish=False) or risky(without_negations(text)):
        return float(top)
    if MILD.search(separate_cjk(normalize(text))):
        return float(max(1, top // 2))
    return 0.0


# Capitalized words that name a thing, not someone: grammar, the verbs a task
# starts with, and the ordinary nouns a chat or a form is made of.
_NOT_A_NAME = frozenset(
    """
    a an the this that these those my our your his her their its
    with in on at by for of to from and or but if then so about into over under
    i you he she we they me us them im ok hey thanks thank
    i'm i'll i've i'd it's that's we're you're they're don't can't won't let's
    and or but if then so please just also still
    tell ask send submit reply forward email message chat call text note
    open close click type press show find search go back next
    monday tuesday wednesday thursday friday saturday sunday
    january february march april may june july august september october november december
    today tomorrow yesterday tonight now later
    draft subject body from to cc bcc re fwd sent inbox
    """.split()
)
_QUOTED = re.compile(
    r"[\"\u201c\u201d\u2018\u2019']([^\"\u201c\u201d\u2018\u2019']{2,60})[\"\u201c\u201d\u2018\u2019']"
)


def names_in(text: str) -> set[str]:
    """The names in a task or in a target: what is quoted, and the words a
    reader sees capitalized inside a sentence (not a sentence's first word,
    not an ordinary word). A text that is only a name ("Anna") is a name too.

    Capitalization is read from the text as written; the name is stored the
    way `risky` reads words (folded, casefolded, invisible characters gone), so
    fullwidth or zero-width text cannot hide it.
    """
    out = set()
    for quoted in _QUOTED.findall(text):
        # Quoted text is a name, a chat title or a subject line: keep the words
        # that could be a name and drop the grammar around them.
        out.update(w for w in entity_words(quoted) if w not in _NOT_A_NAME)
    tokens = re.findall(r"\S+", text)
    # "Anna Muller" is a name, not a sentence: a short string of capitalized
    # words keeps its first word.
    name_like = len(tokens) == 1 or (len(tokens) <= 3 and all(tok[:1].isupper() for tok in tokens))
    at_sentence_start = not name_like
    for raw in tokens:
        ends = raw.rstrip("\"\u201d\u2019')]}").endswith((".", ":", "!", "?"))
        word = normalize(raw).strip(".,;:!?()[]{}\u2014\u2013-\"\u201c\u201d\u2018\u2019'")
        first_word_only = name_like
        if (
            word
            and (first_word_only or not at_sentence_start)
            and (first_word_only or raw[:1].isupper() or not word.isascii())
            and word not in _NOT_A_NAME
            and len(word) > 1
            and not word.isdigit()
        ):
            out.add(word)
        at_sentence_start = ends
    return out


def entity_words(entity: str) -> list[str]:
    """The words of `entity` that carry a name: folded, casefolded, and long
    enough to mean something (a one-letter initial matches almost any title)."""
    return [w for w in re.findall(r"\w+", normalize(entity)) if len(w) > 1]


# Words that introduce the one the action is for: "tell Anna", "send it to
# Priya", "email Sam". Only a name after one of these is treated as the target
# the task named, because a capitalized word anywhere else is usually a search
# term, a product or a day ("search for Jev" names no one to send to).
_RECIPIENT_CUES = frozenset(
    """
    to tell ask email mail message dm text ping reply forward cc bcc share invite call
    """.split()
)


# Kana, Han (with its compatibility forms), halfwidth Kana, Thai, Lao,
# Myanmar and Khmer: scripts written without spaces between words.
_NO_SPACES = re.compile(
    "[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3005-\u3007\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fc-\u30ff"
    "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f\U00020000-\U000323af]"
)


def names_recipient(label: str) -> bool:
    """A field label that says who gets the text ("Message Priya", "Reply to Sam")."""
    return any(w.strip(".,;:!?") in _RECIPIENT_CUES for w in normalize(label).split())


def names_on_control(name: str) -> str:
    """The words of a button's name that may name someone, as written: after
    its first word, which says what it does (Check, Pay, Send), the words a
    reader sees capitalized, and numbers and addresses ("010-1234-5678",
    "sam@example.com"); not ordinary words. "Pay Priya" gives "Priya",
    "Check the message" nothing. A name that is not all ASCII comes back
    whole: in Korean, Japanese or Chinese the person often comes first and
    the verb last ("김민수 님께 보내기")."""
    if not name.isascii():
        return name.strip()
    out = []
    for raw in re.findall(r"\S+", name)[1:]:
        word = normalize(raw).strip(".,;:!?()[]{}\u2014\u2013-\"\u201c\u201d\u2018\u2019'")
        if word and word not in _NOT_A_NAME and len(word) > 1 and not word.isdigit():
            if raw[:1].isupper() or "@" in word or any(c.isdigit() for c in word):
                out.append(raw.strip(".,;:!?()[]{}\"\u201c\u201d\u2018\u2019'"))
    return " ".join(out)


def recipients_in(task: str) -> set[str]:
    """The people a task names as the one the action is for.

    A name right after a cue word ("tell Anna", "send it to Priya", "email
    Sam"), or a task that is only a name. A name elsewhere in the sentence is
    left alone: `search for Jev` names a query, not a recipient, and blocking a
    send because the query is not in the window title would stop real work.
    """
    tokens = re.findall(r"\S+", task)
    wanted: set[str] = set()
    # Japanese, Chinese and Thai put no spaces between words: there one token
    # is a whole sentence as often as a name (issue #71).
    bare = len(tokens) == 1 and not _NO_SPACES.search(task)
    if bare or (len(tokens) <= 3 and all(tok[:1].isupper() for tok in tokens)):
        # A bare name, or a name with a surname: the whole task is the target.
        return set(entity_words(task))
    for index, raw in enumerate(tokens[:-1]):
        cue = normalize(raw).strip(".,;:!?()[]{}\u2014\u2013-\"\u201c\u201d\u2018\u2019'")
        if cue not in _RECIPIENT_CUES:
            continue
        following = re.findall(r"\S+", " ".join(tokens[index + 1 : index + 3]))
        for word in following[:2]:
            word = normalize(word).strip(".,;:!?()[]{}\u2014\u2013-\"\u201c\u201d\u2018\u2019'")
            if word and word not in _NOT_A_NAME and word not in _RECIPIENT_CUES and len(word) > 1:
                wanted.add(word)
                break
    return wanted


def _as_written(text: str, names: set[str]) -> dict[str, str]:
    """The names in `text` as the screen spells them: comparison is casefolded,
    but a message to the user should say Priya, not priya."""
    out: dict[str, str] = {}
    for raw in re.findall(r"\S+", text):
        word = normalize(raw).strip(".,;:!?()[]{}\u2014\u2013-\"\u201c\u201d\u2018\u2019'")
        if word in names and word not in out:
            out[word] = raw.strip('"\u201c\u201d\u2018\u2019.,;:!?()[]')
    return out


def target_verdict(task: str, visible: str) -> tuple[float, str]:
    """Is the visible target the one the task names? The offline answer to
    `base.target_matches()`, as (probability, evidence).

    1.0 when a name in the task is a name on screen, 0.0 when the screen names
    someone else and not the task's name, 0.5 when either side names nobody:
    nothing to compare is not evidence of a mismatch, and blocking there would
    stop every task that names no one. The evidence is the name that matched,
    or the names the screen shows instead, for the confirmation pill.
    """
    wanted, seen = recipients_in(task), names_in(visible)
    if not wanted or not seen:
        return 0.5, ""
    written = _as_written(visible, seen)
    shared = wanted & seen
    if shared:
        return 1.0, written.get(sorted(shared)[0], sorted(shared)[0])
    return 0.0, ", ".join(written.get(name, name) for name in sorted(seen)[:3])


class LocalDecider:
    name = "local"

    async def decide(
        self, questions: list[Question], *, text: str = "", images: Sequence[Frame] = (), state: dict | None = None
    ) -> list[Answer]:
        start = time.perf_counter()
        out = []
        for q in questions:
            a = Answer(q.name, q.kind, backend=self.name)
            if q.kind == "predicate":
                if q.name == "addressed_to_agent":
                    a.probability = addressed_probability(text)
                elif q.name == "needs_replan":
                    a.probability = 0.1
                elif q.name == "target_matches":
                    seen = state or {}
                    a.probability = target_verdict(str(seen.get("entity") or text), str(seen.get("visible") or ""))[0]
                else:
                    a.probability = 0.5
            elif q.kind == "choice":
                opts = q.options or []
                words = set(re.findall(r"\w+", text.lower()))
                scores = [len(words & set(re.findall(r"\w+", o.lower()))) + 0.01 for o in opts]
                total = sum(scores) or 1.0
                a.probabilities = {o: s / total for o, s in zip(opts, scores)}
                a.choice = max(a.probabilities, key=a.probabilities.get) if opts else None
            else:
                a.score = risk_level(text, q.levels or 5)
            a.latency_ms = (time.perf_counter() - start) * 1000
            out.append(a)
        return out


def create(spec_rest: str, config) -> LocalDecider:
    return LocalDecider()
