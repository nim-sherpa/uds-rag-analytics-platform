#!/usr/bin/env python3
"""
Train the ML classifier (TF-IDF + logistic regression) and label every response.

    python scripts/run_ml.py                 # train on the rules' labels (available now)
    python scripts/run_ml.py --source human  # train on the team's tuning labels (once done)

The blind test set is never used for training.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds.classify import ml  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", choices=ml.SOURCES, default="rules")
    ap.add_argument("--human-weight", type=float, default=1.0,
                    help="weight of each team-labeled example vs a rule-labeled one (rules+human)")
    a = ap.parse_args()
    try:
        ml.train_and_predict(a.source, human_weight=a.human_weight)
    except RuntimeError as exc:
        print(f"STOPPED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
