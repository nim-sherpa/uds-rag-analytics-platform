"""
Tests for Phase 3a: coding scheme approval check, reference sampling, label
storage and agreement metrics. Synthetic data only.
"""

from __future__ import annotations

import copy
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from uds import config, scheme  # noqa: E402
from uds.evaluation import metrics  # noqa: E402
from uds.review import sampling, store  # noqa: E402


# ---------------------------------------------------------------------------
# Coding scheme
# ---------------------------------------------------------------------------

class TestScheme:
    def test_current_scheme_is_approved(self):
        s = scheme.status()
        assert s.status == "approved" and s.version == "1.0" and s.multi_label

    def test_editing_a_definition_turns_it_into_a_draft(self):
        tax = copy.deepcopy(config.taxonomy())
        tax["themes"][0]["definition"] += " (edited)"
        s = scheme.status(tax)
        assert s.status == "draft" and "re-approval" in s.reason

    def test_editing_detection_patterns_does_not(self):
        tax = copy.deepcopy(config.taxonomy())
        tax["themes"][0]["explicit"] = r"\bco-?op\b"
        assert scheme.status(tax).status == "approved"


# ---------------------------------------------------------------------------
# Metrics (checked against hand-computed values)
# ---------------------------------------------------------------------------

class TestMetrics:
    def test_kappa_textbook_example(self):
        # 50 items: both yes 20, both no 15, A yes/B no 5, A no/B yes 10
        a = ["y"] * 20 + ["n"] * 15 + ["y"] * 5 + ["n"] * 10
        b = ["y"] * 20 + ["n"] * 15 + ["n"] * 5 + ["y"] * 10
        # po = 0.70; pe = (25*30 + 25*20)/2500 = 0.50 -> kappa = 0.40
        assert metrics.cohen_kappa(a, b) == pytest.approx(0.40)
        assert metrics.percent_agreement(a, b) == pytest.approx(0.70)

    def test_kappa_perfect_and_constant(self):
        assert metrics.cohen_kappa(["a", "b"], ["a", "b"]) == 1.0
        assert metrics.cohen_kappa(["a", "a"], ["a", "a"]) == 1.0
        assert math.isnan(metrics.cohen_kappa([], []))

    def test_precision_recall_f1(self):
        t = ["pos", "pos", "pos", "neg", "neg"]
        p = ["pos", "pos", "neg", "pos", "neg"]
        r = metrics.classification_report(t, p, ["pos", "neg"])
        assert r["per_class"]["pos"]["precision"] == pytest.approx(2 / 3)
        assert r["per_class"]["pos"]["recall"] == pytest.approx(2 / 3)
        assert r["per_class"]["neg"]["recall"] == pytest.approx(1 / 2)
        assert r["accuracy"] == pytest.approx(3 / 5)
        assert metrics.confusion_matrix(t, p, ["pos", "neg"]) == [[2, 1], [1, 1]]

    def test_sampling_weights_change_accuracy(self):
        t, p = ["a", "a"], ["a", "b"]
        assert metrics.percent_agreement(t, p, [3, 1]) == pytest.approx(0.75)

    def test_multilabel_scores_each_category_separately(self):
        true = [{"x", "y"}, {"x"}, set()]
        pred = [{"x"}, {"x", "y"}, set()]
        r = metrics.multilabel_report(true, pred, ["x", "y"])
        assert r["per_class"]["x"]["f1"] == 1.0
        assert r["per_class"]["y"]["precision"] == 0.0
        assert r["exact_match"] == pytest.approx(1 / 3)


# ---------------------------------------------------------------------------
# Sampling + storage on a synthetic demo database
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    d = tmp_path_factory.mktemp("demo")
    subprocess.run([sys.executable, str(ROOT / "scripts/make_demo_data.py"), str(d)],
                   check=True, capture_output=True, cwd=ROOT)
    return d


@pytest.fixture
def conns(demo, monkeypatch):
    monkeypatch.setenv("UDS_DB_PATH", str(demo / "uds.db"))
    monkeypatch.setenv("UDS_REVIEW_DB_PATH", str(demo / "review.db"))
    from uds import db
    return db.connect(), store.connect()


class TestSampling:
    def test_sizes_and_assignment(self, conns):
        _, rev = conns
        items = [dict(r) for r in rev.execute("SELECT * FROM reference_item")]
        by = lambda s, a: sum(1 for i in items if i["set_name"] == s and i["assigned_to"] == a)
        assert by("calibration", "both") == 30
        assert (by("test", "both"), by("test", "A"), by("test", "B")) == (100, 50, 50)
        assert (by("tuning", "A"), by("tuning", "B")) == (150, 150)
        assert len({(i["respondent_id"], i["question_id"]) for i in items}) == 530

    def test_blind_sets_come_before_prefilled(self, conns):
        _, rev = conns
        for a in store.ANNOTATORS:
            modes = [i["mode"] for i in store.queue(rev, a)]
            assert modes == sorted(modes, key=lambda m: m == "prefilled")
            sets = [i["set_name"] for i in store.queue(rev, a)]
            assert sets[0] == "calibration" and sets[-1] == "tuning"

    def test_rare_share_and_weights(self, conns):
        _, rev = conns
        for s, n in (("test", 200), ("tuning", 300)):
            rare = rev.execute("SELECT COUNT(*) FROM reference_item WHERE set_name=? "
                               "AND stratum='rare'", (s,)).fetchone()[0]
            assert rare == round(n * 0.2)
            # weights within a set add back up to (roughly) the population
            total = rev.execute("SELECT SUM(weight) FROM reference_item WHERE set_name=?",
                                (s,)).fetchone()[0]
            pop = int(dict(rev.execute("SELECT key, value FROM sample_meta"))["population"])
            assert total == pytest.approx(pop, rel=0.02)

    def test_only_analyzable_responses_are_sampled(self, conns):
        uds, rev = conns
        ids = [r[0] for r in rev.execute("SELECT respondent_id FROM reference_item")]
        bad = uds.execute(
            f"SELECT COUNT(*) FROM response WHERE is_analyzable=0 AND respondent_id IN "
            f"({','.join('?' * len(ids))})", ids).fetchone()[0]
        assert bad == 0

    def test_redraw_is_deterministic_and_refused_once_labeled(self, conns):
        uds, rev = conns
        before = rev.execute("SELECT respondent_id, set_name, assigned_to FROM "
                             "reference_item ORDER BY seq").fetchall()
        assert sampling.draw(uds, rev)["status"] == "exists"
        sampling.draw(uds, rev, force=True)          # no labels yet -> allowed
        after = rev.execute("SELECT respondent_id, set_name, assigned_to FROM "
                            "reference_item ORDER BY seq").fetchall()
        assert [tuple(r) for r in before] == [tuple(r) for r in after]
        it = store.next_item(rev, "A")
        store.save_label(rev, it["respondent_id"], it["question_id"], "A",
                         store.Label("yes", "positive", ("co_op_experiential",)), "blind")
        with pytest.raises(RuntimeError, match="already exist"):
            sampling.draw(uds, rev, force=True)


class TestStore:
    def test_invalid_labels_are_rejected(self):
        bad = [store.Label("maybe", "positive"),
               store.Label("yes", "great"),
               store.Label("yes", "positive", ("not_a_theme",)),
               store.Label("yes", "positive", (), {"co_op_experiential": "positive"})]
        for lab in bad:
            with pytest.raises(ValueError):
                lab.validate({"co_op_experiential"})

    def test_next_item_advances_and_edit_overwrites(self, conns):
        _, rev = conns
        first = store.next_item(rev, "B")
        lab = store.Label("no", "negative", ("no_advantage",))
        store.save_label(rev, first["respondent_id"], first["question_id"], "B", lab, "blind")
        assert store.next_item(rev, "B")["seq"] > first["seq"]
        store.save_label(rev, first["respondent_id"], first["question_id"], "B",
                         store.Label("unclear", "neutral"), "blind")
        assert store.get_label(rev, first["respondent_id"], first["question_id"],
                               "B").stance == "unclear"

    def test_export_has_no_response_text_and_round_trips(self, conns, tmp_path):
        uds, rev = conns
        path = store.export_labels(rev, "B", tmp_path)
        content = path.read_text()
        for (t,) in uds.execute("SELECT raw_text FROM response WHERE word_count >= 4"):
            assert t not in content
        rev.execute("DELETE FROM reference_label WHERE annotator='B'")
        assert store.import_labels(rev, path) >= 1

    def test_import_rejects_labels_from_a_different_sample(self, conns, tmp_path):
        _, rev = conns
        p = tmp_path / "foreign.csv"
        p.write_text(",".join(store.EXPORT_FIELDS) + "\n"
                     'X999,Q_ADVANTAGE,A,yes,positive,[],{},0,,blind,2026-01-01\n')
        with pytest.raises(ValueError, match="not in this sample"):
            store.import_labels(rev, p)
