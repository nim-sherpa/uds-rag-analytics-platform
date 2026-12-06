"""Small, dependency-light statistics used by the analytics layer."""

from __future__ import annotations

import math

import numpy as np
from scipy import stats as sps


def wilson(k: int, n: int, confidence: float = 0.95) -> tuple[float, float]:
    """Wilson score interval for a proportion k/n, as percentages."""
    if n == 0:
        return (math.nan, math.nan)
    z = sps.norm.ppf(1 - (1 - confidence) / 2)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (100 * max(0.0, centre - half), 100 * min(1.0, centre + half))


def chi_square(table: np.ndarray) -> dict:
    """
    Chi-square test of independence on a groups x outcomes count table.
    Rows/columns that are all zero are dropped first. Returns p-value,
    Cramér's V (effect size: ~0.1 small, ~0.3 medium, ~0.5 large) and
    whether any expected count is under 5 (the test is then less reliable).
    """
    t = np.asarray(table, dtype=float)
    t = t[t.sum(axis=1) > 0][:, t.sum(axis=0) > 0]
    if t.shape[0] < 2 or t.shape[1] < 2:
        return {"p_value": math.nan, "cramers_v": math.nan, "effect": "n/a", "dof": 0,
                "small_expected": False}
    chi2, p, dof, expected = sps.chi2_contingency(t, correction=False)
    n = t.sum()
    v = math.sqrt(chi2 / (n * (min(t.shape) - 1))) if n else math.nan
    return {"p_value": float(p), "cramers_v": float(v), "effect": effect_size(v),
            "dof": int(dof), "small_expected": bool((expected < 5).any())}


def effect_size(v: float) -> str:
    """
    Plain-English size of a difference (Cramér's V, Cohen's rough cut-offs).
    With ~20,000 responses even a negligible difference is 'significant',
    so the size matters more than the p-value.
    """
    if math.isnan(v):
        return "n/a"
    return ("negligible" if v < 0.1 else "small" if v < 0.3
            else "medium" if v < 0.5 else "large")


def trend_test(k: list[int], n: list[int], x: list[float]) -> dict:
    """
    Cochran-Armitage test for a straight-line trend in a proportion across
    ordered groups (years). Returns p-value and direction (up/down/flat).
    """
    k, n, x = (np.asarray(a, dtype=float) for a in (k, n, x))
    N, K = n.sum(), k.sum()
    if N == 0 or K in (0, N) or len(x) < 3:
        return {"p_value": math.nan, "direction": "flat"}
    p = K / N
    xbar = (n * x).sum() / N
    t = (k * (x - xbar)).sum()
    var = p * (1 - p) * (n * (x - xbar) ** 2).sum()
    if var <= 0:
        return {"p_value": math.nan, "direction": "flat"}
    z = t / math.sqrt(var)
    return {"p_value": float(2 * sps.norm.sf(abs(z))),
            "direction": "up" if z > 0 else "down"}


def holm(pvalues: list[float]) -> list[float]:
    """Holm-Bonferroni adjustment for testing several things at once."""
    idx = [i for i, p in enumerate(pvalues) if not math.isnan(p)]
    order = sorted(idx, key=lambda i: pvalues[i])
    m = len(order)
    out = [math.nan] * len(pvalues)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (m - rank) * pvalues[i]))
        out[i] = running
    return out
