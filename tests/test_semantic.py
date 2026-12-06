"""
Semantic layer: embedding cache, similar-response search, theme discovery.

A fake embedding model (deterministic word-bag vectors) stands in for the
real one, so these tests run offline in seconds and never download anything.
"""

import copy
import hashlib
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402
from uds.analytics import frame as fr  # noqa: E402
from uds.semantic import embed, topics  # noqa: E402

V = "test-v1"
DIM = 512   # wide enough that unrelated words rarely collide

# Three clearly different kinds of answer, 30 each, across three years.
GROUPS = {
    "coop": ["co-op gave me real job experience early", "my co-op jobs helped my resume a lot",
             "co-op experience made interviews easy"],
    "boston": ["being in boston city helped find jobs", "the boston location and city network",
               "boston area companies hire from the city"],
    "cost": ["tuition is too expensive for the value", "the cost and tuition debt hurt me",
             "expensive tuition not worth the cost"],
}


class FakeModel:
    calls = 0

    def encode(self, texts, **_):
        FakeModel.calls += len(texts)
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in t.lower().split():
                out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1
        out /= np.linalg.norm(out, axis=1, keepdims=True) + 1e-9
        return out


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    patched = copy.deepcopy(config.settings())
    patched["analytics"]["label_version"] = V
    patched["semantic"]["kmeans"]["k"] = 3
    monkeypatch.setattr(config, "settings", lambda: patched)
    monkeypatch.setenv("UDS_VECTORS_DIR", str(tmp_path / "vectors"))
    monkeypatch.setattr(embed, "load_model", lambda name=None: FakeModel())
    FakeModel.calls = 0

    c = db.reset_database(tmp_path / "t.db")
    c.execute("INSERT INTO survey VALUES ('S','test',2016,2018)")
    c.execute("INSERT INTO question VALUES ('Q','S','Advantage?','open_ended')")
    for t in config.taxonomy()["themes"]:
        c.execute("INSERT INTO theme (theme_code, label) VALUES (?,?)", (t["code"], t["label"]))
    rid = 0
    for g, texts in GROUPS.items():
        for i in range(30):
            rid += 1
            text = texts[i % 3] + ("" if i < 6 else f" {i}")   # 3 texts written twice
            year = 2016 + i % 3
            c.execute("INSERT INTO respondent (respondent_id, survey_year) VALUES (?,?)",
                      (f"R{rid}", year))
            c.execute("INSERT INTO response (response_id, respondent_id, survey_id, question_id, "
                      "survey_year, raw_text, clean_text, word_count, is_analyzable, text_hash) "
                      "VALUES (?,?,'S','Q',?,?,?,?,1,?)",
                      (rid, f"R{rid}", year, text, text, len(text.split()),
                       hashlib.sha1(text.encode()).hexdigest()))
            c.execute("INSERT INTO response_stance (response_id, stance, method, model_version) "
                      "VALUES (?,?,?,?)", (rid, "yes", "t", V))
            if g == "coop":
                c.execute("INSERT INTO response_theme (response_id, theme_code, presence, method, "
                          "model_version) VALUES (?,?,?,?,?)", (rid, "co_op_experiential",
                                                                "explicit", "t", V))
    c.commit()
    fr.theme_labels.cache_clear()
    return c


class TestEmbeddings:
    def test_each_distinct_text_is_embedded_once_and_cached(self, conn):
        v = embed.embed_all(conn, verbose=False)
        n = len(v.hashes)
        assert FakeModel.calls == n and n < 90                 # duplicates embedded once
        embed.embed_all(conn, verbose=False)
        assert FakeModel.calls == n                            # second run uses the cache

    def test_vectors_live_in_the_ignored_vectors_dir(self, conn, tmp_path):
        embed.embed_all(conn, verbose=False)
        assert embed.cache_path().parent == tmp_path / "vectors"

    def test_similar_finds_same_kind_of_answer(self, conn):
        r = embed.similar(conn, query="tuition cost too expensive", k=5)
        assert all(("tuition" in t or "cost" in t) for t in r["text"])
        assert r["score"].is_monotonic_decreasing

    def test_similar_dedupes_identical_texts(self, conn):
        r = embed.similar(conn, query="boston city", k=20)
        assert r["text"].is_unique

    def test_similar_to_a_response_excludes_itself_and_respects_years(self, conn):
        r = embed.similar(conn, response_id=1, k=5, years=[2017])
        assert 1 not in set(r["response_id"]) and set(r["survey_year"]) == {2017}

    def test_needs_exactly_one_input(self, conn):
        with pytest.raises(ValueError):
            embed.similar(conn)


class TestDiscovery:
    def test_kmeans_finds_the_groups_and_flags_the_uncovered_ones(self, conn):
        run = topics.discover(conn, "kmeans", verbose=False)
        rows = conn.execute("SELECT topic_id, size, closest_theme, uncoded_share "
                            "FROM discovered_theme WHERE run_id = ?", (run,)).fetchall()
        assert sorted(r["size"] for r in rows) == [30, 30, 30]
        coded = [r for r in rows if r["closest_theme"] == "co_op_experiential"]
        assert len(coded) == 1 and coded[0]["uncoded_share"] == 0
        # Boston and cost answers have no approved category: candidate gaps.
        assert sorted(r["uncoded_share"] for r in rows if r not in coded) == [1.0, 1.0]

    def test_results_stay_separate_from_the_approved_labels(self, conn):
        before = conn.execute("SELECT COUNT(*) FROM response_theme").fetchone()[0]
        topics.discover(conn, "kmeans", verbose=False)
        assert conn.execute("SELECT COUNT(*) FROM response_theme").fetchone()[0] == before

    def test_agreement_with_itself_is_perfect(self, conn):
        run = topics.discover(conn, "kmeans", verbose=False)
        assert topics.agreement(conn, run, run) == pytest.approx(1.0)

    def test_representatives_come_from_their_group(self, conn):
        run = topics.discover(conn, "kmeans", verbose=False)
        ex = topics.representatives(conn, run, n=3)
        assign = dict(conn.execute("SELECT response_id, topic_id FROM response_cluster "
                                   "WHERE run_id = ?", (run,)))
        assert all(assign[r] == t for r, t in zip(ex["response_id"], ex["topic_id"]))
        assert ex.groupby("topic_id").size().max() <= 3

    def test_unknown_method(self, conn):
        with pytest.raises(ValueError):
            topics.discover(conn, "magic", verbose=False)
