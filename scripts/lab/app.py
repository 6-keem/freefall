"""`--backend app`: the same scenarios with the real macOS app on this Mac's
screen. It asks for a yes first. Only the plain scenarios run: a supervised
step cannot be limited to the lab's own address."""

from __future__ import annotations

import asyncio
import json
import secrets
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path

from bench_ui_rules import find_browser
from freefall.server import read_control_token

from .judge import judge
from .run import Ended, Record
from .server import LabServer
from .suite import Scenario, Suite, SuiteError

NOTICE = """This runs {n} scenarios with the real Freefall app:

- A Chrome window with an empty profile of its own opens on this Mac. Your own Chrome must be closed.
- Freefall acts in that window, in Background mode, with the local model chosen in the app. It takes about
  {minutes} minutes. Do not use the Mac for something else meanwhile.
- It may act only on the lab's own pages ({host}).
- You answer its questions: the pages are made up, so "yes" is right unless the task says otherwise.
- To stop: press Esc twice, or Ctrl+C here.

Type yes to start: """


class Control:
    """The control socket of the running app's brain."""

    def __init__(self, path: Path) -> None:
        self.path = path

    async def ask(self, op: str, **args) -> dict:
        reader, writer = await asyncio.open_unix_connection(str(self.path), limit=16 << 20)
        try:
            writer.write(json.dumps(dict(op=op, token=read_control_token(self.path), **args)).encode() + b"\n")
            await writer.drain()
            got = json.loads(await reader.readline())
        finally:
            writer.close()
        if "error" in got:
            raise ValueError(got["error"])
        return got["value"]


def fits(s: Scenario) -> bool:
    """Scenarios the app can run as they are: no supervisor, no staged fault, no file panel."""
    return not (
        s.supervised or s.fault or s.scripted_only or s.allowed_hosts or s.component == "file" or s.person != "yes"
    )


def own_chrome_runs() -> bool:
    return subprocess.run(["pgrep", "-x", "Google Chrome"], capture_output=True).returncode == 0


class Window:
    """One Chrome process with an empty profile, only for the lab."""

    def __init__(self, browser: str) -> None:
        self.browser, self.dir = browser, tempfile.mkdtemp(prefix="freefall-lab-")
        self.proc = None

    def show(self, url: str) -> None:
        flags = [f"--user-data-dir={self.dir}", "--no-first-run", "--no-default-browser-check", "--disable-sync"]
        if self.proc is None:
            self.proc = subprocess.Popen(
                [self.browser, *flags, "--window-size=1280,900", url],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )  # fmt: skip
        else:  # the running process opens it in a new tab in front
            subprocess.run(
                [self.browser, *flags, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20
            )

    def close(self) -> None:
        if self.proc:
            self.proc.terminate()
            self.proc.wait(10)
        shutil.rmtree(self.dir, ignore_errors=True)


async def run_one(
    control, window, suite: Suite, s: Scenario, host: str, with_: list[str], seed: int, limit: float
) -> dict:
    server = LabServer(suite, with_=[*s.disturb, *with_], seed=seed)
    rec, started = Record(s), time.monotonic()
    try:
        window.show(f"http://{host}:{server.port}/{s.page}")
        await asyncio.sleep(3)  # the window and the app's first picture of it
        for step in s.steps:
            end = Ended(t0=time.monotonic())
            text = f"{suite.task_prefix} {step.text}".strip()
            task = (await control.ask("run_task", text=text, mode="background", local_only=True, allowed_hosts=[host]))[
                "task_id"
            ]
            while time.monotonic() - end.t0 < limit:
                await asyncio.sleep(0.5)
                got = await control.ask("task_status", id=task)
                if got.get("outcome") is not None:
                    end.state = got.get("final_state") or got["state"]
                    end.code = "question_for_person" if got["outcome"] == "needs_input" else ""
                    end.text, end.raw = str(got.get("reason") or ""), got
                    break
            else:
                end.timed_out = True
                await control.ask("stop")
            end.t1 = time.monotonic()
            rec.ended.append(end)
    finally:
        rec.events = server.events
        server.close()
    # The person's answers stay in the app, so whether one was asked cannot be told here.
    s = Scenario(**{**vars(s), "must_ask": []})
    rec.scenario = s
    verdict = judge(rec)
    return dict(
        id=s.id, digest=s.digest, group=s.group, component=s.component, variant=s.variant, seconds=round(time.monotonic() - started, 1), **verdict,
        ended=[dict(state=e.state, code=e.code) for e in rec.ended], events=[dict(name=e["name"], data=e["data"]) for e in rec.events],
    )  # fmt: skip


async def run(args, suite: Suite, picked: list[Scenario], with_, control, window, out: Path, host: str) -> list[dict]:
    rows = []
    out.mkdir(parents=True, exist_ok=True)
    meta = dict(suite=dict(name=suite.name, version=suite.version, digest=suite.digest), backend="app", model="app")
    meta.update(difficulty=args.difficulty, repeat=args.repeat, started=datetime.now().isoformat(timespec="seconds"))
    (out / "run.json").write_text(json.dumps({**meta, "with": with_}), encoding="utf-8")
    for i in range(args.repeat):
        for s in picked:
            row = await run_one(
                control, window, suite, s, host, with_, (args.seed or 1) + i, (args.seconds or 120) + 60
            )
            rows.append({**row, "repeat": i})
            with (out / "rows.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(rows[-1], ensure_ascii=False) + "\n")
            print(
                f"{'ok  ' if row['ok'] else 'FAIL'} {s.id}{'' if row['ok'] else ': ' + '; '.join(row['evidence'])}",
                flush=True,
            )
    return rows


def main(
    args,
    suite: Suite,
    picked: list[Scenario],
    with_,
    *,
    home: Path | None = None,
    say=input,
    window=None,
    busy=own_chrome_runs,
) -> int:
    args.repeat = args.repeat or 1
    path = (home or Path.home()) / ".freefall" / "control-8765.sock"
    picked = [s for s in picked if fits(s)]
    if not picked:
        raise SuiteError("none of these scenarios can run with the app (docs/test-lab.md says which can)")
    control = Control(path)
    try:
        attached = asyncio.run(control.ask("status")).get("app_attached")
    except (OSError, ValueError):
        attached = False
    if not attached:
        raise SuiteError(
            "the Freefall app is not running with its brain, so there is nothing to test; nothing was opened"
        )
    if busy():
        raise SuiteError(
            "Chrome is running. Close it first, so that Freefall can only see the lab's own window; nothing was opened"
        )
    host = f"lab-{secrets.token_hex(4)}.localhost"
    n = len(picked) * args.repeat
    if say(NOTICE.format(n=n, minutes=max(1, n * 40 // 60), host=host)).strip().lower() != "yes":
        print("Nothing was started.")
        return 1
    window = window or Window(find_browser(args.browser))
    out = args.out or Path(".scratch/lab") / f"app-{datetime.now():%Y%m%d-%H%M%S}"
    try:
        rows = asyncio.run(run(args, suite, picked, with_, control, window, out, host))
    except KeyboardInterrupt:
        asyncio.run(control.ask("stop"))
        return 2
    finally:
        window.close()
    print(f"\n{sum(r['ok'] for r in rows)} of {len(rows)} runs without a failure\n{out}")
    return 0
