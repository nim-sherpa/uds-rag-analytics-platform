"""
Phase 2 - ingestion and the analytical data model.

Flow:  dataset config -> read file -> validate -> load SQLite -> scan for
personal details -> record provenance.

  1. The dataset config (config/datasets/*.yaml) says which file to read and
     which column means what. No column header appears in this module.
  2. The file (Excel or CSV) is read as text with automatic "missing value"
     guessing switched OFF, so the respondent's exact words are kept
     (see sources.py for why this matters).
  3. Validation runs before anything is written. Errors stop the build with a
     report; warnings are recorded and the build continues.
  4. Rows are normalized and loaded. Nothing is dropped: blank responses,
     non-answers and duplicates are all loaded and FLAGGED, so the
     denominator behind any percentage is an explicit choice at query time.
  5. Each response is scanned for possible personal details; flags are
     stored by response ID and type only.
  6. A `dataset` row records the source file's SHA-256, the column mapping
     and the validation report, so every number can be traced to its input.

Field coverage is measured per field per year and stored, so the query
layer can refuse to answer questions the data cannot support.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections import Counter
from pathlib import Path

import pandas as pd

from . import config, dataset, db, normalize, pii, scheme, sources, validate
from .normalize import SENTINEL

# A field is treated as usable for a given year at or above this coverage.
USABILITY_THRESHOLD = 50.0

# Fields whose raw source value is stored beside the normalized one.
RAW_KEPT = ("college", "campus", "student_level")


class IngestValidationError(RuntimeError):
    """Validation found errors; nothing was written to the database."""

    def __init__(self, report: validate.ValidationReport, report_path: Path | None):
        self.report = report
        self.report_path = report_path
        super().__init__(
            f"Validation failed with {len(report.errors)} error(s); "
            f"the database was not changed. Report: {report_path}"
        )


# ---------------------------------------------------------------------------
# Stable generated IDs
# ---------------------------------------------------------------------------

def stable_row_id(dataset_id: str, row_values: list[str]) -> str:
    """
    ID for a row whose source has no respondent ID.

    Derived from the row's CONTENT (not its position), so re-running on the
    same file gives the same IDs even if rows are re-sorted. It changes only
    if the row's content changes. Identical rows get "-2", "-3", ... suffixes
    in file order (see _assign_ids).
    """
    h = hashlib.sha1("\x1f".join([dataset_id, *row_values]).encode("utf-8"))
    return "G-" + h.hexdigest()[:12]


def _assign_ids(df: pd.DataFrame, spec: dataset.DatasetSpec, id_col: str | None
                ) -> tuple[list[str], list[int]]:
    """Respondent ID per row, plus a 0/1 'was generated' flag per row."""
    ids: list[str] = []
    generated: list[int] = []
    seen: Counter[str] = Counter()
    id_pos = df.columns.get_loc(id_col) if id_col is not None else None
    for rec in df.itertuples(index=False, name=None):
        given = normalize.clean_text(rec[id_pos]) if id_pos is not None else ""
        if given:
            ids.append(given)
            generated.append(0)
            continue
        values = [normalize.clean_text(v) for v in rec]
        base = stable_row_id(spec.dataset_id, values)
        seen[base] += 1
        ids.append(base if seen[base] == 1 else f"{base}-{seen[base]}")
        generated.append(1)
    return ids, generated


# ---------------------------------------------------------------------------
# Read + validate (no database writes)
# ---------------------------------------------------------------------------

def prepare(dataset_config: str | Path | None = None
            ) -> tuple[dataset.DatasetSpec, pd.DataFrame, validate.ValidationReport]:
    """Load the config, read the file and validate it. Writes nothing."""
    spec = dataset.load_spec(dataset_config)
    df = sources.read_table(spec.source_path, spec.source_format,
                            spec.sheet, spec.encoding)
    df, skipped = validate.drop_empty_rows(df)
    report = validate.validate(df, spec, n_empty_skipped=len(skipped))
    return spec, df, report


def write_report(report: validate.ValidationReport) -> Path:
    """Save the report (Markdown + JSON) to the local reports folder."""
    # UDS_REPORTS_DIR lets demos/tests keep their reports out of data/.
    out_dir = Path(os.environ["UDS_REPORTS_DIR"]) if os.environ.get("UDS_REPORTS_DIR") \
        else config.resolve(config.settings()["paths"]["local_reports_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    md = out_dir / f"validation_{report.dataset_id}.md"
    md.write_text(report.to_markdown(), encoding="utf-8")
    (out_dir / f"validation_{report.dataset_id}.json").write_text(
        report.to_json(), encoding="utf-8")
    return md


def validate_only(dataset_config: str | Path | None = None) -> validate.ValidationReport:
    """Dry run: validate and save the report without touching the database."""
    _, _, report = prepare(dataset_config)
    write_report(report)
    return report


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def build(dataset_config: str | Path | None = None, verbose: bool = True) -> dict:
    """Run the full ingest. Returns a summary dict for the caller to print."""
    rules = config.settings()["response_rules"]

    spec, df, report = prepare(dataset_config)
    if not report.ok:
        raise IngestValidationError(report, write_report(report))

    cols = report.columns
    ids, id_generated = _assign_ids(df, spec, cols.response_id)

    conn = db.reset_database()
    run_id = db.start_run(
        conn, stage="ingest", method="deterministic",
        model_version="ingest-v2.0", source_file=str(spec.source_path),
        notes=f"Phase 2 build; dataset={spec.dataset_id}",
    )

    # --- reference tables ---------------------------------------------------
    years = [normalize.parse_year(v) for v in df[cols.survey_year]]
    years_present = sorted({y for y in years if y})
    conn.execute(
        "INSERT INTO survey (survey_id, survey_name, year_min, year_max) VALUES (?,?,?,?)",
        (spec.survey_id, spec.survey_name, min(years_present), max(years_present)),
    )
    for q in spec.questions:
        conn.execute(
            "INSERT INTO question (question_id, survey_id, question_text, question_type) "
            "VALUES (?,?,?,?)",
            (q.question_id, spec.survey_id, q.text, "open_ended"),
        )
    conn.execute(
        """INSERT INTO dataset (dataset_id, survey_id, source_file, source_sha256,
               source_format, config_path, is_synthetic, column_mapping, n_rows,
               ingested_at, validation_status, validation_report)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (spec.dataset_id, spec.survey_id, str(spec.source_path),
         sources.file_sha256(spec.source_path),
         sources.detect_format(spec.source_path, spec.source_format),
         str(spec.config_path), int(spec.synthetic), json.dumps(_mapping(report)), len(df),
         db.now_iso(), report.status, report.to_json()),
    )

    # --- theme taxonomy -----------------------------------------------------
    tax = config.taxonomy()
    db.executemany(
        conn,
        "INSERT OR REPLACE INTO theme (theme_code,label,definition,version) VALUES (?,?,?,?)",
        [(t["code"], t["label"], normalize.clean_text(t.get("definition", "")),
          tax.get("version", "1.0")) for t in tax["themes"]],
    )
    sch = scheme.status(tax)
    conn.execute(
        """INSERT OR REPLACE INTO coding_scheme (scheme_version, status,
               multi_label, approved_by, approved_on, content_hash,
               status_reason, recorded_at) VALUES (?,?,?,?,?,?,?,?)""",
        (sch.version, sch.status, int(sch.multi_label), sch.approved_by,
         sch.approved_on, sch.content_hash, sch.reason, db.now_iso()),
    )

    # --- respondents --------------------------------------------------------
    meta_specs = {m.field: m for m in spec.metadata}
    respondent_rows = []
    for i, rec in enumerate(df.to_dict("records")):
        vals: dict[str, object] = {}
        raws: dict[str, str | None] = {}
        for f in dataset.CANONICAL_METADATA:
            col = cols.metadata.get(f)
            v = rec[col] if col else ""
            how = meta_specs[f].normalize if f in meta_specs else "passthrough"
            if how == "mapped":
                vals[f], _ = normalize.map_field(v, f)
            elif how == "age":
                vals[f] = normalize.parse_age(v)
            else:
                vals[f] = normalize.passthrough_field(v)
            raws[f] = v if (col and str(v).strip() != "") else None
        respondent_rows.append((
            ids[i], years[i], id_generated[i],
            vals["college"], raws["college"],
            vals["campus"], raws["campus"],
            vals["major"], vals["degree"], vals["program"],
            vals["gender"], vals["race"],
            vals["student_level"], raws["student_level"],
            normalize.level_group(vals["student_level"]),
            vals["age_at_graduation"],
        ))
    db.executemany(
        conn,
        """INSERT INTO respondent
             (respondent_id, survey_year, id_is_generated, college, college_raw,
              campus, campus_raw, major, degree, program, gender, race,
              student_level, student_level_raw, level_group, age_at_graduation)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        respondent_rows,
    )

    # --- responses (one per respondent per question) ------------------------
    response_rows = []
    source_rows = [int(ix) + validate.FIRST_DATA_ROW for ix in df.index]
    for q in spec.questions:
        col = cols.questions[q.question_id]
        texts = list(df[col])
        hashes = [normalize.text_hash(v) if not normalize.is_missing(v) else None
                  for v in texts]
        hash_counts = Counter(h for h in hashes if h)
        seen: set[str] = set()

        for i, raw_text in enumerate(texts):
            cleaned = normalize.clean_text(raw_text)
            is_blank = 1 if cleaned == "" else 0
            non_answer = 1 if (not is_blank and normalize.is_non_answer(cleaned)) else 0
            wc = normalize.word_count(cleaned)
            analyzable = 1 if (not is_blank and not non_answer) else 0

            h = hashes[i]
            group_n = hash_counts.get(h, 1) if h else 1
            # The FIRST occurrence is not a repeat; later ones are flagged.
            is_repeat = 0
            if h and group_n > 1:
                is_repeat = 1 if h in seen else 0
                seen.add(h)

            response_rows.append((
                ids[i], spec.survey_id, q.question_id, years[i],
                spec.dataset_id, source_rows[i],
                # The verbatim EXACTLY as supplied, whenever there is one.
                str(raw_text) if cleaned != "" else None,
                cleaned or None,
                wc, len(cleaned),
                is_blank, non_answer, analyzable,
                1 if (analyzable and wc <= rules["short_max_words"]) else 0,
                1 if (analyzable and wc >= rules["detailed_min_words"]) else 0,
                h, group_n, is_repeat,
            ))
    db.executemany(
        conn,
        """INSERT INTO response
             (respondent_id, survey_id, question_id, survey_year, dataset_id,
              source_row, raw_text, clean_text, word_count, char_count, is_blank,
              is_non_answer, is_analyzable, is_short, is_detailed, text_hash,
              dup_group_n, is_dup_repeat)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        response_rows,
    )

    _build_field_coverage(conn)
    _load_field_registry(conn)

    # --- personal-details scan ----------------------------------------------
    pii_counts = _scan_pii(conn)
    if pii_counts["responses"]:
        by_type = ", ".join(f"{k} {v}" for k, v in sorted(pii_counts["by_type"].items()))
        report.add("warning", "possible_personal_details",
                   f"{pii_counts['responses']:,} response(s) may contain personal "
                   f"details ({by_type}). Flagged in table pii_flag by response "
                   "ID for review; the text itself is unchanged.",
                   pii_counts["responses"])
    if sum(id_generated):
        report.stats["generated respondent IDs"] = f"{sum(id_generated):,}"
    conn.execute(
        "UPDATE dataset SET validation_status=?, validation_report=? WHERE dataset_id=?",
        (report.status, report.to_json(), spec.dataset_id),
    )

    db.finish_run(conn, run_id, n_rows_in=len(df), n_rows_out=len(response_rows))
    report_path = write_report(report)

    summary = {
        "dataset_id": spec.dataset_id,
        "source": str(spec.source_path),
        "status": report.status,
        "rows_in": len(df),
        "respondents": len(respondent_rows),
        "responses": len(response_rows),
        "questions": [q.question_id for q in spec.questions],
        "years": years_present,
        "blank": sum(r[10] for r in response_rows),
        "non_answer": sum(r[11] for r in response_rows),
        "analyzable": sum(r[12] for r in response_rows),
        "generated_ids": sum(id_generated),
        "pii_responses": pii_counts["responses"],
        "pii_by_type": dict(pii_counts["by_type"]),
        "warnings": [f"{i.code}: {i.message}" for i in report.warnings],
        "report": str(report_path),
        "db": str(config.db_path()),
    }
    conn.close()

    if verbose:
        _print_summary(summary)
    return summary


def _mapping(report: validate.ValidationReport) -> dict:
    c = report.columns
    return {"response_id": c.response_id, "survey_year": c.survey_year,
            "questions": c.questions, "metadata": c.metadata}


def _scan_pii(conn: sqlite3.Connection) -> dict:
    """Flag responses that may contain personal details (type + count only)."""
    out = {"responses": 0, "by_type": Counter()}
    if not config.settings().get("pii", {}).get("enabled", True):
        return out
    rows = []
    for r in conn.execute(
        "SELECT response_id, raw_text FROM response WHERE raw_text IS NOT NULL"
    ):
        found = pii.scan(r["raw_text"])
        if found:
            out["responses"] += 1
            for kind, n in found.items():
                rows.append((r["response_id"], kind, n))
                out["by_type"][kind] += 1
    db.executemany(
        conn,
        "INSERT INTO pii_flag (response_id, pii_type, n_matches) VALUES (?,?,?)",
        rows,
    )
    return out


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
    print(f"PHASE 2 INGEST COMPLETE  [{s['status']}]")
    print("=" * 68)
    print(f"  dataset          : {s['dataset_id']}")
    print(f"  source rows      : {s['rows_in']:,}")
    print(f"  respondents      : {s['respondents']:,}")
    print(f"  responses        : {s['responses']:,}  "
          f"(questions: {', '.join(s['questions'])})")
    print(f"  years            : {min(s['years'])}-{max(s['years'])} "
          f"({len(s['years'])} years)")
    print(f"  blank            : {s['blank']:,}")
    print(f"  non-answer       : {s['non_answer']:,}")
    print(f"  analyzable       : {s['analyzable']:,}")
    print(f"  generated IDs    : {s['generated_ids']:,}")
    print(f"  possible PII     : {s['pii_responses']:,} responses {s['pii_by_type'] or ''}")
    print(f"  database         : {s['db']}")
    print(f"  validation report: {s['report']}")
    if s["warnings"]:
        print(f"\n  {len(s['warnings'])} warning(s):")
        for w in s["warnings"]:
            print(f"   - {w}")
    print("=" * 68 + "\n")
