"""Issue #66, the lab's presets and time budget: a verdict needs enough pairs,
a run that runs out of time stops between scenarios with its pairs complete,
and --resume goes on with the same comparison. All values are invented."""

import argparse
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from test_issue_66_lab import lab, needs_chrome, row  # noqa: E402

from lab import main, modes, report  # noqa: E402


@pytest.mark.parametrize("n", range(1, 6))
def test_five_pairs_all_one_way_are_still_too_few(n):
    rows = []
    for k in range(n):
        rows += [row("s", False, "gave up", modes=[], has=["steps"], repeat=k)]
        rows += [row("s", True, modes=["steps"], has=["steps"], repeat=k)]
    (e,) = modes.effects(rows, ["steps"])
    assert e["better"] == n and e["verdict"] == "too few runs"


def test_each_preset_compares_what_it_names():
    every = list(modes.MODES)
    assert modes.settings(every, "all") == [tuple(every), ()]
    assert list(modes.comparisons("all", every)) == ["all modes"]
    left = modes.comparisons("left-out", every)
    assert list(left) == ["detailed", "steps", "answers and rewrite"]
    on, off = left["answers and rewrite"][0]
    assert on == tuple(every) and set(on) - set(off) == {"answers", "rewrite"}
    assert left["detailed"][0][0] == tuple(m for m in every if m != "steps")  # steps would hide it
    assert modes.settings(["rules"], "alone") == [("rules",), ()]
    # Every repeat of a scenario keeps its settings together.
    order = modes.order({"a": every, "b": every}, 2, "left-out")
    blocks = [(i, k) for i, k, _ in order]
    assert all(blocks[j] == blocks[j - 1] or blocks[j] not in blocks[:j] for j in range(1, len(blocks)))


def test_a_time_is_written_with_its_unit():
    assert main.duration("10m") == 600 and main.duration("90s") == 90 and main.duration("2h") == 7200
    for bad in ("10", "m", "-1m", "ten minutes"):
        with pytest.raises(argparse.ArgumentTypeError):
            main.duration(bad)


def test_the_presets_choose_their_scenarios(capsys):
    assert lab("--preset", "smoke", "--list") == 0
    assert "10 scenarios" in capsys.readouterr().out
    assert lab("--preset", "rules", "--list") == 0
    listed = capsys.readouterr().out
    assert "13 scenarios" in listed and "button-native" in listed and "button-ja" not in listed
    assert lab("--preset", "modes-1", "--only", "stepper") == 2
    assert "leave out --ablate, --only, --suite" in capsys.readouterr().err


@needs_chrome
def test_a_budget_stops_between_scenarios_and_resume_goes_on(tmp_path, capsys):
    out = tmp_path / "run"
    base = ("--ablate", "detailed,rules", "--simulate", "base=0,detailed=1", "--only", "text-filled,stepper")
    assert lab(*base, "--jobs", 2, "--budget", "1s", "--out", out) in (0, 1)
    assert "The time is up" in capsys.readouterr().err
    rows = report.load(out)[1]
    settings = len(modes.settings(["detailed", "rules"]))
    assert len(rows) % settings == 0 and 0 < len(rows) < 2 * settings  # whole scenarios only
    assert lab(*base, "--jobs", 2, "--repeat", 2, "--resume", out) == 0
    meta, rows = report.load(out)
    assert meta["repeat"] == 2 and len({(r["id"], r["repeat"], *r["modes"]) for r in rows}) == len(rows) == 4 * settings
