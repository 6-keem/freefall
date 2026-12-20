"""Live mode never handles personal information (fork patch).

Live models are hosted, so a screen where gate 1 (privacy_route.Gate1) finds
personal information is never sent: the backend gets one black frame and a
note, the user a message, and act, find, check and draw are refused with a
pointer to `task delegate`. Typing a personal value is refused too. With
local_only or privacy_route set, a screen with no element table to check is
withheld as well (fail closed). Fake backend, simulated clock, no network.
"""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from freefall.config import Config
from freefall.elements import ElementStore, ElementTable
from freefall.known_values import make_entry, parse
from freefall.live.agent import LiveAgent
from freefall.live.base import LiveEvent
from freefall.live.fake import FakeLiveBackend
from freefall.server.session import Session
from freefall.types import Frame

real_sleep = asyncio.sleep
W, H = 64, 40


def screen(i: int) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (W, H), "white" if i % 2 else "gray").save(buf, "JPEG")
    return buf.getvalue()


def table(seq: int, **el) -> ElementTable:
    return ElementTable("t", seq, W, H, {1: {"role": "AXStaticText", "x": 0, "y": 0, "w": 20, "h": 10, **el}})


CLEAN = {"title": "Search results"}
EMAIL = {"title": "Contact", "value": "hanako@example.com"}
NAME_FIELD = {"role": "AXTextField", "title": "氏名"}


class Done(Exception):
    pass


def run_frames(monkeypatch, screens, *, strict=False, with_tables=True, known=None):
    """Run LiveAgent._frames on a simulated clock, one new frame per second;
    `screens[i]` is frame i+1's table contents (None: no table). Returns the
    frames the backend got, with their notes, and the agent."""
    now = [0.0]
    frames: list[Frame] = []
    store = ElementStore() if with_tables else None

    async def sleep(d):
        now[0] += max(d, 1e-3)
        await real_sleep(0)

    async def wait_for(pred, timeout=5):
        if len(frames) >= len(screens):
            raise Done
        now[0] = float(len(frames) + 1)
        i = len(frames) + 1
        frames.append(Frame(screen(i), W, H, now[0], seq=i))
        if store is not None and screens[i - 1] is not None:
            store.put(table(i, **screens[i - 1]))
        elif store is not None:
            store.clear()
        return frames[-1]

    session = Mock()
    session.clock.now = lambda: now[0]
    session.ring.wait_for = wait_for
    session.ring.newest = lambda: frames[-1] if frames else None
    session.frame_hold = lambda f: None
    session.emit = AsyncMock()
    backend = FakeLiveBackend()
    sent: list[tuple[Frame, str]] = []

    async def send_frame(frame, note=""):
        sent.append((frame, note))
        return True

    backend.send_frame = send_frame
    agent = LiveAgent(session, backend, None, None, idle_gap_s=0.5, elements=store, strict=strict, known=known)
    monkeypatch.setattr("freefall.live.agent.asyncio", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr("freefall.live.agent.time", SimpleNamespace(monotonic=lambda: now[0]))

    async def go():
        try:
            await agent._frames()
        except Done:
            pass

    asyncio.run(go())
    return sent, agent, session


def black(frame: Frame) -> bool:
    with Image.open(BytesIO(frame.jpeg)) as im:
        return max(im.convert("L").getextrema()) < 16


def test_clean_screens_are_sent_as_before(monkeypatch):
    sent, agent, session = run_frames(monkeypatch, [CLEAN, CLEAN, CLEAN])
    assert [f.seq for f, _ in sent] == [1, 2, 3]
    assert not any(black(f) for f, _ in sent)
    assert agent.metrics.frames_withheld == 0
    session.emit.assert_not_awaited()


def test_frames_without_a_table_are_sent_when_no_privacy_option_is_on(monkeypatch):
    sent, agent, _ = run_frames(monkeypatch, [None, None], with_tables=False)
    assert [f.seq for f, _ in sent] == [1, 2] and not any(black(f) for f, _ in sent)


@pytest.mark.parametrize("private", [EMAIL, NAME_FIELD])
def test_a_private_screen_is_withheld_and_the_user_is_told(monkeypatch, private):
    sent, agent, session = run_frames(monkeypatch, [CLEAN, private, private, CLEAN])
    real = [f for f, _ in sent if not black(f)]
    blanks = [(f, note) for f, note in sent if black(f)]
    assert [f.seq for f in real] == [1, 4]  # frames 2 and 3 never left
    assert len(blanks) == 1 and "personal information" in blanks[0][1] and "delegate" in blanks[0][1]
    assert agent.metrics.frames_withheld == 2
    session.emit.assert_awaited_once()
    assert session.emit.await_args.args[0] == "say"
    assert not agent.private  # the clean screen resumed sending


@pytest.mark.parametrize("with_tables", [True, False])
def test_strict_withholds_screens_it_cannot_check(monkeypatch, with_tables):
    sent, agent, _ = run_frames(monkeypatch, [None, None, CLEAN], strict=True, with_tables=with_tables)
    if with_tables:
        assert [f.seq for f, _ in sent if not black(f)] == [3]
    else:
        assert all(black(f) for f, _ in sent) and len(sent) == 1
    assert agent.private in ([], ["NO_TEXT"])
    assert agent.metrics.frames_withheld == 2 + (not with_tables)


def tool_agent(contents, *, strict=False, known=None):
    store = ElementStore()
    if contents is not None:
        store.put(table(1, **contents))
    session = Mock()
    session.clock.now = lambda: 0.0
    session.ring.newest = lambda: Frame(screen(1), W, H, 0.0, seq=1)
    session.emit = AsyncMock()
    backend = FakeLiveBackend()
    agent = LiveAgent(session, backend, None, None, elements=store, strict=strict, known=known)
    agent.tool_act = AsyncMock(return_value={"ok": True, "done": ["ran"]})
    agent.tool_find = AsyncMock(return_value={"ok": True, "found": True})
    agent.tool_say = AsyncMock(return_value={"ok": True})
    return agent, backend


def call(agent, name, **args):
    asyncio.run(agent._tool(LiveEvent("tool_call", call_id="c1", name=name, args=args)))
    return agent.backend.results[-1][1]


@pytest.mark.parametrize("private", [EMAIL, NAME_FIELD])
def test_screen_tools_are_refused_on_a_private_screen(private):
    agent, _ = tool_agent(private)
    act = call(agent, "act", lines=['click @"name field"', 'type "Hanako"'])
    assert not act["ok"] and "personal information" in act["error"] and "delegate" in act["error"]
    assert not call(agent, "find", target="name field")["ok"]
    agent.tool_act.assert_not_awaited()
    agent.tool_find.assert_not_awaited()
    assert call(agent, "say", text="Handing this to the planner")["ok"]


def test_typing_a_personal_value_is_refused_even_on_a_clean_screen():
    agent, _ = tool_agent(CLEAN)
    refused = call(agent, "act", lines=['click @"field"', 'type "hanako@example.com"'])
    assert not refused["ok"] and "EMAIL" in refused["error"]
    agent.tool_act.assert_not_awaited()
    assert call(agent, "act", lines=['click @"search field"', 'type "ramen near me"'])["ok"]


def test_strict_refuses_screen_tools_without_a_table():
    agent, _ = tool_agent(None, strict=True)
    assert "NO_TEXT" in call(agent, "act", lines=["press enter"])["error"]
    lax, _ = tool_agent(None)
    assert call(lax, "act", lines=["press enter"])["ok"]


def test_live_prompt_tells_the_model_to_delegate_personal_work():
    from freefall.live.agent import LIVE_PROMPT

    assert "personal information" in LIVE_PROMPT and "delegate" in LIVE_PROMPT


@pytest.mark.parametrize("option", [{"local_only": True}, {"privacy_route": "ollama:qwen3-vl"}])
def test_session_makes_live_strict_under_local_only_or_privacy_route(option):
    async def run():
        cfg = Config(provider="fake:scripted", decider="local", grounder="", live_provider="fake:fixture", **option)
        s = Session(cfg)
        s.ring.push(Frame(screen(1), W, H, s.clock.now(), seq=1))
        await s.live_start()
        agent = s.live
        refused = await agent._private_refusal(LiveEvent("tool_call", name="act", args={"lines": ["press enter"]}))
        await s.live_stop()
        return agent.strict, refused

    strict, refused = asyncio.run(run())
    assert strict and refused is not None and "NO_TEXT" in refused["error"]


def test_a_delegated_task_note_reaches_the_live_model_without_values():
    agent, backend = tool_agent(CLEAN)
    agent.s.job = None
    agent.s.tasks.get = lambda i: i
    agent.s.describe = lambda t: {"state": "done", "notes": ["Typed hanako@example.com into Email"]}
    backend.send_text = AsyncMock()
    asyncio.run(agent._watch_delegate(1))
    text = backend.send_text.await_args.args[0]
    assert "hanako@example.com" not in text and "[EMAIL_1]" in text


# The user's own values (config known_values, salted hashes): an unlabeled name
# or address the patterns miss.
MINE = make_entry(["山田太郎", "山田", "東京都港区芝公園4丁目2番8号"], salt=bytes(range(16)))
OWN_NAME = {"title": "ようこそ 山田 太郎 さん"}


@pytest.mark.parametrize("known", [None, parse(MINE)])
def test_a_screen_with_the_users_own_name_is_withheld_only_with_known_values(monkeypatch, known):
    sent, agent, _ = run_frames(monkeypatch, [CLEAN, OWN_NAME, CLEAN], known=known)
    real = [f.seq for f, _ in sent if not black(f)]
    if known:
        assert real == [1, 3] and agent.metrics.frames_withheld == 1
    else:
        assert real == [1, 2, 3] and agent.metrics.frames_withheld == 0


@pytest.mark.parametrize("known", [None, parse(MINE)])
def test_typing_a_known_value_is_refused_only_with_known_values(known):
    agent, _ = tool_agent(CLEAN, known=known)
    result = call(agent, "act", lines=['click @"name field"', 'type "山田 太郎"'])
    if known:
        assert not result["ok"] and "KNOWN" in result["error"]
        assert "山田" not in result["error"]
        agent.tool_act.assert_not_awaited()
    else:
        assert result["ok"]


def test_session_passes_config_known_values_to_live():
    async def run(cfg):
        s = Session(cfg)
        s.ring.push(Frame(screen(1), W, H, s.clock.now(), seq=1))
        await s.live_start()
        agent = s.live
        await s.live_stop()
        return agent.known

    base = dict(provider="fake:scripted", decider="local", grounder="", live_provider="fake:fixture")
    assert asyncio.run(run(Config(**base))) is None
    known = asyncio.run(run(Config(**base, known_values=MINE)))
    assert known and known.find("山田太郎") == [(0, 4)]
