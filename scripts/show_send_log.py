#!/usr/bin/env python3
"""
Show what has been sent to AI models: one line per request.

    python scripts/show_send_log.py            # last 50 requests + totals
    python scripts/show_send_log.py --all      # every request
    python scripts/show_send_log.py --csv out.csv

IDs and counts only; the log never holds response text. Use it as the record
of exactly which responses left this machine, when, and to which model.
"""

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds.classify import llm_labeler  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--csv", type=Path, default=None, help="write the full log to a CSV file")
    a = ap.parse_args()
    rows = llm_labeler.send_log()
    if not rows:
        print("Send log is empty: nothing has been sent to an AI model.")
        return 0
    if a.csv:
        with a.csv.open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"Wrote {len(rows)} log rows to {a.csv}")
    by = Counter((r["provider"], r["location"]) for r in rows)
    print("Totals (requests): " + ", ".join(f"{p} ({loc}): {n}" for (p, loc), n in by.items()))
    cloud = [r for r in rows if r["location"] == "cloud"]
    ids = {i for r in cloud for i in __import__("json").loads(r["response_ids"])}
    print(f"Distinct responses ever sent to a CLOUD provider: {len(ids)}")
    print()
    print(f"{'when':20} {'provider':8} {'model':24} {'texts':>5} {'resp':>5} {'names':>5} {'other':>5}  gate")
    for r in rows if a.all else rows[:50]:
        print(f"{r['sent_at'][:19]:20} {r['provider']:8} {r['model'][:24]:24} {r['n_texts']:>5} "
              f"{r['n_responses']:>5} {r['names_redacted']:>5} {r['patterns_redacted']:>5}  "
              f"{r['gate_reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
