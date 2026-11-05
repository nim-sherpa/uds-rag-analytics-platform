"""
Phase 2 - ingestion and the analytical data model.

Reads the raw workbook (READ-ONLY - the original file is never modified),
normalizes it, and loads it into the SQLite analytical model.

Design notes for anyone reading this later:

  * Nothing is dropped. Blank responses, non-answers and duplicates are all
    loaded and FLAGGED. Analysis filters them at query time, which means the
    denominator behind any percentage is an explicit, auditable choice rather
    than something buried in a preprocessing step.

  * Duplicate text is flagged, never deleted. In this corpus duplicates are
    overwhelmingly different people writing the same short answer ("No",
    "Co-op") - deleting them would destroy real data.

  * Field coverage is measured per field per year and stored, so the query
    layer can refuse to answer questions the data cannot support.
"""

from __future__ import annotations

import sqlite3
from collections import Counter

import pandas as pd

from . import config, db, normalize
from .normalize import SENTINEL

# Columns we normalize through the curated maps in normalization.yaml.
MAPPED_FIELDS = {
    "college": "COLLEGE_DESC",
    "campus": "CAMPUS_DESC",
    "race": "IPEDS_RACE_NAME",
    "gender": "GENDER_DESC",
    "student_level": "STUDENT_LEVEL_DESC",
}

# High-cardinality free-text fields: normalized for whitespace only.
PASSTHROUGH_FIELDS = {
    "major": "MAJOR_DESC",
    "degree": "DEGREE_DESC",
    "program": "PROGRAM_DESC",
}

# A field is treated as usable for a given year at or above this coverage.
USABILITY_THRESHOLD = 50.0


def load_raw() -> pd.DataFrame:
    """Read the source workbook as strings, so nothing is silently coerced."""
    cfg = config.settings()
    path = config.raw_workbook_path()
    if not path.exists():
        raise FileNotFoundError(
            f"Raw workbook not found at {path}. "
            "Copy it into data/raw/ (see README)."
        )
    df = pd.read_excel(path, sheet_name=cfg["paths"]["raw_sheet"], dtype=str)
    df.columns = [str(c) for c in df.columns]
    return df


def find_response_column(df: pd.DataFrame) -> str:
    """
    Locate the open-ended column by PREFIX.

    The header in the workbook is the full question text with irregular
    internal spacing, so matching the whole string exactly is brittle.
    """
    prefix = config.settings()["source_columns"]["response_text_prefix"]
    norm_prefix = normalize.clean_text(prefix).lower()
    for col in df.columns:
        if normalize.clean_text(col).lower().startswith(norm_prefix):
            return col
    raise KeyError(
        f"No column starting with {prefix!r}. Columns present: {list(df.columns)}"
    )


def build(verbose: bool = True) -> dict:
    """Run the full ingest. Returns a summary dict for the caller to print."""
    cfg = config.settings()
    rules = cfg["response_rules"]
    src = cfg["source_columns"]

    df = load_raw()
    resp_col = find_response_column(df)
    id_col = src["response_id"]
    year_col = src["year"]

    conn = db.reset_database()
    run_id = db.start_run(
        conn, stage="ingest", method="deterministic",
        model_version="ingest-v1.0", source_file=str(config.raw_workbook_path()),
        notes="Phase 2 build",
    )

    survey_id = cfg["project"]["survey_id"]
    question_id = cfg["question"]["question_id"]

    # --- reference tables ---------------------------------------------------
    years = [normalize.parse_year(y) for y in df[year_col]]
    years_present = sorted({y for y in years if y})
    conn.execute(
        "INSERT INTO survey (survey_id, survey_name, year_min, year_max) VALUES (?,?,?,?)",
        (survey_id, cfg["project"]["survey_name"],
         min(years_present), max(years_present)),
    )
    conn.execute(
        "INSERT INTO question (question_id, survey_id, question_text, question_type) "
        "VALUES (?,?,?,?)",
        (question_id, survey_id, normalize.clean_text(cfg["question"]["text"]),
         "open_ended"),
    )

    # --- theme taxonomy -----------------------------------------------------
    tax = config.taxonomy()
    db.executemany(
        conn,
        "INSERT OR REPLACE INTO theme (theme_code,label,definition,version) VALUES (?,?,?,?)",
        [(t["code"], t["label"], normalize.clean_text(t.get("definition", "")),
          tax.get("version", "1.0")) for t in tax["themes"]],
    )

    # --- duplicate groups (computed before insert so counts are available) --
    hashes = [normalize.text_hash(v) if not normalize.is_missing(v) else None
              for v in df[resp_col]]
    hash_counts = Counter(h for h in hashes if h)
    seen: set[str] = set()

    unmapped: dict[str, Counter] = {f: Counter() for f in MAPPED_FIELDS}

    respondent_rows, response_rows = [], []

    for i, row in enumerate(df.itertuples(index=False)):
        rec = dict(zip(df.columns, row))

        respondent_id = normalize.clean_text(rec[id_col])
        year = normalize.parse_year(rec[year_col])

        # ---- respondent attributes ----
        vals: dict[str, str] = {}
        raws: dict[str, str | None] = {}
        for field, source_col in MAPPED_FIELDS.items():
            v, raw = normalize.map_field(rec.get(source_col), field)
            vals[field] = v
            raws[field] = raw
            # Track values that fell through the map while not being missing,
            # so the normalization map can be extended rather than guessed at.
            if v == SENTINEL and not normalize.is_missing(rec.get(source_col)):
                unmapped[field][normalize.clean_text(rec.get(source_col))] += 1

        for field, source_col in PASSTHROUGH_FIELDS.items():
            vals[field] = normalize.passthrough_field(rec.get(source_col))

        respondent_rows.append((
            respondent_id, year,
            vals["college"], raws["college"],
            vals["campus"], raws["campus"],
            vals["major"], vals["degree"], vals["program"],
            vals["gender"], vals["race"],
            vals["student_level"], raws["student_level"],
            normalize.level_group(vals["student_level"]),
            normalize.parse_age(rec.get("APPROX_AGE_AT_GRADUATION")),
        ))

        # ---- the response itself ----
        raw_text = rec.get(resp_col)
        cleaned = normalize.clean_text(raw_text)
        # Preserve the verbatim EXACTLY as supplied whenever there is one.
        raw_str = str(raw_text) if cleaned != "" else None

        is_blank = 1 if cleaned == "" else 0
        non_answer = 1 if (not is_blank and normalize.is_non_answer(cleaned)) else 0
        wc = normalize.word_count(cleaned)
        analyzable = 1 if (not is_blank and not non_answer) else 0

        h = hashes[i]
        group_n = hash_counts.get(h, 1) if h else 1
        # The FIRST occurrence is not marked a repeat; later ones are flagged
        # so they can be excluded from "distinct wording" views if wanted.
        is_repeat = 0
        if h and group_n > 1:
            is_repeat = 1 if h in seen else 0
            seen.add(h)

        response_rows.append((
            respondent_id, survey_id, question_id, year,
            raw_str if cleaned != "" else None,
            cleaned or None,
            wc, len(cleaned),
            is_blank, non_answer, analyzable,
            1 if (analyzable and wc <= rules["short_max_words"]) else 0,
            1 if (analyzable and wc >= rules["detailed_min_words"]) else 0,
            h, group_n, is_repeat,
        ))

    db.executemany(
        conn,
        """INSERT INTO respondent
             (respondent_id, survey_year, college, college_raw, campus, campus_raw,
              major, degree, program, gender, race, student_level,
              student_level_raw, level_group, age_at_graduation)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        respondent_rows,
    )
    db.executemany(
        conn,
        """INSERT INTO response
             (respondent_id, survey_id, question_id, survey_year, raw_text,
              clean_text, word_count, char_count, is_blank, is_non_answer,
              is_analyzable, is_short, is_detailed, text_hash, dup_group_n,
              is_dup_repeat)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        response_rows,
    )

    _build_field_coverage(conn)
    _load_field_registry(conn)

    db.finish_run(conn, run_id, n_rows_in=len(df), n_rows_out=len(response_rows))

    summary = {
        "rows_in": len(df),
        "respondents": len(respondent_rows),
        "responses": len(response_rows),
        "years": years_present,
        "blank": sum(r[8] for r in response_rows),
        "non_answer": sum(r[9] for r in response_rows),
        "analyzable": sum(r[10] for r in response_rows),
        "unmapped": {k: dict(v) for k, v in unmapped.items() if v},
        "db": str(config.db_path()),
    }
    conn.close()

    if verbose:
        _print_summary(summary)
    return summary


def _build_field_coverage(conn: sqlite3.Connection) -> None:
    """
    Measure, per field per year, how much is actually populated.

    'Populated' means present AND not the "Not Available" sentinel. This is
    the factual basis for the system refusing to answer unanswerable
    questions, rather than relying on a hand-maintained list.
    """
    fields = [
        "college", "campus", "major", "degree", "program",
        "gender", "race", "student_level", "level_group",
    ]
    rows = []
    for field in fields:
        for r in conn.execute(
            f"""SELECT survey_year AS y,
                       COUNT(*) AS n,
                       SUM(CASE WHEN {field} IS NOT NULL AND {field} != ?
                                THEN 1 ELSE 0 END) AS pop
                  FROM respondent GROUP BY survey_year""",
            (SENTINEL,),
        ):
            pct = (r["pop"] / r["n"] * 100) if r["n"] else 0.0
            rows.append((field, r["y"], r["n"], r["pop"], round(pct, 2),
                         1 if pct >= USABILITY_THRESHOLD else 0))

    # Age is numeric and uses NULL rather than the sentinel.
    for r in conn.execute(
        """SELECT survey_year AS y, COUNT(*) AS n,
                  SUM(CASE WHEN age_at_graduation IS NOT NULL THEN 1 ELSE 0 END) AS pop
             FROM respondent GROUP BY survey_year"""
    ):
        pct = (r["pop"] / r["n"] * 100) if r["n"] else 0.0
        rows.append(("age_at_graduation", r["y"], r["n"], r["pop"], round(pct, 2),
                     1 if pct >= USABILITY_THRESHOLD else 0))

    # Response text coverage.
    for r in conn.execute(
        """SELECT survey_year AS y, COUNT(*) AS n,
                  SUM(is_analyzable) AS pop FROM response GROUP BY survey_year"""
    ):
        pct = (r["pop"] / r["n"] * 100) if r["n"] else 0.0
        rows.append(("response_text", r["y"], r["n"], r["pop"], round(pct, 2),
                     1 if pct >= USABILITY_THRESHOLD else 0))

    db.executemany(
        conn,
        """INSERT OR REPLACE INTO field_coverage
             (field_name, survey_year, n_total, n_populated, pct_populated, is_usable)
           VALUES (?,?,?,?,?,?)""",
        rows,
    )


def _load_field_registry(conn: sqlite3.Connection) -> None:
    """Load the declared availability contract from settings.yaml."""
    reg = config.settings().get("field_availability", {})
    rows = [
        (name,
         1 if spec.get("available", False) else 0,
         1 if spec.get("exists_in_source", True) else 0,
         1 if spec.get("derived", False) else 0,
         normalize.clean_text(spec.get("note", "")))
        for name, spec in reg.items()
    ]
    db.executemany(
        conn,
        """INSERT OR REPLACE INTO field_registry
             (field_name, available, exists_in_source, is_derived, note)
           VALUES (?,?,?,?,?)""",
        rows,
    )


def _print_summary(s: dict) -> None:
    print("\n" + "=" * 68)
    print("PHASE 2 INGEST COMPLETE")
    print("=" * 68)
    print(f"  source rows      : {s['rows_in']:,}")
    print(f"  respondents      : {s['respondents']:,}")
    print(f"  responses        : {s['responses']:,}")
    print(f"  years            : {min(s['years'])}-{max(s['years'])} "
          f"({len(s['years'])} years)")
    print(f"  blank            : {s['blank']:,}")
    print(f"  non-answer       : {s['non_answer']:,}")
    print(f"  analyzable       : {s['analyzable']:,}")
    print(f"  database         : {s['db']}")
    if s["unmapped"]:
        print("\n  !! UNMAPPED VALUES (add these to config/normalization.yaml):")
        for field, vals in s["unmapped"].items():
            for v, n in sorted(vals.items(), key=lambda x: -x[1]):
                print(f"       {field}: {v!r} ({n})")
    else:
        print("\n  all categorical values mapped cleanly")
    print("=" * 68 + "\n")
