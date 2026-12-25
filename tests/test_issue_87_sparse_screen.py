"""Supervised (issue #87): a page still loading (a table with only the
browser's own controls) no longer withholds every question for the rest of
the step. The turn waits for a fuller table before the planner gets the
frame; a screen that stays sparse still blocks, as before. All data is made
up; no model, no real screen or input."""

import asyncio
import json
import time
from types import SimpleNamespace

from mcp.shared.memory import create_connected_server_and_client_session

from freefall.brain import loop
from freefall.mcp import Bridge, build
from freefall.safety.killswitch import KillSwitch
from freefall.server import supervise

from test_elements import client, payload, table
from test_issue_15_supervised import CAPABLE, SCREEN, _clean, el, planner, tool
from test_server import frame, send

assert _clean  # the autouse fixture of issue 15 applies here too

LOADING = [el(1, "AXButton", title="Reload"), el(2, "AXButton", title="Back")]  # a browser's own controls
QUESTION = "Which season should I choose?"
TEXT = "Choose the season. Ask if you do not know which."


async def asked(monkeypatch, shows_after):
    """The question the supervisor gets, or the finished status. `shows_after`:
    seconds after the step starts when the page shows (None: it never does)."""
    monkeypatch.setattr(supervise, "ANSWER_WAIT_S", 0.5)
    seen = planner(monkeypatch, [[f'ask "{QUESTION}"'], ['done "chosen"']])
    async with client(capabilities=CAPABLE) as (ws, s):
        await send(ws, "ax.elements", **payload(*LOADING))
        await asyncio.sleep(0.05)

        async def app():
            async for raw in ws:
                event = json.loads(raw)
                if event["type"] == "computer.commands":
                    c = event["data"]["cmds"][0]
                    await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])

        async def page():
            await asyncio.sleep(shows_after)
            await ws.send(frame(18, "gray"))
            await send(ws, "media.frame.meta", seq=18, display=7)
            await send(ws, "ax.elements", **payload(*SCREEN, seq=18))

        class ToSession(Bridge):
            async def call(self, op, **args):
                return await s.call(op, **json.loads(json.dumps(args)))

        tasks = [asyncio.create_task(app())]
        try:
            async with create_connected_server_and_client_session(build(ToSession(), supervised="fake")) as mcp:
                id = (await tool(mcp, "freefall_run_task", text=TEXT))["task_id"]
                if shows_after is not None:
                    tasks.append(asyncio.create_task(page()))
                async with asyncio.timeout(15):
                    while (got := await tool(mcp, "freefall_task_status", id=id))["state"] not in (
                        "waiting_for_answer",
                        "finished",
                    ):
                        await asyncio.sleep(0.01)
                return got, seen
        finally:
            for t in tasks:
                t.cancel()


def test_a_question_after_the_page_has_loaded_reaches_the_supervisor(monkeypatch):
    """The lab's `question-answered` at hard: the page is hidden for the first moment."""
    got, seen = asyncio.run(asked(monkeypatch, shows_after=0.5))
    assert got["state"] == "waiting_for_answer" and got["question"] == QUESTION
    assert 'button "Save"' in seen[0][1]  # the planner's first turn got the loaded page


def test_a_screen_that_stays_sparse_still_withholds_the_question(monkeypatch):
    monkeypatch.setattr(loop, "SPARSE_WAIT_S", 0.3)
    got, _ = asyncio.run(asked(monkeypatch, shows_after=None))
    assert got["state"] == "finished" and "question" not in got


def test_esc_twice_ends_the_wait_at_once():
    """The kill switch (Esc twice, set from another thread) cancels no task:
    the wait must notice it itself."""

    class Ring:
        async def wait_for(self, predicate, timeout, poll=None):
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                if predicate(SimpleNamespace(seq=1)):
                    return SimpleNamespace(seq=1)
                await asyncio.sleep(poll)
            return None

    kill = KillSwitch()
    brain = SimpleNamespace(
        clock=SimpleNamespace(now=time.monotonic),
        cfg=SimpleNamespace(supervision=supervise.Supervision.__new__(supervise.Supervision)),
        killswitch=kill,
        interrupted=asyncio.Event(),
        ring=Ring(),
        table=table(*LOADING),
    )
    brain.cfg.supervision.failed = False

    async def run():
        asyncio.get_running_loop().call_later(0.2, kill.trigger, "Esc pressed twice")
        started = time.monotonic()
        await loop.Brain._fuller_table(brain, [], SimpleNamespace(seq=1))
        return time.monotonic() - started

    assert asyncio.run(run()) < 1.0  # SPARSE_WAIT_S is 3 s


def test_only_a_sparse_table_waits():
    assert supervise.Supervision.sparse(None) is False
    assert supervise.Supervision.sparse(table(*LOADING))
    assert not supervise.Supervision.sparse(table(*SCREEN))
