"""Where upstream 0.3.1 and later meets this fork's patches: the paths a clean
textual merge would have got wrong. All values are invented."""

import asyncio

import pytest

from freefall.act.executor import ExecResult
from freefall.brain.loop import NO_ACKNOWLEDGEMENT, RunResult
from freefall.clock import ActionTiming
from freefall.commands import Command, parse_line
from freefall.config import Config
from freefall.mcp import QUERIES
from freefall.providers.base import ProviderError
from freefall.safety import egress
from freefall.safety.gate import SECURE_FIELD, Verdict
from test_privacy_route import NAME_FIELD, PLAIN, brain_with, table

LAN = "http://192.168.1.9:11434/v1"


@pytest.fixture(autouse=True)
def no_server_addresses(monkeypatch):
    for vendor in ("OLLAMA", "LMSTUDIO", "VLLM", "NEMOTRON", "OPENAI_COMPATIBLE"):
        monkeypatch.delenv(f"FREEFALL_{vendor}_BASE_URL", raising=False)


def dispatch(brain, line):
    brain.task, frame = "fill in the form", brain.ring.newest()
    t = frame.t
    asyncio.run(brain._dispatch(parse_line(line), ActionTiming(1, 1, line, t, t, t, t, t), frame))


@pytest.mark.parametrize(
    "changes",
    [
        {"provider": "ollama:qwen3-vl:8b", "base_urls": {"ollama": LAN}},
        {"privacy_route": "ollama:qwen3-vl:8b", "base_urls": {"ollama": LAN}},
        {"base_urls": {"ollama": LAN}},  # an MCP caller may pick it
    ],
)
def test_a_server_on_the_network_is_local_but_the_screen_leaves_this_computer(changes):
    cfg = Config(**{"provider": "lmstudio:qwen", "decider": "local", **changes})
    assert egress.is_local("provider", "ollama:qwen3-vl:8b", cfg)
    assert egress.screen_stays_local(cfg) is False


def test_an_ollama_cloud_model_is_not_local_anywhere():
    cfg = Config(local_only=True)
    egress.require_local("provider", "ollama:qwen3-vl:8b", cfg)
    for kind, spec in (("provider", "ollama:qwen3-vl:235b-cloud"), ("decider", "structured:ollama:gemma4:cloud")):
        with pytest.raises(egress.LocalOnlyError):
            egress.require_local(kind, spec, cfg)


@pytest.mark.parametrize("first", [None, "ax_focus_failed: no"])
def test_the_line_sent_after_a_password_question_carries_the_value_not_its_label(first):
    brain, *_ = brain_with([table(*PLAIN)])
    label = brain.redactor.text("ada@example.com")
    assert label == "[EMAIL_1]"
    brain.cfg.dry_run = False
    brain.gate.live = True
    brain.gate.confirm = lambda cmd, v: asyncio.sleep(0, True)
    replies, sent = [*([first] if first else []), SECURE_FIELD, None], []

    async def assess(*a, **kw):
        return Verdict("allow", "fast", fast=kw.get("allow_fast", True))

    async def execute(cmd, frame):
        sent.append((cmd.args["text"], cmd.args.get("confirmed")))
        return ExecResult(cmd, error=replies.pop(0))

    brain.gate.assess, brain.executor.execute = assess, execute
    dispatch(brain, f'type "{label}"')
    assert replies == [] and sent[-1] == ("ada@example.com", True)
    assert {text for text, _ in sent} == {"ada@example.com"}


def test_a_zoom_comes_back_after_an_unreadable_reply_with_privacy_routing_on():
    """The zoom is cut from a masked copy; the retry compares the frame itself."""
    brain, cloud, local, _ = brain_with([table(*PLAIN, NAME_FIELD)])
    brain.cfg.max_turns = 3
    images = []

    async def stream(messages, *, images=(), **kw):
        seen.append(list(images))
        if len(seen) == 2:
            raise ProviderError("ollama error: tool call parsing failed")
        yield "inspect 0 80 400 60\n" if len(seen) == 1 else 'done "ok"\n'

    seen = images
    local.stream = stream
    asyncio.run(brain.run("fill in the form"))
    assert cloud.calls == [] and len(seen) == 3
    assert len(seen[1]) == 2 and seen[2] == seen[1]


def test_an_unacknowledged_line_is_unknown_and_the_next_return_counts_as_a_send():
    brain, *_ = brain_with([table(*PLAIN)])
    brain.cfg.dry_run = False
    brain._in_opener = "app"

    async def execute(cmd, frame):
        return ExecResult(cmd, error=NO_ACKNOWLEDGEMENT)

    brain.executor.execute = execute
    dispatch(brain, 'type "ada"')
    step = brain.timings[-1].extra["evidence"]
    assert step.ack == "unknown" and brain._in_opener == ""


def test_a_line_taken_back_takes_its_click_point_with_it():
    brain, *_ = brain_with([table(*PLAIN)])
    click = parse_line("click 20 20")
    brain._repeats(click)
    assert brain._turn_points
    brain._unrecord(click)
    assert brain._turn_actions == [] and brain._turn_points == []


def test_a_turn_whose_click_never_went_out_is_no_visit_for_the_loop_guard():
    brain, *_ = brain_with([table(*PLAIN)])
    brain._turn_frame = brain.ring.newest()
    for ran in (True, False):
        brain._turn_actions, brain._turn_points = ["click 20 20"], [(20, 20)] if ran else []
        brain._after_repeat(None, RunResult("max_turns"))
    assert len(brain._visits) == 1


def test_element_names_in_the_planner_history_are_labelled_and_stay_off_after_a_local_turn():
    brain, *_ = brain_with([table(*PLAIN)])
    element = {"role": "AXButton", "title": "x" * 70 + " ada@example.com"}
    cmd = Command("el_press", {"el": 1, "element": element}, "press #1")
    brain.router.last = "cloud"
    brain._note_element(cmd, "ok")
    assert "[EMAIL_1" in brain._planner_history()[-1] and "ada@" not in brain._planner_history()[-1]
    brain.router.last = "local"
    brain._note_element(cmd, "ok")
    assert brain._planner_history()[-1] == "press #1 (ok)"


def test_a_copy_of_a_line_skipped_as_a_revisit_is_skipped_too():
    brain, *_ = brain_with([table(*PLAIN)])
    brain._repeat_streak, brain._repeat_tail = 0, "click 20 20"
    assert brain._repeats(parse_line("click 20 20"))


def test_only_reading_mcp_operations_have_a_deadline():
    assert not QUERIES & {"run_task", "act", "decide", "stop", "set_mode", "supervised_run", "supervised_answer"}
