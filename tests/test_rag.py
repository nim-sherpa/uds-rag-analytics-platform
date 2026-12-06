"""
Phase 5 retrieval: keyword index, hybrid search, relevance floor, year
spread, filters, refusals, category quotes, reference documents, metrics.

Offline: a fake embedding model (word-bag vectors) and a small synthetic
database, so the expected results are known and nothing is downloaded.
"""

import copy
import hashlib
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402
from uds.analytics import frame as fr  # noqa: E402
from uds.analytics import queries  # noqa: E402
from uds.rag import documents, evaluate, fts  # noqa: E402
from uds.rag import retrieve as R  # noqa: E402
from uds.semantic import embed  # noqa: E402

V = "test-v1"
DIM = 512
YEARS = [2016, 2017, 2018]

# Three kinds of answer. Each base text is reused with a numeric suffix so
# texts differ; the first 6 of each kind are exact duplicates (3 texts x 2).
KINDS = {
    "nuworks": ["nuworks portal helped me find my co-op job listings",
                "the nuworks site and career services found my job",
                "nuworks postings led to interviews and my job"],
    "toronto": ["the toronto campus gave me canadian job contacts",
                "studying in toronto helped me work in canada",
                "toronto location and canadian employers were great"],
    "general": ["my professors were helpful and classes were good",
                "the classes and professors prepared me well overall",
                "good professors and solid classes in my program"],
}


class FakeModel:
    def encode(self, texts, **_):
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in re.findall(r"[a-z0-9-]+", t.lower()):
                out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1
        out /= np.linalg.norm(out, axis=1, keepdims=True) + 1e-9
        return out


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    patched = copy.deepcopy(config.settings())
    patched["analytics"]["label_version"] = V
    patched["analytics"]["min_cell_size"] = 5
    patched["rag"].update({"min_similarity": 0.45, "keyword_min_similarity": 0.1,
                           "keyword_min_weight": 0.4, "max_per_year": 2, "k": 6,
                           "quote_min_words": 3})
    monkeypatch.setattr(config, "settings", lambda: patched)
    monkeypatch.setenv("UDS_VECTORS_DIR", str(tmp_path / "vectors"))
    monkeypatch.setattr(embed, "load_model", lambda name=None: FakeModel())

    c = db.reset_database(tmp_path / "t.db")
    c.execute("INSERT INTO survey VALUES ('S','test',2016,2018)")
    c.execute("INSERT INTO question VALUES ('Q','S','Advantage?','open_ended')")
    for t in config.taxonomy()["themes"]:
        c.execute("INSERT INTO theme (theme_code, label) VALUES (?,?)", (t["code"], t["label"]))
    c.executemany("INSERT INTO field_registry VALUES (?,?,?,?,?)", [
        ("student_level", 1, 1, 0, ""), ("college", 1, 1, 0, ""), ("program", 1, 1, 0, ""),
        ("citizenship", 0, 0, 0, "No such field.")])
    c.executemany("INSERT INTO field_coverage VALUES (?,?,10,10,100,?)",
                  [(f, y, 1) for y in YEARS for f in ("level_group", "college", "program")])
    rid = 0
    for kind, texts in KINDS.items():
        for i in range(30):
            rid += 1
            text = texts[i % 3] + ("" if i < 6 else f" {i}")
            year = YEARS[(i // 3) % 3]
            level = "Graduate" if i % 2 else "Undergraduate"
            c.execute("INSERT INTO respondent (respondent_id, survey_year, college, program, "
                      "level_group) VALUES (?,?,?,?,?)",
                      (f"R{rid}", year, "College of Engineering", "BSME Mechanical Engineering",
                       level))
            c.execute("INSERT INTO response (response_id, respondent_id, survey_id, question_id, "
                      "survey_year, raw_text, clean_text, word_count, is_analyzable, text_hash) "
                      "VALUES (?,?,'S','Q',?,?,?,?,1,?)",
                      (rid, f"R{rid}", year, text, text, len(text.split()),
                       hashlib.sha1(text.encode()).hexdigest()))
            c.execute("INSERT INTO response_stance (response_id, stance, method, model_version) "
                      "VALUES (?,?,?,?)", (rid, "yes", "t", V))
            if kind == "nuworks":
                c.execute("INSERT INTO response_theme (response_id, theme_code, presence, "
                          "confidence, evidence, method, model_version) VALUES (?,?,?,?,?,?,?)",
                          (rid, "co_op_experiential", "explicit", 0.9, "co-op job", "t", V))
                c.execute("INSERT INTO response_aspect_sentiment (response_id, theme_code, "
                          "sentiment, method, model_version) VALUES (?,?,?,?,?)",
                          (rid, "co_op_experiential", "positive" if i % 2 else "negative", "t", V))
    c.commit()
    fr.theme_labels.cache_clear()
    return c


def ids_of(kind: str) -> set[int]:
    start = list(KINDS).index(kind) * 30
    return set(range(start + 1, start + 31))


class TestKeywordIndex:
    def test_build_indexes_every_analyzable_answer(self, conn):
        assert fts.build(conn) == 90 and fts.is_current(conn)

    def test_index_rebuilds_when_answers_change(self, conn):
        fts.build(conn)
        conn.execute("UPDATE response SET is_analyzable = 0 WHERE response_id = 1")
        assert not fts.is_current(conn)
        fts.ensure(conn)
        assert fts.is_current(conn)

    def test_request_words_are_dropped(self):
        assert fts.terms("Show me quotes about what people say about NUworks") == ["nuworks"]

    def test_search_finds_exact_names_and_respects_scope(self, conn):
        hits = [r for r, _ in fts.search(conn, "NUworks", k=100)]
        assert set(hits) == ids_of("nuworks")
        allowed = {1, 2, 31}
        assert {r for r, _ in fts.search(conn, "NUworks", allowed=allowed)} == {1, 2}

    def test_rare_words_carry_more_weight(self, conn):
        w = fts.term_weights(conn, "toronto professors")
        assert w["toronto"] == pytest.approx(w["professors"])     # both in 30 answers
        w = fts.term_weights(conn, "nuworks job")                  # job: 60 answers
        assert w["nuworks"] > w["job"]


class TestRetrieve:
    def test_hybrid_finds_the_topic(self, conn):
        r = R.retrieve(conn, "What do people say about NUworks?")
        assert r.ok and set(r.quotes["response_id"]) <= ids_of("nuworks")

    def test_identical_texts_appear_once_with_their_count(self, conn):
        r = R.retrieve(conn, "nuworks portal job", k=30, spread=False)
        assert r.quotes["text"].is_unique
        assert r.quotes["n_same_text"].max() == 2

    def test_quotes_spread_across_years(self, conn):
        r = R.retrieve(conn, "toronto canada")
        assert r.quotes.groupby("survey_year").size().max() <= 2
        assert r.quotes["survey_year"].nunique() == 3

    def test_off_topic_question_gets_insufficient_evidence(self, conn):
        r = R.retrieve(conn, "parking garage fees")
        assert r.status == R.INSUFFICIENT and r.quotes.empty and r.reason

    def test_all_three_modes_run(self, conn):
        for mode in ("semantic", "keyword", "hybrid"):
            assert R.retrieve(conn, "toronto campus", mode=mode).ok
        with pytest.raises(ValueError):
            R.retrieve(conn, "x", mode="magic")

    def test_filters_match_the_analytics_scope(self, conn):
        filters, years = {"level_group": "Graduate"}, [2017, 2018]
        r = R.retrieve(conn, "toronto canada", filters=filters, years=years, k=30)
        sc = queries.scope(conn, filters=filters, years=years)
        assert set(r.quotes["response_id"]) <= set(sc.df["response_id"])
        assert set(r.quotes["level_group"]) == {"Graduate"}
        assert set(r.quotes["survey_year"]) <= set(years)

    def test_citizenship_is_refused(self, conn):
        r = R.retrieve(conn, "quotes from international students",
                       filters={"citizenship": "International"})
        assert r.status == R.UNAVAILABLE and r.quotes.empty

    def test_result_serialises(self, conn):
        d = R.retrieve(conn, "nuworks").to_dict()
        assert d["status"] == "ok" and d["config"]["mode"] == "hybrid"

    def test_personal_details_are_masked(self, conn):
        conn.execute("UPDATE response SET raw_text = raw_text || ' email me at a.b@example.com' "
                     "WHERE response_id = 1")
        conn.execute("INSERT INTO pii_flag VALUES (1, 'email', 1)")
        r = R.retrieve(conn, "nuworks portal helped me find my co-op job listings", k=30,
                       spread=False)
        q = r.quotes.set_index("response_id")
        assert 1 in q.index
        assert "@example.com" not in q.loc[1, "text"] and q.loc[1, "pii_flag"]


class TestCategoryQuotes:
    def test_quotes_come_only_from_the_category(self, conn):
        r = R.quotes_for_theme(conn, "co_op_experiential")
        assert r.ok and set(r.quotes["response_id"]) <= ids_of("nuworks")
        assert (r.quotes["evidence"] == "co-op job").all()

    def test_sentiment_filter_uses_per_category_sentiment(self, conn):
        r = R.quotes_for_theme(conn, "co_op_experiential", sentiment="negative", k=30)
        neg = {i for i in ids_of("nuworks") if (i - 1) % 2 == 0}
        assert set(r.quotes["response_id"]) <= neg

    def test_category_with_no_answers(self, conn):
        assert R.quotes_for_theme(conn, "alumni_network").status == R.INSUFFICIENT

    def test_unknown_category(self, conn):
        assert R.quotes_for_theme(conn, "astrology").status == R.UNAVAILABLE


class TestDocuments:
    def test_no_folder_means_no_results(self, conn, tmp_path):
        idx = documents.build_index(tmp_path / "missing")
        assert idx.chunks.empty
        assert documents.search_documents("anything", index=idx).empty

    def test_chunks_overlap(self):
        parts = documents.chunk(" ".join(str(i) for i in range(10)), words=4, overlap=1)
        assert parts == ["0 1 2 3", "3 4 5 6", "6 7 8 9"]

    def test_markdown_is_searched_and_other_formats_skipped(self, conn, tmp_path):
        d = tmp_path / "docs"
        d.mkdir()
        (d / "method.md").write_text("The survey was sent to graduates every year by email.\n\n"
                                     "Response rates were highest in the toronto cohort.")
        (d / "slides.pptx").write_bytes(b"not readable")
        idx = documents.build_index(d)
        assert idx.skipped == ["slides.pptx"] and len(idx.chunks) == 1
        hit = documents.search_documents("survey sent to graduates by email", index=idx,
                                         min_similarity=0.2)
        assert list(hit["file"]) == ["method.md"]

    def test_unchanged_files_are_not_re_embedded(self, conn, tmp_path, monkeypatch):
        d = tmp_path / "docs"
        d.mkdir()
        (d / "a.txt").write_text("one two three four")
        documents.build_index(d)
        calls = []
        monkeypatch.setattr(embed, "load_model",
                            lambda name=None: calls.append(1) or FakeModel())
        documents.build_index(d)
        assert not calls


class TestMetrics:
    def test_recall_is_capped_and_mrr_uses_first_hit(self):
        res = R.Retrieval("q", R.OK, quotes=pd.DataFrame({"response_id": [5, 1, 2]}))
        s = evaluate.score_one({"id": "x"}, res, rel={1, 2}, k=10)
        assert s.recall == 1.0 and s.mrr == 0.5 and s.precision == pytest.approx(2 / 3)

    def test_refusal_is_correct_only_for_off_topic(self):
        res = R.Retrieval("q", R.INSUFFICIENT)
        assert evaluate.score_one({"id": "x", "expect": "insufficient"}, res, set(), 10).correct
        assert not evaluate.score_one({"id": "x"}, res, {1}, 10).correct

    def test_relevance_rules(self, conn):
        df = fr.load(conn)
        text = pd.Series(dict(conn.execute("SELECT response_id, raw_text FROM response")))
        asp = fr.aspects(conn)
        q = {"regex": "toronto"}
        assert evaluate.relevant_ids(conn, q, df, text, asp) == ids_of("toronto")
        q = {"themes_any": ["co_op_experiential"], "filters": {"level_group": "Graduate"}}
        got = evaluate.relevant_ids(conn, q, df, text, asp)
        assert got and got <= ids_of("nuworks")

    def test_eval_set_is_well_formed(self):
        qs = evaluate.questions()
        assert 20 <= len(qs) <= 40 and len({q["id"] for q in qs}) == len(qs)
        assert {"nuworks", "covid", "toronto"} <= {q["id"] for q in qs}
        assert any(q.get("expect") == "insufficient" for q in qs)
        assert any(q["question"].lower().startswith("why") for q in qs)
