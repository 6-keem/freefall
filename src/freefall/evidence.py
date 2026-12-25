"""Verified outcomes and run receipts: no silent failure, no silent mistake.

Every line that acts gets a step record: the command (typed text replaced by
its length), whether the app acknowledged it, and how its effect was
checked:

- ack: `acked` (the app answered ok), `unknown` (sent, no answer: it may
  have run), `failed` (an error), `refused` (the gate, allowed_hosts or a
  mode refused it; nothing ran), `simulated` (dry-run).
- verify: `match` / `mismatch` (typed text read back from the field by the
  client, which reports only whether it matched, never the value),
  `changed` (the screen changed after the line), `no_change`, `unchecked`.

A task ends in one of four states, with a reason:

- `done`: the model said done, the final check (step_done) passed, and no
  step was unknown, mismatched or refused after the last success. A task with
  requirements also needs evidence for each (requirements.py).
- `needs_human`: a typed value did not read back, the run ended on a
  question, or a refused line was the last thing it tried.
- `unknown`: an action was never acknowledged, done was not verified, it was
  refused because a requirement was open until the run ended, or an earlier
  try may already have sent it (`may_have_sent`, open_sends.py).
- `failed`: an error, a stop, a timeout or the turn limit; a model or
  provider error is named.

Consequential steps (send, submit, Return in a field, opening a link) keep a
small before and after picture taken from the masked frame (gate 2,
privacy_route.mask_frame), next to the receipt on this computer only. They
are deleted after `evidence_retention_days`.

The receipt is one JSON file per task in `<data_dir>/receipts/`: the request
(private values as labels), the models used per turn and each privacy
switch, the steps, the state and reason, and token counts. Each step has
`at`: epoch seconds when its event was posted to the OS (the moment a key
was pressed), on the same clock as `started` and `finished`; absent or null
when unknown. A click's `click` holds what the repeated-step guard decided
for it (brain/click_verdicts.py): counts and fixed words only. No screenshots
beyond those thumbnails, no typed values, no accessibility text.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

from .commands import Command
from .decide.commits import commits

STATES = ("done", "needs_human", "unknown", "failed")
# Outcome.code: why, as a fixed word with nothing of the run in it (supervised mode).
CODES = frozenset(
    "done typed_text_mismatch model_error question_for_person not_acknowledged action_refused action_failed "
    "no_visible_change not_verified timeout max_turns stuck stopped unverified ended_early no_answer "
    "requirements_open may_have_sent human_check".split()
)
# Labels on elements that send, submit or apply (English, Japanese, Korean).
# A wide net; decide/commits.py, the words the gate asks about, adds the rest.
SUBMIT_WORDS = re.compile(
    r"send|submit|apply|confirm|purchase|pay|post|register|sign up|送信|応募|確定|登録|提出|購入|申し込|申込|エントリー|"
    r"전송|제출|확인|지원|등록|구매",
    re.I,
)


# Lines whose effect must show on screen for the task to count as done.
SCREEN_VERBS = ("click", "double", "el_click", "el_press", "scroll")


@dataclass
class Step:
    turn: int
    index: int
    command: str  # as written, typed text replaced by its length
    verb: str
    ack: str = "unchecked"
    verify: str = "unchecked"
    consequential: bool = False
    reason: str = ""
    before: str | None = None  # thumbnail file name, next to the receipt
    after: str | None = None
    at: float | None = None  # epoch seconds (same clock as the receipt's started/finished) the OS event was posted
    click: dict[str, Any] | None = None  # brain/click_verdicts.py; None for other lines and older receipts


@dataclass
class Outcome:
    state: str
    reason: str
    code: str = ""


def describe(cmd: Command) -> str:
    """The command as a receipt shows it: no typed value."""
    if cmd.verb in ("type", "el_type"):
        n = len(cmd.args.get("text", ""))
        target = f" #{cmd.args['el']}" if cmd.verb == "el_type" and "el" in cmd.args else ""
        return f"type{target} ({n} characters)"
    return cmd.as_written


def consequential(cmd: Command, name: str = "") -> bool:
    """A line whose effect is hard to take back: a submit or send, Return,
    or opening a link."""
    if cmd.verb == "open":
        return "://" in cmd.args.get("text", "")
    if cmd.verb == "press":
        keys = [str(k).lower() for k in cmd.args.get("keys", [])]
        return any(k in ("return", "enter") for k in keys)
    if cmd.verb in ("click", "double", "el_click", "el_press"):
        return bool(name and (SUBMIT_WORDS.search(name) or commits(name)))
    return False


def outcome(status: str, summary: str, error: str | None, verified_p: float | None, steps: list[Step], *,
            failed_model: str = "", dry_run: bool = False, requirements_open: bool = False) -> Outcome:  # fmt: skip
    """The task's state from the run's status and its steps."""
    if any(s.verify == "mismatch" for s in steps):
        return Outcome("needs_human", "a typed value did not read back from its field", "typed_text_mismatch")
    unknown = [s for s in steps if s.ack == "unknown"]
    if status == "error":
        model = f" ({failed_model})" if failed_model else ""
        return Outcome(
            "failed", f"model or provider error{model}: {error or summary or 'unknown error'}", "model_error"
        )
    if status == "asked":
        return Outcome("needs_human", summary or "the run ended on a question for the user", "question_for_person")
    if unknown:
        return Outcome(
            "unknown",
            f"{unknown[-1].command}: sent, the app did not acknowledge it (it may have run)",
            "not_acknowledged",
        )
    if requirements_open and status != "stopped":
        return Outcome("unknown", "not every requirement was seen to be met", "requirements_open")
    if status != "done":
        return Outcome("failed", f"{status}: {summary or error or 'not finished'}", status)
    acting = [s for s in steps if s.ack != "simulated" or dry_run]
    if acting and acting[-1].ack in ("refused", "failed"):
        return Outcome(
            "needs_human",
            f"the last action was {acting[-1].ack}: {acting[-1].reason or acting[-1].command}",
            f"action_{acting[-1].ack}",
        )
    last = acting[-1] if acting else None
    if last and last.verb in SCREEN_VERBS and last.ack == "acked" and last.verify == "no_change":
        # A click or scroll the app acknowledged, with nothing on screen
        # changing after it: background clicks into a browser page can be
        # posted and acknowledged without reaching the page.
        return Outcome(
            "unknown", f"{last.command}: sent, but nothing on screen changed (not confirmed)", "no_visible_change"
        )
    if verified_p is None:
        return Outcome("unknown", "done was not checked against the screen", "not_verified")
    return Outcome("done", summary or "done, verified", "done")


def thumbnail(jpeg: bytes, edge: int = 320) -> bytes | None:
    try:
        from PIL import Image

        img = Image.open(BytesIO(jpeg)).convert("RGB")
        img.thumbnail((edge, edge))
        buf = BytesIO()
        img.save(buf, "JPEG", quality=70)
        return buf.getvalue()
    except Exception:
        return None


@dataclass
class Receipt:
    task_id: str
    request: str
    started: float = field(default_factory=time.time)
    finished: float | None = None
    state: str = "unknown"
    reason: str = ""
    status: str = ""
    turns: list[dict[str, Any]] = field(default_factory=list)  # turn, route, provider, tokens
    steps: list[Step] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["version"] = 1
        return d


def receipts_dir(data_dir: str) -> str:
    """Where receipts go: FREEFALL_RECEIPTS_DIR, else <data_dir>/receipts."""
    return os.environ.get("FREEFALL_RECEIPTS_DIR") or str(Path(data_dir).expanduser() / "receipts")


def task_receipts_dir(path: object) -> str:
    """A folder an MCP client names for one task's receipt (`receipts_dir`):
    an absolute path inside the user's home or temporary folder (not the
    folder itself), a folder this user owns, created owner-only when missing.
    The brain uses it in place of FREEFALL_RECEIPTS_DIR, which the app's brain
    never sees. Raises ValueError otherwise."""
    if not isinstance(path, str) or not path or len(path) > 1024 or "\0" in path:
        raise ValueError("invalid receipts_dir")
    if not Path(path).is_absolute():
        raise ValueError("receipts_dir must be an absolute path")
    real = Path(path).resolve()
    roots = {Path.home().resolve(), Path(tempfile.gettempdir()).resolve()}
    if os.name == "posix":
        roots.add(Path("/tmp").resolve())
    if not any(real != r and real.is_relative_to(r) for r in roots):
        raise ValueError("receipts_dir must be inside your home or temporary folder")
    if not real.exists():
        real.mkdir(mode=0o700, parents=True)
        real.chmod(0o700)
    if not real.is_dir():
        raise ValueError("receipts_dir is not a folder")
    if hasattr(os, "getuid") and real.stat().st_uid != os.getuid():
        raise ValueError("receipts_dir is not owned by you")
    return str(real)


def safe_id(task_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", task_id)[:80] or "task"


def write(directory: str | Path, receipt: Receipt, thumbs: dict[str, bytes], retention_days: float = 7) -> Path:
    """Write the receipt and its thumbnails (owner-only), then delete
    evidence older than `retention_days`. Returns the receipt's path."""
    d = Path(directory)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = safe_id(receipt.task_id)
    if thumbs:
        folder = d / name
        folder.mkdir(mode=0o700, exist_ok=True)
        for fname, data in thumbs.items():
            _write_private(folder / fname, data)
    path = d / f"{name}.json"
    _write_private(path, json.dumps(receipt.to_dict(), ensure_ascii=False, indent=1).encode("utf-8"))
    prune(d, retention_days)
    return path


def _write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def prune(directory: Path, retention_days: float, now: float | None = None) -> int:
    """Delete thumbnails and receipts older than `retention_days`."""
    if retention_days <= 0:
        return 0
    cutoff = (now or time.time()) - retention_days * 86400
    n = 0
    for p in sorted(directory.glob("**/*"), reverse=True):
        try:
            if p.is_file() and p.suffix in (".jpg", ".json") and p.stat().st_mtime < cutoff:
                p.unlink()
                n += 1
            elif p.is_dir() and not any(p.iterdir()):
                p.rmdir()
        except OSError:
            continue
    return n
