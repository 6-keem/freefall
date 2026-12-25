"""`freefall serve` with the candidate rules per kind of UI switched on: the
product has no setting for them, so the lab starts its brain with this."""

import sys
from pathlib import Path

sys.path[0] = str(Path(__file__).resolve().parents[1])

from bench_ui_rules import CANDIDATES  # noqa: E402
from freefall.brain import ui_rules  # noqa: E402
from freefall.cli import main  # noqa: E402

ui_rules.RULES.update(CANDIDATES)
sys.exit(main())
