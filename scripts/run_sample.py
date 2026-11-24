#!/usr/bin/env python3
"""
Draw the human reference sample (Phase 3).

    python scripts/run_sample.py

Stores the sample in data/review/review.db (NOT in uds.db, which is rebuilt
from scratch). Safe to re-run: an existing sample is kept as is. Once any
label exists, the sample can never be redrawn by this script.

Prints counts only, never response text.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402
from uds.review import sampling, store  # noqa: E402


def main() -> int:
    uds = db.connect()
    review = store.connect()
    result = sampling.draw(uds, review)
    if result["status"] == "exists":
        print(f"Sample already drawn ({result['items']} items) in {config.review_db_path()}.")
    else:
        print(f"Drew {result['items']} items from {result['population']:,} analyzable responses")
        for s, n in result["by_set"].items():
            print(f"  {s:<12} {n}")
        print(f"  (from the rare-category stratum: {result['rare_items']})")
        names = store.annotators()
        for a, n in result["per_person"].items():
            print(f"  {names[a]:<12} {n} responses to label")
        print(f"Saved to {config.review_db_path()}")
    print(f"Sample fingerprint: {store.sample_fingerprint(review)}  "
          "(every annotator's machine must show this same code)")
    for p in store.progress(review):
        print(f"  {p['name']:<12} {p['set']:<12} {p['done']}/{p['total']} labeled")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
