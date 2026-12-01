"""
Dataset configs: which file to read and which column means what.

A dataset config (config/datasets/*.yaml) is the ONLY place that knows a
survey export's column headers. The ingest code works on canonical names
(`survey_year`, `college`, ...), so a new survey export, or the same survey
with renamed headers, needs a new YAML file rather than a code change.

load_spec() checks the config itself (not the data) and reports every
problem at once, so a broken config fails before any file is opened.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from . import config, normalize

# Canonical metadata fields = columns of the `respondent` table.
CANONICAL_METADATA = (
    "college", "campus", "major", "degree", "program",
    "gender", "race", "student_level", "age_at_graduation",
)
NORMALIZERS = ("mapped", "passthrough", "age")
FORMATS = ("auto", "xlsx", "csv")


class DatasetConfigError(ValueError):
    """The dataset YAML itself is invalid (wrong keys, unknown fields, ...)."""


@dataclass(frozen=True)
class ColumnRef:
    """Points at one source column, by exact header or by header prefix."""

    column: str | None = None
    column_prefix: str | None = None

    def describe(self) -> str:
        if self.column is not None:
            return f"column {self.column!r}"
        return f"column starting with {self.column_prefix!r}"

    def matches(self, columns: Iterable[str]) -> list[str]:
        """
        All headers this reference matches.

        Comparison ignores case and collapses whitespace, because survey
        exports often carry double spaces or trailing blanks in headers.
        """
        cols = list(columns)
        if self.column is not None:
            want = normalize.clean_text(self.column).lower()
            return [c for c in cols if normalize.clean_text(c).lower() == want]
        want = normalize.clean_text(self.column_prefix).lower()
        return [c for c in cols if normalize.clean_text(c).lower().startswith(want)]


@dataclass(frozen=True)
class QuestionSpec:
    question_id: str
    ref: ColumnRef
    text: str


@dataclass(frozen=True)
class MetadataSpec:
    field: str          # canonical name, e.g. "college"
    ref: ColumnRef
    normalize: str      # mapped | passthrough | age


@dataclass(frozen=True)
class DatasetSpec:
    dataset_id: str
    survey_id: str
    survey_name: str
    source_path: Path
    source_format: str
    sheet: str | int | None
    encoding: str
    id_ref: ColumnRef | None
    year_ref: ColumnRef
    questions: tuple[QuestionSpec, ...]
    metadata: tuple[MetadataSpec, ...]
    config_path: Path
    synthetic: bool = False     # True only for made-up demo/test data
    raw: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)


def _ref(node: Any, where: str, problems: list[str]) -> ColumnRef | None:
    if not isinstance(node, dict):
        problems.append(f"{where}: expected a mapping with 'column' or 'column_prefix'")
        return None
    col, prefix = node.get("column"), node.get("column_prefix")
    if (col is None) == (prefix is None):
        problems.append(f"{where}: give exactly one of 'column' or 'column_prefix'")
        return None
    if not str(col if col is not None else prefix).strip():
        problems.append(f"{where}: column name is empty")
        return None
    return ColumnRef(
        column=str(col) if col is not None else None,
        column_prefix=str(prefix) if prefix is not None else None,
    )


def load_spec(path: str | Path | None = None) -> DatasetSpec:
    """Load and check a dataset config. Defaults to settings.active_dataset."""
    cfg_path = Path(path).resolve() if path else config.active_dataset_path()
    raw = config._load_yaml(cfg_path)
    problems: list[str] = []

    dataset_id = str(raw.get("dataset_id", "")).strip()
    if not dataset_id:
        problems.append("dataset_id is required")

    survey = raw.get("survey") or {}
    survey_id = str(survey.get("survey_id", "")).strip()
    if not survey_id:
        problems.append("survey.survey_id is required")
    survey_name = str(survey.get("survey_name", survey_id)).strip()

    source = raw.get("source") or {}
    src_path = str(source.get("path", "")).strip()
    if not src_path:
        problems.append("source.path is required")
    fmt = str(source.get("format", "auto")).lower()
    if fmt not in FORMATS:
        problems.append(f"source.format must be one of {FORMATS}, got {fmt!r}")

    cols = raw.get("columns") or {}
    id_ref = None
    if cols.get("response_id") is not None:
        id_ref = _ref(cols["response_id"], "columns.response_id", problems)
    year_ref = _ref(cols.get("survey_year"), "columns.survey_year", problems)

    questions: list[QuestionSpec] = []
    qnodes = raw.get("questions") or []
    if not qnodes:
        problems.append("questions: at least one open-ended question is required")
    seen_q: set[str] = set()
    for i, q in enumerate(qnodes):
        qid = str((q or {}).get("question_id", "")).strip()
        if not qid:
            problems.append(f"questions[{i}].question_id is required")
            continue
        if qid in seen_q:
            problems.append(f"questions[{i}]: duplicate question_id {qid!r}")
        seen_q.add(qid)
        ref = _ref(q, f"questions[{i}]", problems)
        text = normalize.clean_text(q.get("text", "")) or qid
        if ref:
            questions.append(QuestionSpec(qid, ref, text))

    norm_fields = config.normalization().get("fields", {})
    metadata: list[MetadataSpec] = []
    for name, node in (raw.get("metadata") or {}).items():
        where = f"metadata.{name}"
        if name not in CANONICAL_METADATA:
            problems.append(
                f"{where}: unknown field. Allowed: {', '.join(CANONICAL_METADATA)}"
            )
            continue
        how = str((node or {}).get("normalize", "passthrough"))
        if how not in NORMALIZERS:
            problems.append(f"{where}.normalize must be one of {NORMALIZERS}")
            continue
        if how == "mapped" and name not in norm_fields:
            problems.append(
                f"{where}: 'mapped' needs a map for {name!r} in config/normalization.yaml"
            )
            continue
        if how == "age" and name != "age_at_graduation":
            problems.append(f"{where}: 'age' only applies to age_at_graduation")
            continue
        ref = _ref(node, where, problems)
        if ref:
            metadata.append(MetadataSpec(name, ref, how))

    if problems:
        raise DatasetConfigError(
            f"Invalid dataset config {cfg_path}:\n  - " + "\n  - ".join(problems)
        )

    return DatasetSpec(
        dataset_id=dataset_id,
        survey_id=survey_id,
        survey_name=survey_name,
        source_path=config.resolve(src_path),
        source_format=fmt,
        sheet=source.get("sheet", 0),
        encoding=str(source.get("encoding", "utf-8-sig")),
        id_ref=id_ref,
        year_ref=year_ref,  # type: ignore[arg-type]  (checked above)
        questions=tuple(questions),
        metadata=tuple(metadata),
        config_path=cfg_path,
        synthetic=bool(raw.get("synthetic", False)),
        raw=raw,
    )
