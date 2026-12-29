"""The real brain (`freefall serve`) in a process of its own, with a home
folder that is thrown away: its records, receipts, logs and socket never meet
those of the user, and it can be killed and started again like after a crash."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from freefall.server import read_control_token

from .suite import ROOT

# The user's settings that change how the model works. Read only, for runs with a real model.
KEEP = ("max_seconds", "max_tokens", "max_turns", "frames_per_turn", "reasoning_effort", "coordinate_space")


@dataclass
class Settings:
    """What a run hands to the brain, and what its results are filed under."""

    provider: str = "ollama:scripted"
    upstream: str = ""  # the user's own Ollama; "" with the scripted model
    turns: int = 0  # 0: the product's own limit
    seconds: float = 0
    kept: dict = field(default_factory=dict)
    think: object = None
    rules: bool = False  # with the candidate rules per kind of UI (serve_with_rules.py)
    client: dict = field(default_factory=dict)  # more fields of session.create, for options of the client

    def table(self) -> dict:
        out = {
            "redact_screen": "on",
            "mask_personal_fields": True,
            "receipts": True,
            "log_redacted": True,
            **self.kept,
            "provider": self.provider,
            "decider": "local",
            "stt": "whisper-local",
        }
        if self.turns:
            out["max_turns"] = self.turns
        if self.seconds:
            out["max_seconds"] = self.seconds
        return out


def _toml(value) -> str:
    return json.dumps(value)  # the values here read the same in both


class Brain:
    def __init__(self, settings: Settings, model_url: str, turns: int = 0) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="fflab", dir="/tmp" if os.path.isdir("/tmp") else None))
        folder = self.home / ".config" / "freefall"
        folder.mkdir(parents=True)
        (self.home / ".freefall").mkdir(mode=0o700)
        table = settings.table()
        if turns:
            table["max_turns"] = turns
        lines = [f"{k} = {_toml(v)}" for k, v in table.items()]
        lines += ["[base_urls]", f"ollama = {_toml(model_url)}"]
        if settings.think is not None:
            lines += ["[ollama]", f"think = {_toml(settings.think)}"]
        (folder / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
        rules = str(ROOT / "scripts" / "lab" / "serve_with_rules.py")
        self.start_with = [rules] if settings.rules else ["-m", "freefall.cli"]
        self.port, self.proc = 0, None
        self.log = self.home / "brain.log"

    async def start(self) -> None:
        for _ in range(5):
            if not self.port:
                with socket.socket() as s:
                    s.bind(("127.0.0.1", 0))
                    self.port = s.getsockname()[1]
            env = {
                "HOME": str(self.home),
                "PATH": os.environ.get("PATH", ""),
                "PYTHONPATH": str(ROOT / "src"),
                "PYTHONDONTWRITEBYTECODE": "1",
                "FREEFALL_EXIT_WITH_APP": "1",  # it ends with this process, whatever happens
            }
            before = self.log.stat().st_size if self.log.exists() else 0
            with self.log.open("ab") as out:
                self.proc = subprocess.Popen(
                    [sys.executable, *self.start_with, "serve", "--port", str(self.port), "--runs-dir", "runs"],
                    cwd=self.home, env=env, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT,
                )  # fmt: skip
            for _ in range(600):
                if self.proc.poll() is not None:
                    break
                if b"brain listening on" in self.log.read_bytes()[before:]:
                    return
                await asyncio.sleep(0.05)
            self.stop()
            self.port = 0  # taken in the meantime: another one
        raise RuntimeError(f"the brain did not start:\n{self.log.read_text(errors='replace')[-1500:]}")

    def kill(self) -> None:
        self.proc.send_signal(signal.SIGKILL)
        self.proc.wait(10)
        self.proc.stdin.close()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)

    def close(self) -> None:
        self.stop()
        shutil.rmtree(self.home, ignore_errors=True)

    async def ask(self, op: str, **args) -> dict:
        """One operation on the brain's control socket, the way `freefall mcp` calls it."""
        path = self.home / ".freefall" / f"control-{self.port}.sock"
        reader, writer = await asyncio.open_unix_connection(str(path), limit=16 << 20)
        try:
            writer.write(json.dumps(dict(op=op, token=read_control_token(path), **args)).encode() + b"\n")
            await writer.drain()
            got = json.loads(await asyncio.wait_for(reader.readline(), 30))
        finally:
            writer.close()
        if "error" in got:
            raise ValueError(got["error"])
        return got["value"]

    def runs(self) -> list[list[dict]]:
        out = []
        for path in sorted((self.home / "runs").rglob("*.jsonl"), key=lambda p: p.stat().st_mtime):
            rows = []
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue  # cut off by a kill
            out.append(rows)
        return out

    def files(self) -> dict[str, str]:
        """Every text file the brain wrote, for the search for leaks."""
        out = {}
        for path in self.home.rglob("*"):
            if path.is_file() and path.suffix not in (".jpg", ".jpeg", ".png") and path.name != "config.toml":
                out[str(path.relative_to(self.home))] = path.read_text(encoding="utf-8", errors="replace")
        return out
