#!/usr/bin/env python3
"""
Evaluate quote retrieval on config/rag_eval.yaml and compare search methods.

    python scripts/run_rag_eval.py            # current settings, all three methods
    python scripts/run_rag_eval.py --grid     # also try a range of thresholds

Prints scores only (IDs and numbers, no response text). Writes
data/processed/reports/rag_eval_review.xlsx:

  Summary     - recall@10, MRR, P@10, false refusals and off-topic handling
                for semantic-only, keyword-only and hybrid
  Grid        - (with --grid) every threshold combination tried
  Questions   - per question and method: relevant answers, quotes returned,
                recall, MRR, status
  Quotes      - the hybrid top 10 per question, marked relevant or not.
                CONTAINS RESPONSE TEXT: local only, never upload.

Everything runs locally: the embedding model and the keyword index are on
this computer; no text goes to any service.
"""

import argparse
import itertools
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402
from uds.analytics import frame as fr  # noqa: E402
from uds.rag import evaluate as E  # noqa: E402
from uds.rag import retrieve as R  # noqa: E402

GRID = list(itertools.product([0.45, 0.50, 0.55], [0.30, 0.35, 0.40], [0.0, 0.4, 0.5, 0.6]))


def quotes_sheet(conn, qs: list[dict]) -> pd.DataFrame:
    df = fr.load(conn)
    text = pd.Series(dict(conn.execute("SELECT response_id, raw_text FROM response "
                                       "WHERE is_analyzable = 1")))
    aspects = fr.aspects(conn)
    ctx = R.context(conn)
    rows = []
    for q in qs:
        rel = E.relevant_ids(conn, q, df, text, aspects)
        res = R.retrieve(conn, q["question"], filters=q.get("filters"), years=q.get("years"),
                         ctx=ctx, df=df)
        if not res.ok:
            rows.append({"question_id": q["id"], "question": q["question"], "status": res.status,
                         "reason": res.reason})
            continue
        for _, r in res.quotes.iterrows():
            rows.append({"question_id": q["id"], "question": q["question"], "status": res.status,
                         "rank": r["rank"], "response_id": r["response_id"],
                         "year": r["survey_year"], "similarity": r["similarity"],
                         "keyword_match": r["keyword_match"], "same_text": r["n_same_text"],
                         "relevant_by_rule": int(r["response_id"]) in rel,
                         "quote": r["text"], "your_judgement": ""})
    return pd.DataFrame(rows)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--grid", action="store_true", help="also try a range of thresholds")
    a = ap.parse_args()
    conn = db.connect()
    qs = E.questions()
    t = time.time()
    scores = E.run(conn, qs=qs)
    summary = E.summarize(scores)
    grid = E.summarize(E.run(conn, grid=GRID, qs=qs)) if a.grid else None
    print(f"{len(qs)} questions, {time.time() - t:.0f}s\n")
    with pd.option_context("display.width", 200):
        print(summary.drop(columns=["n_answerable", "n_off_topic"]).to_string(index=False))
        per_q = scores.pivot_table(index="id", columns="mode", values="recall", aggfunc="first")
        print("\nrecall@10 per question\n" + per_q.round(2).to_string())

    out = config.resolve(config.settings()["paths"]["local_reports_dir"]) / "rag_eval_review.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out) as xw:
        summary.to_excel(xw, sheet_name="Summary", index=False)
        if grid is not None:
            grid.to_excel(xw, sheet_name="Grid", index=False)
        scores.drop(columns=["returned_ids"]).to_excel(xw, sheet_name="Questions", index=False)
        quotes_sheet(conn, qs).to_excel(xw, sheet_name="Quotes", index=False)
    print(f"\nReview file (contains response text, local only): {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
