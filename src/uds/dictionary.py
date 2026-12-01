"""
Phase 1 - Data Dictionary generator.

Reads the live schema and config, so the dictionary describes what the
database actually contains rather than what someone remembered to write down.

Column descriptions are curated here (a schema cannot explain *why* a column
exists); structure, types and observed values come from the database.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from . import config, db
from .normalize import SENTINEL

# Curated descriptions. Anything not listed falls back to "—".
DESCRIPTIONS: dict[str, dict[str, str]] = {
    "survey": {
        "survey_id": "Stable key for the survey instrument.",
        "survey_name": "Human-readable survey name.",
        "year_min": "Earliest survey year present.",
        "year_max": "Latest survey year present.",
    },
    "question": {
        "question_id": "Stable key for one question within a survey.",
        "survey_id": "Parent survey.",
        "question_text": "Full question wording as presented to respondents.",
        "question_type": "`open_ended` for free-text questions.",
    },
    "respondent": {
        "respondent_id": "De-identified respondent key — the `Dummy ID` from "
                         "the source workbook, or a generated `G-…` ID when "
                         "the source has none. No direct identifiers exist "
                         "anywhere in this database.",
        "survey_year": "Survey year (2016–2026).",
        "id_is_generated": "1 = the source had no ID for this row, so a stable "
                           "one was generated from the row's content.",
        "college": "Normalized college name, reconciled across years.",
        "college_raw": "College exactly as it appeared in the source, kept "
                       "so every normalization decision is auditable.",
        "campus": "Normalized campus. Unavailable for 2016–2022.",
        "campus_raw": "Campus as supplied.",
        "major": "Major as supplied (whitespace-normalized only).",
        "degree": "Degree as supplied. All of 2016 is `Not Available`.",
        "program": "Program as supplied. 671 distinct values.",
        "gender": "`Male` / `Female` / `Not Reported` / `Not Available`. "
                  "Binary only — no non-binary category exists in the source. "
                  "All of 2017 is `Not Available`.",
        "race": "IPEDS race/ethnicity category, truncations repaired. "
                "98.3% missing in 2018. **Not a citizenship field.**",
        "student_level": "Detailed level, e.g. `Graduate (CPS)`.",
        "student_level_raw": "Level as supplied, including truncated forms.",
        "level_group": "Coarse roll-up — `Undergraduate` / `Graduate` / "
                       "`Law` / `Not Available`. Use this for undergrad vs "
                       "graduate comparisons. Unavailable for 2016 and 2017.",
        "age_at_graduation": "Approximate age. NULL where absent — present "
                             "only in 2017, 2019, 2023, 2026.",
    },
    "response": {
        "response_id": "Surrogate key for one answer to one question.",
        "respondent_id": "Who answered.",
        "survey_id": "Parent survey.",
        "question_id": "Which question.",
        "survey_year": "Denormalized for query convenience.",
        "dataset_id": "Which ingested file this came from (see `dataset`).",
        "source_row": "Row number in the source file (header = row 1), so any "
                      "answer can be found in the original export.",
        "raw_text": "**The verbatim exactly as supplied.** Never edited. "
                    "This is the evidence of record and what gets quoted. "
                    "NULL when blank. Read with automatic missing-value "
                    "detection off, so an answer like “None” is kept as typed.",
        "clean_text": "Whitespace- and unicode-normalized copy used for "
                      "pattern matching only.",
        "word_count": "Words in `clean_text`.",
        "char_count": "Characters in `clean_text`.",
        "is_blank": "1 = no text at all. Retained, not deleted.",
        "is_non_answer": "1 = text present but carries no content — “none”, "
                         "“n/a”, “idk”, punctuation only.",
        "is_analyzable": "1 = neither blank nor a non-answer. **Standard "
                         "denominator for theme percentages.**",
        "is_short": "1 = ≤3 words. ~24% of analyzable responses.",
        "is_detailed": "1 = ≥11 words (the corpus median).",
        "text_hash": "Case- and punctuation-insensitive fingerprint, for "
                     "duplicate detection only.",
        "dup_group_n": "How many responses share this exact text.",
        "is_dup_repeat": "1 = a later occurrence of text seen earlier. "
                         "**Flag only — duplicates are never deleted**, "
                         "because they are overwhelmingly different people "
                         "giving the same short answer.",
    },
    "theme": {
        "theme_code": "Stable machine key. Never change once data is labelled.",
        "label": "Display name.",
        "definition": "The coding rule a human reviewer applies.",
        "version": "Taxonomy version.",
    },
    "response_theme": {
        "response_id": "Which response.",
        "theme_code": "Which theme. **One response may have many themes.**",
        "presence": "`explicit` (stated outright) / `implicit` (strongly "
                    "implied) / `not_mentioned` (checked for, genuinely "
                    "absent) / `unclear` (ambiguous — needs a human). "
                    "Four-valued by design: a missing label is never read as "
                    "proof of absence.",
        "confidence": "0–1. Absence in a very short answer gets low "
                      "confidence, because “Yes” tells us little.",
        "evidence": "The exact span that triggered the label, with context, "
                    "so every claim traces to the respondent's own words.",
        "method": "`rules` / `llm` / `human`.",
        "model_version": "Classifier version. Part of the primary key, so a "
                         "new version lands alongside the old rather than "
                         "overwriting it.",
        "run_id": "Links to `pipeline_run` for full provenance.",
        "needs_review": "1 = routed to human review.",
        "reviewed_by": "Analyst who confirmed or overrode the label.",
        "reviewed_at": "When reviewed.",
    },
    "response_stance": {
        "response_id": "Which response.",
        "stance": "`yes` / `no` / `mixed` / `unclear` / `no_response` — does "
                  "the respondent perceive an advantage? **`unclear` is "
                  "never folded into `no`**, which would inflate the "
                  "no-advantage figure.",
        "confidence": "0–1. Highest for a leading “Yes”/“No”.",
        "evidence": "Triggering span.",
        "method": "Classifier family.",
        "model_version": "Classifier version.",
        "run_id": "Provenance link.",
        "needs_review": "1 = low confidence.",
    },
    "response_sentiment": {
        "response_id": "Which response.",
        "sentiment": "`positive` / `neutral` / `negative` / `mixed`. "
                     "**Independent of stance** — a flat “No” is a negative "
                     "judgment delivered in neutral tone.",
        "score": "+1 / 0 / −1 convenience encoding.",
        "confidence": "0–1. Lower when inferred from stance rather than "
                      "observed in the wording.",
        "evidence": "Triggering span.",
        "method": "Classifier family.",
        "model_version": "Includes the sentiment *definition* used, so labels "
                         "produced under different definitions are never "
                         "pooled.",
        "run_id": "Provenance link.",
        "needs_review": "1 = low confidence.",
    },
    "response_aspect_sentiment": {
        "response_id": "Which response.",
        "theme_code": "Which category the sentiment is about.",
        "sentiment": "`positive` / `neutral` / `negative` toward that category.",
        "method": "Method that produced it (e.g. `llm`).",
        "model_version": "Method version.",
        "run_id": "Provenance link.",
    },
    "coding_scheme": {
        "scheme_version": "Version of the coding scheme (categories + stance and sentiment values).",
        "status": "`approved` or `draft`. Computed: an approved scheme whose categories were edited afterwards reports `draft`.",
        "multi_label": "1 = a response may carry several categories (approved by UDS).",
        "approved_by": "Who approved it.",
        "approved_on": "Approval date.",
        "content_hash": "Fingerprint of codes, labels and definitions.",
        "status_reason": "Plain-English explanation of the status.",
        "recorded_at": "When this build recorded it.",
    },
    "dataset": {
        "dataset_id": "Key from the dataset config (`config/datasets/*.yaml`).",
        "survey_id": "Parent survey.",
        "source_file": "Path of the file that was ingested.",
        "source_sha256": "Fingerprint of the exact file, so a build can be "
                         "traced to its input.",
        "source_format": "`xlsx` or `csv`.",
        "config_path": "Dataset config used.",
        "is_synthetic": "1 only for made-up demo/test data. Cloud AI providers may receive response text only from synthetic datasets unless written approval is on file.",
        "column_mapping": "JSON: which source column fed each field.",
        "n_rows": "Data rows read (completely empty rows excluded).",
        "ingested_at": "UTC time of the build.",
        "validation_status": "`passed` / `passed_with_warnings`. A failed "
                             "validation never reaches the database.",
        "validation_report": "JSON validation report — counts, column names "
                             "and row numbers only, no response text.",
    },
    "pii_flag": {
        "response_id": "Response that may contain personal details.",
        "pii_type": "`email` / `url` / `ssn` / `phone` / `id_number` / "
                    "`social_handle` / `person_name`.",
        "n_matches": "How many matches of that type. The matched text itself "
                     "is never stored.",
    },
    "field_coverage": {
        "field_name": "Field being measured.",
        "survey_year": "Year measured.",
        "n_total": "Respondents that year.",
        "n_populated": "Present AND not `Not Available`.",
        "pct_populated": "Percentage populated.",
        "is_usable": "1 = at or above the 50% usability threshold.",
    },
    "field_registry": {
        "field_name": "Field name.",
        "available": "0 = the system must refuse to analyze this field.",
        "exists_in_source": "0 = the field does not exist at all "
                            "(e.g. citizenship).",
        "is_derived": "1 = produced by this project, not supplied by UDS.",
        "note": "Why, and what to do instead.",
    },
    "pipeline_run": {
        "run_id": "Run key.",
        "stage": "`ingest` or `classify`.",
        "started_at": "UTC start.",
        "finished_at": "UTC finish.",
        "method": "Method used.",
        "model_version": "Version produced.",
        "config_hash": "Fingerprint of the config files (including the dataset config), so you can "
                       "always tell whether two label sets were produced "
                       "under the same rules.",
        "source_file": "Input file.",
        "n_rows_in": "Rows read.",
        "n_rows_out": "Rows written.",
        "notes": "Free text.",
    },
}

TABLE_PURPOSE = {
    "survey": "One row per survey instrument. Lets a second survey be added "
              "without touching query code.",
    "question": "One row per question within a survey.",
    "respondent": "One row per respondent, carrying all demographics. "
                  "Normalized values sit beside the raw source strings.",
    "response": "One row per answer to one question. **Nothing is deleted** — "
                "blanks, non-answers and duplicates are retained and flagged.",
    "theme": "The theme taxonomy, loaded from `config/taxonomy.yaml`.",
    "response_theme": "**Many-to-many.** The heart of the model: one response "
                      "can carry several themes, each with a four-valued "
                      "presence judgment and its supporting evidence.",
    "response_stance": "One row per response — does this person perceive an "
                       "advantage?",
    "response_sentiment": "One row per response — evaluative polarity.",
    "field_coverage": "**Anti-hallucination.** Measured coverage per field "
                      "per year, consulted before answering.",
    "field_registry": "**Anti-hallucination.** Declared availability, "
                      "including fields that do not exist at all.",
    "pipeline_run": "Provenance for every ingest and classification run.",
    "response_aspect_sentiment": "Sentiment toward EACH category a response mentions (e.g. positive about co-op, negative about cost).",
    "coding_scheme": "The coding scheme version in force and whether UDS approved it.",
    "dataset": "One row per ingested file: source fingerprint, column mapping "
               "and validation result.",
    "pii_flag": "Responses that **may** contain personal details, by type "
                "only. Pattern-based; a review aid, not proof. The response "
                "text is never altered.",
}


def _rows(conn: sqlite3.Connection, table: str) -> list[dict]:
    return [dict(r) for r in conn.execute(f"PRAGMA table_info({table})")]


def generate(verbose: bool = True) -> str:
    cfg = config.settings()
    conn = db.connect()
    L: list[str] = []
    A = L.append

    A("# Phase 1 — Data Dictionary")
    A("")
    A(f"**Survey:** {cfg['project']['survey_name']} "
      f"({min(cfg['project']['years_expected'])}–"
      f"{max(cfg['project']['years_expected'])})  ")
    A(f"**Generated:** {date.today().isoformat()} "
      f"(regenerate with `python scripts/run_dictionary.py`)  ")
    A(f"**Database:** `{cfg['paths']['database']}`")
    A("")
    A("> Generated from the live schema, so it cannot drift from the "
      "database. Contains structure and category names only — no student "
      "verbatims.")
    A("")
    A("---")
    A("")

    # ---- source mapping ----
    A("## 1. Source → model mapping")
    A("")
    A("The source workbook has 12 columns in a single sheet. This is where "
      "each one goes.")
    A("")
    A("| Source column | Becomes | Treatment |")
    A("|---|---|---|")
    for src, tgt, how in [
        ("`Dummy ID`", "`respondent.respondent_id`",
         "De-identified key. Unique across all 23,286 rows."),
        ("`Do you feel Northeastern students…`",
         "`response.raw_text` / `clean_text`",
         "Verbatim preserved exactly; a normalized copy is used for matching."),
        ("`Year`", "`respondent.survey_year`", "Parsed to integer."),
        ("`CAMPUS_DESC`", "`respondent.campus` (+ `campus_raw`)",
         "Mapped to canonical campus. Ambiguous bare `CA` kept as its own "
         "honest label rather than guessed."),
        ("`COLLEGE_DESC`", "`respondent.college` (+ `college_raw`)",
         "16 raw spellings reconciled to 9 colleges."),
        ("`MAJOR_DESC`", "`respondent.major`", "Whitespace-normalized only."),
        ("`DEGREE_DESC`", "`respondent.degree`", "Whitespace-normalized only."),
        ("`GENDER_DESC`", "`respondent.gender`",
         "`Not Available` and `Not Reported` kept distinct — they mean "
         "different things."),
        ("`IPEDS_RACE_NAME`", "`respondent.race`",
         "Truncations repaired; code `99` treated as missing."),
        ("`PROGRAM_DESC`", "`respondent.program`", "Whitespace-normalized only."),
        ("`STUDENT_LEVEL_DESC`",
         "`respondent.student_level` + `level_group`",
         "Truncations repaired; rolled up to UG / Grad / Law."),
        ("`APPROX_AGE_AT_GRADUATION`", "`respondent.age_at_graduation`",
         "Integer or NULL. Only 4 of 11 years have it."),
    ]:
        A(f"| {src} | {tgt} | {how} |")
    A("")
    A("**Derived in this project, not present in the source:** all theme, "
      "stance and sentiment labels, every `is_*` response flag, and both "
      "coverage tables.")
    A("")

    # ---- conventions ----
    A("## 2. Conventions")
    A("")
    A(f"- **Missing data is the literal string `{SENTINEL}`**, never NULL and "
      "never blank, in every categorical field. Unavailable data stays "
      "countable and reportable instead of silently dropping out of a "
      "denominator. The one exception is `age_at_graduation`, which is "
      "numeric and uses NULL.")
    A("- **Nothing is deleted.** Blank responses, non-answers and duplicates "
      "are loaded and flagged, so the denominator behind any percentage is "
      "an explicit choice made at query time.")
    A("- **Raw values are kept beside normalized ones** (`*_raw` columns) so "
      "every normalization decision can be audited or reversed.")
    A("- **Every derived label carries provenance** — method, model version, "
      "run, and the evidence span it came from.")
    A("")

    # ---- tables ----
    A("## 3. Tables")
    A("")
    tables = [r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    order = ["survey", "dataset", "question", "respondent", "response", "pii_flag", "coding_scheme", "theme",
             "response_theme", "response_stance", "response_sentiment",
             "field_coverage", "field_registry", "pipeline_run"]
    tables = [t for t in order if t in tables] + \
             [t for t in tables if t not in order]

    for t in tables:
        n = db.scalar(conn, f"SELECT COUNT(*) FROM {t}")
        A(f"### `{t}`")
        A("")
        A(f"*{TABLE_PURPOSE.get(t, '—')}*")
        A("")
        A(f"**Rows:** {n:,}")
        A("")
        A("| Column | Type | Null | Key | Description |")
        A("|---|---|---|---|---|")
        for c in _rows(conn, t):
            key = "PK" if c["pk"] else ""
            nullable = "no" if c["notnull"] or c["pk"] else "yes"
            desc = DESCRIPTIONS.get(t, {}).get(c["name"], "—")
            A(f"| `{c['name']}` | {c['type'] or '—'} | {nullable} | {key} | "
              f"{desc} |")
        A("")

    # ---- views ----
    views = [r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='view' ORDER BY name")]
    if views:
        A("## 4. Views")
        A("")
        for v in views:
            A(f"### `{v}`")
            A("")
            A("The analysis-ready join used by most queries: response text, "
              "flags, respondent demographics, stance and sentiment in one "
              "row. Themes are **not** joined here, because doing so would "
              "multiply rows and silently break counts — join "
              "`response_theme` explicitly when you need it.")
            A("")

    # ---- controlled vocabularies ----
    A("## 5. Controlled vocabularies")
    A("")
    for title, sql in [
        ("Theme", "SELECT theme_code AS v, label AS l, definition AS d "
                  "FROM theme ORDER BY theme_code"),
    ]:
        A(f"### {title} codes")
        A("")
        A("| Code | Label | Definition |")
        A("|---|---|---|")
        for r in conn.execute(sql):
            A(f"| `{r['v']}` | {r['l']} | {(r['d'] or '')} |")
        A("")

    A("### Presence values (`response_theme.presence`)")
    A("")
    A("| Value | Meaning |")
    A("|---|---|")
    for v, m in [
        ("`explicit`", "Stated outright."),
        ("`implicit`", "Strongly implied."),
        ("`not_mentioned`", "Checked for and genuinely absent — **not** the "
                            "same as “never assessed”."),
        ("`unclear`", "Ambiguous; routed to human review."),
    ]:
        A(f"| {v} | {m} |")
    A("")

    A("### Stance values (`response_stance.stance`)")
    A("")
    A("| Value | Meaning |")
    A("|---|---|")
    for v, m in [
        ("`yes`", "Perceives an advantage."),
        ("`no`", "Perceives no advantage."),
        ("`mixed`", "Qualified — names an advantage and a reservation."),
        ("`unclear`", "Genuine uncertainty (“not sure”, “depends”). "
                      "**Never counted as `no`.**"),
        ("`no_response`", "Blank or non-answer."),
    ]:
        A(f"| {v} | {m} |")
    A("")

    A("### Category values observed")
    A("")
    for field in ("college", "level_group", "gender", "race"):
        vals = [r["v"] for r in conn.execute(
            f"SELECT DISTINCT {field} AS v FROM respondent ORDER BY 1")]
        A(f"**`{field}`** — {', '.join(f'`{v}`' for v in vals)}")
        A("")

    # ---- recipes ----
    A("## 6. Query recipes")
    A("")
    A("The denominator is the thing to get right. These are the correct "
      "forms.")
    A("")
    A("**Percentage of respondents mentioning a theme**")
    A("")
    A("```sql")
    A("SELECT ROUND(100.0 * COUNT(DISTINCT t.response_id)")
    A("            / (SELECT COUNT(*) FROM response WHERE is_analyzable = 1),")
    A("            1) AS pct")
    A("  FROM response_theme t")
    A("  JOIN response r ON r.response_id = t.response_id")
    A(" WHERE t.theme_code = 'co_op_experiential'")
    A("   AND t.presence IN ('explicit','implicit')")
    A("   AND r.is_analyzable = 1;")
    A("```")
    A("")
    A("**Advantage vs no advantage** — report `unclear` separately rather "
      "than folding it into either side.")
    A("")
    A("```sql")
    A("SELECT s.stance, COUNT(*) AS n,")
    A("       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct")
    A("  FROM response_stance s")
    A("  JOIN response r ON r.response_id = s.response_id")
    A(" WHERE r.is_analyzable = 1")
    A(" GROUP BY s.stance ORDER BY n DESC;")
    A("```")
    A("")
    A("**Undergraduate vs graduate** — note the year exclusion.")
    A("")
    A("```sql")
    A("SELECT p.level_group, COUNT(DISTINCT t.response_id) AS mentions")
    A("  FROM response_theme t")
    A("  JOIN response   r ON r.response_id  = t.response_id")
    A("  JOIN respondent p ON p.respondent_id = r.respondent_id")
    A(" WHERE t.theme_code = 'networking_connections'")
    A("   AND t.presence IN ('explicit','implicit')")
    A("   AND r.is_analyzable = 1")
    A("   AND p.level_group != 'Not Available'")
    A("   AND r.survey_year NOT IN (2016, 2017)   -- level unavailable")
    A(" GROUP BY p.level_group;")
    A("```")
    A("")
    A("**Check a field is usable before analyzing it**")
    A("")
    A("```sql")
    A("SELECT survey_year, pct_populated, is_usable")
    A("  FROM field_coverage WHERE field_name = 'campus'")
    A(" ORDER BY survey_year;")
    A("```")
    A("")

    conn.close()
    md = "\n".join(L)
    out = config.resolve(cfg["paths"]["reports_dir"]) / "02_data_dictionary.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    if verbose:
        print(f"Wrote {out}  ({len(md):,} chars)")
    return md
