"""Local read (supervised mode): a read-only step's screen text goes to a
process on this computer in chunks, and never to the supervisor, the run log
or a receipt. All data here is made up."""

import asyncio
import json
import logging

from mcp.shared.memory import create_connected_server_and_client_session

from freefall.mcp import Bridge, build
from freefall.server import supervise

from test_elements import client
from test_issue_15_supervised import CAPABLE, _clean, planner, tool  # noqa: F401  (_clean: autouse)
from test_server import send

SECRET = "Quillon-notice-4471"
LONG = SECRET + " " + "あ" * (supervise.CHUNK_CHARS * 2)


def item(text, x=10, y=10, w=100, h=16):
    return dict(text=text, x=x, y=y, w=w, h=h)


def reading(monkeypatch, texts=(), *, http=False, caps=(*CAPABLE, "ax.read"), reply=None, **kw):
    """Runs `body(mcp, session, asked)` against a client that answers ax.read."""

    def run(body):
        async def go():
            models = planner(monkeypatch, [['done "ok"']])
            async with client(capabilities=list(caps), **kw) as (ws, s):
                asked = []

                async def app():
                    async for raw in ws:
                        event = json.loads(raw)
                        asked.append(event["type"])
                        if event["type"] == "ax.read":
                            answer = reply or dict(texts=list(texts))
                            await send(ws, "ax.text", query_id=event["data"]["query_id"], frame=[1280, 800], **answer)

                class ToSession(Bridge):
                    async def call(self, op, **args):
                        return await s.call(op, **json.loads(json.dumps(args)))

                playing = asyncio.create_task(app())
                try:
                    server = build(ToSession(), supervised="fake", http=http)
                    async with create_connected_server_and_client_session(server) as mcp:
                        await body(mcp, s, asked)
                finally:
                    playing.cancel()
                assert not models  # no model ran

        asyncio.run(go())

    return run


async def read(mcp, **kw):
    return await tool(mcp, "freefall_run_task", text="Read the notices", read_only=True, local_read=True, **kw)


async def chunks(s, id):
    got, token = [], None
    while True:
        part = await s.call("local_read", id=id, token=token)
        got.append(part)
        if (token := part["next"]) is None:
            return got


def test_the_text_is_fetched_in_chunks_and_never_told_to_the_supervisor(monkeypatch, caplog, tmp_path):
    caplog.set_level(logging.DEBUG)

    async def body(mcp, s, asked):
        got = await read(mcp)
        assert got["final_state"] == "done" and got["local_chunks"] == 4 and got["local_complete"]
        assert got["text"] == "4 chunks available locally"
        told = [got, await tool(mcp, "freefall_task_status", id=got["task_id"])]
        told.append(await tool(mcp, "freefall_status"))
        assert SECRET not in json.dumps(told)
        assert set(asked) <= {"ax.read", "session.created", "computer.label.updated", "task.updated"}
        parts = await chunks(s, got["task_id"])
        assert all(len(p["text"]) <= supervise.CHUNK_CHARS for p in parts)
        assert "".join(p["text"] for p in parts).replace("\n", "") == "Title" + LONG + "End"
        assert [p["chunk"] for p in parts] == [1, 2, 3, 4] and parts[0]["frame"] == [1280, 800]
        assert s.tasks.list() == []  # no task, so no title, history or receipt
        tools = {t.name for t in (await mcp.list_tools()).tools}
        assert not any("read" in name for name in tools)

    reading(monkeypatch, [item("Title"), item(LONG), item("End")])(body)
    out = caplog.text
    assert SECRET not in out
    assert not any(SECRET.encode() in f.read_bytes() for f in tmp_path.rglob("*") if f.is_file())


def test_many_elements_and_a_region(monkeypatch):
    rows = [item(f"row number {i}", y=i * 20) for i in range(400)]

    async def body(mcp, s, asked):
        got = await read(mcp)
        text = "\n".join(p["text"] for p in await chunks(s, got["task_id"]))
        assert text.splitlines() == [r["text"] for r in rows]
        got = await read(mcp, region=[0, 0, 200, 60])
        assert (await s.call("local_read", id=got["task_id"]))["text"] == "row number 0\nrow number 1\nrow number 2"

    reading(monkeypatch, rows)(body)


def test_a_cut_read_says_so(monkeypatch):
    async def body(mcp, s, asked):
        got = await read(mcp)
        assert got["local_complete"] is False

    reading(monkeypatch, reply=dict(texts=[item("a")], truncated=True))(body)


def refused(got, code):
    assert got == dict(task_id=None, state="refused", code=code), got


def test_the_flags_come_together(monkeypatch):
    async def body(mcp, s, asked):
        for flags, code in [
            (dict(local_read=True), "local_read_needs_read_only"),
            (dict(read_only=True), "read_only_needs_local_read"),
            (dict(region=[0, 0, 1, 1]), "local_read_needs_read_only"),
        ]:
            refused(await tool(mcp, "freefall_run_task", text="x", **flags), code)
        refused(await read(mcp, region=[0, 0, 0, 1]), "invalid_request")
        assert "ax.read" not in asked

    reading(monkeypatch)(body)


def test_a_caller_over_http_is_refused(monkeypatch):
    async def body(mcp, s, asked):
        refused(await read(mcp), "caller_not_local")
        assert "ax.read" not in asked

    reading(monkeypatch, http=True)(body)


def test_clients_and_apps_that_cannot_be_read(monkeypatch):
    async def old_client(mcp, s, asked):
        refused(await read(mcp), "client_cannot_read")

    reading(monkeypatch, caps=CAPABLE)(old_client)

    async def blocked(mcp, s, asked):
        refused(await read(mcp), "app_excluded")
        assert not s.supervised

    reading(monkeypatch, reply=dict(texts=[], blocked=True))(blocked)


def test_only_a_known_read_and_its_own_token(monkeypatch):
    async def body(mcp, s, asked):
        first, second = await read(mcp), await read(mcp)
        no = dict(task_id=None, state="refused")
        assert await s.call("local_read", id=12345) == no | dict(code="unknown_read")
        token = (await s.call("local_read", id=first["task_id"]))["next"]
        for bad in (token, "x.1", token + "9", 5):
            id = second["task_id"] if bad == token else first["task_id"]
            assert await s.call("local_read", id=id, token=bad) == no | dict(code="bad_token")
        for _ in range(supervise.READS_KEPT):
            await read(mcp)
        assert await s.call("local_read", id=first["task_id"]) == no | dict(code="unknown_read")

    reading(monkeypatch, [item(LONG)])(body)
