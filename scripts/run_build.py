#!/usr/bin/env python3
"""
Phase 2 entry point: build the analytical database from the raw workbook.

    python scripts/run_build.py

Rebuilds data/processed/uds.db from scratch every time. That is safe - the
database is a derived artifact, fully reproducible from data/raw + config/.
The raw workbook is opened read-only and never modified.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import ingest  # noqa: E402


def main() -> int:
    ingest.build(verbose=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
