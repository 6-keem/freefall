"""Issue #17: Ollama loads the model when the user is about to ask (talk keys
down, command box open), so the first answer does not wait for it. Fake server."""

import asyncio
import json
from http.server import BaseHTTPRequestHandler
from threading import Thread

import pytest
from loopback_http import LoopbackHTTPServer

from freefall.config import Config
from freefall.server import session as session_mod
from freefall.server.session import HEADER, Session

MODEL = "qwen3.5:9b-16k"
PCM = HEADER.pack(2, 0.0, 0) + b"\0\0" * 240


@pytest.fixture
def ollama():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append((self.path, body))
            self.send_response(server.status)
            self.end_headers()
            self.wfile.write(b'{"done": true, "done_reason": "load"}')

        def log_message(self, *args):
            pass

    server = LoopbackHTTPServer(("127.0.0.1", 0), Handler)
    server.status = 200
    server.seen = seen
    Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def session(ollama, **kw):
    kw = {"provider": f"ollama:{MODEL}", **kw}
    s = Session(Config(base_urls={"ollama": f"http://127.0.0.1:{ollama.server_port}/v1"}, stt="off", **kw))
    s.telemetry = None
    return s


def run(s, *steps):
    """Each step, then the warm-up it started, if any."""

    async def go():
        for step in steps:
            result = step(s)
            if asyncio.iscoroutine(result):
                await result
            if s.warming:
                await asyncio.wait_for(s.warming, 10)

    asyncio.run(go())


def talk(s):
    s.audio.clear()
    s.media(PCM)
    s.media(PCM)  # the same recording


def front(name):
    return lambda s: s.receive(json.dumps({"type": "client.state", "data": {"frontmost_app": name}}))


LOADED = [("/api/generate", {"model": MODEL})]  # no prompt, no options, no keep_alive


def test_the_talk_keys_load_the_model_with_its_name_only(ollama):
    run(session(ollama), talk)
    assert ollama.seen == LOADED


def test_the_command_box_loads_the_model_but_other_apps_do_not(ollama):
    s = session(ollama)
    run(s, front("Safari"))
    assert ollama.seen == []
    run(s, front("Freefall"))
    assert ollama.seen == LOADED


def test_no_second_ping_until_the_model_may_be_gone(ollama):
    s = session(ollama)
    run(s, talk, talk, front("Freefall"))
    assert ollama.seen == LOADED
    s.warmed_t -= session_mod.WARM_LOCAL_EVERY_S
    s.warming = None
    run(s, front("Freefall"))  # still in front: not opened again
    assert ollama.seen == LOADED
    run(s, talk)
    assert ollama.seen == LOADED * 2


def test_nothing_is_sent_while_a_task_runs(ollama):
    s = session(ollama)
    s.current = 1
    run(s, talk)
    assert ollama.seen == [] and s.warming is None


def test_a_failure_is_quiet(ollama, capsys):
    ollama.status = 500
    s = session(ollama)
    run(s, talk)
    assert len(ollama.seen) == 1 and len(s.audio) == 960
    assert "provider warm-up skipped: ProviderError" in capsys.readouterr().err


def test_the_privacy_route_model_is_loaded_when_the_planner_is_hosted(ollama):
    run(session(ollama, provider="openai:gpt-6-luna", privacy_route=f"ollama:{MODEL}"), talk)
    assert ollama.seen == LOADED


def test_only_the_planner_when_both_are_local(ollama):
    run(session(ollama, privacy_route="ollama:other"), talk)
    assert ollama.seen == LOADED


def test_a_hosted_server_or_planner_gets_nothing(ollama, monkeypatch):
    monkeypatch.setattr(session_mod, "get_provider", lambda *a: pytest.fail("built a provider"))
    hosted = session(ollama)
    hosted.cfg.base_urls["ollama"] = "https://8.8.8.8/v1"
    run(hosted, talk)
    run(session(ollama, provider="openai:gpt-6-luna"), talk)
    assert ollama.seen == []
