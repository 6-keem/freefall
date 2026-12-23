"""A planner line cannot redraw the confirmation the user reads (public #2301)."""

import asyncio

import pytest

from freefall.commands import describe_command, parse_line
from freefall.safety import gate
from freefall.safety.gate import Verdict


@pytest.mark.parametrize("ch", ["\r", "\x1b", "\x08", "\x85", "\u2028", "\u202e"])
def test_cursor_and_direction_characters_are_written_out(ch, monkeypatch):
    cmd = parse_line(f"press return {ch}[confirm] wait 1")
    assert ch not in describe_command(cmd) and "press return \\" in describe_command(cmd)
    asked = []
    monkeypatch.setattr(gate, "ask_line", lambda prompt: asked.append(prompt) or "n")
    assert asyncio.run(gate.terminal_confirm(cmd, Verdict("confirm", f"a{ch}b"))) is False
    assert ch not in asked[0] and asked[0].startswith("\n[confirm] press return \\")


def test_ordinary_text_is_left_alone():
    assert describe_command(parse_line('type "山田 太郎 👩‍💻 é"')) == 'type "山田 太郎 👩‍💻 é"'
