"""
Chart specifications, chosen by code from the shape of a result (never by
the AI), following the agreed Ask Husky rules:

  ranking        sorted horizontal bar
  trend          line with confidence band, gaps for excluded years
  groups         grouped bar
  composition    100% stacked bar (no pies)
  two years      dumbbell
  single number  stat tile

Every chart has a finding as its title and shows n. These are plain
dictionaries; the Phase 7 interface draws them (palette "nu").
"""

from __future__ import annotations

from ..analytics import guard
from ..analytics.queries import Result
from . import router as RT
from .facts import Facts

PALETTE = "nu"


def _rows(t, cols):
    return [{c: (r[c].item() if hasattr(r[c], "item") else r[c]) for c in cols if c in t}
            for _, r in t.iterrows()]


def _highlight(t, col):
    """The value the comparison is about (co-op, 'yes', 'positive'), drawn in red."""
    vals = list(dict.fromkeys(t[col]))
    for v in ("yes", "positive", "detailed (11+ words)"):
        if v in vals:
            return v
    return vals[0] if vals else None


def for_result(plan: RT.Plan, r: Result, f: Facts, all_years: list[int]) -> dict | None:
    if not r.ok or r.table.empty:
        return None
    base = {"title": f.chart_title or r.title, "n": int(r.base_n), "palette": PALETTE,
            "unit": "% of answers", "label_version": r.label_version,
            # what the values mean, so the chart theme can pick colours by meaning
            "meaning": ("concern" if plan.intent == RT.CONCERNS else
                        plan.metric if plan.metric in ("stance", "sentiment") else
                        "sentiment" if plan.intent in (RT.SENTIMENT, RT.CATEGORY_SENTIMENT) else
                        "stance" if plan.intent == RT.STANCE else
                        "length" if plan.intent == RT.LENGTH else "theme")}
    t = r.table
    if f.kind == "ranking":
        t = t.sort_values("pct", ascending=False)
        return base | {"type": "bar_ranked", "x": "pct", "y": "theme",
                       "data": _rows(t, ["theme", "pct", "ci_low", "ci_high", "n", "base"])}
    if f.kind == "single":
        row = t.iloc[0]
        return base | {"type": "stat_tile", "value": float(row["pct"]), "label": str(row["theme"]),
                       "detail": f"{int(row['n']):,} of {int(row['base']):,} answers",
                       "data": _rows(t.head(1), ["theme", "pct", "ci_low", "ci_high", "n", "base"])}
    if f.kind == "trend":
        shown = set(int(y) for y in t["survey_year"])
        wanted = plan.years or all_years
        gaps = [y for y in wanted if y not in shown and min(shown) <= y <= max(shown)]
        sig = next((x for x in r.tests if x.get("test") == "Cochran-Armitage trend"), None)
        return base | {"type": "line_ci", "x": "survey_year", "y": "pct", "band": ["ci_low", "ci_high"],
                       "gaps": gaps, "significant": bool(sig and sig.get("significant")),
                       "direction": sig.get("direction") if sig else None,
                       "data": _rows(t, ["survey_year", "pct", "ci_low", "ci_high", "n", "base"])}
    if f.kind == "two_years":
        return base | {"type": "dumbbell", "x": "pct", "y": "survey_year",
                       "significant": bool(f.allow_significant),
                       "data": _rows(t, ["survey_year", "pct", "ci_low", "ci_high", "n", "base"])}
    if f.kind == "groups":
        by = r.by
        value_col = next((c for c in ("theme", "stance", "sentiment", "length") if c in t), None)
        return base | {"type": "bar_grouped", "x": "pct", "y": by, "series": value_col,
                       "group_label": guard.LABELS.get(by, by),
                       "highlight": value_col and _highlight(t, value_col),
                       "suppressed": [str(g) for g in r.suppressed],
                       "data": _rows(t, [by, value_col, "pct", "ci_low", "ci_high", "n", "base"])}
    if f.kind == "composition":
        part = next(c for c in ("stance", "sentiment", "length", "sentiment") if c in t)
        bar = "theme" if "theme" in t else None
        return base | {"type": "stacked_100", "part": part, "bar": bar,
                       "data": _rows(t, [c for c in ("theme", part, "pct", "n", "base") if c])}
    return None
