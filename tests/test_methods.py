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


# ---------------------------------------------------------------------------
# Guardrails before text goes to a cloud provider
# ---------------------------------------------------------------------------

class TestNameRedaction:
    def test_free_standing_names_replaced_orgs_and_places_kept(self):
        from uds import pii
        out, n = pii.redact_names(["I worked with Sarah Chen at Fidelity in Boston.",
                                   "Northeastern co-op was great"])
        assert "Sarah" not in out[0] and "[NAME]" in out[0]
        assert "Fidelity" in out[0] and "Boston" in out[0]
        assert out[1] == "Northeastern co-op was great" and n == 1

    def test_keep_terms_are_never_redacted(self):
        from uds import pii
        out, _ = pii.redact_names(["Talk to Sarah"], keep=("sarah",))
        assert out == ["Talk to Sarah"]

    def test_scrub_for_cloud_does_patterns_then_names(self):
        from uds import pii
        out, counts = pii.scrub_for_cloud(["Email jane.doe@gmail.com, Professor Lee or Sarah"])
        assert out == ["Email [EMAIL], [NAME] or [NAME]"]
        assert counts == {"patterns": 2, "names": 1}


@pytest.fixture
def cloud_env(demo, monkeypatch, tmp_path):
    """A private copy of the demo with planted personal details, and a stand-in
    model that reports itself as a CLOUD provider (so guardrails apply)."""
    import shutil
    for f in ("uds.db", "review.db"):
        shutil.copy(demo / f, tmp_path / f)
    monkeypatch.setenv("UDS_DB_PATH", str(tmp_path / "uds.db"))
    monkeypatch.setenv("UDS_REVIEW_DB_PATH", str(tmp_path / "review.db"))
    monkeypatch.setenv("UDS_REPORTS_DIR", str(tmp_path / "reports"))
    monkeypatch.setenv("UDS_LLM_CACHE_PATH", str(tmp_path / "cache" / "llm_cache.db"))
    monkeypatch.setattr(providers, "FAKE_LOCATION", "cloud")
    c = sqlite3.connect(tmp_path / "uds.db")
    rev = sqlite3.connect(tmp_path / "review.db")
    sample = rev.execute("SELECT respondent_id, question_id FROM reference_item ORDER BY seq").fetchall()
    ids = [c.execute("SELECT response_id FROM response WHERE respondent_id=? AND question_id=? "
                     "AND is_analyzable=1", k).fetchone() for k in sample]
    ids = [i[0] for i in ids if i]
    flagged, named = ids[0], ids[1]
    # A flagged response (email) must be held back entirely ...
    c.execute("UPDATE response SET clean_text=?, text_hash='planted-1' WHERE response_id=?",
              ("Yes, co-op. Reach me at planted.person@example.com", flagged))
    c.execute("INSERT INTO pii_flag VALUES (?, 'email', 1)", (flagged,))
    # ... and an unflagged one with a free-standing name must be scrubbed.
    c.execute("UPDATE response SET clean_text=?, text_hash='planted-2' WHERE response_id=?",
              ("Yes, co-op with Sarah Chen was the best part", named))
    c.commit()
    return {"dir": tmp_path, "flagged": flagged, "named": named}


class TestCloudGuardrails:
    def test_flagged_held_back_names_scrubbed_and_every_request_logged(self, cloud_env, monkeypatch):
        calls: list = []
        monkeypatch.setattr(providers, "FAKE_RESPONDER", keyword_responder(calls))
        s = llm_labeler.label("fake", "reference", verbose=False)
        sent = "\n".join(calls)
        assert "planted.person" not in sent and "Reach me" not in sent     # held back
        assert "Sarah" not in sent and "co-op with [NAME]" in sent         # scrubbed
        assert s["held_back"] == 1 and s["names_redacted"] >= 1
        assert s["labeled"] == s["responses"] - 1
        log = llm_labeler.send_log()
        assert len(log) == len(calls)                                       # one row per request
        logged = {i for r in log for i in json.loads(r["response_ids"])}
        assert cloud_env["named"] in logged and cloud_env["flagged"] not in logged
        assert all(r["location"] == "cloud" for r in log)
        # the log holds IDs and counts only, never text
        dump = json.dumps(log)
        assert "co-op" not in dump and "Sarah" not in dump

    def test_dry_run_sends_nothing_and_writes_what_would_be_sent(self, cloud_env, monkeypatch):
        calls: list = []
        monkeypatch.setattr(providers, "FAKE_RESPONDER", keyword_responder(calls))
        c = sqlite3.connect(cloud_env["dir"] / "uds.db")
        q = "SELECT COUNT(*) FROM response_stance WHERE method='llm'"
        before = c.execute(q).fetchone()[0]
        s = llm_labeler.label("fake", "reference", verbose=False, dry_run=True)
        assert calls == [] and llm_labeler.send_log() == []
        preview = Path(s["preview_file"]).read_text(encoding="utf-8")
        assert "co-op with [NAME]" in preview and "Sarah" not in preview
        assert "planted.person" not in preview
        assert str(cloud_env["dir"]) in s["preview_file"]        # stays beside the cache
        assert c.execute(q).fetchone()[0] == before            # nothing stored

    def test_dry_run_reports_a_refusal_instead_of_raising(self, tmp_path, monkeypatch):
        from uds import db
        patched = copy.deepcopy(config.settings())
        patched["classification"]["llm"]["approval_on_file"] = False
        monkeypatch.setattr(config, "settings", lambda: patched)
        monkeypatch.setattr(db, "connect", lambda *a, **k: _db_with(tmp_path, 0))
        monkeypatch.setattr(llm_labeler, "_targets", lambda *a, **k: [])
        monkeypatch.setenv("UDS_LLM_CACHE_PATH", str(tmp_path / "llm_cache.db"))
        conn = _db_with(tmp_path, 0)
        conn.execute("CREATE TABLE question (question_id, question_text)")
        conn.execute("CREATE TABLE pii_flag (response_id)")
        monkeypatch.setattr(db, "connect", lambda *a, **k: conn)
        s = llm_labeler.label("gemini", "reference", verbose=False, dry_run=True)
        assert "REFUSED" in s["gate"]

    def test_missing_name_model_stops_before_anything_is_sent(self, cloud_env, monkeypatch):
        from uds import pii
        calls: list = []
        monkeypatch.setattr(providers, "FAKE_RESPONDER", keyword_responder(calls))
        patched = copy.deepcopy(config.settings())
        patched["classification"]["llm"]["guardrails"]["name_model"] = "no_such_model_xx"
        monkeypatch.setattr(config, "settings", lambda: patched)
        monkeypatch.setattr(pii, "_NLP", None)
        with pytest.raises(pii.NameModelMissing):
            llm_labeler.label("fake", "reference", verbose=False)
        assert calls == []
        monkeypatch.setattr(pii, "_NLP", None)     # don't leak the failed state

    def test_local_provider_is_not_scrubbed_or_held_back(self, cloud_env, monkeypatch):
        monkeypatch.setattr(providers, "FAKE_LOCATION", "local")
        calls: list = []
        monkeypatch.setattr(providers, "FAKE_RESPONDER", keyword_responder(calls))
        s = llm_labeler.label("fake", "reference", verbose=False)
        assert s["held_back"] == 0 and "Sarah Chen" in "\n".join(calls)

    def test_settings_have_guardrails_on(self):
        g = llm_labeler.guardrails()
        assert g["redact_names"] and g["hold_back_flagged"]
