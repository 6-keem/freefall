"""local_only_keys (safety/local_keys.py): a listed key combo is pressed only
on a local planner turn; a hosted turn's press is refused and recorded, and
only local turns learn what the keys do."""

import asyncio
import json
from io import BytesIO

import pytest
from PIL import Image

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.config import Config, ConfigError, load_config
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore, parse_table
from freefall.privacy_route import Detection, PrivacyRouter, Route
from freefall.providers.fake import FakeProvider
from freefall.safety import local_keys
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import Frame

HINT = "fills the personal fields of the web form on screen"
KEYS = local_keys.parse([{"keys": "cmd+shift+y", "hint": HINT}])


def line(text):
    return parse_line(text, width=1280, height=800)


# ------------------------------------------------------------------ parsing


@pytest.mark.parametrize(
    "spelling",
    ["cmd+shift+y", "Command+Shift+Y", "shift+cmd+y", "META + shift + y", "y+shift+⌘", "rightcmd+rightshift+y"],
)
def test_every_spelling_of_the_combo_is_the_same(spelling):
    assert local_keys.parse([spelling])[0].keys == KEYS[0].keys == frozenset({"cmd", "shift", "y"})


@pytest.mark.parametrize(
    "bad",
    [
        "cmd+shift+y",
        [{"keys": "cmd+nokey"}],
        [{"keys": "cmd+y", "extra": 1}],
        [{"keys": 5}],
        [{"keys": "cmd+y", "hint": "x" * 400}],
        [7],
        ["a"] * 17,
    ],
)
def test_bad_entries_are_refused(bad):
    with pytest.raises(ValueError):
        local_keys.parse(bad)


# ------------------------------------------------------------------ the rule


@pytest.mark.parametrize(
    "text",
    [
        "press cmd+shift+y",
        "press Command+Shift+Y",
        "press shift+command+y",
        "key cmd+shift+y",
        "hotkey cmd+shift+y",
        "press cmd+shift+option+y",
        "press rightcmd+shift+y",
    ],
)
def test_a_hosted_turn_may_not_press_it_in_any_spelling(text):
    why = local_keys.refusal(line(text), set(), KEYS, local_turn=False)
    assert why and "cmd+shift+y" in why and "local" in why
    assert local_keys.refusal(line(text), set(), KEYS, local_turn=True) is None


def test_held_keys_count_as_part_of_the_combo():
    assert local_keys.refusal(line("press y"), {"cmd", "shift"}, KEYS, False)
    assert local_keys.refusal(line("hold y"), {"cmd", "shift"}, KEYS, False)
    assert local_keys.refusal(line('type "abcY"'), {"cmd", "shift"}, KEYS, False)
    assert local_keys.refusal(line("press y"), {"shift"}, KEYS, False) is None
    assert local_keys.refusal(line('type "y"'), set(), KEYS, False) is None  # no modifier held: just a letter
    assert local_keys.refusal(line("press cmd+shift+t"), set(), KEYS, False) is None
    assert local_keys.refusal(line("click 10 10"), {"cmd", "shift"}, KEYS, False) is None


def test_hint_and_scrub():
    assert HINT in local_keys.hint(KEYS) and "cmd+shift+y" in local_keys.hint(KEYS)
    assert local_keys.hint([]) is None
    lines = ["press Command+Shift+Y", "key shift+cmd+y (refused: x)", "press cmd+shift+t", "click 10 10"]
    out = local_keys.scrub(lines, KEYS)
    assert out == [local_keys.PLACEHOLDER, local_keys.PLACEHOLDER, "press cmd+shift+t", "click 10 10"]


# ------------------------------------------------------------------ the brain

NAME_FIELD = {"role": "AXTextField", "label": "氏名", "value": "山田 太郎"}


def _frame(seq):
    buf = BytesIO()
    Image.new("RGB", (1280, 800), "white").save(buf, "JPEG")
    return Frame(buf.getvalue(), 1280, 800, 0.0, seq=seq)


def _brain(routes, script, tmp_path, local_only=False):
    """`routes`: per turn, True = gate 1 routes it local. None: no router."""
    clock, ring, backend, ks = SessionClock(), FrameRing(), DryRunBackend(), KillSwitch()
    ring.push(_frame(1))
    elements = ElementStore()
    elements.put(
        parse_table(
            {
                "table": "t1",
                "frame_seq": 1,
                "frame": [1280, 800],
                "elements": [{"n": 1, "x": 10, "y": 10, "w": 300, "h": 30, **NAME_FIELD}],
            }
        )
    )
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    cloud = FakeProvider(script=list(script), model="cloud")
    local = FakeProvider(script=list(script), model="local")
    router = None
    if routes is not None:
        router = PrivacyRouter(Route("local", local, FakeDecider({"risk": 0, "step_done": 0.9})))
        turns = iter(routes)

        async def detect(table, frame=None):
            return Detection(next(turns))

        router.detect = detect
    brain = Brain(
        provider=local if local_only else cloud,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        elements=elements,
        router=router,
        config=BrainConfig(
            max_turns=len(script),
            verify_done=False,
            early_done_threshold=None,
            local_only_keys=KEYS,
            local_only=local_only,
            receipts_dir=str(tmp_path / "receipts"),
            receipt_id="task-1",
        ),
        printer=lambda _: None,
    )
    return brain, backend, cloud, local


def _prompt(provider, i=0):
    return "\n".join(m.content for m in provider.calls[i]["messages"])


def test_a_hosted_turn_press_is_refused_and_recorded(tmp_path):
    brain, backend, cloud, local = _brain([False], ["press cmd+shift+y\n"], tmp_path)
    result = asyncio.run(brain.run("fill in the form"))
    assert backend.posted == [] and result.status != "done"
    assert local.calls == [] and HINT not in _prompt(cloud)
    assert "refused" in brain.confirmed[0]
    step = json.loads(open(brain.receipt_path, encoding="utf-8").read())["steps"][0]
    assert step["ack"] == "refused" and step["reason"].startswith("local_only_keys:")
    assert "local" in brain.outcome.reason or brain.outcome.state != "done"


def test_a_local_turn_presses_it_and_learns_the_hint(tmp_path):
    brain, backend, cloud, local = _brain([True], ["press cmd+shift+y\n"], tmp_path)
    asyncio.run(brain.run("fill in the form"))
    assert backend.posted and cloud.calls == []
    assert HINT in _prompt(local)
    step = json.loads(open(brain.receipt_path, encoding="utf-8").read())["steps"][0]
    assert step["verb"] == "press" and step["ack"] == "simulated" and step["consequential"] is False


def test_a_local_only_run_presses_it_without_a_router(tmp_path):
    brain, backend, _, local = _brain(None, ["press cmd+shift+y\n"], tmp_path, local_only=True)
    asyncio.run(brain.run("fill in the form"))
    assert backend.posted and HINT in _prompt(local)


def test_without_a_router_or_local_only_it_is_refused(tmp_path):
    brain, backend, cloud, _ = _brain(None, ["press cmd+shift+y\n"], tmp_path)
    asyncio.run(brain.run("fill in the form"))
    assert backend.posted == [] and HINT not in _prompt(cloud)


def test_a_hosted_turn_after_a_local_one_reads_a_placeholder(tmp_path):
    brain, backend, cloud, local = _brain([True, False], ["press cmd+shift+y\n", 'done "ok"\n'], tmp_path)
    asyncio.run(brain.run("fill in the form"))
    assert backend.posted and len(local.calls) == 1 and len(cloud.calls) == 1
    seen = _prompt(cloud)
    assert local_keys.PLACEHOLDER in seen and "cmd+shift+y" not in seen and HINT not in seen


# ------------------------------------------------------------------ config and session


def test_config_reads_and_checks_entries(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text(f'local_only_keys = [{{ keys = "cmd+shift+y", hint = "{HINT}" }}]\n', encoding="utf-8")
    assert load_config(path).local_only_keys == [{"keys": "cmd+shift+y", "hint": HINT}]
    path.write_text('local_only_keys = [{ keys = "cmd+nokey" }]\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(path)


def test_a_session_joins_the_configured_and_the_task_keys(tmp_path):
    from freefall.server.session import Session

    s = Session(
        Config(provider="fake:demo", decider="fake", data_dir=str(tmp_path / "d"), local_only_keys=["cmd+shift+y"])
    )
    try:
        b = s.brain(planning=True, local_only_keys=[{"keys": "ctrl+shift+u", "hint": "x"}])
        assert [k.combo for k in b.cfg.local_only_keys] == ["cmd+shift+y", "control+shift+u"]
        assert b.cfg.local_only is False
        assert s.brain(planning=True, local_only=True).cfg.local_only is True
        with pytest.raises(ValueError):
            asyncio.run(s.call("run_task", text="x", mode="dry-run", local_only_keys=[{"keys": "cmd+nokey"}]))
    finally:
        s.tasks.close()
        if s.capture:  # run_task starts the screen capture before it checks its arguments
            s.capture.stop()


def test_the_mcp_tool_passes_the_keys_on():
    from freefall.mcp import build

    class Bridge:
        async def call(self, name, **kw):
            self.sent = (name, kw)
            return {}

    bridge = Bridge()
    entry = {"keys": "cmd+shift+y", "hint": HINT}
    asyncio.run(build(bridge).call_tool("freefall_run_task", {"text": "x", "local_only_keys": [entry]}))
    assert bridge.sent[0] == "run_task" and bridge.sent[1]["local_only_keys"] == [entry]
