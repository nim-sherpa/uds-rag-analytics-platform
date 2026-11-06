#!/usr/bin/env python3
"""
Phase 1 entry point: regenerate the Data Dictionary.

    python scripts/run_dictionary.py

Reads the live schema and writes docs/02_data_dictionary.md.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import dictionary  # noqa: E402


def main() -> int:
    dictionary.generate(verbose=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
