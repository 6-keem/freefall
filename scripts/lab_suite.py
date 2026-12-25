#!/usr/bin/env python3
"""The test lab: Freefall's real brain against made-up web pages, with a report
that says what went wrong and where. Start with docs/test-lab.md.

    make lab                                                    # no model, about a minute
    .venv/bin/python scripts/lab_suite.py --model ollama:MODEL  # the model of your settings
    .venv/bin/python scripts/lab_suite.py --only date           # one scenario, group or component
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "src")]

from lab.main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
