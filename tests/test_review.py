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

    def test_fleiss_kappa_hand_computed(self):
        # 4 items x 2 raters: yy, yn, nn, nn -> P_bar 0.75, P_e 34/64 -> 0.4667
        r = [["y", "y"], ["y", "n"], ["n", "n"], ["n", "n"]]
        assert metrics.fleiss_kappa(r) == pytest.approx((0.75 - 34 / 64) / (1 - 34 / 64))
        assert metrics.fleiss_kappa([["a"] * 4, ["b"] * 4]) == 1.0
        with pytest.raises(ValueError):
            metrics.fleiss_kappa([["a", "b"], ["a"]])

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
    def test_sizes_and_rater_counts(self, conns):
        _, rev = conns
        people = list(store.annotators())
        items = [dict(r) for r in rev.execute("SELECT * FROM reference_item")]
        count = lambda s, n: sum(1 for i in items if i["set_name"] == s and i["n_raters"] == n)  # noqa: E731
        assert count("calibration", len(people)) == 30
        assert (count("test", 2), count("test", 1)) == (100, 100)
        assert count("tuning", 1) == 300
        assert len({(i["respondent_id"], i["question_id"]) for i in items}) == 530

    def test_work_is_split_evenly(self, conns):
        _, rev = conns
        totals = [len(store.queue(rev, a)) for a in store.annotators()]
        assert max(totals) - min(totals) <= 2
        assert sum(totals) == 30 * len(totals) + 200 + 100 + 300

    def test_every_pair_of_people_shares_items(self, conns):
        _, rev = conns
        from itertools import combinations
        pairs = {tuple(sorted(r[0].split(","))) for r in rev.execute(
            """SELECT GROUP_CONCAT(a.annotator) FROM reference_assignment a
                 JOIN reference_item i USING (respondent_id, question_id)
                WHERE i.set_name='test' AND i.n_raters=2
                GROUP BY a.respondent_id, a.question_id""")}
        assert pairs == {tuple(sorted(p)) for p in combinations(store.annotators(), 2)}

    def test_blind_sets_come_before_prefilled(self, conns):
        _, rev = conns
        for a in store.annotators():
            q = store.queue(rev, a)
            modes = [i["mode"] for i in q]
            assert modes == sorted(modes, key=lambda m: m == "prefilled")
            assert q[0]["set_name"] == "calibration" and q[-1]["set_name"] == "tuning"

    def test_rare_share_and_weights(self, conns):
        _, rev = conns
        for s, n in (("test", 200), ("tuning", 300)):
            rare = rev.execute("SELECT COUNT(*) FROM reference_item WHERE set_name=? "
                               "AND stratum='rare'", (s,)).fetchone()[0]
            assert rare == round(n * 0.2)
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
        q = "SELECT respondent_id, annotator FROM reference_assignment ORDER BY 1, 2"
        before = [tuple(r) for r in rev.execute(q)]
        assert sampling.draw(uds, rev)["status"] == "exists"
        sampling.draw(uds, rev, force=True)          # no labels yet -> allowed
        assert [tuple(r) for r in rev.execute(q)] == before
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

    def test_unknown_annotator_rejected(self, conns):
        _, rev = conns
        it = store.next_item(rev, "A")
        with pytest.raises(ValueError, match="unknown annotator"):
            store.save_label(rev, it["respondent_id"], it["question_id"], "Z",
                             store.Label("yes", "positive"), "blind")

    def test_shared_items_and_completion(self, conns):
        _, rev = conns
        assert not store.set_complete(rev, "calibration")
        cal = [i for i in store.queue(rev, "A") if i["set_name"] == "calibration"]
        for a in store.annotators():
            for i in cal:
                store.save_label(rev, i["respondent_id"], i["question_id"], a,
                                 store.Label("yes", "positive"), "blind")
        assert store.set_complete(rev, "calibration")
        items = store.shared_items(rev, "calibration")
        assert len(items) == 30 and all(it["agree_all"] for it in items)

    def test_export_has_no_response_text_and_round_trips(self, conns, tmp_path):
        uds, rev = conns
        path = store.export_labels(rev, "B", tmp_path)
        content = path.read_text()
        for (t,) in uds.execute("SELECT raw_text FROM response WHERE word_count >= 4"):
            assert t not in content
        rev.execute("DELETE FROM reference_label WHERE annotator='B'")
        assert store.import_labels(rev, path) >= 1

    def test_import_rejects_items_not_assigned_to_that_person(self, conns, tmp_path):
        _, rev = conns
        solo = rev.execute(
            """SELECT a.respondent_id, a.question_id, a.annotator FROM reference_assignment a
                 JOIN reference_item i USING (respondent_id, question_id)
                WHERE i.n_raters = 1 LIMIT 1""").fetchone()
        other = next(a for a in store.annotators() if a != solo[2])
        p = tmp_path / "wrong.csv"
        p.write_text(",".join(store.EXPORT_FIELDS) + "\n" + f"{solo[0]},{solo[1]},{other},"
                     "yes,positive,[],{},0,,blind,2026-01-01\n")
        with pytest.raises(ValueError, match="not assigned"):
            store.import_labels(rev, p)

    def test_import_rejects_labels_from_a_different_sample(self, conns, tmp_path):
        _, rev = conns
        p = tmp_path / "foreign.csv"
        p.write_text(",".join(store.EXPORT_FIELDS) + "\n"
                     'X999,Q_ADVANTAGE,A,yes,positive,[],{},0,,blind,2026-01-01\n')
        with pytest.raises(ValueError, match="not in this sample"):
            store.import_labels(rev, p)
