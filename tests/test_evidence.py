"""Verified outcomes and run receipts (evidence.py): every state transition,
and a receipt that holds no typed value. All values are invented."""

import asyncio
import json
import os
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from freefall import evidence
from freefall.act.executor import ExecResult, Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.brain.loop import NO_ACKNOWLEDGEMENT
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import Frame

S = evidence.Step


def step(ack="acked", verify="changed", **kw):
    return S(1, 1, "click 10 10", "click", ack, verify, **kw)


@pytest.mark.parametrize(
    "status, verified_p, steps, error, want",
    [
        ("done", 0.9, [step()], None, "done"),
        ("done", None, [step()], None, "unknown"),  # verification missing: not done
        ("done", 0.9, [step(ack="unknown")], None, "unknown"),  # ack missing
        ("stopped", None, [step(ack="unknown")], None, "unknown"),
        ("done", 0.9, [S(1, 1, "type (5 characters)", "type", "acked", "mismatch")], None, "needs_human"),
        ("done", 0.9, [step(verify="no_change")], None, "unknown"),  # the click did nothing visible
        ("done", 0.9, [step(verify="no_change"), step()], None, "done"),  # a later step did change the screen
        ("done", 0.9, [step(verify="unchecked")], None, "done"),
        ("done", 0.9, [S(1, 1, "scroll down", "scroll", "acked", "no_change")], None, "unknown"),
        ("done", 0.9, [S(1, 1, "type (5 characters)", "type", "acked", "no_change")], None, "done"),
        ("done", 0.9, [step(), step(ack="refused")], None, "needs_human"),  # never done after a refusal
        ("asked", None, [], None, "needs_human"),
        ("error", None, [], "HTTP 401", "failed"),
        ("max_turns", None, [step()], None, "failed"),
        ("stopped", None, [step()], None, "failed"),
    ],
)
def test_state_transitions(status, verified_p, steps, error, want):
    out = evidence.outcome(status, "", error, verified_p, steps, failed_model="openai:gpt-5.5")
    assert out.state == want and out.reason


def test_provider_errors_are_named():
    out = evidence.outcome("error", "", "HTTP 401", None, [], failed_model="openai:gpt-5.5")
    assert "openai:gpt-5.5" in out.reason and "HTTP 401" in out.reason


def test_commands_never_carry_typed_values():
    cmd = parse_line('type "山田 太郎"', width=1280, height=800)
    assert evidence.describe(cmd) == "type (5 characters)"


@pytest.mark.parametrize(
    "line, name, want",
    [
        ("press return", "", True),
        ('open "https://example.com/entry"', "", True),
        ('open "Safari"', "", False),
        ("click 10 10", "送信する", True),
        ("click 10 10", "Submit application", True),
        ("click 10 10", "戻る", False),
    ],
)
def test_consequential_steps(line, name, want):
    assert evidence.consequential(parse_line(line, width=1280, height=800), name) is want


def test_old_evidence_is_deleted(tmp_path):
    r = evidence.Receipt("task-1", "req")
    path = evidence.write(tmp_path, r, {"step-1-before.jpg": b"x"}, retention_days=7)
    old = time.time() - 8 * 86400
    for p in (path, tmp_path / "task-1" / "step-1-before.jpg"):
        os.utime(p, (old, old))
    assert evidence.prune(tmp_path, 7) == 2
    assert not path.exists() and not (tmp_path / "task-1").exists()


# ------------------------------------------------------------------ the brain


def frame(seq=1) -> Frame:
    buf = BytesIO()
    Image.new("RGB", (1280, 800), "white").save(buf, "JPEG")
    return Frame(buf.getvalue(), 1280, 800, float(seq), seq=seq)


def run(script, tmp_path, *, typed=None, error=None, step_done=0.9, verify_done=True):
    clock, ring, backend, ks = SessionClock(), FrameRing(), DryRunBackend(), KillSwitch()
    ring.push(frame(1))
    decider = FakeDecider({"risk": 0, "step_done": step_done})
    brain = Brain(
        provider=FakeProvider(script=script),
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(
            max_turns=2,
            dry_run=False,
            verify_done=verify_done,
            early_done_threshold=None,
            receipts_dir=str(tmp_path / "receipts"),
            receipt_id="task-7",
        ),
        printer=lambda _: None,
    )

    async def execute(cmd, f):
        ring.push(frame(ring.newest().seq + 1))  # the screen after the line
        return ExecResult(cmd, posted_t=clock.now(), typed_match=typed, error=error)

    brain.executor.execute = execute
    result = asyncio.run(brain.run("fill in the entry form"))
    return brain, result


def assert_owner_only(path: Path) -> None:
    """Only this user may open it. Windows has no modes: its access list may
    name this user, SYSTEM and the administrators, nobody else."""
    if sys.platform != "win32":
        assert oct(path.stat().st_mode & 0o777) == ("0o700" if path.is_dir() else "0o600")
        return
    script = (
        "[Security.Principal.WindowsIdentity]::GetCurrent().User.Value;"
        "$p = $env:ACL_PATH;"
        "$i = if ([IO.Directory]::Exists($p)) { [IO.DirectoryInfo]$p } else { [IO.FileInfo]$p };"
        "$i.GetAccessControl().GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])"
        " | ForEach-Object { $_.IdentityReference.Value }"
    )
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        env={**os.environ, "ACL_PATH": str(path)}, capture_output=True, text=True, check=True, timeout=60,
    )  # fmt: skip
    me, *allowed = out.stdout.split()
    owner, system, administrators = "S-1-3-4", "S-1-5-18", "S-1-5-32-544"
    assert allowed and set(allowed) <= {me, owner, system, administrators}, allowed


def share_with_all_users(folder: Path) -> None:
    """Windows: what is made in `folder` is readable by every user by default."""
    if sys.platform == "win32":
        subprocess.run(["icacls", str(folder), "/grant", "*S-1-5-32-545:(OI)(CI)R"], check=True, timeout=60)


def receipt(brain) -> dict:
    return json.loads(Path(brain.receipt_path).read_text(encoding="utf-8"))


def test_a_typed_value_that_does_not_read_back_needs_a_human(tmp_path):
    brain, result = run('type "山田 太郎"\ndone "filled"\n', tmp_path, typed="mismatch")
    assert brain.outcome.state == "needs_human"
    r = receipt(brain)
    assert r["state"] == "needs_human" and r["steps"][0]["verify"] == "mismatch"
    assert "山田" not in Path(brain.receipt_path).read_text(encoding="utf-8")


def test_an_unacknowledged_action_is_unknown(tmp_path):
    brain, _ = run("click 10 10\n", tmp_path, error=NO_ACKNOWLEDGEMENT)
    assert brain.outcome.state == "unknown" and "may have run" in brain.outcome.reason
    assert receipt(brain)["steps"][0]["ack"] == "unknown"


def test_done_without_a_final_check_is_not_done(tmp_path):
    brain, result = run('type "hello"\ndone "ok"\n', tmp_path, typed="match", verify_done=False)
    assert result.status == "done" and brain.outcome.state == "unknown"


def test_a_verified_run_is_done_with_evidence_for_the_submit(tmp_path):
    share_with_all_users(tmp_path)
    brain, result = run('type "hello"\npress return\ndone "sent"\n', tmp_path, typed="match")
    assert brain.outcome.state == "done", brain.outcome
    r = receipt(brain)
    submit = r["steps"][1]
    assert submit["consequential"] and submit["before"] and submit["after"]
    folder = Path(brain.receipt_path).with_suffix("")
    assert (folder / submit["before"]).is_file() and (folder / submit["after"]).is_file()
    assert r["request"] == "fill in the entry form" and r["turns"][0]["provider"].startswith("fake")
    assert "hello" not in Path(brain.receipt_path).read_text(encoding="utf-8")
    assert_owner_only(Path(brain.receipt_path))
    assert_owner_only(folder / submit["before"])


def test_mcp_task_status_has_the_state_reason_and_receipt(tmp_path):
    from types import SimpleNamespace

    from freefall.config import Config
    from freefall.server.session import Session

    s = Session(Config(provider="fake:demo", decider="fake", data_dir=str(tmp_path / "data")))
    try:
        t = s.tasks.add("send the form", activate=True)
        b = SimpleNamespace(outcome=evidence.Outcome("unknown", "done was not checked"), receipt_path="/r.json")
        s.record_outcome(t, b, SimpleNamespace(status="done"))
        d = s.describe_mcp(s.tasks.get(t.id))
        assert (d["final_state"], d["reason"], d["receipt"]) == ("unknown", "done was not checked", "/r.json")
        assert any("unknown: done was not checked" in n for n in s.tasks.notes(t.id))
    finally:
        s.tasks.close()


# ----------------------------------------------- receipts_dir from an MCP client


def test_a_task_receipts_dir_is_checked_and_created_owner_only(tmp_path):
    share_with_all_users(tmp_path)
    new = tmp_path / "client" / "receipts"
    assert evidence.task_receipts_dir(str(new)) == str(new.resolve())
    assert new.is_dir()
    assert_owner_only(new)
    assert evidence.task_receipts_dir(str(new)) == str(new.resolve())  # an existing folder is fine
    (tmp_path / "a-file").write_text("x", encoding="utf-8")
    for bad, why in [
        ("receipts", "absolute"),
        (str(Path(tmp_path.anchor) / "etc" / "freefall-receipts"), "home or temporary"),
        (str(Path.home()), "home or temporary"),
        (str(tmp_path / "a-file"), "not a folder"),
        ("", "invalid"),
        (7, "invalid"),
    ]:
        with pytest.raises(ValueError, match=why):
            evidence.task_receipts_dir(bad)


def test_a_symlink_out_of_home_and_temp_is_refused(tmp_path):
    link = tmp_path / "out"
    link.symlink_to("/etc")
    with pytest.raises(ValueError, match="home or temporary"):
        evidence.task_receipts_dir(str(link / "receipts"))


def test_the_task_receipts_dir_overrides_the_environment_and_is_not_pruned(tmp_path, monkeypatch):
    from freefall.config import Config
    from freefall.server.session import Session

    monkeypatch.setenv("FREEFALL_RECEIPTS_DIR", str(tmp_path / "env"))
    s = Session(Config(provider="fake:demo", decider="fake", data_dir=str(tmp_path / "data")))
    try:
        assert s.brain(planning=True).cfg.receipts_dir == str(tmp_path / "env")
        mine = str(tmp_path / "mine")
        b = s.brain(planning=True, task_receipts_dir=mine)
        assert b.cfg.receipts_dir == mine and b.cfg.evidence_retention_days == 0
    finally:
        s.tasks.close()


def test_run_task_refuses_a_receipts_dir_outside_home_and_temp(tmp_path):
    from freefall.config import Config
    from freefall.server.session import Session

    s = Session(Config(provider="fake:demo", decider="fake", data_dir=str(tmp_path / "data")), ws=object())
    s.modes = {"dry-run", "background"}
    try:
        with pytest.raises(ValueError, match="home or temporary"):
            asyncio.run(s.call("run_task", text="send the form", receipts_dir=str(Path(tmp_path.anchor) / "etc" / "x")))
        assert s.tasks.list() == []
        seen = {}

        def brain(*_, **kw):
            seen.update(kw)
            raise RuntimeError("stop here")

        s.brain = brain
        with pytest.raises(RuntimeError):
            asyncio.run(s.call("run_task", text="send the form", receipts_dir=str(tmp_path / "r")))
        assert seen["task_receipts_dir"] == str((tmp_path / "r").resolve())
    finally:
        s.tasks.close()


def test_steps_carry_the_time_they_ran_within_the_task(tmp_path):
    brain, _ = run('type "hello"\npress return\ndone "sent"\n', tmp_path, typed="match")
    r = receipt(brain)
    ats = [s["at"] for s in r["steps"]]
    assert all(isinstance(a, float) for a in ats)
    assert ats == sorted(ats)
    assert all(r["started"] <= a <= r["finished"] for a in ats)
