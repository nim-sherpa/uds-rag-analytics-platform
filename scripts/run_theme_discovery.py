#!/usr/bin/env python3
"""
Discover themes the approved categories may miss, and write a review sheet.

    python scripts/run_theme_discovery.py            # embed (cached), run both methods
    python scripts/run_theme_discovery.py --report   # only rewrite the sheet from the latest runs

Everything runs locally: a small embedding model on this computer, no API.
Writes data/processed/reports/theme_discovery_review.xlsx:

  How to review    - what the columns mean and what to decide
  Runs             - both methods: groups found, unassigned share, quality
                     (silhouette) and how much the two methods agree
  Candidate gaps   - discovered groups that the approved categories mostly
                     MISS (many answers with no category): the main thing
                     to review
  BERTopic groups  - every group: size, keywords, closest approved category,
                     trend over years
  K-means groups   - the comparison method
  Emerging         - groups whose share rises or falls steadily over years
  Examples         - the 5 answers nearest each group's centre.
                     CONTAINS RESPONSE TEXT: local only, never upload.

Discovered groups never change the approved labels. A reviewer marks each
candidate keep / merge / propose / ignore; proposals go to UDS.
"""

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402
from uds.analytics import frame as fr  # noqa: E402
from uds.semantic import topics  # noqa: E402

GAP_MIN_UNCODED = 0.25     # a quarter or more of the group has no approved category
GAP_MIN_SIZE = 50


def topic_table(conn, run_id: str) -> pd.DataFrame:
    labels = fr.theme_labels()
    t = pd.read_sql_query(
        "SELECT topic_id, size, keywords, closest_theme, closest_share, uncoded_share, trend, "
        "trend_p FROM discovered_theme WHERE run_id = ? ORDER BY size DESC", conn, params=(run_id,))
    t["keywords"] = t["keywords"].map(lambda k: ", ".join(w for w in json.loads(k) if w))
    t["closest_theme"] = t["closest_theme"].map(lambda c: labels.get(c, c) if c else "")
    t.loc[t["topic_id"] == -1, "keywords"] = "(unassigned: answers not close to any group)"
    return t.rename(columns={
        "topic_id": "Group", "size": "Answers", "keywords": "Keywords",
        "closest_theme": "Closest approved category", "closest_share": "Share with that category",
        "uncoded_share": "Share with NO category", "trend": "Trend over years",
        "trend_p": "Trend p-value"})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", action="store_true", help="only rewrite the sheet")
    a = ap.parse_args()
    conn = db.connect()

    if a.report:
        b_run, k_run = topics.latest_run(conn, "bertopic"), topics.latest_run(conn, "kmeans")
        if not (b_run and k_run):
            print("STOPPED: no discovery runs yet; run without --report first.", file=sys.stderr)
            return 1
    else:
        b_run = topics.discover(conn, "bertopic")
        k_run = topics.discover(conn, "kmeans")

    ari = topics.agreement(conn, b_run, k_run)
    runs = pd.read_sql_query(
        "SELECT run_id, method, model, label_version, n_docs, metrics, created_at "
        "FROM discovery_run WHERE run_id IN (?, ?)", conn, params=(b_run, k_run))
    m = runs["metrics"].map(json.loads)
    runs = runs.drop(columns="metrics").assign(
        groups=m.map(lambda x: x["n_topics"]),
        unassigned_share=m.map(lambda x: x["outlier_share"]),
        silhouette=m.map(lambda x: x["silhouette_cosine"]),
        agreement_with_other_method=round(ari, 3))

    bt, km = topic_table(conn, b_run), topic_table(conn, k_run)
    gaps = bt[(bt["Group"] >= 0) & (bt["Share with NO category"] >= GAP_MIN_UNCODED)
              & (bt["Answers"] >= GAP_MIN_SIZE)].sort_values("Share with NO category", ascending=False)
    gaps = gaps.assign(**{"Decision (keep / merge / propose / ignore)": "", "Reviewer note": ""})
    emerging = bt[(bt["Group"] >= 0) & (bt["Trend over years"] != "flat")] \
        .sort_values(["Trend over years", "Trend p-value"])

    ex = topics.representatives(conn, b_run, n=5)
    kw = dict(zip(bt["Group"], bt["Keywords"]))
    ex.insert(1, "keywords", ex["topic_id"].map(kw))

    how = pd.DataFrame({"How to review": [
        "These groups were found WITHOUT the 14 approved categories, by clustering answers "
        "that mean similar things (local embedding model; nothing sent to any service).",
        "Start with 'Candidate gaps': groups where a quarter or more of the answers got NO "
        "approved category. Each is either (a) a theme the scheme is missing, (b) a labeling "
        "weakness (the answers fit a category but the labels missed them), or (c) noise.",
        "Read the keywords and the 5 example answers (Examples tab), then decide: keep "
        "(real, already covered), merge (part of an existing category), propose (new "
        "category for UDS), or ignore.",
        f"BERTopic leaves loose answers unassigned (group -1); K-means assigns everything. "
        f"They agree moderately (adjusted Rand index {ari:.2f}; 0 = chance, 1 = identical).",
        "Silhouette measures how separated the groups are (-1 to 1). Short survey answers "
        "overlap a lot, so low values are normal; compare the methods, not the absolute number.",
        "Trend: share of each year's answers in the group; 'up'/'down' only when the "
        "Cochran-Armitage test is significant at p < 0.01.",
        "Labels compared against: " + runs["label_version"].iloc[0] + ".",
        "The Examples tab contains response text (NDA-covered). Keep this file local.",
    ]})

    out = config.resolve(config.settings()["paths"]["local_reports_dir"]) / "theme_discovery_review.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out) as xw:
        how.to_excel(xw, sheet_name="How to review", index=False)
        runs.to_excel(xw, sheet_name="Runs", index=False)
        gaps.to_excel(xw, sheet_name="Candidate gaps", index=False)
        bt.to_excel(xw, sheet_name="BERTopic groups", index=False)
        km.to_excel(xw, sheet_name="K-means groups", index=False)
        emerging.to_excel(xw, sheet_name="Emerging", index=False)
        ex.to_excel(xw, sheet_name="Examples", index=False)
        for ws in xw.book.worksheets:
            for col in ws.columns:
                width = max(len(str(c.value or "")) for c in col)
                ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 90)
            ws.freeze_panes = "A2"

    print(f"BERTopic {b_run}: {int((bt['Group'] >= 0).sum())} groups; "
          f"K-means {k_run}: {len(km)} groups; agreement {ari:.2f}")
    print(f"Candidate gaps to review: {len(gaps)}; emerging/declining groups: {len(emerging)}")
    print(f"Wrote {out}  (contains response text: local only)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
