#!/usr/bin/env python3
"""
Phase 3 entry point: classify theme, stance and sentiment.

    python scripts/run_classify.py

Requires scripts/run_build.py to have been run first. Idempotent: re-running
replaces the labels for this model version only, leaving other versions intact
so results can be compared across taxonomy revisions.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds.classify import runner  # noqa: E402


def main() -> int:
    runner.classify_all(verbose=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
