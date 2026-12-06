#!/usr/bin/env python3
"""
Export the processed, analysis-ready data to a local Excel workbook.

    python scripts/run_export.py

Writes data/processed/UDS_Processed_Export.xlsx with one sheet per view:
  Responses        - one row per response: verbatim, demographics, flags,
                      stance and sentiment
  Themes (long)     - one row per (response, theme) pair that was mentioned
                      (explicit or implicit) - the multi-label join
  Field Coverage    - measured per-field, per-year population
  Summary           - headline counts for the whole corpus
  Field Registry    - declared availability of every field

This file stays LOCAL. It is NOT committed to git (data/ is deny-by-default
in .gitignore) and must not be uploaded anywhere - it contains the full
NDA-covered verbatims.
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402


def main() -> int:
    conn = db.connect()
    # One label version only (the database also holds ML and AI runs).
    version = config.settings()["analytics"]["label_version"]

    responses = pd.read_sql_query("""
        SELECT
            r.respondent_id, r.survey_year,
            p.college, p.campus, p.major, p.degree, p.program,
            p.gender, p.race, p.student_level, p.level_group,
            p.age_at_graduation,
            r.raw_text AS response_text,
            r.word_count,
            r.is_blank, r.is_non_answer, r.is_analyzable,
            r.is_short, r.is_detailed, r.is_dup_repeat,
            s.stance, s.confidence AS stance_confidence,
            se.sentiment, se.score AS sentiment_score,
            se.confidence AS sentiment_confidence
        FROM response r
        JOIN respondent p        ON p.respondent_id = r.respondent_id
        LEFT JOIN response_stance    s  ON s.response_id  = r.response_id
                                       AND s.model_version  = :v
        LEFT JOIN response_sentiment se ON se.response_id = r.response_id
                                       AND se.model_version = :v
        ORDER BY r.survey_year, r.respondent_id
    """, conn, params={"v": version})

    themes_long = pd.read_sql_query("""
        SELECT
            t.response_id, r.respondent_id, r.survey_year,
            t.theme_code, th.label AS theme_label,
            t.presence, t.confidence, t.evidence
        FROM response_theme t
        JOIN response r ON r.response_id = t.response_id
        JOIN theme th   ON th.theme_code  = t.theme_code
        WHERE t.presence IN ('explicit','implicit') AND t.model_version = :v
        ORDER BY r.survey_year, r.respondent_id, t.theme_code
    """, conn, params={"v": version})

    coverage = pd.read_sql_query("""
        SELECT field_name, survey_year, n_total, n_populated,
               pct_populated, is_usable
        FROM field_coverage
        ORDER BY field_name, survey_year
    """, conn)

    registry = pd.read_sql_query("""
        SELECT field_name, available, exists_in_source, is_derived, note
        FROM field_registry ORDER BY available DESC, field_name
    """, conn)

    n = len(responses)
    summary_rows = [
        ("Total responses", n),
        ("Analyzable responses", int(responses.is_analyzable.sum())),
        ("Blank", int(responses.is_blank.sum())),
        ("Non-answer", int(responses.is_non_answer.sum())),
        ("Survey years", f"{responses.survey_year.min()}-{responses.survey_year.max()}"),
        ("", ""),
        ("Stance: yes", f"{(responses.stance=='yes').sum():,} "
                        f"({(responses.stance=='yes').mean()*100:.1f}%)"),
        ("Stance: no", f"{(responses.stance=='no').sum():,} "
                       f"({(responses.stance=='no').mean()*100:.1f}%)"),
        ("Stance: mixed", f"{(responses.stance=='mixed').sum():,} "
                          f"({(responses.stance=='mixed').mean()*100:.1f}%)"),
        ("Stance: unclear", f"{(responses.stance=='unclear').sum():,} "
                            f"({(responses.stance=='unclear').mean()*100:.1f}%)"),
    ]
    summary = pd.DataFrame(summary_rows, columns=["Metric", "Value"])

    out_path = config.resolve("data/processed/UDS_Processed_Export.xlsx")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out_path, engine="openpyxl") as xl:
        summary.to_excel(xl, sheet_name="Summary", index=False)
        responses.to_excel(xl, sheet_name="Responses", index=False)
        themes_long.to_excel(xl, sheet_name="Themes (long)", index=False)
        coverage.to_excel(xl, sheet_name="Field Coverage", index=False)
        registry.to_excel(xl, sheet_name="Field Registry", index=False)

    conn.close()
    print(f"Wrote {out_path}")
    print(f"  Responses       : {len(responses):,} rows")
    print(f"  Themes (long)   : {len(themes_long):,} rows")
    print(f"  Field Coverage  : {len(coverage):,} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
