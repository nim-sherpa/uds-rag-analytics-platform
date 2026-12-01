#!/usr/bin/env python3
"""
Score every labeling method against the team's labels on the blind test set.

    python scripts/run_evaluate.py

Writes data/processed/reports/evaluation_test.md (numbers only, no
response text) and records the scores in data/review/review.db.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds.evaluation import evaluate  # noqa: E402


def main() -> int:
    ev = evaluate.evaluate("test")
    path = evaluate.write_report(ev)
    print(evaluate.render(ev))
    print(f"\nSaved {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
