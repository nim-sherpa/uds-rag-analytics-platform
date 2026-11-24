"""
Agreement and accuracy metrics, written out in plain Python so every
formula is visible and testable.

Used for:
  * agreement BETWEEN the two annotators (Cohen's kappa) on overlap items;
  * accuracy of each automated method AGAINST the human labels
    (accuracy, precision, recall, F1, confusion matrix).

Plain-English reminders
  precision  of the responses the method put in category X, how many were
             really X?
  recall     of the responses that really are X, how many did the method
             find?
  F1         the balance of the two (harmonic mean).
  macro      average over categories, each category counts equally
             (rare categories matter as much as common ones).
  weighted   average over categories weighted by how often each occurs.
  kappa      agreement corrected for the agreement you'd get by chance.
             Cohen's kappa compares two raters; Fleiss' kappa generalizes
             it to any number of raters per item (used when four people
             each label some of the shared items).
             Rough reading: <0.4 weak, 0.4-0.6 moderate, 0.6-0.8
             substantial, >0.8 near-perfect.
"""

from __future__ import annotations

from collections import Counter
from typing import Hashable, Sequence


def _w(n: int, weights: Sequence[float] | None) -> list[float]:
    return [1.0] * n if weights is None else [float(w) for w in weights]


def percent_agreement(a: Sequence[Hashable], b: Sequence[Hashable],
                      weights: Sequence[float] | None = None) -> float:
    if len(a) != len(b):
        raise ValueError("label lists differ in length")
    if not a:
        return float("nan")
    w = _w(len(a), weights)
    return sum(wi for x, y, wi in zip(a, b, w) if x == y) / sum(w)


def cohen_kappa(a: Sequence[Hashable], b: Sequence[Hashable]) -> float:
    """Cohen's kappa for two raters over the same items."""
    if len(a) != len(b):
        raise ValueError("label lists differ in length")
    n = len(a)
    if n == 0:
        return float("nan")
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    if pe == 1.0:                     # both raters used one identical label
        return 1.0 if po == 1.0 else 0.0
    return (po - pe) / (1 - pe)


def confusion_matrix(y_true: Sequence[Hashable], y_pred: Sequence[Hashable],
                     labels: Sequence[Hashable]) -> list[list[int]]:
    """Rows = true label, columns = predicted label, in `labels` order."""
    idx = {l: i for i, l in enumerate(labels)}
    m = [[0] * len(labels) for _ in labels]
    for t, p in zip(y_true, y_pred):
        if t in idx and p in idx:
            m[idx[t]][idx[p]] += 1
    return m


def classification_report(y_true: Sequence[Hashable], y_pred: Sequence[Hashable],
                          labels: Sequence[Hashable],
                          weights: Sequence[float] | None = None) -> dict:
    """
    Per-class precision / recall / F1 / support, plus accuracy, macro and
    weighted averages. `weights` are per-item sampling weights (default 1).
    """
    if len(y_true) != len(y_pred):
        raise ValueError("label lists differ in length")
    w = _w(len(y_true), weights)
    per = {}
    for c in labels:
        tp = sum(wi for t, p, wi in zip(y_true, y_pred, w) if t == c and p == c)
        fp = sum(wi for t, p, wi in zip(y_true, y_pred, w) if t != c and p == c)
        fn = sum(wi for t, p, wi in zip(y_true, y_pred, w) if t == c and p != c)
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        per[c] = {"precision": prec, "recall": rec, "f1": f1,
                  "support": sum(wi for t, wi in zip(y_true, w) if t == c)}
    total = sum(v["support"] for v in per.values())
    present = [c for c in labels if per[c]["support"] > 0]
    macro = {m: (sum(per[c][m] for c in present) / len(present) if present else 0.0)
             for m in ("precision", "recall", "f1")}
    weighted = {m: (sum(per[c][m] * per[c]["support"] for c in labels) / total
                    if total else 0.0) for m in ("precision", "recall", "f1")}
    return {"per_class": per, "accuracy": percent_agreement(y_true, y_pred, weights),
            "macro": macro, "weighted": weighted, "n": len(y_true)}


def multilabel_report(true_sets: Sequence[set], pred_sets: Sequence[set],
                      codes: Sequence[str],
                      weights: Sequence[float] | None = None) -> dict:
    """
    Category labels allow several per response, so each category is scored
    as its own yes/no question: was category X applied or not?
    """
    per = {}
    for c in codes:
        t = [c in s for s in true_sets]
        p = [c in s for s in pred_sets]
        r = classification_report(t, p, [True], weights)["per_class"][True]
        per[c] = r
    present = [c for c in codes if per[c]["support"] > 0]
    total = sum(per[c]["support"] for c in codes)
    macro = {m: (sum(per[c][m] for c in present) / len(present) if present else 0.0)
             for m in ("precision", "recall", "f1")}
    weighted = {m: (sum(per[c][m] * per[c]["support"] for c in codes) / total
                    if total else 0.0) for m in ("precision", "recall", "f1")}
    exact = percent_agreement([frozenset(s) for s in true_sets],
                              [frozenset(s) for s in pred_sets], weights)
    return {"per_class": per, "macro": macro, "weighted": weighted,
            "exact_match": exact, "n": len(true_sets)}


def per_theme_kappa(a_sets: Sequence[set], b_sets: Sequence[set],
                    codes: Sequence[str]) -> dict[str, float]:
    """Annotator agreement per category (each as a yes/no decision)."""
    return {c: cohen_kappa([c in s for s in a_sets], [c in s for s in b_sets])
            for c in codes}


def fleiss_kappa(ratings: Sequence[Sequence[Hashable]]) -> float:
    """
    Fleiss' kappa: agreement among a FIXED number of raters per item.

    `ratings` has one entry per item, each a list of the labels the raters
    gave (e.g. 4 labels per calibration item, 2 per shared test item).
    Which rater gave which label doesn't matter, so this works when
    different pairs of people rate different items.
    """
    items = [list(r) for r in ratings]
    if not items:
        return float("nan")
    n = len(items[0])
    if n < 2 or any(len(r) != n for r in items):
        raise ValueError("every item needs the same number (>= 2) of ratings")
    cats = sorted({x for r in items for x in r}, key=str)
    N = len(items)
    counts = [Counter(r) for r in items]
    p_bar = sum((sum(c[k] ** 2 for k in cats) - n) / (n * (n - 1)) for c in counts) / N
    p_j = [sum(c[k] for c in counts) / (N * n) for k in cats]
    p_e = sum(p * p for p in p_j)
    if p_e == 1.0:
        return 1.0 if p_bar == 1.0 else 0.0
    return (p_bar - p_e) / (1 - p_e)


def per_theme_fleiss(theme_sets: Sequence[Sequence[set]], codes: Sequence[str]) -> dict[str, float]:
    """Agreement per category (ticked or not), across any number of raters."""
    return {c: fleiss_kappa([[c in s for s in item] for item in theme_sets]) for c in codes}
