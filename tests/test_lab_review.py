"""The test lab, found in a review: every pair counts in a verdict, a line cut
off by an interrupt costs no later line, and --resume does not mix two
simulations. All values are invented."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from test_issue_66_lab import lab, needs_chrome, row  # noqa: E402

from lab import main, modes, report  # noqa: E402


def test_left_out_counts_the_pairs_of_a_scenario_without_one_mode_of_the_group():
    """A plan without answers still has the pair "all on" against "all on without rewrite"."""
    every = ["detailed", "steps", "answers", "rewrite"]
    has = ["detailed", "steps", "rewrite"]  # no answers in this plan
    rows = []
    for k in range(3):
        rows += [row("s", False, "gave up", modes=["detailed", "steps"], has=has, repeat=k)]
        rows += [row("s", True, modes=has, has=has, repeat=k)]
    by = {e["mode"]: e for e in modes.effects(rows, every, "left-out")}
    assert by["answers and rewrite"]["pairs"] == 3 and by["answers and rewrite"]["better"] == 3


def test_a_line_cut_off_by_an_interrupt_costs_no_later_line(tmp_path, monkeypatch):
    path = tmp_path / "run"
    path.mkdir()
    (path / "rows.jsonl").write_text(json.dumps(row("a", True)) + "\n" + '{"id": "b", "ok"')  # killed mid-line
    meta = dict(
        started="2026-01-01", suite=dict(name="s", version="1", digest="d"), commit="c", model="none",
        difficulty="easy", seed=1, repeat=1, backend="headless", **{"with": []},
    )  # fmt: skip
    folder = main.Folder(path, meta)
    folder.add(row("c", True))
    assert [r["id"] for r in report.load(path)[1]] == ["a", "c"]

    history = tmp_path / "history.jsonl"
    history.write_text('{"started": "2026-01-01", "su')  # killed mid-line
    monkeypatch.setattr(main, "HISTORY", history)
    folder.finish(history=True)
    lines = history.read_text().splitlines()
    assert json.loads(lines[-1])["runs"] == 2


@needs_chrome
def test_resume_refuses_another_simulation(tmp_path, capsys):
    out = tmp_path / "run"
    base = ("--ablate", "rules", "--only", "text-filled")
    assert lab(*base, "--simulate", "base=1", "--out", out) == 0
    assert lab(*base, "--simulate", "base=0", "--repeat", 2, "--resume", out) == 2
    assert "simulate changed" in capsys.readouterr().err
