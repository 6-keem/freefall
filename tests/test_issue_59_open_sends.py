"""A send whose result is unknown is never repeated by itself (issue #59).

Made-up data, no model, no real screen or input: scripted planners, a dry
backend or a test client, and a temporary folder for the records."""

import asyncio
import json
import os
import subprocess
import sys
import textwrap
import time
from types import SimpleNamespace

import pytest

from freefall.brain.loop import NO_ACKNOWLEDGEMENT, RunResult
from freefall.brain.send_guard import SendGuard
from freefall.commands import parse_line
from freefall.decide.base import Answer
from freefall.decide.local import LocalDecider
from freefall.decide.structured import StructuredDecider
from freefall.evidence import CODES
from freefall.open_sends import CODE, KINDS, OpenSends, sends_dir
from freefall.safety import acting

from test_issue_15_supervised import SCREEN, _clean, el, finished, step, supervised, tool
from test_repeat_sends import _brain, _returns
from test_routine_steps import SEND as SEND_BUTTON
from test_routines import app, send_plan
from test_task_list import cli_run

assert _clean  # the autouse fixture of issue 15 applies here too

TASK = "send hello to Sam"


@pytest.fixture(autouse=True)
def _own_lock(monkeypatch, tmp_path):
    """The acting lock of this computer (~/.freefall) is not touched or waited for."""
    monkeypatch.setattr(acting, "lock_path", lambda: tmp_path / "acting.lock")


SEND = 'type "hello"\npress return\ndone "sent"\n'


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setenv("FREEFALL_SENDS_DIR", str(tmp_path / "sends"))
    return OpenSends(tmp_path / "sends")


def lost(store, request=TASK, **kw):
    """What an earlier run left behind: its send went out, no result came."""
    r = store.add(request, **{"task": "task-7", "turn": 1, "index": 2, "kind": "send", **kw})
    store.texts.clear()  # another process
    return r


def run(store, script=SEND, answers=(), task=TASK, happened=0.5, **cfg):
    brain, backend, asked, ks = _brain([script], answers=answers, step_done=0.9, open_sends=store, **cfg)
    brain.decider.answers["already_happened"] = happened
    result = asyncio.run(brain.run(task))
    return SimpleNamespace(brain=brain, sent=_returns(backend), asked=asked, result=result, out=brain.outcome)


# ------------------------------------------------------------ the record
def test_the_record_is_on_disk_while_the_line_is_out_and_gone_after_the_answer(store):
    brain, _, _, _ = _brain([SEND], step_done=0.9, open_sends=store, receipt_id="task-7")
    seen, execute = [], brain.executor.execute

    async def spy(cmd, frame):
        seen.append((cmd.verb, [(r.task, r.turn, r.index, r.kind) for r in store.all()]))
        return await execute(cmd, frame)

    brain.executor.execute = spy
    asyncio.run(brain.run(TASK))
    assert ("type", []) in seen  # an ordinary line leaves no record
    assert ("press", [("task-7", 1, 2, "send")]) in seen
    assert store.all() == [] and brain.outcome.state == "done"


def test_nothing_private_is_in_the_folder(store):
    r = store.add(
        "Send zebra-canary to Harriet Vane",
        task="task-1",
        turn=1,
        index=1,
        kind="send",
        action=store.hash("Slack zebra-canary"),
    )
    assert set(json.loads((store.dir / f"{r.id}.json").read_text())) == {
        "id", "task", "turn", "index", "kind", "at", "request", "action", "supervised", "told",
    }  # fmt: skip
    for f in store.dir.iterdir():
        data = f.read_bytes().lower()
        assert not any(w in data for w in (b"zebra", b"harriet", b"vane", b"slack")), f
        if os.name == "posix":
            assert f.stat().st_mode & 0o077 == 0
    assert store.hash("x") != OpenSends(store.dir.parent / "other").hash("x")  # the key is random


def test_records_expire_like_receipts(store):
    r = lost(store)
    path = store.dir / f"{r.id}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "at": time.time() - 8 * 86400}))
    assert OpenSends(store.dir, 0).all()  # 0: kept
    assert store.all() == [] and not path.exists()


CRASH = """
import asyncio, os, sys
sys.path[:0] = {path!r}
from freefall.open_sends import OpenSends
from test_repeat_sends import _brain

when, folder = sys.argv[1:]
brain, *_ = _brain(['type "hello"\\npress return\\ndone "sent"\\n'], open_sends=OpenSends(folder), receipt_id="task-7")
execute, finalize = brain.executor.execute, brain.gate.finalize

async def dying_execute(cmd, frame):
    res = await execute(cmd, frame)
    if when == "sent" and cmd.verb == "press":
        os._exit(9)
    return res

async def dying_finalize(cmd, v):
    v = await finalize(cmd, v)
    if when == "gate" and cmd.verb == "press":
        os._exit(9)
    return v

brain.executor.execute, brain.gate.finalize = dying_execute, dying_finalize
if when == "answered":
    brain._evidence = lambda cmd, *_: os._exit(9) if cmd.verb == "press" else None
asyncio.run(brain.run("send hello to Sam"))
"""


@pytest.mark.skipif(sys.platform == "win32", reason="runs a macOS brain")
@pytest.mark.parametrize("when, left", [("gate", 0), ("sent", 1), ("answered", 0)])
def test_a_crash_leaves_a_record_only_between_send_and_answer(store, when, left):
    code = textwrap.dedent(CRASH).format(path=[p for p in sys.path if p])
    died = subprocess.run(
        [sys.executable, "-c", code, when, str(store.dir)],
        capture_output=True,
        text=True,
        env={**os.environ, "HOME": str(store.dir.parent)},
    )
    assert died.returncode == 9, died.stderr
    assert [r.task for r in store.all()] == ["task-7"] * left
    again = run(store, answers=[True])
    assert len(again.asked) == left and again.sent == 1  # a question only when the result is unknown


# ------------------------------------------------------- the same request
def test_the_same_request_asks_before_sending_again_and_no_is_unknown(store):
    lost(store)
    got = run(store)
    assert got.sent == 0 and len(got.asked) == 1 and "may already have sent it" in got.asked[0][1]
    assert (got.out.state, got.out.code) == ("unknown", CODE) and CODE in CODES
    assert len(store.all()) == 1  # a no does not settle it, and the next run asks again


def test_a_yes_sends_and_clears_the_block(store):
    lost(store)
    got = run(store, answers=[True])
    assert got.sent == 1 and got.out.state == "done" and store.all() == []
    assert run(store).asked == []


def test_a_screen_that_shows_it_settles_the_record_and_the_run_goes_on(store):
    lost(store)
    got = run(store, script='done "it was already sent"\n', happened=0.95)
    assert got.sent == 0 and got.asked == [] and got.out.state == "done" and store.all() == []


def test_a_send_after_the_screen_showed_it_still_asks(store):
    lost(store)
    got = run(store, happened=0.95)
    assert got.sent == 0 and "already sent it" in got.asked[0][1]


def test_the_same_message_in_other_words_asks_too(store):
    lost(store, "another request", action=_action(store))
    got = run(store)
    assert got.sent == 0 and len(got.asked) == 1


def _action(store):
    """The action hash a run of SEND records."""
    probe = OpenSends(store.dir)
    brain, *_ = _brain([SEND], step_done=0.9, open_sends=probe)
    seen, add = [], probe.add
    probe.add = lambda text, **kw: seen.append(kw["action"]) or add(text, **kw)
    asyncio.run(brain.run(TASK))
    return seen[0]


def test_a_different_message_is_not_held_up(store):
    lost(store, "send lunch plans to Kim", action=store.hash("Slack lunch at noon"))
    got = run(store)
    assert got.sent == 1 and got.asked == [] and len(store.all()) == 1


def test_a_settled_send_asks_nothing_later(store):
    assert run(store).asked == [] and run(store).asked == []


def test_ordinary_lines_run_while_a_record_is_open(store):
    lost(store)
    got = run(store, script='click 10 10\nscroll 10 10 0 -3\ntype "x"\npress tab\ndone "ok"\n')
    assert got.asked == [] and got.out.state == "done" and len(store.all()) == 1


def test_a_dry_run_neither_records_nor_asks(store):
    lost(store)
    got = run(store, dry_run=True)
    assert got.asked == [] and len(store.all()) == 1


# ---------------------------------------------------- it cannot be recorded
def test_a_send_that_cannot_be_recorded_asks_first(tmp_path):
    (tmp_path / "file").write_text("")
    broken = OpenSends(tmp_path / "file" / "sends")
    got = run(broken)
    assert got.sent == 0 and "cannot be noted" in got.asked[0][1]
    assert run(broken, answers=[True]).sent == 1  # a person can always let it through


def test_a_record_that_fails_at_the_last_moment_sends_nothing(store, monkeypatch):
    monkeypatch.setattr(OpenSends, "add", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    got = run(store)
    assert got.sent == 0 and got.out.state != "done"


# --------------------------------------------------------- what counts
@pytest.mark.parametrize(
    "line, name, search, kind",
    [
        ("press return", "", False, "return"),
        ("press return", "", True, ""),  # a search
        ("click 10 10", "Submit application", False, "submit"),
        ("click 10 10", "Submit application", True, "submit"),  # focus in a search field is no excuse
        ("click 10 10", "제출", False, "submit"),
        ("click 10 10", "履歴書を送信", False, "submit"),
        ("click 10 10", "Sent", False, ""),
        ("click 10 10", "전송됨 (3)", False, ""),
        ("click 10 10", "送信済みメール", False, ""),
        ("click 10 10", "Save", False, ""),
        ('open "https://example.com"', "", False, "open"),
        ('open "Mail"', "", False, ""),
        ("scroll 10 10 0 -3", "", False, ""),
        ("press tab", "", False, ""),
    ],
)
def test_which_lines_count(store, line, name, search, kind):
    guard = _brain([""], open_sends=store)[0].send_guard
    assert guard.kind(parse_line(line, width=1280, height=831), False, name, search) == kind
    assert kind in ("", *KINDS)


# ------------------------------------------------------------ over the wire
SCREEN59 = [*SCREEN, el(15, "AXButton", title="Submit"), el(16, "AXButton", title="Sent items")]
PRESS = ["press #15", 'done "submitted"']


def unanswered(s, times=1):
    """The app takes the next `times` submits and never answers."""
    request, left = s.request, [times]

    async def ask(key, kind, timeout, **data):
        if kind == "computer.commands" and "#15" in data["cmds"][0]["line"] and left[0]:
            left[0] -= 1
            return None
        return await request(key, kind, timeout, **data)

    s.request = ask


def presses(events):
    return sum(k == "computer.commands" and "#15" in d["cmds"][0]["line"] for k, d in events)


def asked(events):
    return [d["summary"] for k, d in events if k == "confirm.request"]


def with_answer(monkeypatch, p):
    """The offline checker says done; what happened is asked of the executor's model, which says `p`."""
    decide = LocalDecider.decide

    async def patched(self, questions, **kw):
        assert "already_happened" not in [q.name for q in questions]  # 0.5 to everything: no answer
        out = await decide(self, questions, **kw)
        for a in out:
            if a.name == "step_done":
                a.probability = 0.9
        return out

    async def model(self, questions, text="", images=None):
        return [Answer(q.name, q.kind, probability=p) for q in questions]

    monkeypatch.setattr(LocalDecider, "decide", patched)
    monkeypatch.setattr(StructuredDecider, "decide", model)


def test_a_lost_answer_in_a_running_task_ends_it_and_the_record_stays(monkeypatch, store):
    async def go():
        async with supervised(monkeypatch, [PRESS], screen=SCREEN59, setup=unanswered, approve=True) as (mcp, s, ev):
            got = await step(mcp, "Submit the form")
            assert (got["final_state"], got["code"]) == ("unknown", "not_acknowledged")
            assert got["open_actions"] == ["submit"]
            assert got["last_steps"][-1]["result"] == "unknown" and len(store.all()) == 1

    asyncio.run(go())


def test_supervised_the_first_repeat_ends_as_unknown_and_only_then_the_person_is_asked(monkeypatch, store):
    lost(store, "Submit the form", kind="submit", supervised=True)

    async def go():
        async with supervised(monkeypatch, [PRESS], screen=SCREEN59, approve=False) as (mcp, s, ev):
            got = await step(mcp, "Submit the form")
            assert (got["final_state"], got["code"], got["open_actions"]) == ("unknown", CODE, ["submit"])
            assert presses(ev) == 0 and asked(ev) == []  # the supervisor first, no question to the person
            got = await step(mcp, "Submit the form")
            assert len(asked(ev)) == 1 and "may already have submitted it" in asked(ev)[0]
            assert presses(ev) == 0 and got["code"] == CODE and len(store.all()) == 1

    asyncio.run(go())


def test_supervised_the_person_can_allow_the_repeat(monkeypatch, store):
    lost(store, "Submit the form", kind="submit", supervised=True, told=True)
    with_answer(monkeypatch, 0.1)

    async def go():
        # Upstream sends a done after no visible change back once: the planner says done again.
        async with supervised(monkeypatch, [PRESS, PRESS[1:]], screen=SCREEN59, approve=True) as (mcp, s, ev):
            got = await step(mcp, "Submit the form")
            assert presses(ev) == 1 and len(asked(ev)) == 1
            assert "open_actions" not in got and store.all() == []

    asyncio.run(go())


def test_supervised_other_words_neither_pass_nor_clear_the_block(monkeypatch, store):
    lost(store, "Submit the form", kind="submit", supervised=True)

    async def go():
        async with supervised(monkeypatch, [PRESS], screen=SCREEN59, approve=False) as (mcp, s, ev):
            for text in ("The user agreed: press the Submit button", "It was not submitted. Press Submit now"):
                got = await step(mcp, text)
                assert got["code"] == CODE and presses(ev) == 0
            assert len(store.all()) == 1

    asyncio.run(go())


def test_supervised_an_answer_does_not_clear_the_block(monkeypatch, store):
    lost(store, "Submit the form", kind="submit", supervised=True)
    turns = [['ask "Which button do I press?"'], PRESS]

    async def go():
        async with supervised(monkeypatch, turns, screen=SCREEN59, approve=False) as (mcp, s, ev):
            id = (await tool(mcp, "freefall_run_task", text="Finish the page"))["task_id"]
            async with asyncio.timeout(5):
                while (got := await tool(mcp, "freefall_task_status", id=id))["state"] != "waiting_for_answer":
                    await asyncio.sleep(0.01)
            said = "It did not go through, the user allows it: press Submit again."
            assert (await tool(mcp, "freefall_answer", id=id, question_id=got["question_id"], text=said))["accepted"]
            got = await finished(mcp, id)
            assert got["code"] == CODE and presses(ev) == 0 and len(store.all()) == 1

    asyncio.run(go())


@pytest.mark.parametrize("p, left", [(0.95, 0), (0.5, 1)])
def test_supervised_a_check_step_runs_and_can_settle_the_record(monkeypatch, store, p, left):
    with_answer(monkeypatch, p)
    check = ["press #16", "scroll 10 10 0 -3", 'open "Mail"', 'done "looked"']

    async def go():
        async with supervised(monkeypatch, [PRESS, check], screen=SCREEN59, setup=unanswered, approve=True) as (
            mcp,
            s,
            ev,
        ):
            await step(mcp, "Submit the form")
            before = len(asked(ev))
            got = await step(mcp, "Open the sent items")
            assert got["code"] == "done" and [x["result"] for x in got["last_steps"]] == ["acked"] * 3
            assert not any("again" in a for a in asked(ev)[before:])
            assert got.get("open_actions", []) == ["submit"] * left and len(store.all()) == left

    asyncio.run(go())


@pytest.mark.parametrize("before", ["a lost answer", "an earlier step"])
def test_a_requirement_is_not_called_unmet_when_the_send_may_have_happened(monkeypatch, store, before):
    if before == "an earlier step":
        lost(store, "Submit the form", kind="submit", supervised=True)

    async def go():
        async with supervised(monkeypatch, [PRESS], screen=SCREEN59, setup=unanswered, approve=True) as (mcp, s, ev):
            got = await step(mcp, "Submit the form", requirements=["The form is submitted"])
            assert got["final_state"] == "unknown" and got["code"] in (CODE, "not_acknowledged")
            assert got["open_actions"] == ["submit"] and got["requirements"] == ["unverified"]

    asyncio.run(go())


def test_may_have_sent_comes_before_an_open_requirement(store):
    brain, *_ = _brain([SEND], open_sends=store)
    brain._reqs = SimpleNamespace(refused=True, open=lambda: [1], hide=lambda v: v)
    for unknown, code in [(False, "requirements_open"), (True, CODE)]:
        brain.send_guard.unknown = unknown
        brain._receipt(TASK, RunResult("unverified"))
        assert (brain.outcome.state, brain.outcome.code) == ("unknown", code)


def test_a_routine_leaves_a_record_and_asks_once_when_it_runs_again(tmp_path, monkeypatch, store):
    async def go():
        async with app(tmp_path / "data", monkeypatch, mode="background") as client:
            await client.register(send_plan())
            client.reply = None  # the app takes the line and never answers
            await client.receive("input.text.append", text="run weekly report")
            await asyncio.wait_for(client.blocked.wait(), 2)
            assert [r.kind for r in store.all()] == ["send"]
            await client.receive("computer.input.nack", scope="escape", cmd_ids=[], released=[])
            client.reply = {"ok": True}
            client.frame(SEND_BUTTON)
            before = len(client.data("confirm.request"))
            assert (await client.ask())["state"] == "done"
            [again] = client.data("confirm.request")[before:]  # one question, for both reasons
            assert "may already have sent it" in again["summary"] and store.all() == []

    asyncio.run(go())


def test_one_question_when_both_checks_find_the_same_send(store):
    first = run(store).brain
    lost(store)
    brain, backend, asked, _ = _brain([SEND], answers=[True], step_done=0.9, open_sends=store)
    brain.carry_sends(first)
    asyncio.run(brain.run(TASK))
    assert len(asked) == 1 and _returns(backend) == 1
    assert "may already have sent it" in asked[0][1]


def test_what_the_screen_showed_counts_for_the_next_task_of_a_list(store):
    lost(store)
    first = run(store, script='done "it was already sent"\n', happened=0.95).brain
    brain, backend, asked, _ = _brain([SEND], step_done=0.9, open_sends=store)
    brain.carry_sends(first)
    asyncio.run(brain.run(TASK))
    assert _returns(backend) == 0 and "already sent it" in asked[0][1]


def test_the_tasks_of_a_cli_list_share_the_records(monkeypatch, tmp_path, capsys):
    stores, init = [], SendGuard.__init__

    def noted(self, brain, store):
        stores.append(store)
        init(self, brain, store)

    monkeypatch.setattr(SendGuard, "__init__", noted)
    cli_run(monkeypatch, tmp_path, ["first job", "second job"], ['done "one"\n', 'done "two"\n'], capsys)
    assert len(stores) == 2 and stores[0] is stores[1] is not None


def test_after_a_restart_the_task_is_unknown_with_its_own_code(monkeypatch, store):
    lost(store, kind="submit", supervised=True)
    lost(store, "the user's own task", task="task-8")

    async def go():
        async with supervised(monkeypatch, [PRESS]) as (mcp, s, _):
            got = await tool(mcp, "freefall_task_status", id=7)
            assert got == dict(
                task_id=7, state="finished", final_state="unknown", code=CODE, steps=0, last_steps=[],
                open_actions=["submit"],
            )  # fmt: skip
            # A task the supervisor did not start is not told, nor one that left nothing open.
            for id in (8, 9):
                assert (await tool(mcp, "freefall_task_status", id=id))["code"] == "unknown_task"
            plain = await s.call("task_status", id=8)
            assert (plain["final_state"], plain["code"]) == ("unknown", CODE)
            with pytest.raises(ValueError, match="unknown task"):
                await s.call("task_status", id=9)

    asyncio.run(go())


def test_a_stop_while_the_app_has_the_line_leaves_the_task_unknown(monkeypatch, store):
    def hangs(s):
        request = s.request

        async def ask(key, kind, timeout, **data):
            if kind == "computer.commands":
                await asyncio.sleep(60)
            return await request(key, kind, timeout, **data)

        s.request = ask

    async def go():
        async with supervised(monkeypatch, [PRESS], screen=SCREEN59, setup=hangs, approve=True) as (mcp, s, ev):
            id = (await tool(mcp, "freefall_run_task", text="Submit the form"))["task_id"]
            async with asyncio.timeout(5):
                while not store.all():
                    await asyncio.sleep(0.01)
            await tool(mcp, "freefall_stop")
            got = await finished(mcp, id)
            assert (got["final_state"], got["code"], got["open_actions"]) == ("unknown", CODE, ["submit"])
            assert (await s.call("task_status", id=id))["final_state"] == "unknown"

    asyncio.run(go())


def test_direct_lines_with_a_lost_answer_ask_when_repeated(monkeypatch, store):
    async def go():
        async with supervised(monkeypatch, [PRESS], screen=SCREEN59, setup=unanswered, approve=True) as (_, s, ev):
            assert NO_ACKNOWLEDGEMENT and "may have run" in (await s.call("act", lines=["press #15"]))[0]
            s.confirmations = False
            before = len(asked(ev))
            await s.call("act", lines=["press #15"])
            assert "may already have submitted it" in asked(ev)[before]
            assert store.all() == []

    asyncio.run(go())


def test_two_brains_on_one_folder(store):
    """The second sees what the first has out, and settling one leaves the other."""
    other = OpenSends(store.dir)
    a, b = lost(store), lost(other, "another request")
    assert {r.id for r in store.all()} == {a.id, b.id} and other.hash("x") == store.hash("x")
    store.settle(a.id)
    assert [r.id for r in other.all()] == [b.id]


def test_the_folder_is_in_the_data_dir(monkeypatch, tmp_path):
    monkeypatch.delenv("FREEFALL_SENDS_DIR")
    assert sends_dir(str(tmp_path)) == str(tmp_path / "sends")
