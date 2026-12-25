"""Open sends: which consequential actions have no known result (issue #59).

Before a line that sends, submits or opens a link leaves the brain, one small
file is written to `<data_dir>/sends/`. It is deleted once the app answered, so
a file that is still there means: this may have happened, nobody knows. That
holds after a crash, a stop, a lost acknowledgement or a restart. What a run
does with one is in brain/send_guard.py.

A record holds the task's id, the turn and line, the kind of action (KINDS),
the time, whether it was a supervised step, whether the supervisor was told,
and two keyed hashes: of the request, and of what was sent (the app and the
typed text, or the link). Never a request, a typed text, a name or a link. The
hashes are HMAC-SHA256 like known_values, with a random key kept next to the
records, readable by this user only.

Records older than `evidence_retention_days` are deleted, as receipts are (0:
never). Each record is its own file, so several brains can write at once.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from .known_values import digest, normalize

KINDS = ("send", "submit", "return", "open")
CODE = "may_have_sent"  # Outcome.code of a task whose send has no known result


@dataclass(frozen=True)
class OpenSend:
    id: str
    task: str
    turn: int
    index: int
    kind: str
    at: float
    request: str
    action: str = ""  # "": only the request tells it apart
    supervised: bool = False
    told: bool = False  # a supervisor was told that this one blocks a repeat


def sends_dir(data_dir: str) -> str:
    """Where records go: FREEFALL_SENDS_DIR (tests), else <data_dir>/sends."""
    return os.environ.get("FREEFALL_SENDS_DIR") or str(Path(data_dir).expanduser() / "sends")


def _write(path: Path, data: bytes, *, replace_it: bool = True) -> None:
    """Whole or not at all, and on disk when this returns."""
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        if replace_it:
            os.replace(tmp, path)
        else:
            os.link(tmp, path)  # FileExistsError: another brain was first
    finally:
        with suppress(FileNotFoundError):
            os.unlink(tmp)
    if os.name == "posix":  # the new name too
        d = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)


class OpenSends:
    """Methods raise OSError when the folder cannot be used; the caller then
    asks the person instead of sending without a record."""

    # Record id -> the request, in this process's memory only: a later check
    # of the screen can say what to look for. Gone after a restart.
    texts: dict[str, str] = {}

    def __init__(self, directory: str | Path, retention_days: float = 7.0) -> None:
        self.dir = Path(directory)
        self.retention_days = retention_days

    def _key(self) -> bytes:
        path = self.dir / "key"
        if not path.exists():
            self.dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            with suppress(FileExistsError):
                _write(path, secrets.token_bytes(32), replace_it=False)
        return path.read_bytes()

    def hash(self, text: str) -> str:
        return digest(self._key(), normalize(text))

    def _save(self, r: OpenSend) -> None:
        _write(self.dir / f"{r.id}.json", json.dumps(asdict(r)).encode())

    def check_writable(self) -> None:
        self._key()
        _write(self.dir / "probe", b"")

    def add(self, text: str, **fields) -> OpenSend:
        r = OpenSend(id=secrets.token_hex(8), at=time.time(), request=self.hash(text), **fields)
        self._save(r)
        self.texts[r.id] = text
        return r

    def tell(self, r: OpenSend) -> None:
        self._save(replace(r, told=True))

    def settle(self, id: str) -> None:
        """Its result is known. A record that cannot be deleted stays open: a
        repeat then asks once more."""
        self.texts.pop(id, None)
        with suppress(OSError):
            (self.dir / f"{id}.json").unlink()

    def all(self) -> list[OpenSend]:
        """The open records, oldest first; expired ones are deleted."""
        try:
            names = [n for n in os.listdir(self.dir) if n.endswith(".json")]
        except FileNotFoundError:
            return []
        out = []
        cutoff = time.time() - self.retention_days * 86400 if self.retention_days > 0 else 0
        for name in names:
            try:
                r = OpenSend(**json.loads((self.dir / name).read_text("utf-8")))
            except FileNotFoundError:
                continue  # settled just now by another brain
            except (ValueError, TypeError):
                continue  # not a record of ours: ours are written whole
            if r.at < cutoff:
                self.settle(r.id)
            else:
                out.append(r)
        return sorted(out, key=lambda r: r.at)

    def of_task(self, task: str) -> list[OpenSend]:
        return [r for r in self.all() if r.task == task]
