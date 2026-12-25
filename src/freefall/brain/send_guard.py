"""An action whose result is unknown is never sent again by itself (issue #59).

One guard per brain. It writes a record (open_sends.py) right before a
consequential line leaves the brain and settles it when the app answers. While
a record is open:

- The run of the same request starts with a look at the screen (`look`). It
  shows that it happened: the record is settled and the run goes on. It cannot
  tell: the record stays.
- A line that would do it again asks the person first, even with confirmations
  off. Yes lets it through, no stops the run as `unknown` / `may_have_sent`.
- In supervised mode the supervisor comes first: the first time, the step ends
  as `unknown` / `may_have_sent` without a question, so it can have the screen
  checked. After that a repeat asks the person. Nothing the supervisor says
  (an answer, a step in other words) settles a record: every supervised send
  or submit counts as a repeat of an open supervised one.

A record that cannot be written means that a crash could repeat the send, so
the person is asked before it goes out without one. The guard only turns an
allow into a question or a no, never the other way.
"""

from __future__ import annotations

import re
import time
from typing import TYPE_CHECKING, Any

from ..commands import Command
from ..decide.base import Question
from ..decide.commits import commits
from ..evidence import consequential
from ..open_sends import KINDS, OpenSend, OpenSends
from ..requirements import judge
from ..safety.gate import Verdict

if TYPE_CHECKING:
    from .loop import Brain

SHOWN_THRESHOLD = 0.8  # as sure as an early done
BLOCKED = "not sent again: an earlier try may already have done it"
NOT_SAVED = "not sent: it could not be noted on disk first"
DID = {"send": "sent it", "submit": "submitted it", "return": "submitted it", "open": "opened it"}
# A list of what was sent, not a button that sends ("Sent", "전송한 메일").
PAST = re.compile(
    r"(?:\bsent|\bhistory|履歴|一覧|내역|목록|(?:전송|제출|등록|구매)(?:됨| ?완료))[\s\d()]*$"
    r"|^(?:送信|応募|登録|提出|購入)済|^送信(?:トレイ|箱)|^(?:전송|제출|등록|구매)한\s",
    re.I,
)


def already_happened() -> Question:
    return Question(
        name="already_happened",
        kind="predicate",
        instructions=(
            "An earlier run of the task in the text stopped right after it sent, submitted or opened something, "
            "and it is not known if that worked. Does the latest screenshot clearly show that it did, for exactly "
            "this task (the message in the conversation or the sent list, a confirmation, the opened page)? "
            "No when the screen shows something else, an older or another item, a draft, or nothing about it."
        ),
    )


class SendGuard:
    def __init__(self, brain: Brain, store: OpenSends | None) -> None:
        self.b = brain
        self.store = None if brain.cfg.dry_run or brain.cfg.guide else store
        self.supervised = brain.cfg.supervision is not None
        self.request = ""  # what was asked for, when it is not the brain's task (direct lines)
        self.in_brain = True  # no client between: the brain writes the record itself
        self.line: dict[str, Any] | None = None  # the line being dispatched, when it counts
        self.sent: OpenSend | None = None  # its record, until the result is known
        self.unknown = False  # a result of this run stayed unknown, or a repeat was not allowed
        self.shown: list[OpenSend] = []  # the screen showed that these happened
        self.approved: list[OpenSend] = []  # the person allowed a repeat of these
        self.matched: list[OpenSend] = []
        self.looked = self.unsaved = False

    # -------------------------------------------------------------- one line
    def kind(self, cmd: Command, sends: bool, name: str, search: bool) -> str:
        """One of KINDS, or "" for a line that may run any number of times. A
        Return in a search field and a list of sent things are such lines."""
        if sends:
            return "submit" if cmd.verb != "press" and re.search(r"\bsubmit\b", name, re.I) else "send"
        if not consequential(cmd, name) or (search and cmd.verb == "press"):
            return ""
        if cmd.verb in ("open", "press"):
            return "open" if cmd.verb == "open" else "return"
        return "submit" if commits(name) or not PAST.search(name.strip()) else ""

    def prepare(
        self, cmd: Command, timing, sends: tuple[str, str, str] | None, name: str = "", search: bool = False
    ) -> None:
        self.line, self.matched, self.unsaved = None, [], False
        if self.store is None or not (kind := self.kind(cmd, sends is not None, name, search)):
            return
        what = ""
        if kind == "open":
            what = "open " + cmd.args["text"]
        elif sends and sends[2]:  # the app and the text typed before it, however it is sent
            what = f"{sends[1].split(': ')[0]} {sends[2]}"
        self.line = dict(verb=cmd.verb, kind=kind, what=what, turn=timing.turn, index=timing.index)

    def _repeats(self, r: OpenSend, request: str, action: str) -> bool:
        if action and r.action == action:
            return True
        if r.kind == "open" or self.line["kind"] == "open":
            return False  # another link is another action
        return r.request == request or (self.supervised and r.supervised)

    def verdict(self, cmd: Command, v: Verdict) -> Verdict:
        """`v`, or a question or a no when this line may do something again."""
        if self.line is None or v.action == "deny":
            return v
        try:
            request = self.store.hash(self.request or self.b.task)
            action = self.store.hash(self.line["what"]) if self.line["what"] else ""
            self.line["action"] = action
            self.matched = [r for r in self.store.all() + self.shown if self._repeats(r, request, action)]
            self.store.check_writable()
        except OSError:
            self.unsaved = True
        if not self.matched:
            if not self.unsaved:
                return v
            reason = "it cannot be noted on this computer first, so after a crash it could happen twice"
        else:
            r = self.matched[-1]
            if self.supervised and self._tell([m for m in self.matched if m not in self.shown]):
                self.unknown = True
                return Verdict("deny", f"sends again: {BLOCKED}", v.risk, v.decision_ms, v.backend)
            when = time.strftime("%m-%d %H:%M", time.localtime(r.at))
            sure = "already" if r in self.shown else "may already have"
            reason = f"sends again: an earlier try ({when}) {sure} {DID[r.kind]}"
        self.b.print(f"  {cmd.verb}: {reason}, asking")
        if v.force:
            reason = f"{v.reason}; {reason}"
        return Verdict("confirm", reason, v.risk, v.decision_ms, v.backend, force=True)

    def _tell(self, records: list[OpenSend]) -> bool:
        """Mark these as told to the supervisor. False when it knew them all,
        or when that cannot be kept: then the person is asked."""
        new = [r for r in records if not r.told]
        try:
            for r in new:
                self.store.tell(r)
        except OSError:
            return False
        return bool(new)

    def answered(self, v: Verdict) -> None:
        """After the gate: the person's answer."""
        if self.line is None:
            return
        if v.action == "deny":
            self.unknown = self.unknown or any(r not in self.shown for r in self.matched)
            self.line = None
        elif self.matched:
            self.approved += self.matched

    # ------------------------------------------------------------ the record
    def before_send(self, cmd: Command) -> str | None:
        """Right before the line goes out. An error means: do not send it."""
        if self.line is None or cmd.verb != self.line["verb"]:
            return None  # not the line that was prepared: a release after a stop, say
        if not self.unsaved:
            try:
                self.sent = self.store.add(
                    self.request or self.b.task,
                    task=self.b.cfg.receipt_id,
                    turn=self.line["turn"],
                    index=self.line["index"],
                    kind=self.line["kind"],
                    action=self.line["action"],
                    supervised=self.supervised,
                )
            except OSError:
                return NOT_SAVED  # the next try finds out before the gate, and asks
        # The repeat the person allowed is on its way under its own record.
        for r in self.matched:
            if r.kind == self.line["kind"] and self._same(r):
                self.store.settle(r.id)
        return None

    def _same(self, r: OpenSend) -> bool:
        """The very action or request, not only another supervised send."""
        action = self.line["action"]
        return bool(action and r.action == action) or r.request == self.store.hash(self.request or self.b.task)

    def result(self, may_have_run: bool) -> None:
        """The app answered, or it never will."""
        if self.sent is not None and may_have_run:
            self.unknown = True
        elif self.sent is not None:
            self.store.settle(self.sent.id)
        self.sent = None

    def may_have_sent(self) -> bool:
        """A result stayed unknown, also when the run ended before it came."""
        return self.unknown or self.sent is not None

    # ------------------------------------------------------------ the screen
    async def _shows(self, text: str, frame) -> bool:
        if frame is None or self.b._frames_held_now():
            return False
        checker, timeout = judge(self.b)
        answers = await self.b._decide(
            [already_happened()], text=f"Task: {text}", images=[frame], decider=checker, timeout=timeout
        )
        p = answers[0].probability if answers else None
        self.b._log("send_check", p=p)
        return p is not None and p >= SHOWN_THRESHOLD

    async def look(self, frame) -> bool:
        """Before the first turn plans. False: a supervised step ends here."""
        if self.looked or self.store is None:
            return True
        self.looked = True
        try:
            mine = self.store.hash(self.b.task) if (records := self.store.all()) else ""
        except OSError:
            return True  # the line itself asks
        records = [r for r in records if r.request == mine]
        if not records:
            return True
        if await self._shows(self.b.task, frame):
            for r in records:
                self.store.settle(r.id)
            self.shown += records
            self.b.feedback.append(
                "An earlier run of this task stopped, but the screen shows that its last action (send, submit or "
                "open) went through. Do not do it again. Go on with what is left, or write done."
            )
            return True
        if self.supervised and self._tell(records):
            self.unknown = True
            return False
        self.b.feedback.append(
            "An earlier run of this task stopped right after it sent, submitted or opened something, and it is not "
            "known if that worked. Look for it on the screen first. If it is there, do not do it again."
        )
        return True

    async def finish(self, result) -> None:
        """After the last turn. A supervised step that ended well may have
        been the check of an open one: compare the screen once."""
        if self.store is None or result.status != "done":
            return
        try:
            request = self.store.hash(self.b.task) if (records := self.store.all()) else ""
        except OSError:
            return
        for r in records:
            if r in self.approved and r.request == request:
                self.store.settle(r.id)  # the person allowed the repeat, and it is done
        if not self.supervised:
            return
        frame = self.b.ring.newest()
        asked: dict[str, bool] = {}
        for r in records[-3:]:
            text = self.store.texts.get(r.id)
            if r.supervised and text:
                if r.request not in asked:
                    asked[r.request] = await self._shows(text, frame)
                if asked[r.request]:
                    self.store.settle(r.id)


def open_kinds(store: OpenSends | None) -> list[str]:
    """For a supervisor: the kinds of supervised actions still open."""
    try:
        kinds = {r.kind for r in store.all() if r.supervised} if store else set()
    except OSError:
        return []
    return [k for k in KINDS if k in kinds]
