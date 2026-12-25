"""Checks that ask whether a person is there (issue #73).

A page that asks "I am not a robot", for pictures with a bridge, for a code sent
to a phone, says "too many requests", or checks the browser by itself is found
by its words (English, Japanese, Korean) in the element table. While one is on
screen, lines that act on the page do not run: no press, no typing, no reload,
no retry. The planner is told to tell the person and stop; a task that ends on a
question then has the code `human_check`. "browser" is a page that goes on by
itself, so the planner is told to wait instead. Nothing here solves, avoids or
gets around such a check.

Only phrases count, never a single word: "the robot club", "Choose the picture"
and "Loading" are no check. A typed value is not read (it is the user's text);
a check box that is already checked is a check that was done.
"""

from __future__ import annotations

import re

from ..commands import MUTATING, Command
from ..elements import TEXT_KEYS, ElementTable

# Text roles whose value is what the page says, not what someone typed.
_TEXT_ROLES = {"AXStaticText", "AXHeading", "text", "label"}
_CHECKED = {"1", "true", "on", "checked"}
# Lines that change nothing on the page; scrolling to read the check is fine.
_FREE = {"scroll"}
KINDS = {
    "browser": re.compile(
        r"checking (?:your browser|the browser|if the site connection is secure)|verifying you are human"
        r"|ブラウザを(?:確認|チェック)して|브라우저를 확인하(?:고 있|는 중)",
        re.I,
    ),
    "robot": re.compile(
        r"\bi(?:'|’| a)m not a robot|\b(?:re|h)?captcha\b|verify (?:that )?you(?:'re| are) (?:a )?human"
        r"|are you (?:a )?human|human verification|prove you(?:'re| are) (?:a )?human"
        r"|ロボットではありません|ロボットでないことを|画像認証|로봇이 아닙니다|로봇이 아님|자동\s?입력\s?방지|보안\s?문자",
        re.I,
    ),
    "pictures": re.compile(
        r"select all (?:the )?(?:images|pictures|squares|tiles) with|click (?:on )?(?:all|each) (?:the )?(?:images|pictures)"
        r"|(?:画像|写真)をすべて選択|すべての(?:画像|写真)を選択|(?:이미지|사진)(?:을|를) 모두 선택|모든 (?:이미지|사진)(?:을|를)? 선택",
        re.I,
    ),
    "code": re.compile(
        r"one-time (?:code|password|passcode)|ワンタイム(?:パスワード|コード)|(?:確認|認証)コードを(?:送信|お送り)"
        r"|일회용\s?(?:비밀번호|코드)|인증\s?번호(?:를|가)?\s?(?:발송|전송|보냈)",
        re.I,
    ),
    "limit": re.compile(
        r"too many requests|unusual traffic|rate limit|リクエストが多すぎ|アクセスが集中|요청이 너무 많|비정상적인 (?:트래픽|접근)",
        re.I,
    ),
}
REASON = "the page asks for a check that a person is there"
TELL = (
    "{line} was not run: the page asks for a check that a person is there. Do not press, type into, reload or "
    'retry it, and do not try to get around it. Tell the user with say "..." what the page asks, and stop; '
    "after they have done it, the task can go on."
)
WAIT = (
    "{line} was not run: the page is checking the browser by itself. Do not press or reload anything: write "
    "wait 3000 and look again."
)


def find(table: ElementTable | None) -> str | None:
    """The kind of check for a person on this screen (a key of KINDS), or None."""
    if table is None:
        return None
    texts = []
    for el in table.elements.values():
        role = el.get("role")
        if role in ("AXCheckBox", "checkbox") and str(el.get("value", "")).lower() in _CHECKED:
            continue  # checked: that check was done
        for key in TEXT_KEYS:
            if key == "value" and role not in _TEXT_ROLES:
                continue
            if isinstance(text := el.get(key), str):
                texts.append(text)
    text = " \n".join(texts)
    return next((kind for kind, words in KINDS.items() if words.search(text)), None)


def refusal(cmd: Command, kind: str | None) -> str:
    """Why `cmd` must not run while a check of `kind` is on screen, or ""."""
    if kind is None or cmd.verb not in MUTATING or cmd.verb in _FREE:
        return ""
    return (WAIT if kind == "browser" else TELL).format(line=cmd.as_written)
