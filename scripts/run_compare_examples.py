#!/usr/bin/env python3
"""
Compare two methods against the team's labels on the blind test set, with
real examples of where they agree and disagree.

    python scripts/run_compare_examples.py
    python scripts/run_compare_examples.py --before ml-tfidf-lr-v1-rules \
        --after ml-tfidf-lr-v1-rules_human-w10

Writes data/processed/reports/ml_vs_human_examples.xlsx:
  Summary        - accuracy before vs after, per field; counts fixed/broken
  Stance mix-ups - human label x method label, before and after
  Categories     - per category: missed / extra, before vs after
  Examples       - every test item: response text, human label, before,
                   after, and what changed (fixed / broke / still wrong)

CONTAINS RESPONSE TEXT (NDA-covered). It stays local: data/ is git-ignored.
Do not upload or share outside the approved channel.
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402
from uds.evaluation import evaluate as ev  # noqa: E402
from uds.review import store  # noqa: E402


def _themes(s) -> str:
    return ", ".join(sorted(s)) if s else "(none)"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--before", default="ml-tfidf-lr-v1-rules")
    ap.add_argument("--after", default="ml-tfidf-lr-v1-rules_human-w10")
    a = ap.parse_args()

    uds, rev = db.connect(), store.connect()
    gold = ev.gold_labels(uds, rev, "test")
    before, after = ev.predictions(uds, a.before), ev.predictions(uds, a.after)
    if not before or not after:
        print("One of the versions has no predictions. Run scripts/run_ml.py first.")
        return 1
    text = dict(uds.execute("SELECT response_id, clean_text FROM response"))
    names = {t["code"]: t["label"] for t in config.taxonomy()["themes"]}

    rows, cat = [], Counter()
    for g in gold.items:
        b, f = before.get(g.response_id, {}), after.get(g.response_id, {})
        row = {"Response": text.get(g.response_id, ""), "Weight": round(g.weight, 2)}
        status = []
        for fld in ("stance", "sentiment"):
            h, bv, av = getattr(g, fld), b.get(fld), f.get(fld)
            row[f"Human {fld}"], row[f"Before {fld}"], row[f"After {fld}"] = h, bv, av
            if h is None:
                continue
            ok_b, ok_a = bv == h, av == h
            row[f"{fld.title()} change"] = ("same, right" if ok_b and ok_a else
                                            "FIXED" if ok_a else
                                            "BROKE" if ok_b else "still wrong")
            status.append(row[f"{fld.title()} change"])
        h, bt, at = g.themes or set(), b.get("themes", set()), f.get("themes", set())
        row["Human categories"] = _themes({names[c] for c in h})
        row["Before categories"] = _themes({names[c] for c in bt})
        row["After categories"] = _themes({names[c] for c in at})
        row["Before missed"] = _themes({names[c] for c in h - bt})
        row["Before extra"] = _themes({names[c] for c in bt - h})
        row["After missed"] = _themes({names[c] for c in h - at})
        row["After extra"] = _themes({names[c] for c in at - h})
        row["Categories change"] = ("same, right" if bt == h and at == h else
                                    "FIXED" if at == h else "BROKE" if bt == h else
                                    "closer" if len(h ^ at) < len(h ^ bt) else
                                    "further" if len(h ^ at) > len(h ^ bt) else "still wrong")
        for c in names:
            cat[(c, "human")] += c in h
            cat[(c, "before_missed")] += c in h - bt
            cat[(c, "before_extra")] += c in bt - h
            cat[(c, "after_missed")] += c in h - at
            cat[(c, "after_extra")] += c in at - h
        rows.append(row)

    ex = pd.DataFrame(rows)
    order = {"FIXED": 0, "BROKE": 1, "still wrong": 2, "closer": 3, "further": 4, "same, right": 9}
    ex["_o"] = ex[["Stance change", "Sentiment change", "Categories change"]].apply(
        lambda r: min(order.get(v, 9) for v in r), axis=1)
    ex = ex.sort_values("_o").drop(columns="_o")

    n = len(ex)
    summ = []
    for fld, col in (("Stance", "stance"), ("Sentiment", "sentiment")):
        acc_b = (ex[f"Before {col}"] == ex[f"Human {col}"]).mean()
        acc_a = (ex[f"After {col}"] == ex[f"Human {col}"]).mean()
        c = ex[f"{fld} change"].value_counts()
        summ.append({"Field": fld, "Matches human, before": f"{acc_b:.0%}",
                     "Matches human, after": f"{acc_a:.0%}",
                     "Fixed": c.get("FIXED", 0), "Broke": c.get("BROKE", 0),
                     "Still wrong": c.get("still wrong", 0)})
    c = ex["Categories change"].value_counts()
    summ.append({"Field": "Categories (exact set)",
                 "Matches human, before": f"{(ex['Before categories'] == ex['Human categories']).mean():.0%}",
                 "Matches human, after": f"{(ex['After categories'] == ex['Human categories']).mean():.0%}",
                 "Fixed": c.get("FIXED", 0), "Broke": c.get("BROKE", 0),
                 "Still wrong": c.get("still wrong", 0) + c.get("closer", 0) + c.get("further", 0)})
    summ = pd.DataFrame(summ)

    def mix(col):
        return pd.crosstab(ex[f"Human stance"], ex[col], rownames=["Human"], colnames=[col])
    cats = pd.DataFrame([{
        "Category": names[c], "Human tagged": cat[(c, "human")],
        "Missed before": cat[(c, "before_missed")], "Missed after": cat[(c, "after_missed")],
        "Extra before": cat[(c, "before_extra")], "Extra after": cat[(c, "after_extra")],
    } for c in names]).sort_values("Human tagged", ascending=False)

    note = pd.DataFrame({"Note": [
        f"Test set: {n} responses the team labeled blind; neither method trained on them.",
        f"Before = {a.before}  |  After = {a.after}",
        "Percentages here are unweighted counts of the 200 items; the main evaluation report weights them.",
        "Missed = the team tagged it, the method didn't. Extra = the method tagged it, the team didn't.",
        "CONTAINS RESPONSE TEXT. Keep local; do not upload or share outside the approved channel.",
    ]})

    out = config.resolve(config.settings()["paths"]["local_reports_dir"]) / "ml_vs_human_examples.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out) as xw:
        note.to_excel(xw, sheet_name="Summary", index=False)
        summ.to_excel(xw, sheet_name="Summary", index=False, startrow=len(note) + 2)
        mix("Before stance").to_excel(xw, sheet_name="Stance mix-ups")
        mix("After stance").to_excel(xw, sheet_name="Stance mix-ups", startrow=8)
        cats.to_excel(xw, sheet_name="Categories", index=False)
        ex.to_excel(xw, sheet_name="Examples", index=False)
        for ws in xw.book.worksheets:
            for col in ws.columns:
                w = max(len(str(c.value or "")) for c in col)
                ws.column_dimensions[col[0].column_letter].width = min(max(10, w + 2), 60)
            ws.freeze_panes = "A2"

    print(summ.to_string(index=False))
    print()
    print(cats.to_string(index=False))
    print(f"\nWrote {out}  (contains response text - keep local)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
