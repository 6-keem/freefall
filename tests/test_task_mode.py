"""`run_task(mode=...)` holds for that task only (public #2268)."""

import asyncio

import pytest

from freefall.config import Config
from freefall.server.session import Session


@pytest.mark.parametrize("own, task", [("background", "dry-run"), ("dry-run", "drive")])
def test_the_session_mode_comes_back_when_the_task_ends(own, task):
    async def run():
        s = Session(Config(provider="fake", decider="fake"))
        s.modes, s.consent, s.mode = {"background", "drive", "dry-run"}, True, own
        gate, seen = asyncio.Event(), []

        async def plan(b, t, routine=None):
            seen.append(s.mode)
            await gate.wait()
            s.current = None

        s.plan, s.scripted_ok = plan, lambda mode, provider=None: True
        try:
            await s.start("write a poem in Notes", mode=task)
            await asyncio.sleep(0)
            assert seen == [task] and s.mode == task
            gate.set()
            await s.job
            await asyncio.sleep(0)
            assert s.mode == own
            # A task that names no mode runs in the session's own.
            await s.start("write a poem in Notes")
            await s.job
            assert seen == [task, own] and s.mode == own
        finally:
            await s.close()

    asyncio.run(run())


def test_a_stopped_task_and_a_refused_one_leave_the_mode_alone():
    async def run():
        s = Session(Config(provider="fake", decider="fake"))
        s.modes, s.mode = {"background", "dry-run"}, "background"

        async def plan(b, t, routine=None):
            await asyncio.Event().wait()

        s.plan, s.scripted_ok = plan, lambda mode, provider=None: True
        try:
            await s.start("write a poem in Notes", mode="dry-run")
            await s.stop()
            await asyncio.sleep(0)
            assert s.mode == "background"

            def refuse(*a, **kw):
                raise ValueError("no brain")

            s.brain = refuse
            with pytest.raises(ValueError, match="no brain"):
                await s.start("write a poem in Notes", mode="dry-run")
            assert s.mode == "background"
        finally:
            await s.close()

    asyncio.run(run())
