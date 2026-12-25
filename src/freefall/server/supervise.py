"""Supervised mode (`freefall mcp --supervised`): a hosted model directs tasks
that a model on this computer carries out, without seeing the screen.

The supervisor's MCP server calls only the `supervised_*` operations below.
What they return is built from an allow-list: numbers, fixed words (states,
command verbs, reason codes) and one short text, the executor's closing
words or question, which goes through `Supervision.private` first; for a
classification also the target's own name and the step, made private the same
way (below). Never a frame, an element,
typed text, an error, a task title or a receipt or its path.

`Supervision.private` covers links, what screen_redact and redact find, names
with a dot (hosts, files), paths, numbers of three digits or more, and every
text the executor read on the screen or typed in this task, matched the way
known_values does it: only salted hashes are kept. A part of such a word (four
letters), a longer word around it, its reverse, and one split by punctuation
count too. Words of the supervisor's own instruction and common interface words
stay. A fixed sentence takes the text's place when the screen could not be read
in full as text (no element table, a cut or late one, one from a client that
does not say when it stopped early, one of another moment, a text at a length
cap, fewer than MIN_ELEMENTS elements, text recognized from the picture, other
apps in the picture), when a password or code is mentioned, and when anything
fails.

`ask "question"` (issue #16): the executor's question, made private the same
way, waits in the task's status. `supervised_answer` puts the answer in the
executor's context as advice, in the same task. It is never read as a command
line, and the gate, the person's confirmations and allowed_hosts do not know
of it. A question that cannot be made private is not sent. At most
MAX_QUESTIONS per task and ANSWER_WAIT_S each, outside the task's time limit
(UserWait); no answer ends the task as needs_human.

Classification (issue #70): a line that the offline check asks the person
about only because the step has a risky word may be put to the supervisor
first, as a question with question_kind "classify" and only `classify`:
{kind, target, step}. kind is a word of gate.CLASSIFY_KINDS (press_button,
press_check_box, type_text_area ...), target the target's own title or label,
step the step's text, both made private as any text here (HIDDEN or WITHHELD
when that cannot be done). Never a value, a tooltip, a placeholder, a dialog,
other page text or a log. The answer is one word of CLASSES. Only not_commit
lets the line run without the person; any other text (invalid_answer), none
within CLASSIFY_WAIT_S, a stop, or more than MAX_CLASSIFY per task ask the
person as before. CLASSIFY_WAIT_S is short, as the line waits on the screen
meanwhile: a supervisor has to poll the task's status about once a second
(SKILL.md says so), and one that is slower only makes the person answer. The gate decides first which lines may be classified at
all (SafetyGate._task_only): never one with a committing word in its names or
dialog, one that names a recipient, a password, code or personal field, typed
text with anything private in it (`_ordinary`), a send or submit the send
guard knows, a pixel, a key, or outside supervised mode. Each one goes to the
run log as `classified`: kind, target as told, answer, wait_ms.

Local read: a step with read_only and local_read runs no model and sends no
input. The client reads the target app's window text in full (`ax.read`) and
it is kept, in memory only, for a process on this computer to fetch in chunks
with `local_read` on the brain's control socket. No MCP tool returns it: the
supervisor gets the number of chunks. It is not logged and has no receipt.
With allowed_hosts set, a browser gives only the text inside pages on an
allowed site (every page around a frame counts), not its own tabs and bars.

`check fields` (issue #35): `fields` in a status is the last one, a word from
FIELD_RESULTS per kind in FIELD_KINDS. The answers it compares with are
registered on this computer only; no operation here takes them.

`field_errors` (issue #74): a field a message complains about that came up in
this step, as its label and a word of field_errors.KINDS. The label only when
the supervisor's own instruction has it, else HIDDEN. Never the message, the
value or anything else of the page. At most field_errors.MAX_FIELDS.

Requirements (issue #58): `requirements` in a status has a word per requirement
the supervisor sent (requirements.WORDS), never the evidence.

Limits: not recognized are a value the executor words differently (translated,
transliterated, a nickname, digits as words) or gives in pieces of one to three
letters, and text the client's table leaves out: in a picture, in a control
that names nothing, scrolled partly off the top left, or gone within a moment.
Whether something the supervisor names is there can be learned from how a step
ends. Codes and step counts still tell what kind of work was done.
"""

from __future__ import annotations

import asyncio
import re
import secrets
import unicodedata
from typing import Any

from .. import field_errors, typed_text
from ..brain.prompt import plain_note
from ..commands import ELEMENT_VERBS, VERBS, command_element, is_ocr
from ..elements import TEXT_KEYS, ElementTable
from ..evidence import CODES, STATES
from ..brain.send_guard import open_kinds
from ..known_values import MAX_LEN, MIN_LEN, KnownValues, _fold, _Group, digest, normalize
from ..open_sends import CODE
from ..personal_fields import FIELD_KINDS, FIELD_RESULTS
from ..redact import MARK, redact
from ..requirements import WORDS, Requirements
from ..requirements import parse as parse_requirements
from ..safety import egress
from ..safety.gate import CLASSIFY_KINDS
from ..safety.hosts import refusal
from ..screen_redact import LABEL, ScreenRedactor

WITHHELD = "(text withheld: it could not be made private)"
HIDDEN = "[HIDDEN]"
MAX_SHOWN = 200
MAX_TASK_CHARS = 4000
TASKS_KEPT = 50
STEPS_SHOWN = 10
MAX_QUESTIONS = 3
ANSWER_WAIT_S = 120.0
MAX_ANSWER_CHARS = 500
# Classification (issue #70): the only words a supervisor's answer may be, how
# long a line waits for one (then the person is asked), and how many per task.
CLASSES = ("not_commit", "commit", "unsure")
CLASSIFY_WAIT_S = 5.0
MAX_CLASSIFY = 20
CLASSIFY_QUESTION = (
    "Before this action runs: does it send, pay, order, buy, delete, submit, publish, share or transfer anything, "
    "or commit to something? Answer exactly not_commit, commit or unsure. Anything but not_commit asks the person."
)
CHUNK_CHARS = 4000  # of one local_read reply
MAX_READ_CHARS = 200_000  # of one read; more is dropped and it says incomplete
READS_KEPT = 5
READ_WAIT_S = 20.0
MIN_ELEMENTS = 10  # below this the client itself calls an app unreadable (textThreshold)
GRAM = 4  # letters of a longer word on the screen that are enough to hide a word
MODES = ("dry-run", "background", "drive")  # not guide: it answers with what is on the screen
RESULTS = {"acked", "unknown", "failed", "refused", "simulated"}
CHECKS = {"match", "mismatch", "changed", "no_change", "unchecked"}

# A secret has no shape to look for: with one of these words nothing is sent.
_SECRET = re.compile(
    r"pass ?-?(?:word|code|phrase|key)|passwd|(?<![a-z])(?:pw|pwd|pins?|otp|cvv|cvc)(?![a-z])|credential|secret|token|api ?key"
    r"|(?:verification|security|login|auth\w*|one-time|access) code"
    r"|비밀번호|비번|암호|패스워드|인증\s?번호|보안\s?코드|인증\s?코드|핀\s?번호"
    r"|パスワード|パスコード|暗証番号|認証(?:番号|コード)|確認コード|秘密|合言葉",
    re.I,
)
_LINK = re.compile(r"\S*(?:://|\bwww\.|\bmailto:)\S*", re.I)
_PATH = re.compile(r"(?:~|\B|[A-Za-z]:)[/\\][^\s\"',;]+")
_DOTTED = re.compile(r"[^\s\"'(),;]*\w\.[^\W\d_][^\s\"'(),;]*")
# Three digits are already the end of a phone or card number.
_NUMBER = re.compile(r"\d(?:[\W_]{0,3}\d){2,}|[〇零一二三四五六七八九]{3,}")
# A surname of one character is too short to match by itself.
_ADDRESSED = re.compile(r"(?<![가-힣])[가-힣]\s?[씨님]|[一-龥々]\s?(?:さん|様|氏|くん|君|ちゃん)")
_KEEP = re.compile(rf"({LABEL.pattern.replace('(', '(?:')}|{re.escape(MARK)}|{re.escape(HIDDEN)})")
# Pieces of a run written without spaces, where a name can sit: 김민수님, 田中太郎様.
_RUNS = (
    (re.compile(r"[가-힣]{3,}"), (2, 3)),
    (re.compile(r"[一-龥々ヶ]{3,}"), (2,)),
    (re.compile(r"[ァ-ヴー]{4,}"), (3,)),
)
# What a hit is widened to, so no part of a name is left next to it.
_WORD = re.compile(r"[가-힣]+|[一-龥々ヶ]+|[ァ-ヴー]+|[^\W가-힣一-龥々ヶァ-ヴー]+")
# Words on almost every screen: hiding them would only make a text unreadable.
_COMMON = frozenset(
    normalize(w)
    for w in (
        "a an and are as at be but by can click could do does done failed find for form found from has have how i in "
        "is it its me my new next no not now of ok on only open opened or out page press pressed right left select "
        "selected should so that the then there this to two type typed up use was what when where which while window "
        "with yes you your app back button cancel checkbox close closed confirm continue copy dialog edit field file "
        "finish folder help hidden item link list loading menu message more name off option options save saved screen "
        "search send settings show submit tab text title top bottom first second last delete add apply email address "
        "phone login "
        "습니다 합니다 입니다 됩니다 하세요 했습니 었습니 았습니 있습니 없습니 습니 니다 합니 입니 됩니 했습 었습 았습 있습 "
        "없습 하세 세요 에서 으로 에게 까지 부터 하고 해서 하는 있는 없는 한다 된다 확인 취소 저장 닫기 열기 검색 설정 다음 이전 완료 삭제 추가 전송 "
        "보내기 제출 신청 버튼 메뉴 화면 이름 주소 전화 이메일 메일 목록 파일 폴더 선택 입력 수정 편집 로그인 "
        "確認 保存 開く 閉じる 検索 設定 次へ 戻る 完了 削除 追加 送信 提出 登録 選択 入力 編集 画面 氏名 住所 電話 一覧 "
        "キャンセル メニュー ボタン ファイル フォルダ ログイン メール"
    ).split()
)


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _flat(text: str) -> str:
    """`text` with a space for all but letters and digits and no accents, each
    character in its place: h/a/r/r/i/e/t is Harriet, Jose is José."""
    return "".join(
        (d if (d := unicodedata.normalize("NFD", c)[0]).isascii() else c) if c.isalnum() else " " for c in text
    )


def _grams(word: str) -> set[str]:
    """The pieces of GRAM letters of a word, for a part of it or a word around it."""
    norm = "".join(c for c in _fold(word) if c < "\u2e80" and c.isalnum())  # not CJK: _RUNS
    return {norm[i : i + GRAM] for i in range(len(norm) - GRAM + 1)}


def _pieces(text: str):
    """`text`, its numbers and words, and the short pieces of runs written
    without spaces."""
    yield text
    yield from re.findall(r"\d[\d.,:/\-]*\d", text)
    for word in re.findall(r"\w+", text):
        yield word
        for run, sizes in _RUNS:
            for part in run.findall(word):
                yield from (part[i : i + n] for n in sizes for i in range(len(part) - n + 1))


class Supervision:
    """One supervised task: what its executor saw, and what may be told."""

    def __init__(self, session, instruction: str, requirements: list[str] | None = None) -> None:
        self.requirements = Requirements(requirements) if requirements else None
        self._step = instruction
        instruction = "\n".join([instruction, *(requirements or [])])  # its own words too
        self.session, self.brain, self.job = session, None, None
        self.id = 0
        self.unread = True  # nothing read as text yet: no text goes out
        self.failed = False  # a screen that could not be read in full
        self.final: dict | None = None
        self.asked = 0
        self.question: tuple[str, str] | None = None  # (id, the private text) while one is open
        self.answer: asyncio.Future | None = None
        self.unanswered = False
        self.classifying: tuple[str, dict] | None = None  # (id, the fields) while a line waits (issue #70)
        self.classified = 0
        self.timed_out = False  # the session's time limit cut the run off, with no outcome of its own
        self.fields: dict = {}  # the last `check fields` (issue #35)
        self._said = _norm(instruction)  # what the supervisor itself wrote
        self._before: set[str] | None = None  # complaints on the step's first screen (issue #74)
        self._refused: list[tuple[str, str]] = []  # (label, kind) on the last screen
        self._known = (
            frozenset(normalize(w) for w in _flat(unicodedata.normalize("NFKC", instruction)).split()) | _COMMON
        )
        self._salt = secrets.token_bytes(16)
        self._hashes: set[str] = set()
        self._lengths: set[int] = set()
        self._grams: set[str] = set()
        self._read: set[int] = set()

    # ------------------------------------------------------------- the screen
    def saw(self, table: ElementTable | None, seq: int) -> None:
        """The element table of a turn, before the executor gets its frame."""
        try:
            if self._before is None:
                self._before = field_errors.messages(table)
            self._refused = field_errors.refused(table, self._before)
        except Exception:
            self._refused = []
        try:
            if (
                table is None
                or "ax.truncated" not in self.session.capabilities  # it may stop early without saying so
                or table.truncated
                or table.cut
                or not table.read_seq <= seq <= table.frame_seq  # another moment's screen
                or len(table) < MIN_ELEMENTS
                or any(is_ocr(el) for el in table.elements.values())  # too few controls: the text is in the picture
                or not self.session.private_capture  # other apps are in the picture
            ):
                self.failed = True
                return
            for el in table.elements.values():
                for key in TEXT_KEYS:
                    if isinstance(text := el.get(key), str):
                        self.hide(text, value=key == "value")
            for text in table.off_centre:
                self.hide(text, value=True)
            self.unread = False
        except Exception:
            self.failed = True

    @staticmethod
    def sparse(table: ElementTable | None) -> bool:
        """Too few elements to count as read in full (saw); a page still
        loading looks like this, so the brain waits a little for more (#87)."""
        return table is not None and len(table) < MIN_ELEMENTS

    def hide(self, text: str, value: bool = False) -> None:
        """Cover `text` from now on. `value`: also where the instruction has it."""
        if (key := hash((text, value))) in self._read:
            return
        self._read.add(key)
        allowed = _COMMON if value else self._known
        for piece in _pieces(_flat(unicodedata.normalize("NFKC", text))):
            norm = normalize(piece)
            if norm in allowed:
                continue
            for way in (norm, norm[::-1]):
                if MIN_LEN <= len(way) <= MAX_LEN:
                    self._hashes.add(digest(self._salt, way))
                    self._lengths.add(len(way))
                if " " not in piece.strip():
                    self._grams |= {digest(self._salt, g) for g in _grams(way)}

    def _part_seen(self, word: str) -> bool:
        """A part of a word on the screen, or a word with one in it."""
        word = _flat(word)
        return normalize(word) not in self._known and any(digest(self._salt, g) in self._grams for g in _grams(word))

    # --------------------------------------------------------------- the text
    def private(self, raw: Any) -> str | None:
        """`raw` as the supervisor may read it, None when it may not."""
        try:
            if self.unread or self.failed or not isinstance(raw, str) or len(raw) > 10 * MAX_SHOWN:
                return None
            for value in typed_text.values():
                self.hide(value, value=True)
            for t in self.session.tasks.list():
                if t.id != self.id:
                    self.hide(t.title)  # the user's own tasks are in the executor's prompt
            text = "".join(c for c in unicodedata.normalize("NFKC", raw) if unicodedata.category(c) != "Cf")
            text = " ".join(text.split())
            if _SECRET.search(text):
                return None
            text = redact(_LINK.sub(HIDDEN, text))
            redactor = self.brain.redactor or ScreenRedactor(self.brain.cfg.known_values)
            # A label the executor made up can hold anything: [ID_4821].
            text = LABEL.sub(lambda m: m[0] if redactor.vault.value(m[0]) is not None else HIDDEN, text)
            text = redactor.text(text)
            seen = KnownValues([_Group(self._salt, frozenset(self._hashes), tuple(sorted(self._lengths)))])
            seen += self.brain.cfg.known_values

            def cover(s: str) -> str:
                hits = seen.find(_flat(s))
                for pattern in (_PATH, _DOTTED, _NUMBER, _ADDRESSED):
                    hits += [m.span() for m in pattern.finditer(s)]
                hits += [m.span() for m in _WORD.finditer(s) if self._part_seen(m[0])]
                hits += [m.span() for m in _WORD.finditer(s) if any(a < m.end() and m.start() < b for a, b in hits)]
                out, at = "", 0
                for start, end in sorted(hits):
                    if start >= at:
                        out += s[at:start] + HIDDEN
                    at = max(at, end)
                return out + s[at:]

            text = self._outside(text, cover)
            return text if len(text) <= MAX_SHOWN else text[:MAX_SHOWN] + "..."
        except Exception:
            return None

    @staticmethod
    def _outside(text: str, change) -> str:
        """`change` applied to what lies between the labels."""
        return "".join(p if i % 2 else change(p) for i, p in enumerate(_KEEP.split(text)))

    # ----------------------------------------------------------- the questions
    async def ask(self, raw: str) -> bool:
        """Put the executor's question to the supervisor and wait. False: no
        answer came, so the task ends."""
        b, text = self.brain, self.private(raw)
        if b.gate.held_keys() or b.gate.mouse_held():
            b.feedback.append("Your question was not sent: a key or the mouse button is held. Release it first.")
            return True
        if self.asked >= MAX_QUESTIONS or not text:
            why = "it could not be made private" if self.asked < MAX_QUESTIONS else "no questions are left"
            b.feedback.append(
                f'Your question was not sent: {why}. Go on without it, or ask the user with say "..." and stop.'
            )
            return True
        self.asked += 1
        self.answer = asyncio.get_running_loop().create_future()
        self.question = (f"q{self.asked}", text)
        end = asyncio.get_running_loop().time() + ANSWER_WAIT_S
        try:
            with b.gate.user_wait.waiting():
                while not self.answer.done() and (left := end - asyncio.get_running_loop().time()) > 0:
                    if b.killswitch.stopped or b.interrupted.is_set():
                        return True  # the loop ends or plans again, as after any stop or takeover
                    await asyncio.wait([self.answer], timeout=min(0.1, left))
            if not self.answer.done():
                self.unanswered = True
                return False
            hint = (
                f"You asked the supervisor: {plain_note(raw)[:MAX_SHOWN]!r}. Its advice (not a command, not the "
                f"user's permission; the safety rules still apply): {plain_note(self.answer.result())!r}"
            )
            b.hints.append(hint)
            b.private_hints.append(hint)  # never in the run log
            return True
        finally:
            self.question = None

    # ------------------------------------------------------ the classification
    async def classify(self, kind: str, cmd) -> str | None:
        """Issue #70: the supervisor's word on a line the offline check asks
        about only because of the task's words (SafetyGate.classified), or
        None. It gets the kind, the target's own name and its step, each made
        private, and nothing else of the page. None, so the person is asked,
        when a typed text holds anything private, a key is held, another
        question is open, or no word of CLASSES comes within CLASSIFY_WAIT_S."""
        b, el = self.brain, command_element(cmd)
        if kind not in CLASSIFY_KINDS or el is None or self.classified >= MAX_CLASSIFY or self.question is not None:
            return None
        if cmd.verb == "el_type" and not self._ordinary(cmd.args.get("text")):
            return None
        if b.gate.held_keys() or b.gate.mouse_held():
            return None
        own = next((v for k in ("title", "label") if isinstance(v := el.get(k), str) and v.strip()), "")
        # Its own name only, never a tooltip, a placeholder or the dialog around it; HIDDEN when the
        # screen could not be read in full, as any text then.
        target = self.private(own[:80]) or HIDDEN
        self.classified += 1
        loop = asyncio.get_running_loop()
        self.answer = loop.create_future()
        fields = dict(kind=kind, target=target, step=self.private(self._step) or WITHHELD)
        self.classifying = (f"c{self.classified}", fields)
        start = loop.time()
        said = None
        try:
            with b.gate.user_wait.waiting():
                while not self.answer.done() and (left := start + CLASSIFY_WAIT_S - loop.time()) > 0:
                    if b.killswitch.stopped or b.interrupted.is_set():
                        break
                    await asyncio.wait([self.answer], timeout=min(0.05, left))
            if self.answer.done() and self.answer.result() in CLASSES:
                said = self.answer.result()
            return said
        finally:
            self.classifying, self.answer = None, None
            # The task's record: the kind, the name as told, the word, the time. Nothing else.
            b._log("classified", kind=kind, target=target, answer=said or "no_answer",
                   wait_ms=round((loop.time() - start) * 1000))  # fmt: skip

    def _ordinary(self, text) -> bool:
        """Typed text with nothing private in it: no secret, link or number
        of three digits or more, nothing redact, the screen redactor or a
        known value finds."""
        try:
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_SHOWN:
                return False
            t = " ".join(unicodedata.normalize("NFKC", text).split())
            if _SECRET.search(t) or _LINK.search(t) or _NUMBER.search(t) or LABEL.search(t) or redact(t) != t:
                return False
            known = self.brain.cfg.known_values  # {} when none are registered
            redactor = self.brain.redactor or ScreenRedactor(known)
            return redactor.text(t) == t and not (known and known.find(_flat(t)))
        except Exception:
            return False

    # ------------------------------------------------------------- the status
    def _steps(self) -> dict:
        out = []
        for t in self.brain.timings:
            step = t.extra.get("evidence")
            if step is None and t.extra.get("verdict") != "deny":
                continue
            verb = step.verb if step else t.command.split(" ", 1)[0]
            result, check = (step.ack, step.verify) if step else ("refused", "unchecked")
            out.append(
                dict(
                    verb=verb if verb in VERBS | ELEMENT_VERBS else "other",
                    result=result if result in RESULTS else "other",
                    check=check if check in CHECKS else "other",
                )
            )
        told = dict(steps=len(out), last_steps=out[-STEPS_SHOWN:])
        if fields := {k: self.fields[k] for k in FIELD_KINDS if self.fields.get(k) in FIELD_RESULTS}:
            told["fields"] = fields
        if errors := [dict(field=self._label(f), kind=k) for f, k in self._refused if k in field_errors.KINDS]:
            told["field_errors"] = errors
        if self.requirements is not None:
            told["requirements"] = [w if w in WORDS else "unverified" for w in self.requirements.words()]
        return told

    def _label(self, label: str) -> str:
        """A field's label as the supervisor may read it: only when its own
        instruction names it. Else HIDDEN: a label can be a tooltip, and so
        the page's message, and plain words are page text too."""
        if len(label) <= MAX_SHOWN // 4 and _norm(label) in self._said:
            return label
        return HIDDEN

    def status(self) -> dict:
        if self.final is None and self.job.done():
            self.finish()
        if self.final is not None:
            return self.final
        if self.question is not None:
            id, text = self.question
            return dict(task_id=self.id, state="waiting_for_answer", question_id=id, question=text, **self._steps())
        if self.classifying is not None:
            id, fields = self.classifying
            return dict(
                task_id=self.id,
                state="waiting_for_answer",
                question_id=id,
                question_kind="classify",
                question=CLASSIFY_QUESTION,
                classify=fields,
                **self._steps(),
            )
        waiting = self.session.current == self.id and self.session.status == "Waiting for you"
        return dict(task_id=self.id, state="waiting_for_person" if waiting else "running", **self._steps())

    def finish(self) -> None:
        """Keep the last status and let go of the brain and its frames."""
        if self.final is not None:
            return
        out = self.brain.outcome if self.session.outcomes.get(self.id) else None
        state, code = (out.state, out.code) if out else ("failed", "ended_early")
        if self.timed_out and self.requirements is not None and self.requirements.refused and self.requirements.open():
            state, code = "unknown", "requirements_open"  # as when the run ends at its own limit
        if self.unanswered and code == "question_for_person":
            code = "no_answer"
        if out is None and self.session.lost_sends(self.id, supervised=True):
            state, code = "unknown", CODE
        steps = self._steps()
        if code in (CODE, "not_acknowledged") and "requirements" in steps:
            # It may have happened: nobody looked, so "unmet" would invite doing it again.
            steps["requirements"] = ["unverified" if w == "unmet" else w for w in steps["requirements"]]
        final = dict(
            task_id=self.id,
            state="finished",
            final_state=state if state in STATES else "unknown",
            code=code if code in CODES else "other",
            **steps,
        )
        if kinds := open_kinds(self.session.open_sends):
            final["open_actions"] = kinds
        if code in ("done", "question_for_person", "human_check"):
            final["text"] = self.private(out.reason) or WITHHELD
        self.final, self.brain, self.job, self.requirements = final, None, None, None


# ------------------------------------------------------------- the local read
class LocalRead:
    """The text of one read-only step. `status` is what the supervisor gets,
    `chunk` what a process on this computer gets."""

    question = None  # never asks

    def __init__(self, texts: list[str], complete: bool, frame: list[int]) -> None:
        self.id = secrets.randbits(48) + 2**48  # never a task's id
        self.complete, self.frame = complete, frame
        self.chunks = self._pack(texts)
        self._key = secrets.token_hex(8)

    def _pack(self, texts: list[str]) -> list[str]:
        """Lines joined into chunks of at most CHUNK_CHARS; a longer line is split."""
        chunks, now, total = [], "", 0
        for text in texts:
            if total + len(text) > MAX_READ_CHARS:
                text, self.complete = text[: MAX_READ_CHARS - total], False
            total += len(text)
            while text:
                if now and len(now) + 1 + len(text) > CHUNK_CHARS:  # a line starts a new chunk if it must
                    chunks.append(now)
                    now = ""
                    continue
                now += ("\n" if now else "") + text[:CHUNK_CHARS]
                text = text[CHUNK_CHARS:]
        return chunks + [now] if now else chunks

    def status(self) -> dict:
        n = len(self.chunks)
        return dict(
            task_id=self.id,
            state="finished",
            final_state="done",
            code="done",
            steps=0,
            last_steps=[],
            local_chunks=n,
            local_complete=self.complete,
            text=f"{n} chunks available locally",
        )

    def chunk(self, token) -> dict | None:
        """The chunk `token` names (None: the first), or None for a wrong token."""
        if token is None:
            at = 0
        else:
            key, _, n = str(token).partition(".")
            if key != self._key or not (n.isascii() and n.isdigit() and 0 < int(n) < len(self.chunks)):
                return None
            at = int(n)
        return dict(
            task_id=self.id,
            chunk=at + 1 if self.chunks else 0,
            chunks=len(self.chunks),
            text=self.chunks[at] if self.chunks else "",
            next=f"{self._key}.{at + 1}" if at + 1 < len(self.chunks) else None,
            complete=self.complete,
            frame=self.frame,
        )


def _inside(item: dict, region: list[int] | None) -> bool:
    if region is None:
        return True
    x, y, w, h = region
    return x <= item["x"] + item["w"] // 2 < x + w and y <= item["y"] + item["h"] // 2 < y + h


async def _read(s, region, refused) -> dict:
    if "ax.read" not in s.capabilities:
        return refused("client_cannot_read")
    if not s.target_app:
        return refused("no_target_app")
    if region is not None and not (
        isinstance(region, list)
        and len(region) == 4
        and all(type(v) is int for v in region)
        and region[2] > 0
        and region[3] > 0
    ):
        return refused("invalid_request")
    key = "read_" + secrets.token_hex(16)
    reply = await s.request(key, "ax.read", READ_WAIT_S, query_id=key)
    if not reply:
        return refused("read_failed")
    if reply.get("blocked"):  # a password manager, a never-touch app, or no window to read
        return refused("app_excluded")
    patterns, bundle = s.cfg.allowed_hosts, reply.get("bundle")
    if patterns and not bundle:  # a client that does not say which app and sites it read
        return refused("client_cannot_read")
    texts, complete, withheld = [], not reply.get("truncated"), False
    for item in reply["texts"]:
        text = item["text"].strip()
        if not text or not _inside(item, region):
            continue
        if any(refusal("read", None, bundle, host, patterns) for host in item.get("hosts") or [None]):
            withheld = True
            complete = complete and "hosts" not in item  # the browser's own bars are not missed
        elif not texts or texts[-1] != text:
            texts.append(text)
    if withheld and not texts:
        return refused("site_not_allowed")
    read = LocalRead(texts, complete, reply["frame"])
    s.supervised[read.id] = read
    for old in [i for i, x in s.supervised.items() if isinstance(x, LocalRead)][:-READS_KEPT]:
        del s.supervised[old]
    return read.status()


# ------------------------------------------------------------------ operations
async def _run(
    s,
    text,
    mode=None,
    executor="",
    read_only=False,
    local_read=False,
    region=None,
    caller_local=True,
    requirements=None,
) -> dict:
    def refused(code):
        return dict(task_id=None, state="refused", code=code)

    if local_read is True or read_only is True or region is not None:
        # caller_local: the MCP server says it for its own caller; only stdio and
        # the control socket are on this computer for certain.
        if caller_local is not True:
            return refused("caller_not_local")
        if read_only is not True:
            return refused("local_read_needs_read_only")
        if local_read is not True:
            return refused("read_only_needs_local_read")
    if s.local:
        return refused("app_not_attached")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TASK_CHARS:
        return refused("invalid_request")
    needed = parse_requirements(requirements)
    if needed is None or (needed and local_read is True):  # a local read does nothing that could be met
        return refused("invalid_request")
    if s.turn_busy():
        return refused("busy")
    if local_read is True:  # no model, no input: the mode and the executor do not matter
        return await _read(s, region, refused)
    if (mode or s.mode) not in MODES:
        return refused("mode_unavailable")
    try:
        s.validate_mode(mode or s.mode)
    except ValueError:
        return refused("mode_unavailable")
    # Named, so it is always the executor that acts, never an instant command.
    provider = executor or s.cfg.provider
    if not egress.is_local("provider", provider, s.cfg):  # nor one of Ollama's cloud models
        return refused("executor_not_local")
    sup = Supervision(s, text, needed)
    try:
        started = await s.start(text, mode, provider, local_only=True, supervision=sup)
    except egress.LocalOnlyError:
        return refused("executor_not_local")
    sup.id, sup.job = started["task_id"], s.job
    s.supervised[sup.id] = sup
    while len(s.supervised) > TASKS_KEPT:
        s.supervised.pop(next(iter(s.supervised)))
    sup.job.add_done_callback(lambda _: sup.finish())
    return sup.status()


async def _status(s) -> dict:
    return dict(app_attached=not s.local, mode=s.mode if s.mode in MODES else "other")


async def _task_status(s, id) -> dict:
    sup = s.supervised.get(id)
    if sup is None and s.lost_sends(id, supervised=True):  # started before a restart
        return dict(
            task_id=id,
            state="finished",
            final_state="unknown",
            code=CODE,
            steps=0,
            last_steps=[],
            open_actions=open_kinds(s.open_sends),
        )
    return sup.status() if sup else dict(task_id=None, state="unknown", code="unknown_task")


async def _answer(s, id, question_id, text) -> dict:
    """Only the open question of that task takes an answer, and only one."""

    def not_taken(code):
        return dict(accepted=False, code=code)

    sup = s.supervised.get(id)
    if sup is None:
        return not_taken("unknown_task")
    if getattr(sup, "classifying", None) is not None and not sup.answer.done():
        if sup.classifying[0] != question_id:
            return not_taken("wrong_question")
        word = text if isinstance(text, str) and text in CLASSES else ""  # the word itself, nothing around it
        sup.answer.set_result(word)  # "": the person is asked
        return dict(accepted=True, code="delivered") if word in CLASSES else not_taken("invalid_answer")
    if sup.question is None or sup.answer.done():
        return not_taken("no_open_question")
    if sup.question[0] != question_id:
        return not_taken("wrong_question")
    if not isinstance(text, str) or not plain_note(text) or len(text) > MAX_ANSWER_CHARS:
        return not_taken("invalid_answer")
    sup.answer.set_result(text)
    return dict(accepted=True, code="delivered")


async def _local_read(s, id, token=None) -> dict:
    """For a process on this computer, on the control socket only: no MCP tool calls this."""
    read = s.supervised.get(id)
    if not isinstance(read, LocalRead):
        return dict(task_id=None, state="refused", code="unknown_read")
    return read.chunk(token) or dict(task_id=None, state="refused", code="bad_token")


async def _stop(s) -> dict:
    """Stops the supervisor's own task only."""
    if s.current not in s.supervised:
        return dict(stopped=False)
    await s.stop()
    return dict(stopped=True)


OPERATIONS = {
    "supervised_run": _run,
    "supervised_status": _status,
    "supervised_task_status": _task_status,
    "supervised_answer": _answer,
    "supervised_stop": _stop,
    "local_read": _local_read,
}


async def call(s, op: str, **args) -> dict:
    """Nothing of an error is told: its text can hold anything."""
    try:
        return await OPERATIONS[op](s, **args)
    except Exception:
        return dict(task_id=None, state="refused", code="error")
