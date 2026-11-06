#!/usr/bin/env python3
"""
Phase 1 entry point: regenerate the Data Readiness Report.

    python scripts/run_profile.py

Reads the built database and writes docs/01_data_readiness_report.md.
Run after scripts/run_build.py and scripts/run_classify.py so the report
includes the derived classification section.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import profile  # noqa: E402


def main() -> int:
    profile.generate(verbose=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
