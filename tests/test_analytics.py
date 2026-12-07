"""
Phase 4 analytics: availability guard, queries, statistics.

Most tests run on a small synthetic database built here, so the expected
numbers are known exactly. One class checks the real database against the
handoff figures and is skipped when that database isn't present.
"""

import copy
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402
from uds.analytics import frame as fr  # noqa: E402
from uds.analytics import guard, queries, stats  # noqa: E402

V = "test-v1"
YEARS = [2016, 2017, 2018]


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    patched = copy.deepcopy(config.settings())
    patched["analytics"]["label_version"] = V
    patched["analytics"]["min_cell_size"] = 5
    monkeypatch.setattr(config, "settings", lambda: patched)

    c = db.reset_database(tmp_path / "t.db")
    c.execute("INSERT INTO survey VALUES ('S','test',2016,2018)")
    c.execute("INSERT INTO question VALUES ('Q','S','Advantage?','open_ended')")
    for t in config.taxonomy()["themes"]:
        c.execute("INSERT INTO theme (theme_code, label) VALUES (?,?)", (t["code"], t["label"]))

    # Registry: gender exists; citizenship does not; campus exists but sparse.
    c.executemany("INSERT INTO field_registry VALUES (?,?,?,?,?)", [
        ("gender", 1, 1, 0, "Binary only."), ("student_level", 1, 1, 0, ""),
        ("campus", 0, 1, 0, "Recent years only."), ("program", 1, 1, 0, ""),
        ("college", 1, 1, 0, ""), ("citizenship", 0, 0, 0, "No such field.")])
    cov = []
    for y in YEARS:
        cov += [("gender", y, 1), ("level_group", y, int(y != 2016)), ("campus", y, int(y == 2018)),
                ("program", y, 1), ("college", y, 1)]
    c.executemany("INSERT INTO field_coverage VALUES (?,?,10,10,100,?)", cov)

    # 60 respondents: 20 per year. Men say "yes" + co-op; women say "no".
    rid = 0
    for y in YEARS:
        for i in range(20):
            rid += 1
            male = i < 12
            level = "Not Available" if y == 2016 else ("Undergraduate" if i % 2 else "Graduate")
            c.execute("INSERT INTO respondent (respondent_id, survey_year, college, program, "
                      "gender, level_group, campus) VALUES (?,?,?,?,?,?,?)",
                      (f"R{rid}", y, "College of Engineering", "BSME Mechanical Engineering",
                       "Male" if male else "Female", level,
                       "Boston" if y == 2018 else "Not Available"))
            short = int(i < 5)
            c.execute("INSERT INTO response (response_id, respondent_id, survey_id, question_id, "
                      "survey_year, raw_text, clean_text, word_count, is_analyzable, is_short, "
                      "is_detailed) VALUES (?,?,'S','Q',?,?,?,?,1,?,?)",
                      (rid, f"R{rid}", y, "x", "x", 2 if short else 15, short, 1 - short))
            st, se = ("yes", "positive") if male else ("no", "negative")
            c.execute("INSERT INTO response_stance (response_id, stance, method, model_version) "
                      "VALUES (?,?,?,?)", (rid, st, "test", V))
            c.execute("INSERT INTO response_sentiment (response_id, sentiment, method, model_version) "
                      "VALUES (?,?,?,?)", (rid, se, "test", V))
            # A second label version that must NOT be counted.
            c.execute("INSERT INTO response_stance (response_id, stance, method, model_version) "
                      "VALUES (?,?,?,?)", (rid, "unclear", "other", "other-v"))
            if male:
                c.execute("INSERT INTO response_theme (response_id, theme_code, presence, method, "
                          "model_version) VALUES (?,?,?,?,?)",
                          (rid, "co_op_experiential", "explicit", "test", V))
    # One non-answer that must be excluded from every denominator.
    c.execute("INSERT INTO respondent (respondent_id, survey_year) VALUES ('R999', 2018)")
    c.execute("INSERT INTO response (response_id, respondent_id, survey_id, question_id, "
              "survey_year, raw_text, is_analyzable, is_non_answer) "
              "VALUES (999,'R999','S','Q',2018,'n/a',0,1)")
    c.commit()
    fr.theme_labels.cache_clear()
    return c


class TestGuard:
    def test_missing_field_is_refused_without_a_stand_in(self, conn):
        a = guard.check(conn, "citizenship")
        assert a.status == "unavailable" and "stand-in" in a.reason

    def test_unknown_field_is_refused(self, conn):
        assert guard.check(conn, "gpa").status == "unavailable"

    def test_years_outside_the_survey_are_refused(self, conn):
        assert guard.check(conn, "gender", [2015]).status == "unavailable"

    def test_partial_coverage_drops_years(self, conn):
        a = guard.check(conn, "ug_vs_grad")            # alias
        assert a.status == "partial" and a.years == [2017, 2018] and a.excluded_years == [2016]

    def test_field_unusable_in_every_requested_year(self, conn):
        a = guard.check(conn, "campus", [2016, 2017])
        assert a.status == "unavailable" and "2018" in a.reason

    def test_usable(self, conn):
        assert guard.check(conn, "gender").status == "usable"

    def test_years_text(self):
        assert guard._years_text([2016, 2017, 2018, 2021]) == "2016-2018 and 2021"


class TestResponseView:
    def test_view_has_one_row_per_response_with_the_active_labels(self, conn):
        db.sync_active_label(conn)
        n, ids = conn.execute("SELECT COUNT(*), COUNT(DISTINCT response_id) "
                              "FROM v_response_full").fetchone()
        assert n == ids == 61                          # a second label version is stored
        assert {r[0] for r in conn.execute(
            "SELECT stance FROM v_response_full WHERE is_analyzable = 1")} == {"yes", "no"}


class TestQueries:
    def test_only_one_label_version_is_counted(self, conn):
        r = queries.distribution(conn, "stance")
        t = r.table.set_index("stance")
        assert r.base_n == 60                              # non-answer excluded
        assert t.loc["yes", "n"] == 36 and t.loc["no", "n"] == 24
        assert t.loc["unclear", "n"] == 0                  # other-v not mixed in
        assert t.loc["yes", "pct"] == 60.0

    def test_theme_share_and_interval(self, conn):
        r = queries.theme_share(conn, themes=["co_op_experiential"])
        row = r.table.iloc[0]
        assert (row.n, row.base, row.pct) == (36, 60, 60.0)
        assert row.ci_low < 60 < row.ci_high
        assert any("100%" in c for c in r.caveats)

    def test_comparison_drops_unrecorded_years_and_says_so(self, conn):
        r = queries.theme_share(conn, themes=["co_op_experiential"], by="level_group")
        assert r.years == [2017, 2018]
        assert any("2016" in c for c in r.caveats)
        assert set(r.table["level_group"]) == {"Graduate", "Undergraduate"}

    def test_gender_difference_is_significant_and_large(self, conn):
        r = queries.distribution(conn, "stance", by="gender")
        t = r.tests[0]
        assert t["significant"] and t["effect"] == "large"
        assert any("Male/Female" in c for c in r.caveats)

    def test_refusal_passes_through(self, conn):
        r = queries.distribution(conn, "stance", by="citizenship")
        assert r.status == "unavailable" and not r.ok

    def test_unknown_filter_value_lists_real_values(self, conn):
        r = queries.theme_share(conn, filters={"college": "Khoury"})
        assert r.status == "empty" and "College of Engineering" in r.reason

    def test_filter_is_case_insensitive(self, conn):
        r = queries.distribution(conn, "stance", filters={"gender": "female"})
        assert r.base_n == 24

    def test_small_groups_are_hidden(self, conn):
        config.settings()["analytics"]["min_cell_size"] = 30       # men 36, women 24
        r = queries.distribution(conn, "stance", by="gender")
        assert set(r.table["gender"]) == {"Male"} and not r.tests
        assert any("Female (n=24)" in c for c in r.caveats)
        assert any("no comparison" in c for c in r.caveats)

    def test_trend(self, conn):
        r = queries.trend(conn, "stance", "yes")
        assert list(r.table["survey_year"]) == YEARS
        assert all(r.table["pct"] == 60.0)
        assert r.tests[0]["direction"] in ("up", "down", "flat")

    def test_trend_rejects_unknown_value(self, conn):
        assert queries.trend(conn, "theme", "made_up").status == "unavailable"

    def test_response_length(self, conn):
        r = queries.response_length(conn)
        t = r.table.set_index("length")
        assert t.loc["very short (3 words or fewer)", "n"] == 15
        assert t.loc["detailed (11+ words)", "n"] == 45

    def test_category_sentiment_unavailable_without_aspect_labels(self, conn):
        r = queries.category_sentiment(conn)
        assert r.status == "unavailable" and "per-category" in r.reason

    def test_result_serializes(self, conn):
        d = queries.theme_share(conn).to_dict()
        assert isinstance(d["table"], list) and d["status"] == "ok"


class TestStats:
    def test_wilson_known_value(self):
        lo, hi = stats.wilson(50, 100)
        assert round(lo, 1) == 40.4 and round(hi, 1) == 59.6

    def test_wilson_empty(self):
        assert all(math.isnan(x) for x in stats.wilson(0, 0))

    def test_holm(self):
        assert stats.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])

    def test_effect_size_labels(self):
        assert [stats.effect_size(v) for v in (0.05, 0.2, 0.4, 0.6)] == \
            ["negligible", "small", "medium", "large"]

    def test_trend_detects_a_rise(self):
        t = stats.trend_test([10, 30, 50, 70], [100] * 4, [1, 2, 3, 4])
        assert t["direction"] == "up" and t["p_value"] < 0.001


REAL_DB = config.db_path()


@pytest.mark.skipif(not REAL_DB.exists(), reason="real database not built on this machine")
class TestRealDatabase:
    """Counts must match docs/00_PROJECT_STATE.md section 3 (rules labels)."""

    @pytest.fixture(scope="class")
    def real(self):
        # The handoff figures are for the rules labels, so load those
        # explicitly, whatever analytics.label_version is set to.
        c = db.connect(REAL_DB)
        return c, fr.load(c, "rules-v1.0-sent_evaluative")

    def test_corpus(self, real):
        c, df = real
        o = queries.overview(c, df=df)
        assert (o["responses"], o["analyzable"], o["non_answers"]) == (23286, 23218, 68)

    def test_stance_counts(self, real):
        c, df = real
        t = queries.distribution(c, "stance", df=df).table.set_index("stance")["n"]
        assert dict(t) == {"yes": 17004, "no": 2869, "mixed": 944, "unclear": 2401}

    def test_length_mix(self, real):
        c, df = real
        t = queries.response_length(c, df=df).table.set_index("length")["pct"]
        assert list(t) == [24.2, 23.4, 52.3]

    def test_active_labels_cover_almost_every_answer(self, real):
        c, _ = real
        df = fr.load(c)                                   # analytics.label_version
        a = df[df["is_analyzable"] == 1]
        assert a["labelled"].mean() > 0.99

    def test_citizenship_refused(self, real):
        c, df = real
        assert queries.distribution(c, "stance", by="citizenship", df=df).status == "unavailable"
