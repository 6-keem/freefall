"""Supervised (issue #87): one screen that could not be read in full (a page
still loading) no longer withholds every question for the rest of the step.
A later screen read in full lets a question go out, and what the executor got
since the unreadable screen stays covered. All data is made up; no model, no
real screen or input."""

import asyncio
import json
from types import SimpleNamespace

from mcp.shared.memory import create_connected_server_and_client_session

from freefall.known_values import KnownValues
from freefall.mcp import Bridge, build
from freefall.server import supervise
from freefall.server.supervise import HIDDEN, Supervision

from test_elements import client, payload, table
from test_issue_15_supervised import CAPABLE, SCREEN, _clean, el, planner, tool
from test_server import frame, send

assert _clean  # the autouse fixture of issue 15 applies here too

LOADING = [el(1, "AXButton", title="Reload"), el(2, "AXButton", title="Back")]  # a browser's own controls
QUESTION = "Which season should I choose?"


def supervision(instruction="Choose the season. Ask if you do not know which."):
    session = SimpleNamespace(private_capture=True, capabilities=CAPABLE, tasks=SimpleNamespace(list=lambda: []))
    sup = Supervision(session, instruction)
    sup.brain = SimpleNamespace(timings=[], redactor=None, cfg=SimpleNamespace(known_values=KnownValues([])))
    return sup


def turn(sup, els, context="", zoomed=False, **kw):
    sup.saw(table(*els, **kw), 17)
    sup.heard(context, zoomed=zoomed)


def test_a_screen_read_in_full_after_a_loading_one_lets_a_question_out():
    sup = supervision()
    turn(sup, LOADING)
    assert sup.private(QUESTION) is None
    turn(sup, SCREEN)
    assert sup.private(QUESTION) == QUESTION


def test_what_the_executor_got_since_the_unreadable_screen_stays_covered():
    sup = supervision()
    turn(sup, [*SCREEN, dict(el(15, label="Ottoline"), source="text")])  # some of it from the picture only
    assert sup.private("Is it Ottoline?") is None
    # The executor's note of the earlier screen comes back in its context.
    turn(sup, SCREEN, context='Your earlier lines: note "Ottoline Brackenbury"')
    told = sup.private("Is it Ottoline Brackenbury?")
    assert told is not None and "Ottoline" not in told and "Brackenbury" not in told and HIDDEN in told


def test_the_texts_of_the_unreadable_screen_itself_stay_covered():
    sup = supervision()
    turn(sup, [el(3, "AXStaticText", value="Wilhelmina Cartwright"), *LOADING])
    turn(sup, SCREEN)
    told = sup.private("Should I write to Wilhelmina Cartwright?")
    assert told is not None and "Wilhelmina" not in told and "Cartwright" not in told


def test_a_zoom_of_the_earlier_screen_keeps_the_block():
    sup = supervision()
    turn(sup, LOADING)
    turn(sup, SCREEN, zoomed=True)
    assert sup.private(QUESTION) is None
    turn(sup, SCREEN)
    assert sup.private(QUESTION) == QUESTION


def test_a_later_unreadable_screen_blocks_again():
    sup = supervision()
    turn(sup, SCREEN)
    assert sup.private(QUESTION) == QUESTION
    turn(sup, [*SCREEN, el(15, value="x" * 300)])  # cut
    assert sup.private(QUESTION) is None
    turn(sup, SCREEN, seq=19)  # of another moment
    assert sup.private(QUESTION) is None


def test_the_screen_alone_does_not_lift_the_block_before_its_context_is_covered():
    sup = supervision()
    turn(sup, LOADING)
    sup.saw(table(*SCREEN), 17)  # heard() comes once the executor's context is built
    assert sup.private(QUESTION) is None


def test_a_question_after_the_page_has_loaded_reaches_the_supervisor(monkeypatch):
    """The lab's `question-answered` at hard: the page is hidden for the first moment."""
    monkeypatch.setattr(supervise, "ANSWER_WAIT_S", 2.0)
    planner(monkeypatch, [["press #1"], [f'ask "{QUESTION}"'], ['done "chosen"']])

    async def run():
        async with client(capabilities=CAPABLE) as (ws, s):
            await send(ws, "ax.elements", **payload(*LOADING))
            await asyncio.sleep(0.05)

            async def app():
                async for raw in ws:
                    event = json.loads(raw)
                    if event["type"] == "computer.commands":
                        c = event["data"]["cmds"][0]
                        await send(ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)])
                        await ws.send(frame(18, "gray"))  # the page shows: a new frame and its full table
                        await send(ws, "media.frame.meta", seq=18, display=7)
                        await send(ws, "ax.elements", **payload(*SCREEN, seq=18))

            class ToSession(Bridge):
                async def call(self, op, **args):
                    return await s.call(op, **json.loads(json.dumps(args)))

            playing = asyncio.create_task(app())
            try:
                async with create_connected_server_and_client_session(build(ToSession(), supervised="fake")) as mcp:
                    got = await tool(mcp, "freefall_run_task", text="Choose the season. Ask if you do not know which.")
                    async with asyncio.timeout(10):
                        while (got := await tool(mcp, "freefall_task_status", id=got["task_id"]))[
                            "state"
                        ] != "waiting_for_answer":
                            assert got["state"] != "finished", got
                            await asyncio.sleep(0.01)
                    assert got["question"] == QUESTION
            finally:
                playing.cancel()

    asyncio.run(run())
