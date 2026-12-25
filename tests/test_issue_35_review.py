"""`check fields` (issue #35), from the review: a page the task may not act on
is not read, and an earlier result does not outlive the next action."""

import asyncio

from test_issue_15_supervised import _clean, finished, supervised, tool
from test_issue_35_field_check import CHECKS, answering

assert _clean  # the autouse fixture of issue 15 applies here too


def run(monkeypatch, turns, seen=None, **page):
    async def go():
        async with supervised(monkeypatch, turns, seen=seen, capabilities=CHECKS) as (mcp, s, _):
            if page:
                s.cfg.allowed_hosts = ["www.example.com"]
                s.state.update(page)
            id = (await tool(mcp, "freefall_run_task", text="Check the form"))["task_id"]
            return await finished(mcp, id)

    return asyncio.run(go())


def test_a_page_outside_allowed_hosts_is_not_read(monkeypatch):
    asked, seen = answering(monkeypatch), []
    chrome = dict(frontmost_bundle="com.google.Chrome")
    turns = [["check fields"], ['done "ok"']]
    for page in (dict(chrome, frontmost_host="evil.example"), chrome):
        assert "fields" not in run(monkeypatch, turns, seen, **page)
    assert not asked and "check fields refused" in seen[1][1]
    assert "fields" in run(monkeypatch, turns, **dict(chrome, frontmost_host="www.example.com"))
    assert len(asked) == 1


def test_a_result_is_gone_after_the_next_action(monkeypatch):
    answering(monkeypatch)
    assert "fields" in run(monkeypatch, [["check fields"], ["wait 0.01"], ['done "ok"']])
    assert "fields" not in run(monkeypatch, [["check fields"], ["press tab"], ['done "ok"']])
