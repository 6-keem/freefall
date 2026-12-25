"""Issue #117: without a model, `--preset smoke` skips the runs the script cannot play, marks them
"needs model" and does not count them as failures. With a model nothing is skipped."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from test_issue_66_lab import lab, needs_chrome  # noqa: E402

from lab import main, modes  # noqa: E402
from lab.suite import BUILTIN, load  # noqa: E402

NEED = {"web-clean", "form-error-shown", "date-calendar", "text-filled", "stepper", "flow-registration"}


def smoke():
    suite = load(BUILTIN)
    plans, _ = modes.load_plans(BUILTIN / "plans.toml", suite)
    known = {s.id: s for s in suite.scenarios}
    for id_ in main.SMOKE:
        yield known[id_], plans[id_], tuple(m for m in main.RECOMMENDED if plans[id_].has(m))


def test_the_runs_of_smoke_that_need_a_model_are_marked():
    marked = {s.id: modes.needs_model(s, plan, on) for s, plan, on in smoke()}
    assert {k for k, why in marked.items() if why} == NEED
    assert marked["flow-registration"] == "the scenario has several steps"
    assert marked["stepper"] == "the plan has requirements"


def test_requirements_need_a_model_only_when_they_are_on():
    s, plan, _ = next(x for x in smoke() if x[0].id == "stepper")
    assert modes.needs_model(s, plan, ("detailed",)) == ""


@needs_chrome
def test_smoke_without_a_model_skips_them_and_passes(tmp_path, capsys):
    out = tmp_path / "run"
    assert lab("--preset", "smoke", "--out", out) == 0
    printed = capsys.readouterr().out
    assert all(f"needs model {id_}:" in printed for id_ in NEED)
    assert "4 of 4 runs without a failure, 0 new failures, 0 known, 6 skipped (need a model)" in printed
    assert json.loads((out / "run.json").read_text())["needs_model"] == sorted(NEED)
    assert "Skipped, they need a model: " in (out / "report.md").read_text()
