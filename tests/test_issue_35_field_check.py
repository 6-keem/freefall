"""`check fields` (issue #35): the client compares the personal fields on screen
with answers the user registered there; the brain, the model and the supervisor
get fixed words only. All data is made up; no model, no real screen or input."""

import asyncio
import json

import pytest

from freefall.brain.prompt import system_prompt
from freefall.commands import Command, LineParser, Rejected
from freefall.telemetry import Telemetry

from test_issue_15_supervised import CAPABLE, SCREEN, _clean, finished, leaks, supervised, tool

assert _clean  # the autouse fixture of issue 15 applies here too

CHECKS = [*CAPABLE, "ax.fields"]
HASH = "ab" * 32
# What a wrong or hostile client could send along: none of it may come through.
REPLY = {
    "name": "match", "phone": "mismatch", "birth": "empty", "address": "unverified",
    "email": "hana.canary@example.com", "postal": HASH, "Harriet Vane": "match", "kana": ["match"],
}  # fmt: skip
TOLD = {"name": "match", "phone": "mismatch", "address": "unverified", "birth": "empty"}


def answering(monkeypatch, reply=REPLY):
    """The app answers `ax.query` with `fields`; returns the queries it got."""
    from freefall.server.session import Session

    real, asked = Session.request, []

    async def request(self, key, kind, timeout, **data):
        if kind == "ax.query" and data.get("fields"):
            asked.append(data)
            return None if reply is None else dict(query_id=key, elements=[], fields=reply)
        return await real(self, key, kind, timeout, **data)

    monkeypatch.setattr(Session, "request", request)
    return asked


def test_only_a_client_that_can_check_gets_the_line():
    assert "check fields" in system_prompt(check=True) and "check fields" not in system_prompt()
    assert LineParser(100, 100, check=True).feed("check fields\n") == [Command("check_fields", {}, "check fields", 0)]
    assert not any(isinstance(p, Command) for p in LineParser(100, 100).feed("check fields\n"))
    assert not any(
        isinstance(p, Command) for p in LineParser(100, 100, check=True).feed("check fields 010-1111-2222\n")
    )


def test_model_and_supervisor_get_fixed_words_only(monkeypatch):
    asked, seen = answering(monkeypatch), []

    async def run():
        async with supervised(monkeypatch, [["check fields"], ['done "ok"']], seen=seen, capabilities=CHECKS) as (
            mcp,
            s,
            events,
        ):
            id = (await tool(mcp, "freefall_run_task", text="Check the form"))["task_id"]
            got = await finished(mcp, id)
            assert got["fields"] == TOLD
            assert not leaks(got) and HASH not in json.dumps(got)
            sent = [c["line"] for kind, data in events if kind == "computer.commands" for c in data["cmds"]]
            assert not any(line.startswith("check") for line in sent)  # not a line for the client to run

    asyncio.run(run())
    assert len(asked) == 1 and set(asked[0]) == {"query_id", "fields"}  # nothing to compare with is sent
    told = seen[1][1]
    assert "field check: name match, phone mismatch, address unverified, birth empty." in told
    assert "not permission" in told and HASH not in told


def test_no_answer_says_so_and_the_task_goes_on(monkeypatch):
    answering(monkeypatch, reply=None)
    seen = []

    async def run():
        async with supervised(monkeypatch, [["check fields"], ['done "ok"']], seen=seen, capabilities=CHECKS) as (
            mcp,
            *_,
        ):
            id = (await tool(mcp, "freefall_run_task", text="Check the form"))["task_id"]
            assert "fields" not in await finished(mcp, id)

    asyncio.run(run())
    assert "no personal field could be checked" in seen[1][1]


def test_a_match_approves_nothing(monkeypatch):
    answering(monkeypatch, reply={"name": "match"})

    async def run():
        turns = [["check fields"], ["press #13"], ['done "ok"']]
        screen = [*SCREEN[:12], dict(SCREEN[12], title="Submit payment")]
        async with supervised(monkeypatch, turns, screen=screen, approve=False, capabilities=CHECKS) as (
            mcp,
            s,
            events,
        ):
            id = (await tool(mcp, "freefall_run_task", text="Check the form"))["task_id"]
            await finished(mcp, id)
            assert any(kind == "confirm.request" for kind, _ in events)
            assert not any(kind == "computer.commands" for kind, _ in events)

    asyncio.run(run())


def test_answers_cannot_come_from_the_supervisor(monkeypatch):
    async def run():
        async with supervised(monkeypatch, [['done "ok"']], capabilities=CHECKS) as (mcp, *_):
            tools = {t.name: t.inputSchema["properties"] for t in (await mcp.list_tools()).tools}
            assert set(tools["freefall_run_task"]) == {
                "text", "mode", "read_only", "local_read", "region", "requirements",
            }  # fmt: skip
            assert not any(w in json.dumps(tools).lower() for w in ("hash", "salt", "known", "answers"))

    asyncio.run(run())


def test_the_run_log_and_receipt_hold_no_value(monkeypatch, tmp_path):
    """A plain task, with an unredacted log: what the client sent beyond the fixed words is written nowhere."""
    answering(monkeypatch)
    monkeypatch.setenv("FREEFALL_RECEIPTS_DIR", str(tmp_path))

    async def run():
        turns = [["check fields"], ['done "ok"']]
        async with supervised(monkeypatch, turns, capabilities=CHECKS) as (_, s, _events):
            s.cfg.receipts = True
            s.telemetry = Telemetry(str(tmp_path), s.clock, session_id="t", redacted=False)
            await s.start("Check the form", provider="fake")
            await asyncio.wait_for(s.job, 10)

    asyncio.run(run())
    kept = "".join(p.read_text(errors="replace") for p in tmp_path.rglob("*.json*"))
    assert "Check the form" in kept and "phone mismatch" in kept
    assert HASH not in kept and "hana.canary" not in kept


@pytest.mark.parametrize("line", ["check fields", "Check_Fields"])
def test_the_line_takes_no_arguments(line):
    assert not any(isinstance(p, Rejected) for p in LineParser(100, 100, check=True).feed(line + "\n"))
