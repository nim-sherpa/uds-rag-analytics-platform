"""
Tests for Phase 2 ingestion hardening: dataset configs, file reading,
validation, generated IDs, the personal-details scan and an end-to-end
build from a synthetic CSV.

All data here is synthetic and made up for the tests. No survey responses.
"""

from __future__ import annotations

import copy
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, dataset, ingest, pii, sources, validate  # noqa: E402
from uds.dataset import ColumnRef, DatasetConfigError  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def write_yaml(path: Path, data: dict) -> Path:
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def base_config(source: Path, **overrides) -> dict:
    cfg = {
        "dataset_id": "synthetic_test",
        "survey": {"survey_id": "SYN", "survey_name": "Synthetic survey"},
        "source": {"path": str(source), "format": "auto"},
        "columns": {
            "response_id": {"column": "Resp ID"},
            "survey_year": {"column": "Survey Period"},
        },
        "questions": [{
            "question_id": "Q1",
            "column_prefix": "Any advantages",
            "text": "Any advantages? Please explain.",
        }],
        "metadata": {
            "college": {"column": "School", "normalize": "mapped"},
            "gender": {"column": "Sex", "normalize": "mapped"},
            "program": {"column": "Prog", "normalize": "passthrough"},
        },
    }
    cfg.update(overrides)
    return cfg


SYNTHETIC_ROWS = [
    # Resp ID, Survey Period, question text, School, Sex, Prog
    ("A1", "2021", "Yes, co-op gave me real experience", "College of Engineering", "Female", "BS Eng"),
    ("A2", "2021-05-14", "None", "College of Science", "Male", "BS Bio"),
    ("A3", "Spring 2022", "NA", "College of Wizardry", "", ""),
    ("", "2022", "No", "College of Science", "Female", "BS Bio"),
    ("", "2022", "No", "College of Science", "Female", "BS Bio"),  # identical row
    ("A6", "2023", "", "School of Law", "Not Reported", "JD"),
    ("A7", "2023", "Email me at someone@example.com", "School of Law", "Male", "JD"),
]
HEADERS = ["Resp ID", "Survey Period",
           "Any advantages over   peers?  Please explain.",  # irregular spacing
           "School", "Sex", "Prog"]


def synthetic_csv(tmp_path: Path, rows=SYNTHETIC_ROWS, headers=HEADERS) -> Path:
    p = tmp_path / "synthetic.csv"
    pd.DataFrame(rows, columns=headers).to_csv(p, index=False)
    return p


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    """Point the database and reports at tmp_path so tests never touch real data."""
    real = config.settings()
    patched = copy.deepcopy(real)
    patched["paths"]["database"] = str(tmp_path / "test.db")
    patched["paths"]["local_reports_dir"] = str(tmp_path / "reports")
    monkeypatch.setattr(config, "settings", lambda: patched)
    return tmp_path


# ---------------------------------------------------------------------------
# Reading files
# ---------------------------------------------------------------------------

class TestReading:
    def test_csv_keeps_text_that_pandas_would_call_missing(self, tmp_path):
        # Regression: pandas' default NA detection turned the answer "None"
        # into an empty cell, so 45 real responses were counted as blank.
        df = sources.read_table(synthetic_csv(tmp_path))
        col = HEADERS[2]
        assert list(df[col])[1] == "None"
        assert list(df[col])[2] == "NA"
        assert list(df[col])[5] == ""          # truly empty stays empty

    def test_excel_empty_cells_are_empty_strings_not_the_word_none(self, tmp_path):
        p = tmp_path / "s.xlsx"
        pd.DataFrame({"a": ["x", None, "None"], "b": ["1", "2", None]}).to_excel(p, index=False)
        df = sources.read_table(p)
        assert list(df["a"]) == ["x", "", "None"]
        assert list(df["b"]) == ["1", "2", ""]

    def test_unsupported_extension_is_a_clear_error(self, tmp_path):
        p = tmp_path / "s.txt"
        p.write_text("a,b\n1,2\n")
        with pytest.raises(sources.SourceFileError, match="Supported"):
            sources.read_table(p)

    def test_missing_file_is_a_clear_error(self, tmp_path):
        with pytest.raises(sources.SourceFileError, match="not found"):
            sources.read_table(tmp_path / "nope.csv")

    def test_wrong_encoding_suggests_a_fix(self, tmp_path):
        p = tmp_path / "s.csv"
        p.write_bytes("a\ncaf\xe9\n".encode("latin-1"))
        with pytest.raises(sources.SourceFileError, match="cp1252"):
            sources.read_table(p, encoding="utf-8")
        df = sources.read_table(p, encoding="cp1252")
        assert list(df["a"]) == ["café"]


# ---------------------------------------------------------------------------
# Dataset configs
# ---------------------------------------------------------------------------

class TestDatasetConfig:
    def test_active_pgds_config_loads(self):
        spec = dataset.load_spec()
        assert spec.dataset_id == "pgds_2016_2026"
        assert [q.question_id for q in spec.questions] == ["Q_ADVANTAGE"]
        assert {m.field for m in spec.metadata} == set(dataset.CANONICAL_METADATA)

    def test_all_problems_reported_at_once(self, tmp_path):
        bad = base_config(tmp_path / "x.csv")
        bad["metadata"] = {
            "shoe_size": {"column": "Shoes"},                          # unknown field
            "college": {"column": "A", "column_prefix": "B"},          # both given
            "program": {"column": "P", "normalize": "mapped"},         # no map exists
        }
        bad["questions"] = []
        with pytest.raises(DatasetConfigError) as exc:
            dataset.load_spec(write_yaml(tmp_path / "c.yaml", bad))
        msg = str(exc.value)
        for expected in ("shoe_size", "exactly one of", "program", "at least one"):
            assert expected in msg

    def test_column_ref_ignores_case_and_spacing(self):
        headers = ["Any advantages over   peers?  Please explain.", "YEAR "]
        assert ColumnRef(column="year").matches(headers) == ["YEAR "]
        assert ColumnRef(column_prefix="any ADVANTAGES over peers").matches(headers) == [headers[0]]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def run_validate(tmp_path, rows=SYNTHETIC_ROWS, headers=HEADERS, **cfg_overrides):
    src = synthetic_csv(tmp_path, rows, headers)
    spec = dataset.load_spec(write_yaml(tmp_path / "c.yaml", base_config(src, **cfg_overrides)))
    df, skipped = validate.drop_empty_rows(sources.read_table(src))
    return validate.validate(df, spec, n_empty_skipped=len(skipped))


def codes(report, level=None):
    return {i.code for i in report.issues if level is None or i.level == level}


class TestValidation:
    def test_synthetic_file_passes_with_expected_warnings(self, tmp_path):
        r = run_validate(tmp_path)
        assert r.ok
        assert {"generated_ids", "unmapped_values"} <= codes(r, "warning")
        unmapped = next(i for i in r.issues if i.code == "unmapped_values")
        assert "College of Wizardry" in unmapped.message

    def test_missing_required_column_is_an_error(self, tmp_path):
        headers = HEADERS.copy()
        headers[1] = "When"
        r = run_validate(tmp_path, headers=headers)
        assert not r.ok
        assert "missing_column" in codes(r, "error")

    def test_missing_metadata_column_is_only_a_warning(self, tmp_path):
        headers = HEADERS.copy()
        headers[4] = "Gender identity"
        r = run_validate(tmp_path, headers=headers)
        assert r.ok
        msg = next(i.message for i in r.issues if i.code == "missing_column")
        assert "Not Available" in msg

    def test_ambiguous_prefix_is_an_error(self, tmp_path):
        headers = HEADERS.copy()
        headers[5] = "Any advantages (second copy)"
        r = run_validate(tmp_path, headers=headers)
        assert "ambiguous_column" in codes(r, "error")

    def test_rows_without_a_year_stop_the_build_with_row_numbers(self, tmp_path):
        rows = list(SYNTHETIC_ROWS)
        rows[2] = ("A3", "unknown", "Yes", "School of Law", "Male", "JD")
        r = run_validate(tmp_path, rows=rows)
        issue = next(i for i in r.issues if i.code == "missing_year")
        assert issue.level == "error"
        assert issue.rows == [4]        # header is row 1, so index 2 -> row 4

    def test_duplicate_ids_are_an_error(self, tmp_path):
        rows = list(SYNTHETIC_ROWS)
        rows[1] = ("A1",) + rows[1][1:]
        r = run_validate(tmp_path, rows=rows)
        assert "duplicate_ids" in codes(r, "error")

    def test_fully_empty_rows_are_skipped_not_loaded(self, tmp_path):
        rows = list(SYNTHETIC_ROWS) + [("", "", "", "", "", "")]
        r = run_validate(tmp_path, rows=rows)
        assert r.n_rows == len(SYNTHETIC_ROWS)
        assert "empty_rows_skipped" in codes(r, "info")

    def test_report_never_contains_response_text(self, tmp_path):
        r = run_validate(tmp_path)
        text = r.to_markdown() + r.to_json()
        for row in SYNTHETIC_ROWS:
            if len(row[2]) > 4:
                assert row[2] not in text


# ---------------------------------------------------------------------------
# Generated IDs
# ---------------------------------------------------------------------------

class TestGeneratedIds:
    def test_same_content_same_id(self):
        a = ingest.stable_row_id("ds", ["2022", "No", "Science"])
        b = ingest.stable_row_id("ds", ["2022", "No", "Science"])
        c = ingest.stable_row_id("ds", ["2022", "Yes", "Science"])
        assert a == b != c
        assert a.startswith("G-")

    def test_identical_rows_get_distinct_ids_and_order_does_not_matter(self, tmp_path):
        spec = dataset.load_spec(write_yaml(tmp_path / "c.yaml",
                                            base_config(synthetic_csv(tmp_path))))
        df = sources.read_table(spec.source_path)
        ids, gen = ingest._assign_ids(df, spec, "Resp ID")
        assert gen == [0, 0, 0, 1, 1, 0, 0]
        assert ids[3] != ids[4] and ids[4] == ids[3] + "-2"
        # Re-sorting the file must not change the ID of a non-duplicate row.
        shuffled = df.iloc[::-1].reset_index(drop=True)
        ids2, _ = ingest._assign_ids(shuffled, spec, "Resp ID")
        assert set(ids2) == set(ids)


# ---------------------------------------------------------------------------
# Personal-details scan
# ---------------------------------------------------------------------------

class TestPII:
    @pytest.mark.parametrize("text,kind", [
        ("reach me at jane.doe@example.com", "email"),
        ("call 617-555-0123 anytime", "phone"),
        ("my NUID is 001234567", "id_number"),
        ("follow @husky_grad on twitter", "social_handle"),
        ("Professor Smith changed my life", "person_name"),
        ("Dr. Lee was a great mentor", "person_name"),
        ("see www.example.com", "url"),
    ])
    def test_detects(self, text, kind):
        assert pii.scan(text)[kind] == 1

    @pytest.mark.parametrize("text", [
        "co-op in 2019 and 2020 gave me 18 months of experience",
        "my professor of engineering was helpful",
        "I loved my professor. They were always available",
        "Yes, 100% - Northeastern's co-op program",
        "worked 40 hours a week at a startup",
    ])
    def test_no_false_positives_on_ordinary_answers(self, text):
        assert not pii.scan(text)

    def test_email_is_not_also_counted_as_a_handle(self):
        assert pii.scan("a@b.com") == {"email": 1}

    def test_scrub_replaces_and_leaves_the_rest(self):
        out = pii.scrub("Professor Smith: email jane@example.com, co-op was great")
        assert out == "[NAME]: email [EMAIL], co-op was great"


# ---------------------------------------------------------------------------
# End-to-end build (isolated database)
# ---------------------------------------------------------------------------

class TestBuild:
    def _build(self, tmp_path):
        cfg = write_yaml(tmp_path / "c.yaml", base_config(synthetic_csv(tmp_path)))
        summary = ingest.build(cfg, verbose=False)
        return summary, sqlite3.connect(tmp_path / "test.db")

    def test_build_from_csv_with_different_headers(self, isolated):
        s, conn = self._build(isolated)
        assert s["responses"] == len(SYNTHETIC_ROWS)
        assert s["blank"] == 1 and s["generated_ids"] == 2
        # "None" and "NA" are kept as typed and flagged as non-answers.
        rows = dict(conn.execute(
            "SELECT raw_text, is_non_answer FROM response WHERE raw_text IN ('None','NA')"))
        assert rows == {"None": 1, "NA": 1}
        # Unmapped college and blank gender become the sentinel.
        colleges = {r[0] for r in conn.execute("SELECT college FROM respondent")}
        assert "Not Available" in colleges and "College of Wizardry" not in colleges
        # Source row numbers are recorded for traceability.
        assert [r[0] for r in conn.execute(
            "SELECT source_row FROM response ORDER BY response_id")] == list(range(2, 9))

    def test_provenance_and_pii_flags_recorded(self, isolated):
        _, conn = self._build(isolated)
        sha, status = conn.execute(
            "SELECT source_sha256, validation_status FROM dataset").fetchone()
        assert len(sha) == 64 and status == "passed_with_warnings"
        assert conn.execute("SELECT pii_type, n_matches FROM pii_flag").fetchall() == [("email", 1)]
        # The response text itself is not altered by the scan.
        assert conn.execute(
            "SELECT COUNT(*) FROM response WHERE raw_text LIKE '%@example.com%'").fetchone()[0] == 1

    def test_rebuild_gives_identical_ids(self, isolated):
        _, c1 = self._build(isolated)
        first = c1.execute("SELECT respondent_id FROM respondent ORDER BY 1").fetchall()
        c1.close()
        _, c2 = self._build(isolated)
        assert c2.execute("SELECT respondent_id FROM respondent ORDER BY 1").fetchall() == first

    def test_failed_validation_leaves_existing_database_untouched(self, isolated):
        _, conn = self._build(isolated)
        conn.close()
        bad_rows = [("A1", "no year", "Yes", "School of Law", "Male", "JD")]
        src = synthetic_csv(isolated, rows=bad_rows)
        cfg = write_yaml(isolated / "bad.yaml", base_config(src))
        with pytest.raises(ingest.IngestValidationError) as exc:
            ingest.build(cfg, verbose=False)
        assert exc.value.report_path.exists()
        conn = sqlite3.connect(isolated / "test.db")
        assert conn.execute("SELECT COUNT(*) FROM response").fetchone()[0] == len(SYNTHETIC_ROWS)
