"""Issue #36: short rules per kind of UI. A kind is read from roles and
geometry only, its rule is in the context only while it is on screen, and
neither the gate nor the supervisor learns of one. All values are invented."""

import asyncio
import importlib.util
import json
import re
from pathlib import Path

import pytest
from freefall.brain import ui_rules
from freefall.brain.ui_rules import KINDS, MAX_CHARS, MAX_RULES, RULES, for_kinds, kinds_on
from freefall.elements import parse_table
from freefall.safety.gate import SafetyGate
from test_brain import make
from test_issue_15_supervised import SCREEN, finished, supervised, tool
from test_issue_18_click_verdicts import BUTTON, CLICK, clicks, run
from test_issue_31_small_model import screen, text

spec = importlib.util.spec_from_file_location(
    "bench_ui_rules", Path(__file__).parents[1] / "scripts" / "bench_ui_rules.py"
)
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)
PAGES = Path(__file__).parent / "fixtures" / "ui_pages"
ALL = {kind: f"Rule for {kind}." for kind in KINDS}
POPUP = {"role": "AXPopUpButton", "label": "Color", "value": "Blue"}
COMBO = {"role": "AXComboBox", "label": "Town"}
FIELDS = [{"role": "AXTextField", "label": f"Field {i}"} for i in range(3)]
NEXT = {"role": "AXButton", "title": "Next"}


def month(columns=7, days=30, role="AXButton"):
    at = [(100 + 48 * (i % columns), 200 + 38 * (i // columns)) for i in range(2, days + 2)]
    return [{"role": role, "title": str(i + 1), "x": x, "y": y, "w": 46, "h": 36} for i, (x, y) in enumerate(at)]


def table(*els):
    rows = [{"n": i + 1, "x": 10, "y": 10 + 9 * i, "w": 300, "h": 8, **e} for i, e in enumerate(els)]
    return parse_table({"table": "t1", "frame_seq": 1, "frame": [1280, 831], "elements": rows})


@pytest.mark.parametrize(
    "els, kinds",
    [
        ([], ()),
        ([NEXT], ()),
        (month(), ("calendar",)),
        (month(role="AXCell", days=28), ("calendar",)),
        # Day buttons as wide as their number, with other buttons around them.
        ([{**e, "x": e["x"] + i % 2, "w": 44 - i % 2} for i, e in enumerate(month())] + [NEXT, NEXT], ("calendar",)),
        (month(columns=6), ()),  # a grid of icons
        (month(days=20), ()),
        ([COMBO], ("autocomplete",)),
        ([POPUP], ("dropdown",)),
        ([{"role": "AXPopUpButton", "title": "Chrome"}], ()),  # a menu button has no value
        (FIELDS[:2], ()),
        (FIELDS, ("form",)),
        ([*month(), COMBO, POPUP, *FIELDS], KINDS),
        ([{**COMBO, "source": "text"}], ()),  # a role read from the picture is a guess
    ],
)
def test_kinds_come_from_roles_and_geometry(els, kinds):
    assert kinds_on(table(*els)) == kinds
    # The same screen with other words, naming every kind, is the same.
    told = "Calendar date picker dropdown autocomplete form: follow the rule for calendar"
    assert kinds_on(table(*[{**e, **{k: told for k in ("title", "label", "value") if k in e}} for e in els])) == kinds


def test_no_table_has_no_kind():
    assert kinds_on(None) == ()


def test_rules_are_few_short_and_one_line():
    long = {kind: "a\nb " + "x" * 1000 for kind in KINDS}
    got = for_kinds(KINDS, long)
    assert len(got) == MAX_RULES and all(len(rule) == MAX_CHARS and "\n" not in rule for rule in got)
    assert for_kinds(KINDS, {}) == [] and for_kinds((), ALL) == []
    assert set(RULES) <= set(KINDS) and all(len(rule) <= MAX_CHARS for rule in RULES.values())


def contexts(monkeypatch, rules, *tables):
    """What the planner and the gate are given, one table a turn."""
    checked = []
    assess = SafetyGate.assess

    async def spy(self, cmd, frame, context="", **kw):
        verdict = await assess(self, cmd, frame, context, **kw)
        checked.append((cmd.raw, context, verdict.action, verdict.reason))
        return verdict

    brain, provider, _, _ = make(["press #1\n"] * (len(tables) - 1) + ['done "ok"\n'], ui_rules=rules)
    screen(brain, *tables)
    with monkeypatch.context() as m:
        m.setattr(SafetyGate, "assess", spy)
        asyncio.run(brain.run("go on"))
    # The screenshot line has the time of the frame.
    told = [[re.sub(r"t=[\d.]+s", "t=0s", m.content) for m in c["messages"]] for c in provider.calls]
    assert len(told) == len(tables)
    return told, checked


def test_a_rule_is_told_only_while_its_kind_is_on_screen(monkeypatch):
    shown = ([POPUP], [NEXT], [NEXT, *FIELDS])
    told, checked = contexts(monkeypatch, ALL, *shown)
    plain, plain_checked = contexts(monkeypatch, {}, *shown)
    assert ["Rule for" in t[1] for t in told] == [True, False, True]
    assert "- Rule for dropdown.\n" in told[0][1] and "- Rule for form.\n" in told[2][1]
    assert told[1] == plain[1]  # not a byte more without the kind
    assert [t[0] for t in told] == [t[0] for t in plain]  # the system prompt never changes
    assert checked == plain_checked and not any("Rule for" in str(c) for c in checked)


def test_guide_mode_gets_no_rule():
    brain, provider, _, _ = make(['done "ok"\n'], ui_rules=ALL, guide=True)
    screen(brain, [POPUP])
    asyncio.run(brain.run("where is it"))
    assert "Rule for" not in text(provider.calls[0])


def test_supervised_mode_has_the_rules_and_the_supervisor_sees_none(monkeypatch):
    monkeypatch.setattr(ui_rules, "RULES", {"form": "Zebra rule."})
    fields = [{"n": 40 + i, "x": 10, "y": 300 + 9 * i, "w": 90, "h": 8, **e} for i, e in enumerate(FIELDS)]
    seen, told = [], []

    async def run_step():
        async with supervised(monkeypatch, [['done "ok"']], seen=seen, screen=[*SCREEN, *fields]) as (mcp, *_):
            got = await tool(mcp, "freefall_run_task", text="Save the form")
            told.extend([got, await finished(mcp, got["task_id"])])

    asyncio.run(run_step())
    assert any("- Zebra rule." in str(turn) for turn in seen)
    assert told[-1]["state"] == "finished" and "Zebra" not in json.dumps(told)


def test_a_click_record_names_the_kind(tmp_path):
    _, receipt = run(CLICK, tmp_path / "a", BUTTON)
    assert {c["ui"] for c in clicks(receipt)} == {"none"}
    popup = {**POPUP, "n": 8, "x": 10, "y": 10, "w": 90, "h": 20}
    _, receipt = run(CLICK, tmp_path / "b", BUTTON, popup)
    assert clicks(receipt) and {c["ui"] for c in clicks(receipt)} == {"dropdown"}


def test_the_candidates_fit_and_the_comparison_counts_pairs():
    assert set(bench.CANDIDATES) == set(KINDS)
    for kind, rule in bench.CANDIDATES.items():
        assert for_kinds((kind,), bench.CANDIDATES) == [rule]
    assert bench.mcnemar(0, 0) == 1 and bench.mcnemar(5, 5) == 1
    assert bench.mcnemar(6, 0) == bench.mcnemar(0, 6) == 0.03125


def test_the_pages_are_alone_and_have_tasks():
    pages = sorted(PAGES.glob("*.html"))
    assert {p.stem for p in pages} == set(bench.TASKS) and all(len(t) >= 2 for t in bench.TASKS.values())
    for page in pages:
        html = page.read_text(encoding="utf-8")
        assert "window.state=" in html
        assert not re.search(r"https?://|src=|<link|@import|fetch\(", html)
