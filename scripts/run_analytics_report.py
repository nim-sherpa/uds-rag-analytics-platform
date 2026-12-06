#!/usr/bin/env python3
"""
Run the Phase 4 analytics on the core survey questions and write a readable
report (numbers only, no response text).

    python scripts/run_analytics_report.py

Writes data/processed/reports/analytics_report.md (local, git-ignored:
aggregate results from NDA-covered data are shared through UDS's channel,
not GitHub). Uses the label version set in config/settings.yaml ->
analytics.label_version.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402
from uds.analytics import frame as fr  # noqa: E402
from uds.analytics import queries as q  # noqa: E402


def md_table(df, cols, rename=None) -> str:
    d = df[cols].rename(columns=rename or {})
    head = "| " + " | ".join(d.columns) + " |"
    sep = "|" + "|".join("---:" if d[c].dtype.kind in "if" else "---" for c in d.columns) + "|"
    no_commas = {i for i, c in enumerate(cols) if c == "survey_year"}

    def cell(i, v):
        if v != v:
            return ""
        if isinstance(v, int) and i not in no_commas:
            return f"{v:,}"
        return str(v)
    body = ["| " + " | ".join(cell(i, v) for i, v in enumerate(row)) + " |"
            for row in d.itertuples(index=False)]
    return "\n".join([head, sep, *body])


def section(out, title, r, cols, rename=None, note=""):
    out.append(f"## {title}\n")
    if not r.ok:
        out.append(f"**Not available:** {r.reason}\n")
        return
    if note:
        out.append(note + "\n")
    out.append(f"_Base: {r.base_n:,} {r.denominator}; years {r.years[0]}-{r.years[-1]}._\n")
    out.append(md_table(r.table, cols, rename) + "\n")
    for t in r.tests:
        if "p_holm" in t and not t.get("significant"):
            continue
        p = t.get("p_holm", t["p_value"])
        p_txt = "p < 1e-300" if p == 0 else f"p = {p:.2g}"
        size = f", effect {t['effect']}" if "effect" in t else ""
        direction = f", direction {t['direction']}" if "direction" in t else ""
        verdict = "yes" if t.get("significant") else "no"
        out.append(f"- {t['question']} **{verdict}** ({p_txt}{size}{direction})")
    if r.tests:
        out.append("")
    out.append("**Caveats:** " + " ".join(r.caveats) + "\n")


def main() -> int:
    conn = db.connect()
    df = fr.load(conn)
    pct = {"pct": "%", "ci_low": "95% CI low", "ci_high": "95% CI high"}
    o = q.overview(conn, df=df)
    out = [
        "# UDS survey analytics: core results\n",
        f"_Labels: `{o['label_version']}`. {o['responses']:,} responses, {o['analyzable']:,} "
        f"analyzable, {o['non_answers']} non-answers. Every number is computed in code from "
        "the database; percentages carry 95% Wilson intervals._\n",
    ]
    section(out, "1. Do graduates perceive an advantage? (stance)",
            q.distribution(conn, "stance", df=df), ["stance", "n", "pct", "ci_low", "ci_high"], pct)
    section(out, "2. Sentiment", q.distribution(conn, "sentiment", df=df),
            ["sentiment", "n", "pct", "ci_low", "ci_high"], pct)
    section(out, "3. What advantages are named? (category share)", q.theme_share(conn, df=df),
            ["theme", "n", "pct", "ci_low", "ci_high"], pct)
    section(out, "4. Answer length", q.response_length(conn, df=df),
            ["length", "n", "pct", "ci_low", "ci_high"], pct)
    section(out, "5. Stance: undergraduate vs graduate",
            q.distribution(conn, "stance", by="level_group", df=df),
            ["level_group", "stance", "n", "base", "pct"], pct)
    section(out, "6. Top categories: undergraduate vs graduate",
            q.theme_share(conn, by="level_group", df=df,
                          themes=["co_op_experiential", "career_job_placement", "work_experience",
                                  "networking_connections", "no_advantage"]),
            ["level_group", "theme", "n", "base", "pct"], pct,
            note="Only differences that stay significant after the Holm adjustment are listed.")
    section(out, "7. Stance by college", q.distribution(conn, "stance", by="college", df=df,
                                                        filters=None),
            ["college", "stance", "n", "base", "pct"], pct)
    section(out, "8. Stance by gender", q.distribution(conn, "stance", by="gender", df=df),
            ["gender", "stance", "n", "base", "pct"], pct)
    section(out, "9. Co-op mentions over time",
            q.trend(conn, "theme", "co_op_experiential", df=df),
            ["survey_year", "n", "base", "pct", "ci_low", "ci_high"], pct)
    section(out, "10. 'Yes, there is an advantage' over time", q.trend(conn, "stance", "yes", df=df),
            ["survey_year", "n", "base", "pct", "ci_low", "ci_high"], pct)
    section(out, "11. Stance by program group",
            q.distribution(conn, "stance", by="program_group", df=df),
            ["program_group", "stance", "n", "base", "pct"], pct)
    section(out, "12. Sentiment within each category",
            q.category_sentiment(conn, df=df), ["theme", "sentiment", "n", "base", "pct"], pct)
    section(out, "13. Citizenship (guard check)",
            q.distribution(conn, "stance", by="citizenship", df=df), ["stance"])

    dest = config.resolve(config.settings()["paths"]["local_reports_dir"]) / "analytics_report.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(out), encoding="utf-8")
    print(f"Wrote {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
