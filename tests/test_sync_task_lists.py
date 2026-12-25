"""Where upstream's task lists, warmed connections and act-or-wait checks meet
this fork's patches: the paths a clean textual merge got wrong or could.
All values are invented; no model, no network, no real input."""

import asyncio
import json
from types import SimpleNamespace

import pytest

import conftest
from freefall.brain import settle
from freefall.config import Config
from freefall.live.agent import LiveAgent
from freefall.safety.egress import LocalOnlyError
from freefall.server.session import Session
from test_issue_15_supervised import finished, supervised, tool
from test_privacy_route import NAME_FIELD, PLAIN, brain_with, table
from test_task_list import scripted, with_session

LIST = "1. open Notes\n2. make a note"


def test_every_task_of_a_list_keeps_the_limits_of_its_request():
    limits = dict(
        local_only=True,
        privacy_route="ollama:qwen3-vl:8b",
        allowed_hosts=["www.example.com"],
        local_only_keys=[("cmd+shift+y", "fills")],
        known_values=["entry"],
    )

    async def body(s):
        log, asked = [], []
        scripted(s, ["done", "done"], log)
        inner = s.brain
        s.brain = lambda *a, **kw: (asked.append(kw), inner(*a, **kw))[1]
        await s.start(LIST, provider="ollama:qwen3-vl:8b", receipts_dir="/receipts", **limits)
        await s.list_job
        assert log == ["open Notes", "make a note"] and len(asked) == 2
        for kw in asked:
            assert {k: kw[k] for k in limits} == limits and kw["task_receipts_dir"] == "/receipts"

    with_session(body)


def test_a_local_only_list_names_the_real_reason_and_queues_nothing():
    async def body(s):
        with pytest.raises(LocalOnlyError):
            await s.start(LIST, provider="openai:gpt-6-luna", local_only=True)
        assert s.tasks.list() == [] and not s.turn_busy()

    with_session(body)


def test_a_supervised_instruction_with_steps_stays_one_supervised_task(monkeypatch):
    seen = []

    async def run():
        async with supervised(monkeypatch, [['done "ok"']], seen=seen) as (mcp, s, _):
            got = await tool(mcp, "freefall_run_task", text="1. open the form\n2. save it")
            assert "list" not in got
            end = await finished(mcp, got["task_id"])
            assert "list" not in end and s.list_job is None and len(s.tasks.list()) == 1

    asyncio.run(run())
    assert "2. save it" in seen[0][1]


def test_a_request_typed_during_a_supervised_task_is_still_refused():
    """Queued after it, the supervisor's stop would have stopped it too."""

    async def body(s):
        hold = asyncio.Event()
        scripted(s, ["hold"], [], hold)
        await s.start("open the form", user=True)
        s.supervised[s.current] = SimpleNamespace()
        with pytest.raises(ValueError, match="busy"):
            await s.start("write a summary", user=True)
        assert s.list is None
        hold.set()
        await s.job

    with_session(body)


def test_a_list_report_puts_no_request_in_the_brain_log(capsys):
    async def body(s):
        scripted(s, ["error", "done"], [])
        await s.start(LIST, user=True)
        await s.list_job

    with_session(body)
    said = capsys.readouterr().err
    assert "task list: 0 of 2 done; task 1 did not finish" in said and "make a note" not in said


def warmed(cfg):
    async def go():
        conftest.WARMED.clear()
        s = Session.__new__(Session)
        s.cfg, s.connecting = cfg, None
        s.warm_connections()
        await s.connecting
        return list(conftest.WARMED)

    return asyncio.run(go())


def test_a_planner_on_this_computer_warms_no_hosted_checker(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    local = dict(provider="ollama:qwen3-vl:8b", decider="openai:gpt-6-luna")
    assert warmed(Config(**local)) == []  # its tasks get the offline checker
    assert warmed(Config(provider="openai:gpt-6-luna", decider="openai:gpt-6-luna", local_only=True)) == []
    named = Config(**local)
    named.named = {"decider"}  # the user chose it: tasks ask it
    assert warmed(named) == ["https://api.openai.com/v1"]


@pytest.mark.parametrize("listed", [None, [1]])
def test_a_delegated_tasks_note_reaches_the_live_model_with_labels(listed):
    async def go():
        sent = []
        s = SimpleNamespace(
            job=None,
            list_job=None,
            tasks=SimpleNamespace(get=lambda tid: tid),
            describe=lambda t: {"state": "done", "notes": ["wrote to ada@example.com"]},
        )

        async def send_text(text):
            sent.append(text)

        agent = SimpleNamespace(s=s, backend=SimpleNamespace(send_text=send_text))
        await LiveAgent._watch_delegate(agent, 1, listed)
        return sent[0]

    said = asyncio.run(go())
    assert "ada@example.com" not in said and "[EMAIL_1]" in said


@pytest.mark.parametrize("routed", [True, False])
def test_with_privacy_routing_the_early_wait_asks_no_model_about_new_frames(monkeypatch, routed):
    """The wait looks at frames gate 1 has not seen, so no checker may get them."""
    judges = []

    def judge(decider):
        judges.append(decider)
        return settle.LocalJudge()

    monkeypatch.setattr(settle, "DecisionJudge", judge)
    monkeypatch.setattr(settle, "SETTLE_EXTRA_S", 0.1)
    brain, *_ = brain_with([table(*PLAIN, NAME_FIELD)])
    if not routed:
        brain.router = None
    brain.cfg.dry_run, brain.cfg.early_done_threshold = False, 0.85
    brain._turn_mutated = True
    checks = []

    async def early():
        checks.append(1)
        brain._early_wait = "loading" if len(checks) == 1 else None
        return 0.1

    async def turn(n):
        return 0, False

    brain._early_done, brain._turn = early, turn
    asyncio.run(brain.run("open the page"))
    assert len(checks) == 2 and len(judges) == (0 if routed else 1)


def test_the_supervisors_replies_have_no_new_field(monkeypatch):
    """Upstream's task lists add fields to the ordinary status only."""

    async def run():
        async with supervised(monkeypatch, [['say "x"', 'done "ok"']]) as (mcp, s, _):
            names = {t.name for t in (await mcp.list_tools()).tools}
            got = await tool(mcp, "freefall_run_task", text="save the form")
            end = await finished(mcp, got["task_id"])
            return names, set(got) | set(end), json.dumps(end)

    names, fields, _ = asyncio.run(run())
    assert names == {
        "freefall_status",
        "freefall_run_task",
        "freefall_task_status",
        "freefall_answer",
        "freefall_stop",
    }
    assert fields <= {"task_id", "state", "steps", "last_steps", "final_state", "code", "text", "fields"}


def test_a_list_task_that_was_stopped_ends_the_list():
    async def body(s):
        log = []
        scripted(s, ["stopped", "done"], log)
        await s.start(LIST + "\nkeep going if one fails", user=True)
        await s.list_job
        assert log == ["open Notes"]

    with_session(body)
