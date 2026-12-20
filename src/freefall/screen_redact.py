"""Labels for private values in the accessibility text a model gets (off by default).

With `redact_screen = "on"`, private values in the element table are
replaced by labels such as `[EMAIL_1]` before the planner prompt and the
decider's app state are built:

- EMAIL, CARD (Luhn), IBAN (mod 97) and KEY shapes, in any language.
- PHONE: international (+CC, E.164), US ((202) 555-0143), Japanese (090,
  03, +81) and Korean (010, 02, 031, +82) numbers. Numbers that could be
  anything else (0312345678, 2025550143) only after a phone cue.
- POSTAL: 〒100-0001 always; 1000001, Korean 06236 and US 94105(-1234) only
  after 郵便番号, 우편번호, zip or postal code.
- DOB: dates (1999年1月2日, 1999/01/02, 01/02/1999, January 2, 1999, 平成11年1月2日)
  after 生年月日, 생년월일, date of birth, DOB or born.
- ID: Korean registration numbers (900101-1234567, any check digit, since
  numbers issued from 2020 have none; 13 digits in one run only after
  주민/외국인/등록번호), US SSNs (123-45-6789 outside the unused ranges; 9
  digits in one run after SSN), My Number (12 digits after マイナンバー or
  個人番号, or 4-4-4 with a valid check digit), Korean driving licences
  (11-23-456789-01) and, after their cue, licence, passport (여권, パスポート,
  passport), student (学籍番号, 학번, student ID) and business numbers (사업자).
- ACCOUNT: 7 to 16 digits after 口座, 銀行, 계좌, 은행 or account number,
  never an amount (1234567円, ₩1234567).
- ADDRESS: Japanese and Korean street addresses without a label: a
  prefecture (東京都, 大阪府 ...) or Korean province or city (서울특별시, 경기도,
  서울 ...), then a municipality (市区町村, 시군구), then a house number (1-2-3,
  一丁目2番3号, 10번지, 테헤란로 152). Without a prefecture only with 丁目. A
  prefecture or city alone, or one with no number after it, is not one.
- KNOWN: the user's own names, addresses and numbers, given as salted
  hashes (known_values.py); never typed back.

A cue is in the 24 characters before the value or anywhere in the element's
other text (a field labelled 生年月日 holds only the date). The label map
stays in this process. When the planner writes `type "[EMAIL_1]"`, the value
is put back just before the line goes to the executor, so the model can
enter an address it never read; IDs, accounts, cards, IBANs and keys never.

Only text is covered. The screenshot still shows every value. Names (other
than known_values), addresses in other countries' forms, one-time codes and
free text are not detected (a name is otherwise only caught as a field by its
label: personal_fields), and neither is a
key with no known prefix and too few digits to look random (the AWS secret
key shape). What the user says or types in the task is sent as is. This
reduces what leaves the computer; it does not guarantee anything.
"""

from __future__ import annotations

import re
from dataclasses import replace

from . import redact as _keys
from .commands import Command, quote
from .elements import TEXT_KEYS, ElementTable
from .known_values import KnownValues

# What `type "[X_1]"` may put back without the user: contact details. An ID
# or account number, card number, IBAN or key typed on the model's say-so is
# how a page that fooled the model would move one, so those are always refused.
RESTORABLE = ("EMAIL", "PHONE", "POSTAL", "DOB")
LABEL = re.compile(r"\[(EMAIL|PHONE|POSTAL|DOB|ID|ACCOUNT|CARD|IBAN|KEY|ADDRESS|KNOWN)_(\d+)\]")

_EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+\-]*@[A-Za-z0-9][A-Za-z0-9\-]*(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_CARD = re.compile(r"(?<![\w.\-])\d(?:[ \-]?\d){12,18}(?![\w\-]|\.\d)")
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?(?![A-Za-z0-9])")
_IBAN_LEN = {"AT": 20, "BE": 16, "CH": 21, "DE": 22, "DK": 18, "ES": 24, "FI": 18, "FR": 27, "GB": 22, "IE": 22, "IT": 27,
             "LU": 20, "NL": 18, "NO": 15, "PL": 28, "PT": 25, "SE": 24}  # fmt: skip
_IBAN_COUNTRIES = frozenset(
    "AD AE AL AT AZ BA BE BG BH BR BY CH CR CY CZ DE DK DO EE EG ES FI FO FR GB GE GI GL GR GT HR HU IE IL IQ IS IT JO "
    "KW KZ LB LC LI LT LU LV MC MD ME MK MR MT MU NL NO PK PL PS PT QA RO RS SA SC SE SI SK SM ST SV TL TN TR UA VA VG XK".split()
)
_PHONE = re.compile(
    r"(?<![\w.,/#\-])(?:\+\d{1,3}[ .\-]?)?(?:\(\d{2,4}\)[ .\-]?)?\d{1,4}(?:[ .\-]\d{2,4}){1,5}(?![\w\-]|[.,]\d)"
)
_DATE = re.compile(r"^\d{4}[.\-]\d{2}[.\-]\d{2}$|^\d{2}[.\-]\d{2}[.\-]\d{4}$")
_PHONE_WORD = re.compile(r"\b(?:tel|phone|mobile|cell|call|fax|whatsapp|dial)\b[^\n]{0,24}$", re.I)
# Japanese, Korean and English cues for the forms a job application asks for.
# \b does not work next to CJK text, so these are plain substrings.
_PHONE_CUE = re.compile(r"電話|携帯|連絡先|TEL|Tel|ＴＥＬ|전화|휴대폰|핸드폰|연락처")
_POSTAL_CUE = re.compile(r"郵便番号|〒|우편번호|(?i:zip(?! ?(?:file|archive))|postal|postcode|post code)")
_BIRTH_CUE = re.compile(r"生年月日|誕生日|생년월일|생일|출생|(?i:date of birth|birth ?date|birthday|\bdob\b|\bborn\b)")
_RRN_CUE = re.compile(r"주민|외국인|등록번호")
_SSN_CUE = re.compile(r"(?i:\bssn\b|social security)")
_MYNUMBER_CUE = re.compile(r"マイナンバー|個人番号|(?i:my ?number)")
_LICENSE_CUE = re.compile(r"운전면허|면허번호|運転免許|免許証|(?i:driver'?s? ?licen[cs]e|licen[cs]e (?:no|number|#))")
# Passport, student and Korean business numbers: letters and digits after a cue.
_DOC_CUE = re.compile(r"여권|学籍番号|학번|사업자|パスポート|旅券|(?i:passport|student (?:id|no|number))")
_ACCOUNT_CUE = re.compile(r"계좌|은행|口座|銀行|(?i:account (?:no|number|#)|bank account)")
# Every word some cue above needs, lower case: a text (with its context)
# holding none of them skips the detectors that need a cue. A plain list of
# words is much faster to search than the cues themselves.
_ANY_CUE = re.compile("|".join(map(re.escape, (
    "電話", "携帯", "連絡先", "tel", "ｔｅｌ", "전화", "휴대폰", "핸드폰", "연락처", "phone", "mobile", "cell", "call", "fax",
    "whatsapp", "dial", "郵便番号", "〒", "우편번호", "zip", "postal", "postcode", "post code", "生年月日", "誕生日",
    "생년월일", "생일", "출생", "birth", "dob", "born", "ssn", "social security", "운전면허", "면허번호", "運転免許", "免許証",
    "driver", "licen", "여권", "学籍番号", "학번", "사업자", "パスポート", "旅券", "passport", "student", "계좌", "은행", "口座",
    "銀行", "account",
))))  # fmt: skip
_DASH = r"[\-－‐]"
# 〒100-0001 always; 100-0001 or 1000001 only after a postal cue.
_POSTAL_MARK = re.compile(rf"(?<=〒)\s?\d{{3}}{_DASH}?\d{{4}}(?!\d)")
_POSTAL = re.compile(rf"(?<![\d\-])\d{{3}}{_DASH}?\d{{4}}(?![\d\-])")
# Mobile 090/080/070/060/050 with or without dashes; landlines 0X-XXXX-XXXX
# and +81 forms. Landlines without dashes count only after a phone cue.
_JP_PHONE = re.compile(
    rf"(?<![\w+\-])(?:\+81[ \-]?(?:\(0\))?\d{{1,4}}|0\d{{1,4}})(?:{_DASH}|[ ()（）])?\d{{1,4}}(?:{_DASH}| )?\d{{4}}(?![\w\-])"
)
_JP_MOBILE = re.compile(r"^0[5-9]0")
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
# A date: 1999/01/02, 1999-1-2, 1999年1月2日, 1999년 1월 2일, 平成11年1月2日, H11.1.2,
# 01/02/1999 (either order), January 2, 1999, 2 Jan 1999.
_BIRTH_DATE = re.compile(
    r"(?<!\d)(?:\d{4}\s?[年년/.\-]\s?\d{1,2}\s?[月월/.\-]\s?\d{1,2}(?:\s?[日일])?"
    r"|(?:昭和|平成|令和|[SHR])\s?\d{1,2}\s?[年.]\s?\d{1,2}\s?[月.]\s?\d{1,2}(?:\s?日)?"
    r"|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4}"
    rf"|(?i:\b{_MONTH}\s\d{{1,2}}(?:st|nd|rd|th)?,?\s\d{{4}}|\d{{1,2}}(?:st|nd|rd|th)?\s{_MONTH},?\s\d{{4}}))(?!\d)"
)
# Korean resident or foreigner registration number: YYMMDD-SNNNNNN (S is
# 1-8), also with a space, no separator or the last six digits starred.
_RRN = re.compile(
    rf"(?<![\d\-])\d{{2}}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(\s?{_DASH}\s?|\s)?[1-8](?:\d{{6}}|\*{{6}})(?![\d*])"
)
# US social security number. No area 000, 666 or 9xx, group 00, serial 0000.
_SSN = re.compile(r"(?<![\d\-])(?!000|666|9\d\d)\d{3}([\- ]?)(?!00)\d{2}\1(?!0000)\d{4}(?![\d\-])")
# Japanese My Number: 12 digits, as 4-4-4 or in one run.
_MYNUMBER = re.compile(r"(?<![\d\-])(?<!\d )\d{4}([ \-]?)\d{4}\1\d{4}(?![\d\-]| \d)")
# Korean driving licence 11-22-333333-44 (region 11-28); 12 digits after a cue.
_LICENSE = re.compile(r"(?<![\d\-])\d{2}(-?)\d{2}\1\d{6}\1\d{2}(?![\d\-])")
_KR_LICENSE = re.compile(r"^(?:1[1-9]|2[0-8])-")
_DOC_NO = re.compile(r"(?<![A-Za-z0-9\-])(?=[A-Za-z0-9\-]*\d{4})[A-Z0-9][A-Z0-9\-]{4,17}(?![A-Za-z0-9\-])")
_ACCOUNT = re.compile(r"(?<![\w\-.,¥$€₩£])\d[\d\-]{5,22}\d(?![\w\-]|[.,]\d|\s?(?:円|원|ドル|달러|(?i:yen|won)\b))")
# Korean phones: mobile 010/011/016-019, Seoul 02, regions 0XX, 070.
_KR_PHONE = re.compile(
    rf"(?<![\w+\-])(?:\+82[ \-]?(?:\(0\))?|0)(1[016-9]|2|[3-6][1-5]|70)(?:{_DASH}|[ )])?\d{{3,4}}(?:{_DASH}| )?\d{{4}}(?![\w\-])"
)
# +CC and 7 to 14 digits in one run (E.164): always a phone number.
_E164 = re.compile(r"(?<![\w+])\+[1-9]\d{7,14}(?!\w)")
# 10 or 11 digits in one run: a phone number only after a phone cue.
_BARE_PHONE = re.compile(r"(?<![\w+\-.,])\d{10,11}(?![\w\-]|[.,]\d)")
# 12345 or 12345-6789 (Korean postal code, US ZIP): only after a postal cue.
_POSTAL5 = re.compile(r"(?<![\d\-])\d{5}(?:-\d{4})?(?![\d\-])")

# Street addresses without a label. A prefecture or province alone (東京都,
# 서울) is not one: a municipality and a house number must follow.
_JP_PREF = (
    "北海道|東京都|京都府|大阪府|(?:青森|岩手|宮城|秋田|山形|福島|茨城|栃木|群馬|埼玉|千葉|神奈川|新潟|富山|石川|福井|山梨|長野"
    "|岐阜|静岡|愛知|三重|滋賀|兵庫|奈良|和歌山|鳥取|島根|岡山|広島|山口|徳島|香川|愛媛|高知|福岡|佐賀|長崎|熊本|大分|宮崎"
    "|鹿児島|沖縄)県"
)
_JP_NUM = r"[0-9０-９]+|[一二三四五六七八九十]+"
_JP_DASH = r"[\-－‐−ー―]"
# 東京都千代田区千代田1-1, 大阪府大阪市北区梅田一丁目2番3号, 神奈川県横浜市中区山下町 10番地.
# 北海道札幌市中央区北1条西2丁目. Without a prefecture only with 丁目: 港区六本木六丁目10-1.
_JP_ADDRESS = re.compile(
    rf"(?:(?:{_JP_PREF})\s?[^\s\d０-９、。,，()（）「」]{{1,12}}?[市区町村郡]"
    rf"|[一-龥ヶケ]{{1,6}}[市区町村郡](?=[^\s\d０-９、。,，]{{0,12}}?(?:{_JP_NUM})丁目))"
    rf"(?:[^\s\d０-９、。,，()（）「」]|[0-9０-９]+条){{0,16}}?\s?"
    rf"(?:{_JP_NUM})(?:丁目|番地?|号|{_JP_DASH}(?=[0-9０-９]))"
    rf"(?:\s?(?:{_JP_NUM})(?:丁目|番地?|号|{_JP_DASH}(?=[0-9０-９]))?)*"
)
_KR_SIDO = (
    "서울특별시|서울시|서울|부산광역시|부산시|부산|대구광역시|대구시|대구|인천광역시|인천시|인천|광주광역시|광주시|광주"
    "|대전광역시|대전시|대전|울산광역시|울산시|울산|세종특별자치시|세종시|세종|경기도|경기|강원특별자치도|강원도|강원"
    "|충청북도|충북|충청남도|충남|전북특별자치도|전라북도|전북|전라남도|전남|경상북도|경북|경상남도|경남|제주특별자치도|제주도|제주"
)
# 서울특별시 강남구 테헤란로 152, 경기도 성남시 분당구 정자동 178-1, 부산 해운대구 우동 1408번지.
_KR_ADDRESS = re.compile(
    rf"(?<![가-힣])(?:{_KR_SIDO})\s?(?:[가-힣]{{1,6}}[시군구]\s?){{1,2}}"
    r"(?:[가-힣0-9]{0,10}[가-힣](?:동|읍|면|리|가|로|길)(?:\s?\d{1,3}(?:번?길|가))?\s?){1,3}"
    r"(?:산\s?)?\d{1,5}(?:-\d{1,5})?(?:번지|번)?(?![\d\-])"
)
_JP_ANCHOR = re.compile(r"[都道府県]|丁目")
_HANGUL = re.compile(r"[가-힣]")


def _cue(cue: re.Pattern[str], text: str, start: int, context: str, near: int = 24) -> bool:
    """`cue` in the `near` characters before `start`, or anywhere in `context`
    (the element's other text: a field labelled 生年月日 holds only the date)."""
    return bool(cue.search(text[max(0, start - near) : start]) or (context and cue.search(context)))


def _kr_phone(text: str, m: re.Match[str], context: str) -> bool:
    s = m.group(0)
    digits = re.sub(r"\D", "", s)
    if s.startswith("+82"):
        return 10 <= len(digits) <= 12
    if not 9 <= len(digits) <= 11 or _DATE.match(s):
        return False
    if m.group(1)[0] == "1" and len(digits) >= 10:
        return True  # mobile, with or without dashes
    return bool(re.search(rf"{_DASH}|[ )]", s)) or _cue(_PHONE_CUE, text, m.start(), context)


def _jp_phone(text: str, m: re.Match[str], context: str) -> bool:
    s = m.group(0)
    digits = re.sub(r"\D", "", s)
    if s.startswith("+81"):
        return 10 <= len(digits) <= 13
    if not 10 <= len(digits) <= 11 or _DATE.match(s):
        return False
    if len(digits) == 11 and _JP_MOBILE.match(digits):
        return True
    return _cue(_PHONE_CUE, text, m.start(), context) or bool(re.search(_DASH, s))


# Key prefixes redact._PATTERNS does not list yet (open PR #261 adds most of
# them there; then this list can shrink). Every pattern in redact._PATTERNS
# is used as well, so a shape added for logs is covered here too.
_MORE_KEYS = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|whsec_[A-Za-z0-9]{16,}"
    r"|glpat-[A-Za-z0-9_\-]{16,}|[rs]k_(?:live|test)_[A-Za-z0-9]{16,})"
)


def luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total, alt = total + d, not alt
    return total % 10 == 0


def mynumber_ok(digits: str) -> bool:
    """Check digit of a Japanese My Number (個人番号)."""
    body = [int(d) for d in reversed(digits[:11])]
    r = sum(p * (n + 1 if n <= 6 else n - 5) for n, p in enumerate(body, 1)) % 11
    return int(digits[11]) == (0 if r <= 1 else 11 - r)


def iban_ok(compact: str) -> bool:
    """ISO 13616 mod-97 check."""
    s = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in s)) % 97 == 1


def _phone(text: str, m: re.Match[str]) -> bool:
    s = m.group(0)
    digits = re.sub(r"\D", "", s)
    if not 7 <= len(digits) <= 15 or _DATE.match(s):
        return False
    parts = re.split(r"[ .\-]", s)
    if "." in s and len(parts) == 4 and all(p.isdigit() and int(p) < 256 for p in parts):
        return False  # an IP address
    if s.startswith("+") or "(" in s:
        return True
    if re.search(r"\d{3}[ .\-]\d{4}$", s) and len(digits) in (7, 10, 11):
        return True
    return bool(_PHONE_WORD.search(text[max(0, m.start() - 32) : m.start()]))


def _iban_end(m: re.Match[str]) -> int | None:
    """Where the IBAN that starts at `m` ends, or None when it is not one."""
    run = m.group(0)
    country = run[:2]
    if country not in _IBAN_COUNTRIES:
        return None
    want = _IBAN_LEN.get(country)
    compact, end = "", 0
    for i, ch in enumerate(run):
        if ch != " ":
            compact += ch
            end = i + 1
            if want and len(compact) == want:
                break
    if not 15 <= len(compact) <= 34 or (want and len(compact) < want):
        return None
    # A wrong checksum is still covered: a typo'd or test IBAN reads as one.
    return m.start() + end if iban_ok(compact) or sum(c.isdigit() for c in compact) >= 8 else None


def find(text: str, context: str = "", known: KnownValues | None = None) -> list[tuple[str, int, int]]:
    """(kind, start, end) of each private value in `text`, left to right,
    never overlapping. The first detector to claim a span keeps it.
    `context`: other text of the same element, for cues such as 生年月日.
    `known`: the user's own values as salted hashes (known_values.py)."""
    hits: list[tuple[str, int, int]] = []

    def add(kind: str, start: int, end: int) -> None:
        if start < end and not any(start < e and s < end for _, s, e in hits):
            hits.append((kind, start, end))

    for m in _EMAIL.finditer(text):
        add("EMAIL", m.start(), m.end())
    for pattern, _ in _keys._PATTERNS:
        for m in pattern.finditer(text):
            # A pattern with a group keeps its first group (`Bearer `, `?key=`)
            # and scrubs the rest: only the rest is the value.
            start = m.end(1) if pattern.groups else m.start()
            while start < m.end() and text[start].isspace():
                start += 1
            add("KEY", start, m.end())
    for m in _MORE_KEYS.finditer(text):
        add("KEY", m.start(), m.end())
    for m in _IBAN.finditer(text):
        if (end := _iban_end(m)) is not None:
            add("IBAN", m.start(), end)
    # A registration number before cards: 13 digits can pass the Luhn check.
    for m in _RRN.finditer(text):
        # No check digit test: numbers issued since October 2020 have none.
        # 13 digits in one run (an order number?) count only after a cue.
        if m.group(1) or "*" in m.group(0) or _cue(_RRN_CUE, text, m.start(), context):
            add("ID", m.start(), m.end())
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and luhn(digits):
            add("CARD", m.start(), m.end())
    for m in _keys._KEYISH_RUN.finditer(text):
        if _keys._scrub_keyish(m) != m.group(0):
            add("KEY", m.start(), m.end())
    # Gate 1 runs this on every text of the screen: skip what cannot match.
    # Every value below has 3 digits or more (H1.1.1), most of them 7.
    digits = sum(c.isdigit() for c in text)
    cued = digits >= 3 and bool(_ANY_CUE.search(f"{text}\n{context}".lower()))
    if digits >= 7:
        # Identity numbers before phones and dates: 123-45-6789 is not a phone.
        for m in _SSN.finditer(text):
            if m.group(1) == "-" or _cue(_SSN_CUE, text, m.start(), context):
                add("ID", m.start(), m.end())
        for m in _MYNUMBER.finditer(text):
            if _cue(_MYNUMBER_CUE, text, m.start(), context) or (
                m.group(1) and mynumber_ok(re.sub(r"\D", "", m.group(0)))
            ):
                add("ID", m.start(), m.end())
        for m in _LICENSE.finditer(text):
            if _KR_LICENSE.match(m.group(0)) or _cue(_LICENSE_CUE, text, m.start(), context):
                add("ID", m.start(), m.end())
    if cued and digits >= 4:
        for m in _DOC_NO.finditer(text):
            if not _DATE.match(m.group(0)) and (
                _cue(_DOC_CUE, text, m.start(), context) or _cue(_LICENSE_CUE, text, m.start(), context)
            ):
                add("ID", m.start(), m.end())
    if digits >= 7:
        for m in _POSTAL_MARK.finditer(text):
            add("POSTAL", m.start() + (m.group(0)[:1].isspace()), m.end())
    if cued:
        for m in _POSTAL.finditer(text):
            if _cue(_POSTAL_CUE, text, m.start(), context, near=12):
                add("POSTAL", m.start(), m.end())
        for m in _POSTAL5.finditer(text):
            if _cue(_POSTAL_CUE, text, m.start(), context, near=12):
                add("POSTAL", m.start(), m.end())
        for m in _BIRTH_DATE.finditer(text):
            if _cue(_BIRTH_CUE, text, m.start(), context):
                add("DOB", m.start(), m.end())
    if digits >= 7:
        for m in _E164.finditer(text):
            add("PHONE", m.start(), m.end())
        for m in _JP_PHONE.finditer(text):
            if _jp_phone(text, m, context):
                add("PHONE", m.start(), m.end())
        for m in _KR_PHONE.finditer(text):
            if _kr_phone(text, m, context):
                add("PHONE", m.start(), m.end())
        for m in _PHONE.finditer(text):
            if _phone(text, m):
                add("PHONE", m.start(), m.end())
    if cued and digits >= 7:
        for m in _BARE_PHONE.finditer(text):
            if _cue(_PHONE_CUE, text, m.start(), context) or _PHONE_WORD.search(
                text[max(0, m.start() - 32) : m.start()]
            ):
                add("PHONE", m.start(), m.end())
        # Bank accounts last: a phone number next to 銀行 stays a phone number.
        for m in _ACCOUNT.finditer(text):
            if 7 <= sum(c.isdigit() for c in m.group(0)) <= 16 and not _DATE.match(m.group(0)):
                if _cue(_ACCOUNT_CUE, text, m.start(), context):
                    add("ACCOUNT", m.start(), m.end())
    if _JP_ANCHOR.search(text):
        for m in _JP_ADDRESS.finditer(text):
            add("ADDRESS", m.start(), m.end())
    if _HANGUL.search(text):
        for m in _KR_ADDRESS.finditer(text):
            add("ADDRESS", m.start(), m.end())
    if known:
        for start, end in known.find(text):
            add("KNOWN", start, end)
    return sorted(hits, key=lambda h: h[1])


def _same(kind: str, value: str) -> str:
    """What makes two readings the same value: digits for a card or phone
    ("4242 4242 ..." is "4242-4242-..."), no spaces and no case for an IBAN or
    an email. A near match is another value (jan@ is not jon@)."""
    if kind in ("CARD", "PHONE", "POSTAL", "DOB", "ACCOUNT"):
        return kind + ":" + re.sub(r"\D", "", value)
    if kind == "ID":
        return kind + ":" + re.sub(r"[\s\-－‐]", "", value).upper()
    if kind in ("IBAN", "EMAIL"):
        return kind + ":" + re.sub(r"\s", "", value).casefold()
    return kind + ":" + value


class Vault:
    """value <-> label for one run, in memory only. One label per value,
    whichever text it was read from and in whatever order: the planner, the
    decider and a later turn must all see the same value as the same label."""

    def __init__(self) -> None:
        self._labels: dict[str, str] = {}
        self._values: dict[str, str] = {}
        self._counts: dict[str, int] = {}

    def label(self, kind: str, value: str) -> str:
        key = _same(kind, value)
        if (got := self._labels.get(key)) is None:
            self._counts[kind] = n = self._counts.get(kind, 0) + 1
            got = self._labels[key] = f"[{kind}_{n}]"
            self._values[got] = value
        return got

    def value(self, label: str) -> str | None:
        return self._values.get(label)

    def __len__(self) -> int:
        return len(self._values)


class ScreenRedactor:
    def __init__(self, known: KnownValues | None = None) -> None:
        self.vault = Vault()
        self.known = known

    def text(self, text: str, context: str = "") -> str:
        """`text` with each private value replaced by its label."""
        out, at = [], 0
        for kind, start, end in find(text, context, self.known):
            out += [text[at:start], self.vault.label(kind, text[start:end])]
            at = end
        return "".join(out) + text[at:]

    def table(self, table: ElementTable) -> ElementTable:
        """A copy of `table` with labels in every text field. The whole text is
        redacted before the prompt's 60 character cut, so no half of a value is
        left at the end of a line. `table` itself is unchanged: the safety gate
        and the client keep the real one."""

        def context(el: dict, key: str) -> str:
            return " ".join(el[k] for k in TEXT_KEYS if k != key and isinstance(el.get(k), str))

        covered = {
            n: {**el, **{k: self.text(el[k], context(el, k)) for k in TEXT_KEYS if isinstance(el.get(k), str)}}
            for n, el in table.elements.items()
        }
        return replace(table, elements=covered)

    def hint(self) -> str | None:
        """A line for the planner once any value has a label."""
        if not len(self.vault):
            return None
        return (
            "Private values in the element list are replaced by labels such as [EMAIL_1]. To enter an email, "
            'phone number, postal code or date of birth, write its label: type "[EMAIL_1]". Addresses, the '
            "user's own names and values ([KNOWN_1]), ID numbers, account numbers, card numbers, IBANs and keys "
            "cannot be entered this way: ask the user."
        )

    def restore(self, cmd: Command) -> tuple[Command, str | None]:
        """`cmd` with labels in typed text replaced by their values, for the
        executor only. (cmd, error) when a label is unknown or may not be typed."""
        text = cmd.args.get("text")
        if cmd.verb not in ("type", "el_type") or not isinstance(text, str):
            return cmd, None
        labels = {m.group(0): m.group(1) for m in LABEL.finditer(text)}
        if not labels:
            return cmd, None
        for label, kind in labels.items():
            if self.vault.value(label) is None:
                return cmd, f"{label} is not a value from this screen"
            if kind not in RESTORABLE:
                return cmd, f"{label} may not be typed by the agent: ask the user to enter it"
        raw = cmd.raw
        for label in labels:
            value = self.vault.value(label) or ""
            text = text.replace(label, value)
            raw = raw.replace(label, quote(value)[1:-1])
        return replace(cmd, args={**cmd.args, "text": text}, raw=raw), None


def make(mode: str, known: KnownValues | None = None) -> ScreenRedactor | None:
    """The redactor for `redact_screen`: None when off."""
    return ScreenRedactor(known) if mode == "on" else None
