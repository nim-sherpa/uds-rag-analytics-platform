"""
Tests for Phase 3b: data-protection gate, AI labeler (with a stand-in model),
scoring against human labels, and the ML classifier. Synthetic data only.
"""

from __future__ import annotations

import copy
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from uds import config  # noqa: E402
from uds.classify import llm_labeler  # noqa: E402
from uds.llm import gate, providers  # noqa: E402

CODES = {t["code"] for t in config.taxonomy()["themes"]}


# ---------------------------------------------------------------------------
# Fixtures: a synthetic demo environment, isolated from real data
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    d = tmp_path_factory.mktemp("demo3b")
    subprocess.run([sys.executable, str(ROOT / "scripts/make_demo_data.py"), str(d)],
                   check=True, capture_output=True, cwd=ROOT)
    return d


@pytest.fixture
def env(demo, monkeypatch, tmp_path):
    monkeypatch.setenv("UDS_DB_PATH", str(demo / "uds.db"))
    monkeypatch.setenv("UDS_REVIEW_DB_PATH", str(demo / "review.db"))
    monkeypatch.setenv("UDS_REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("UDS_LLM_CACHE_PATH", str(demo / "llm_cache.db"))
    return demo


def keyword_responder(calls: list):
    """Stand-in model: labels by simple keywords, quotes exact words."""
    def respond(system: str, user: str, schema: dict) -> str:
        calls.append(user)
        results = []
        for rid, text in re.findall(r"^\[(r\d+)\] (.*)$", user, flags=re.M):
            low = text.lower()
            cats = []
            if "co-op" in low:
                cats.append({"code": "co_op_experiential", "quote": "co-op", "sentiment": "positive"})
            if "alumni" in low:
                cats.append({"code": "alumni_network", "quote": "alumni", "sentiment": "positive"})
            stance = "no" if low.startswith("no") else "yes"
            results.append({"id": rid, "stance": stance,
                            "sentiment": "negative" if stance == "no" else "positive",
                            "categories": cats, "confidence": 0.9})
        return json.dumps({"results": results})
    return respond


# ---------------------------------------------------------------------------
# Data-protection gate
# ---------------------------------------------------------------------------

def _db_with(tmp_path, synthetic: int) -> sqlite3.Connection:
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE dataset (is_synthetic INTEGER)")
    c.execute("INSERT INTO dataset VALUES (?)", (synthetic,))
    return c


def _unapproved(monkeypatch) -> dict:
    """Settings with NO cloud approval, so gate tests don't depend on the live config."""
    patched = copy.deepcopy(config.settings())
    patched["classification"]["llm"]["approval_on_file"] = False
    patched["classification"]["llm"]["approved_cloud_providers"] = []
    monkeypatch.setattr(config, "settings", lambda: patched)
    return patched


class TestGate:
    def test_local_provider_always_allowed(self, tmp_path):
        assert "local" in gate.check("ollama", _db_with(tmp_path, 0))

    def test_cloud_refused_for_real_data(self, tmp_path, monkeypatch):
        _unapproved(monkeypatch)
        with pytest.raises(gate.DataProtectionError, match="REAL survey responses"):
            gate.check("gemini", _db_with(tmp_path, 0))

    def test_cloud_allowed_for_synthetic_data(self, tmp_path):
        assert "synthetic" in gate.check("gemini", _db_with(tmp_path, 1))

    def test_cloud_needs_both_approval_and_listing(self, tmp_path, monkeypatch):
        patched = _unapproved(monkeypatch)
        patched["classification"]["llm"]["approval_on_file"] = True
        with pytest.raises(gate.DataProtectionError):       # approved, but not listed
            gate.check("gemini", _db_with(tmp_path, 0))
        patched["classification"]["llm"]["approved_cloud_providers"] = ["gemini"]
        assert "approval" in gate.check("gemini", _db_with(tmp_path, 0))

    def test_gate_runs_before_the_api_key_is_looked_up(self, tmp_path, monkeypatch):
        # Real (non-synthetic) data + no key: the refusal must be about data
        # protection, never "missing key" - so adding a key can't bypass it.
        _unapproved(monkeypatch)
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.setattr(providers, "_load_dotenv", lambda: None)
        from uds import db
        monkeypatch.setattr(db, "connect", lambda *a, **k: _db_with(tmp_path, 0))
        with pytest.raises(gate.DataProtectionError):
            llm_labeler.label("gemini", "reference", verbose=False)

    def test_real_pgds_config_is_not_synthetic(self):
        from uds import dataset
        assert dataset.load_spec().synthetic is False

    def test_gemini_without_key_explains_how_to_add_it(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        monkeypatch.setattr(providers, "_load_dotenv", lambda: None)
        with pytest.raises(providers.ProviderError, match=r"\.env"):
            providers.get_provider("gemini")


# ---------------------------------------------------------------------------
# Checking model output
# ---------------------------------------------------------------------------

class TestOutputChecks:
    def test_valid_result(self):
        r = llm_labeler.check_result(
            {"stance": "yes", "sentiment": "positive", "confidence": 0.9,
             "categories": [{"code": "co_op_experiential", "quote": "Co-op  program",
                             "sentiment": "positive"}]},
            "The co-op program helped", CODES)
        assert r.categories["co_op_experiential"]["quote"] == "Co-op  program"
        assert r.unverified_quotes == 0 and r.confidence == 0.9

    def test_invented_quote_is_dropped_and_confidence_lowered(self):
        r = llm_labeler.check_result(
            {"stance": "yes", "sentiment": "positive", "confidence": 0.9,
             "categories": [{"code": "alumni_network", "quote": "great alumni",
                             "sentiment": "positive"}]},
            "The co-op program helped", CODES)
        assert r.categories["alumni_network"]["quote"] is None
        assert r.unverified_quotes == 1 and r.confidence == pytest.approx(0.72)

    def test_unknown_category_ignored_and_bad_values_rejected(self):
        r = llm_labeler.check_result(
            {"stance": "yes", "sentiment": "positive", "confidence": 2,
             "categories": [{"code": "made_up", "quote": "x", "sentiment": "positive"}]},
            "x", CODES)
        assert r.categories == {} and r.confidence == 1.0
        with pytest.raises(ValueError):
            llm_labeler.check_result({"stance": "maybe", "sentiment": "positive"}, "x", CODES)

    def test_parse_batch_reports_missing_and_bad_json(self):
        out, problems = llm_labeler.parse_batch(
            json.dumps({"results": [{"id": "r1", "stance": "no", "sentiment": "negative",
                                     "categories": [], "confidence": 0.8}]}),
            {"r1": "No", "r2": "Yes"}, CODES)
        assert set(out) == {"r1"} and any("missing" in p for p in problems)
        assert llm_labeler.parse_batch("not json", {"r1": "x"}, CODES)[1] == ["reply was not valid JSON"]

    def test_prompt_lists_every_category_and_no_ids(self):
        p = llm_labeler.build_system_prompt("Any advantages?", ["note one"])
        assert all(c in p for c in CODES) and "note one" in p
        u = llm_labeler.build_user_prompt([("r1", "text a"), ("r2", "text b")])
        assert "[r1] text a" in u and "respondent" not in u.lower()


# ---------------------------------------------------------------------------
# AI labeler end to end (stand-in model)
# ---------------------------------------------------------------------------

class TestLabeler:
    def test_labels_reference_sample_then_uses_cache(self, env, monkeypatch):
        calls: list = []
        monkeypatch.setattr(providers, "FAKE_RESPONDER", keyword_responder(calls))
        s1 = llm_labeler.label("fake", "reference", verbose=False)
        assert s1["labeled"] == s1["responses"] == 530 and s1["failed"] == 0
        # identical texts are sent once
        assert s1["distinct_texts_sent"] < 530
        n_calls = len(calls)
        s2 = llm_labeler.label("fake", "reference", verbose=False)
        assert len(calls) == n_calls and s2["from_cache"] == 530
        c = sqlite3.connect(env / "uds.db")
        v = s1["model_version"]
        assert c.execute("SELECT COUNT(*) FROM response_stance WHERE model_version=?",
                         (v,)).fetchone()[0] == 530
        assert c.execute("SELECT COUNT(*) FROM response_aspect_sentiment WHERE model_version=?",
                         (v,)).fetchone()[0] > 0

    def test_prefill_and_sample_ignore_ai_runs(self, env):
        from uds import db
        from uds.review import sampling
        assert sampling.latest_model_version(db.connect()).startswith("rules-")

    def test_missing_items_are_retried_individually(self, env, monkeypatch):
        calls: list = []
        inner = keyword_responder(calls)

        def flaky(system, user, schema):   # drops the last item of multi-item batches
            data = json.loads(inner(system, user, schema))
            if len(data["results"]) > 1:
                data["results"] = data["results"][:-1]
            return json.dumps(data)
        monkeypatch.setattr(providers, "FAKE_RESPONDER", flaky)
        monkeypatch.setenv("UDS_LLM_CACHE_PATH", str(env / "fresh_cache.db"))
        s = llm_labeler.label("fake", "reference", limit=25, verbose=False)
        assert s["labeled"] == 25 and s["failed"] == 0


# ---------------------------------------------------------------------------
# Scoring against human labels
# ---------------------------------------------------------------------------

class TestEvaluate:
    def _label_test_set(self, rev, uds, truth):
        from uds.review import store
        for it in rev.execute("SELECT respondent_id, question_id FROM reference_item "
                              "WHERE set_name='test'").fetchall():
            key = tuple(it)
            text = uds.execute("SELECT clean_text FROM response WHERE respondent_id=? "
                               "AND question_id=?", key).fetchone()[0]
            for (a,) in rev.execute("SELECT annotator FROM reference_assignment WHERE "
                                    "respondent_id=? AND question_id=?", key).fetchall():
                store.save_label(rev, *key, a, truth(text), "blind")

    def test_perfect_method_scores_one_and_disputes_are_pending(self, env, monkeypatch):
        from uds import db
        from uds.evaluation import evaluate
        from uds.review import store
        uds, rev = db.connect(), store.connect()

        def truth(text):
            low = text.lower()
            th = tuple(c for c, k in (("co_op_experiential", "co-op"), ("alumni_network", "alumni"))
                       if k in low)
            no = low.startswith("no")
            return store.Label("no" if no else "yes", "negative" if no else "positive", th)
        self._label_test_set(rev, uds, truth)
        # the keyword stand-in model labels exactly like `truth`
        monkeypatch.setattr(providers, "FAKE_RESPONDER", keyword_responder([]))
        monkeypatch.setenv("UDS_LLM_CACHE_PATH", str(env / "eval_cache.db"))
        v = llm_labeler.label("fake", "reference", verbose=False)["model_version"]
        ev = evaluate.evaluate("test", [v], save=False)
        s = ev["results"][v]["scores"]
        assert len(ev["gold"].items) == 200
        assert s["stance"]["accuracy"] == pytest.approx(1.0)
        assert s["themes"]["exact_match"] == pytest.approx(1.0)
        assert "aspects" not in s or s["aspects"]["n"] >= 0
        # now make one shared item disagree: its stance becomes pending
        shared = rev.execute("SELECT respondent_id, question_id FROM reference_item "
                             "WHERE set_name='test' AND n_raters=2 LIMIT 1").fetchone()
        a = rev.execute("SELECT annotator FROM reference_assignment WHERE respondent_id=? "
                        "AND question_id=? LIMIT 1", tuple(shared)).fetchone()[0]
        store.save_label(rev, *shared, a, store.Label("unclear", "neutral"), "blind")
        g = evaluate.gold_labels(uds, rev, "test")
        assert g.pending["stance"] == 1
        store.save_label(rev, *shared, store.ADJUDICATED, store.Label("yes", "positive"),
                         "adjudicated")
        assert evaluate.gold_labels(uds, rev, "test").pending["stance"] == 0
        text = evaluate.render(evaluate.evaluate("test", [v], save=True))
        assert "Summary" in text and "Fleiss" in text

    def test_report_has_no_response_text(self, env):
        from uds import db
        from uds.evaluation import evaluate
        text = evaluate.render(evaluate.evaluate("test", save=False))
        for (t,) in db.connect().execute("SELECT DISTINCT clean_text FROM response WHERE word_count>=4"):
            assert t not in text


# ---------------------------------------------------------------------------
# ML classifier
# ---------------------------------------------------------------------------

class TestML:
    def test_trains_on_rules_and_never_on_the_sample(self, env):
        pytest.importorskip("sklearn")
        from uds import db
        from uds.classify import ml
        from uds.review import store
        uds, rev = db.connect(), store.connect()
        train = ml._training_rows(uds, rev, "rules")
        keys = {tuple(r) for r in rev.execute("SELECT respondent_id, question_id FROM reference_item")}
        rid = {r[2]: (r[0], r[1]) for r in uds.execute(
            "SELECT respondent_id, question_id, response_id FROM response")}
        assert not any(rid[r["response_id"]] in keys for r in train)
        out = ml.train_and_predict("rules", verbose=False)
        assert out["predicted"] > 0

    def test_human_source_excludes_test_set(self, env):
        from uds import db
        from uds.classify import ml
        from uds.review import store
        uds, rev = db.connect(), store.connect()
        test_keys = {tuple(r) for r in rev.execute(
            "SELECT respondent_id, question_id FROM reference_item WHERE set_name='test'")}
        rid = {r[2]: (r[0], r[1]) for r in uds.execute(
            "SELECT respondent_id, question_id, response_id FROM response")}
        rows = ml._training_rows(uds, rev, "human")
        assert not any(rid[r["response_id"]] in test_keys for r in rows)
