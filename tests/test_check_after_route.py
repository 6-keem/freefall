"""A frame no planner turn has seen yet goes to no hosted checker before gate 1
(privacy_route.py) looked at it: the early "is it done?" check, the check after
`done`, and "this/that" at the start of a run. All values are invented."""

import asyncio

import pytest

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore
from freefall.privacy_route import PrivacyRouter, Route
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry

from test_privacy_route import NAME_FIELD, PLAIN, frame, table


class Checker(FakeDecider):
    """Notes the frames of its checks, not those of the safety gate."""

    def __init__(self, step_done=0.1):
        super().__init__({"risk": 0, "step_done": step_done})
        self.frames = []

    async def decide(self, questions, images=(), **kw):
        if questions[0].name != "risk":
            self.frames += [f.seq for f in images]
        return await super().decide(questions, images=images, **kw)


def run(script, second, **cfg):
    """The first screen is clean; `second` (None: no table for it) shows after the first click."""
    clock, ring, ks, elements = SessionClock(), FrameRing(), KillSwitch(), ElementStore()
    ring.push(frame(1))
    elements.put(table(*PLAIN, seq=1))
    executor = Executor(DryRunBackend(), clock, ks)
    execute = executor.execute

    async def shows(cmd, f):
        res = await execute(cmd, f)
        if cmd.verb == "click" and ring.seq == 1:
            new = frame(2)
            new.t = clock.now() + 0.01
            new.changed = True
            ring.push(new)
            if second is not None:
                elements.put(table(*second, seq=2))
        return res

    executor.execute = shows
    hosted, local = Checker(), Checker()
    brain = Brain(
        provider=FakeProvider(script=script, model="cloud"),
        decider=hosted,
        ring=ring,
        executor=executor,
        gate=SafetyGate(hosted),
        clock=clock,
        killswitch=ks,
        elements=elements,
        config=BrainConfig(**{"max_turns": 2, "dry_run": False, "app_response_timeout_s": 0.05, **cfg}),
        printer=lambda _: None,
        router=PrivacyRouter(Route("local", FakeProvider(script=['done "ok"\n'], model="local"), local)),
    )
    asyncio.run(brain.run("open the profile"))
    return hosted, local


PRIVATE = [*PLAIN, NAME_FIELD]
EARLY = (["click 600 600\n", 'done "ok"\n'], dict(early_done_threshold=0.85, verify_done=False))
AT_DONE = (['click 600 600\ndone "ok"\n'], dict(early_done_threshold=None, max_turns=1))


@pytest.mark.parametrize("script, cfg", [EARLY, AT_DONE])
@pytest.mark.parametrize("second", [PRIVATE, None])
def test_a_new_private_screen_is_checked_on_this_computer(script, cfg, second):
    hosted, local = run(script, second, **cfg)
    assert hosted.frames == [] and 2 in local.frames


@pytest.mark.parametrize("script, cfg", [EARLY, AT_DONE])
def test_a_new_clean_screen_still_goes_to_the_usual_checker(script, cfg):
    hosted, local = run(script, [*PLAIN, {"role": "AXStaticText", "title": "求人"}], **cfg)
    assert 2 in hosted.frames and local.frames == []


@pytest.mark.parametrize("elements, where", [(PRIVATE, "local"), (None, "local"), (PLAIN, "hosted")])
def test_the_first_screen_is_checked_before_this_and_that_is_asked(elements, where):
    clock, ring, store = SessionClock(), FrameRing(), ElementStore()
    first = frame(1)
    first.display = DisplayGeometry(0, 0.0, 0.0, 1280.0, 800.0, 1.0)
    ring.push(first)
    if elements is not None:
        store.put(table(*elements, seq=1))

    class El:
        x, y, w, h = 1, 1, 10, 10

        def __init__(self, name):
            self.name = name

        def label(self):
            return self.name

    hosted, local = Checker(), Checker()
    brain = Brain(
        provider=FakeProvider(script=[""], model="cloud"),
        decider=hosted,
        ring=ring,
        executor=Executor(DryRunBackend(), clock, KillSwitch()),
        gate=SafetyGate(hosted),
        clock=clock,
        elements=store,
        printer=lambda _: None,
        cursor=lambda: (5, 5),
        ax_chain=lambda x, y: [El("button"), El("group")],
        router=PrivacyRouter(Route("local", FakeProvider(script=[""], model="local"), local)),
    )
    asyncio.run(brain.ground_target("open this", first))
    assert (hosted.frames, local.frames) == (([1], []) if where == "hosted" else ([], [1]))
