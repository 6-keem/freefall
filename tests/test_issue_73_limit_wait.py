"""Issue #73: "Too many requests. Please wait 3 seconds" asks for time, not
for a person. A press there is refused until the planner has waited; then
one try goes out, and the next needs another wait. All pages are made up."""

import asyncio

from test_brain import make
from test_issue_31_small_model import screen, text
from test_issue_73_human_check import words

PAGE = [
    words("Too many requests. Please wait 3 seconds before you try again."),
    dict(n=3, role="AXButton", title="Try again", x=2, y=40, w=40, h=8),
]


def run(replies):
    brain, provider, _, _ = make(replies, max_turns=4)
    screen(brain, PAGE)
    sent = []
    execute = brain.executor.execute

    async def spy(cmd, frame):
        sent.append(cmd.verb)
        if cmd.verb == "wait":
            await asyncio.sleep(cmd.args["ms"] / 1000)  # as the client does (issue #97 counts the time it took)
        return await execute(cmd, frame)

    brain.executor.execute = spy
    asyncio.run(brain.run("Get me a ticket."))
    return brain, provider, sent


def test_a_try_goes_out_after_a_wait_and_not_before():
    brain, provider, sent = run(["press #3\n", "wait 3100\npress #3\npress #3\n", 'done "ticket"\n'])
    assert sent.count("el_press") == 1, sent
    assert sent.index("wait") < sent.index("el_press")
    assert "wait" in text(provider.calls[1]) and "too many requests" in text(provider.calls[1])
