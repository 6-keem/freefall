"""Where upstream's streamed answers, late-loaded task path and closed re-runs
meet this fork's patches. All values are invented; no model, no network, no
real input."""

import asyncio
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from freefall.open_sends import OpenSends
from freefall.tasks import TaskStore

from test_cli_task_history import run_request
from test_issue_15_supervised import CAPABLE, _clean, finished, leaks, supervised, tool
from test_issue_59_open_sends import _own_lock, lost, run, store
from test_say_stream import card, client, run_task

assert _clean and _own_lock and store  # fixtures

TESTS = Path(__file__).resolve().parent


def test_streamed_words_keep_the_labels_of_the_complete_line(monkeypatch):
    # A label the planner writes is never turned into its value on the card, streamed or whole.
    monkeypatch.setattr("freefall.brain.loop.SAY_STREAM_GAP_S", 0.0)
    from test_say_stream import planner as chunks

    chunks(monkeypatch, 'say "Mail to [EMA', "IL_1] is ", 'ready"\n', 'done "ok"\n')

    async def go():
        async with client() as (ws, _):
            return card(await run_task(ws))

    shown = [d["text"] for _, d in asyncio.run(go())]
    assert shown == ["Mail to [EMA", "Mail to [EMAIL_1] is", "Mail to [EMAIL_1] is ready"]


def test_streamed_words_never_reach_the_supervisor_or_the_run_log(monkeypatch, tmp_path):
    monkeypatch.setattr("freefall.brain.loop.SAY_STREAM_GAP_S", 0.0)
    words = "Harriet Vane, harriet.vane@example.com"

    async def go():
        kw = dict(capabilities=[*CAPABLE, "say.stream"])
        async with supervised(monkeypatch, [["unused"]], **kw) as (mcp, s, events):
            from freefall.telemetry import Telemetry

            s.telemetry = Telemetry(str(tmp_path / "runs"), s.clock, session_id=s.id, redacted=True)
            stream_in_chunks(monkeypatch, [f'say "{words[:12]}', words[12:], '"\n', 'done "ok"\n'])
            # A question: its say lines show as they stream (upstream holds them for other tasks).
            got = await tool(mcp, "freefall_run_task", text="what does the form say?")
            end = await finished(mcp, got["task_id"])
            return got, end, list(events)

    got, end, events = asyncio.run(go())
    partial = [d["text"] for k, d in events if k == "say.partial"]
    assert partial and words.startswith(partial[0])  # the person at this Mac sees them
    assert leaks(got) == [] and leaks(end) == []
    logs = [f.read_text() for f in (tmp_path / "runs").rglob("*") if f.is_file()]
    assert logs and not any("say.partial" in text or leaks(text) for text in logs)


def stream_in_chunks(monkeypatch, chunks):
    from freefall.providers.fake import FakeProvider

    class Planner(FakeProvider):
        async def stream(self, *a, **kw):
            for c in chunks:
                await asyncio.sleep(0.005)
                yield c

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())


def test_a_rerun_that_closes_the_earlier_attempt_leaves_its_open_send(monkeypatch, tmp_path, store):
    text = "send hello to Sam"
    record = lost(store, text)
    run_request(monkeypatch, tmp_path, text, 'note "first try"\n', max_turns=1)
    run_request(monkeypatch, tmp_path, text, 'done "ok"\n')
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as tasks:
        assert tasks.db.execute("SELECT COUNT(*) FROM history WHERE kind='task_closed'").fetchone() == (1,)
    assert [r.id for r in OpenSends(store.dir).all()] == [record.id]
    again = run(store, task=text)  # and the send still asks, with a no as the answer
    assert len(again.asked) == 1 and again.sent == 0 and again.out.code == "may_have_sent"


EARLY = """
import asyncio, json, sys
from ws_test_server import socket_dir, ws_connection
from freefall.config import Config
from freefall.server import Hub

LATE = ["freefall.safety.gate", "freefall.brain.loop", "freefall.act.executor"]

async def go():
    cfg = Config(provider="openai:gpt-6-luna", decider="fake", stt="fake:search", local_only=True,
                 local_only_keys=[{"keys": "cmd+shift+y", "hint": "fills"}])
    seen = {"early": [m for m in LATE if m in sys.modules]}
    hub = Hub(cfg)
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            for kind, data in (("session.create", dict(mode="dry-run", modes=["dry-run"])),
                               ("input.text.append", dict(text="Is the form filled in?"))):
                await ws.send(json.dumps(dict(type=kind, data=data)))  # sent without waiting for an answer
            kinds = []
            async with asyncio.timeout(20):
                while "error" not in kinds:
                    event = json.loads(await ws.recv())
                    kinds.append(event["type"])
            seen["first"], seen["error"] = kinds[0], event["data"]
            s = next(iter(hub.sessions))
            seen["tasks"] = len(s.tasks.list())
            seen["supervised"] = await s.call("supervised_run", text="open the form")
            seen["status"] = await s.call("status")
    return seen

print(json.dumps(asyncio.run(go())))
"""


def test_limits_hold_for_a_request_sent_before_the_task_path_is_loaded():
    out = subprocess.run([sys.executable, "-c", EARLY], capture_output=True, text=True, cwd=TESTS, timeout=60)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["early"] == [] and got["first"] == "session.created" and got["tasks"] == 0, got
    assert "local_only" in json.dumps(got["error"]), got
    assert got["supervised"]["state"] == "refused", got


def test_the_pull_request_check_does_not_run_in_this_fork():
    text = (TESTS.parent / ".github" / "workflows" / "pr-quality.yml").read_text()
    jobs = text.split("\njobs:\n")[1]
    assert jobs.count("\n    steps:") == jobs.count("\n    if: github.repository == ") == 1
