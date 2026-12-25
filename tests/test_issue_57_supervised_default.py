"""`freefall mcp` is supervised mode unless --all-tools asks for every tool (issue #57)."""

import asyncio

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

import freefall.mcp
from freefall.cli import main

SUPERVISED = {"freefall_run_task", "freefall_task_status", "freefall_answer", "freefall_status", "freefall_stop"}
SEES = {"freefall_observe", "freefall_act", "freefall_decide", "freefall_point", "freefall_set_mode", "freefall_tasks"}


class Asked:
    """A brain that only notes what it was asked."""

    def __init__(self):
        self.calls = []

    async def call(self, op, **args):
        self.calls.append((op, args))
        return dict(task_id=1)

    async def close(self):
        pass


def start(monkeypatch, *argv):
    """Runs `freefall mcp *argv` up to its transport: (tool names, http, what run_task asks the brain)."""
    servers, brain, build = [], Asked(), freefall.mcp.build

    def note(bridge=None, *args, **kw):
        server = build(brain, *args, **kw)

        async def http():
            servers.append((server, True))

        server.run = lambda: servers.append((server, False))
        server.run_streamable_http_async = http
        return server

    monkeypatch.setattr(freefall.mcp, "build", note)
    assert main(["mcp", *argv]) == 0
    [(server, http)] = servers

    async def look():
        async with create_connected_server_and_client_session(server) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            await c.call_tool("freefall_run_task", {"text": "Save"})
            return names

    names = asyncio.run(look())
    [asked] = brain.calls
    return names, http, asked


HTTP = [[], ["--http", "127.0.0.1:8799"]]


@pytest.mark.parametrize("http", HTTP)
@pytest.mark.parametrize(
    "flags, executor",
    [([], ""), (["--supervised"], ""), (["--supervised", "ollama:qwen3.5:9b"], "ollama:qwen3.5:9b")],
)
def test_supervised_is_the_default(monkeypatch, http, flags, executor):
    names, over_http, (op, args) = start(monkeypatch, *http, *flags)
    assert names == SUPERVISED and over_http is bool(http)
    # "" is the app's own model (server/supervise.py).
    assert op == "supervised_run" and args["executor"] == executor and args["caller_local"] is not over_http


@pytest.mark.parametrize("http", HTTP)
def test_all_tools_gives_every_tool(monkeypatch, http):
    names, over_http, (op, _) = start(monkeypatch, *http, "--all-tools")
    assert names == SUPERVISED - {"freefall_answer"} | SEES and over_http is bool(http)
    assert op == "run_task"


@pytest.mark.parametrize("http", HTTP)
@pytest.mark.parametrize(
    "flags",
    [
        ["--supervised", "--all-tools"],
        ["--all-tools", "--supervised"],
        ["--supervised", "ollama:qwen3.5:9b", "--all-tools"],
    ],
)
def test_both_options_are_refused(monkeypatch, capsys, http, flags):
    monkeypatch.setattr(freefall.mcp, "run", lambda *a: pytest.fail("started"))
    with pytest.raises(SystemExit) as exc:
        main(["mcp", *http, *flags])
    assert exc.value.code == 2 and "not allowed with argument" in capsys.readouterr().err
