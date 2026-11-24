"""
Pre-flight validation of a survey file against its dataset config.

Runs BEFORE anything is written to the database. Problems are sorted into:

  error   - the build stops. The file can't be loaded faithfully
            (required column missing, rows with no survey year, duplicate
            respondent IDs, ...).
  warning - the build continues, but someone should look (low coverage,
            unmapped category values, generated IDs, possible personal details).
  info    - context worth recording (unused columns, empty rows skipped).

The report contains counts, column names, row NUMBERS and metadata category
values. It never contains response text, so it is safe to show in the UI
and to keep alongside the build.
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict, dataclass, field

import pandas as pd

from . import config, normalize
from .dataset import DatasetSpec

MAX_ROWS_LISTED = 20
# Excel/CSV row number of DataFrame index 0 (row 1 is the header).
FIRST_DATA_ROW = 2


@dataclass
class Issue:
    level: str          # error | warning | info
    code: str           # stable machine key, e.g. "missing_column"
    message: str        # plain-English explanation
    count: int = 0
    rows: list[int] = field(default_factory=list)   # source row numbers (first 20)


@dataclass
class ResolvedColumns:
    """Which actual header each canonical field was matched to."""
    response_id: str | None
    survey_year: str | None
    questions: dict[str, str]           # question_id -> header
    metadata: dict[str, str]            # canonical field -> header


@dataclass
class ValidationReport:
    dataset_id: str
    source_file: str
    n_rows: int
    n_columns: int
    columns: ResolvedColumns
    issues: list[Issue] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    # -- helpers ------------------------------------------------------------
    def add(self, level, code, message, count=0, rows=None) -> None:
        self.issues.append(Issue(level, code, message, count,
                                 _row_numbers(rows if rows is not None else [])))

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "warning"]

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def status(self) -> str:
        if self.errors:
            return "failed"
        return "passed_with_warnings" if self.warnings else "passed"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status
        return d

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)

    def to_markdown(self) -> str:
        icon = {"error": "❌", "warning": "⚠️", "info": "ℹ️"}
        L = [
            f"# Validation report: {self.dataset_id}",
            "",
            f"- **Status:** {self.status}",
            f"- **Source:** `{self.source_file}`",
            f"- **Rows:** {self.n_rows:,} · **Columns:** {self.n_columns}",
            "",
            "## Column mapping",
            "",
            "| Field | Source column |",
            "|---|---|",
            f"| response_id | {self.columns.response_id or '(generated)'} |",
            f"| survey_year | {self.columns.survey_year or '(not found)'} |",
        ]
        for qid, col in self.columns.questions.items():
            L.append(f"| question `{qid}` | {_short(col)} |")
        for f_, col in self.columns.metadata.items():
            L.append(f"| {f_} | {col} |")
        L += ["", "## Issues", ""]
        if not self.issues:
            L.append("None.")
        for lvl in ("error", "warning", "info"):
            for i in (x for x in self.issues if x.level == lvl):
                rows = ""
                if i.rows:
                    more = "…" if i.count > len(i.rows) else ""
                    rows = f" (rows {', '.join(map(str, i.rows))}{more})"
                L.append(f"- {icon[lvl]} **{i.code}**: {i.message}{rows}")
        if self.stats:
            L += ["", "## Stats", "", "| Measure | Value |", "|---|---|"]
            for k, v in self.stats.items():
                L.append(f"| {k} | {v} |")
        L.append("")
        L.append("_Contains counts, column names and row numbers only. "
                 "No response text._")
        return "\n".join(L)


def _short(s: str, n: int = 60) -> str:
    s = normalize.clean_text(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _row_numbers(index_values) -> list[int]:
    return [int(i) + FIRST_DATA_ROW for i in list(index_values)[:MAX_ROWS_LISTED]]


def _resolve(report: ValidationReport, headers: list[str], ref, label: str,
             required: bool) -> str | None:
    """Match one column reference against the headers, recording problems."""
    if ref is None:
        return None
    hits = ref.matches(headers)
    if len(hits) == 1:
        return hits[0]
    if not hits:
        report.add("error" if required else "warning", "missing_column",
                   f"{label}: no {ref.describe()} in the file.")
    else:
        report.add("error", "ambiguous_column",
                   f"{label}: {ref.describe()} matches {len(hits)} columns "
                   f"({', '.join(_short(h, 40) for h in hits)}). Use an exact 'column'.")
    return None


def drop_empty_rows(df: pd.DataFrame) -> tuple[pd.DataFrame, list[int]]:
    """
    Remove rows where EVERY cell is empty (spreadsheet padding, not responses).

    A row with any content at all is kept, so no response is ever lost here.
    Returns the frame and the source row numbers that were skipped.
    """
    empty = df.apply(lambda col: col.str.strip() == "").all(axis=1)
    return df.loc[~empty], [int(i) + FIRST_DATA_ROW for i in df.index[empty]]


def validate(df: pd.DataFrame, spec: DatasetSpec, n_empty_skipped: int = 0) -> ValidationReport:
    """Check `df` (already read as strings) against `spec`."""
    vcfg = config.settings().get("validation", {})
    report = ValidationReport(
        dataset_id=spec.dataset_id,
        source_file=str(spec.source_path),
        n_rows=len(df),
        n_columns=len(df.columns),
        columns=ResolvedColumns(None, None, {}, {}),
    )
    headers = list(df.columns)

    if n_empty_skipped:
        report.add("info", "empty_rows_skipped",
                   f"{n_empty_skipped} completely empty row(s) ignored.",
                   n_empty_skipped)
    if len(df) == 0:
        report.add("error", "no_rows", "The file has no data rows.")
        return report

    # ---- resolve columns ---------------------------------------------------
    cols = report.columns
    cols.survey_year = _resolve(report, headers, spec.year_ref, "survey_year", required=True)
    if spec.id_ref is not None:
        cols.response_id = _resolve(report, headers, spec.id_ref, "response_id", required=False)
        if cols.response_id is None:
            report.issues[-1].message += " Stable IDs will be generated for every row."
    for q in spec.questions:
        col = _resolve(report, headers, q.ref, f"question {q.question_id}", required=True)
        if col:
            cols.questions[q.question_id] = col
    for m in spec.metadata:
        col = _resolve(report, headers, m.ref, f"metadata.{m.field}", required=False)
        if col:
            cols.metadata[m.field] = col
        elif report.issues and report.issues[-1].code == "missing_column":
            report.issues[-1].message += f" '{m.field}' will be 'Not Available' for every row."

    used = {c for c in [cols.response_id, cols.survey_year,
                        *cols.questions.values(), *cols.metadata.values()] if c}
    unused = [c for c in df.columns if c not in used]
    if unused:
        report.add("info", "unused_columns",
                   f"{len(unused)} column(s) not mapped and ignored: "
                   f"{', '.join(_short(c, 40) for c in unused)}.", len(unused))

    # ---- survey year -------------------------------------------------------
    if cols.survey_year:
        years = df[cols.survey_year].map(normalize.parse_year)
        bad = years.isna()
        if bad.any():
            pct = bad.mean() * 100
            report.add("error", "missing_year",
                       f"{int(bad.sum()):,} row(s) ({pct:.2f}%) have no parseable "
                       "4-digit year, so they can't be placed in a survey period. "
                       "Fix the year in the file, then rebuild.",
                       int(bad.sum()), df.index[bad])
        good = sorted({int(y) for y in years.dropna()})
        if good:
            report.stats["survey years"] = f"{good[0]}–{good[-1]} ({len(good)} distinct)"

    # ---- respondent IDs ----------------------------------------------------
    if cols.response_id:
        ids = df[cols.response_id].map(normalize.clean_text)
        empty = ids == ""
        if empty.any():
            report.add("warning", "generated_ids",
                       f"{int(empty.sum()):,} row(s) have no respondent ID; stable "
                       "IDs will be generated from row content.",
                       int(empty.sum()), df.index[empty])
        dup = ids[~empty].duplicated(keep=False)
        if dup.any():
            n_ids = ids[~empty][dup].nunique()
            report.add("error", "duplicate_ids",
                       f"{n_ids:,} respondent ID(s) appear on more than one row "
                       f"({int(dup.sum()):,} rows). Each row must be one respondent.",
                       int(dup.sum()), ids[~empty][dup].index)
    else:
        report.add("warning", "generated_ids",
                   "No respondent ID column: stable IDs will be generated from "
                   "row content for all rows.", len(df))

    # ---- response text -----------------------------------------------------
    for qid, col in cols.questions.items():
        text = df[col].map(normalize.clean_text)
        n_blank = int((text == "").sum())
        n_non = int(text[text != ""].map(normalize.is_non_answer).sum())
        report.stats[f"{qid}: blank"] = f"{n_blank:,}"
        report.stats[f"{qid}: non-answer"] = f"{n_non:,}"
        report.stats[f"{qid}: analyzable"] = f"{len(df) - n_blank - n_non:,}"
        if n_blank == len(df):
            report.add("error", "empty_question",
                       f"Question {qid}: every response is empty.")
        hashes = text[text != ""].map(normalize.text_hash)
        n_dup = int(hashes.duplicated().sum())
        report.stats[f"{qid}: repeated wording (flagged, kept)"] = f"{n_dup:,}"

    # ---- metadata coverage + unmapped values ---------------------------------
    warn_pct = float(vcfg.get("low_coverage_warn_pct", 50.0))
    for m in spec.metadata:
        col = cols.metadata.get(m.field)
        if not col:
            continue
        values = df[col]
        if m.normalize == "mapped":
            uniq = Counter(values)
            normed = {v: normalize.map_field(v, m.field)[0] for v in uniq}
            unmapped = {normalize.clean_text(v): n for v, n in uniq.items()
                        if normed[v] == normalize.SENTINEL and not normalize.is_missing(v)}
            if unmapped:
                listed = ", ".join(f"{v!r} ({n})" for v, n in
                                   sorted(unmapped.items(), key=lambda x: -x[1])[:10])
                report.add("warning", "unmapped_values",
                           f"{m.field}: {len(unmapped)} value(s) aren't in "
                           f"config/normalization.yaml and become 'Not Available': "
                           f"{listed}.", sum(unmapped.values()))
            populated = sum(n for v, n in uniq.items() if normed[v] != normalize.SENTINEL)
        elif m.normalize == "age":
            populated = int(values.map(normalize.parse_age).notna().sum())
        else:
            populated = int((~values.map(normalize.is_missing)).sum())
        pct = populated / len(df) * 100
        report.stats[f"{m.field}: populated"] = f"{pct:.1f}%"
        if pct < warn_pct:
            report.add("warning", "low_coverage",
                       f"{m.field} is populated for only {pct:.1f}% of rows "
                       "overall. Per-year coverage is measured at build time.")

    return report
