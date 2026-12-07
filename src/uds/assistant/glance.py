"""
"At a glance" panel on the chat screen, computed by code from the active
labels (no AI):

  (a) Top concerns: the 3 categories most often mentioned NEGATIVELY in the
      latest complete year, as a share of all answers that year. Summary
      categories that only say THAT someone was critical (config
      app.concerns_exclude) are left out.
  (b) Biggest significant change: the largest change in any category's
      share between the last two complete years, among changes that pass a
      chi-square test after Holm adjustment. If none passes: "No significant
      changes since <year>".
  (c) Base: answers and years, and what the survey covers.

"Latest complete year" = the newest year not listed in app.partial_years,
so the panel moves on by itself when new data arrives or a year is
marked complete.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..analytics import frame as fr
from ..analytics import guard, stats
from . import answer as A
from . import facts as FX


@dataclass
class Glance:
    year: int | None = None                  # latest complete year
    previous: int | None = None
    concerns: list[dict] = field(default_factory=list)   # code, label, short, pct, n, base
    change: dict | None = None               # code, label, short, from, to, diff, p_holm
    no_change_text: str = ""
    base_n: int = 0
    year_n: int = 0
    years_text: str = ""
    covers: str = ""
    partial: list[int] = field(default_factory=list)


def complete_years(all_years: list[int]) -> list[int]:
    part = set(A.partial_years())
    return [y for y in sorted(all_years) if y not in part]


def compute(conn, df: pd.DataFrame | None = None, all_years: list[int] | None = None) -> Glance:
    df = df if df is not None else fr.load(conn)
    all_years = all_years or guard.dataset_years(conn)
    cfg = fr.settings()
    min_n = int(cfg["min_cell_size"])
    alpha = float(cfg["significance_alpha"])
    app = A.app_settings()
    labels = fr.theme_labels()
    exclude = set(app.get("concerns_exclude", []))

    d = df[(df["is_analyzable"] == 1) & df["labelled"]]
    g = Glance(base_n=len(d), years_text=guard._years_text(sorted(d["survey_year"].unique().tolist())),
               covers=" ".join(str(app.get("covers", "")).split()),
               partial=[y for y in A.partial_years() if y in all_years])
    done = [y for y in complete_years(all_years) if (d["survey_year"] == y).sum() >= min_n]
    if not done:
        return g
    g.year = done[-1]
    g.previous = done[-2] if len(done) >= 2 else None
    cur = d[d["survey_year"] == g.year]
    g.year_n = len(cur)

    # (a) Top concerns: negative per-category sentiment, share of all answers that year.
    asp = fr.aspects(conn, df.attrs.get("label_version"))
    if not asp.empty:
        neg = asp[(asp["sentiment"] == "negative") & asp["response_id"].isin(cur["response_id"])]
        counts = neg.groupby("theme_code")["response_id"].nunique()
        rows = []
        for code, k in counts.items():
            if code in exclude or code not in labels or k < min_n:
                continue
            rows.append({"code": code, "label": labels[code], "short": FX.short(code),
                         "n": int(k), "base": g.year_n, "pct": round(100 * k / g.year_n, 1)})
        g.concerns = sorted(rows, key=lambda r: -r["pct"])[:3]

    # (b) Biggest significant change between the last two complete years.
    if g.previous:
        prev = d[d["survey_year"] == g.previous]
        cands, raw_p = [], []
        for code in labels:
            k1 = int(prev["themes"].apply(lambda s, c=code: c in s).sum())
            k2 = int(cur["themes"].apply(lambda s, c=code: c in s).sum())
            if k1 + k2 < min_n:
                continue
            t = stats.chi_square(np.array([[k1, len(prev) - k1], [k2, len(cur) - k2]]))
            p1, p2 = 100 * k1 / len(prev), 100 * k2 / len(cur)
            cands.append({"code": code, "label": labels[code], "short": FX.short(code),
                          "from": round(p1, 1), "to": round(p2, 1),
                          "diff": round(p2 - p1, 1), "n_from": len(prev), "n_to": len(cur)})
            raw_p.append(t["p_value"])
        for c, p in zip(cands, stats.holm(raw_p)):
            c["p_holm"] = p
        sig = [c for c in cands if not math.isnan(c["p_holm"]) and c["p_holm"] < alpha]
        if sig:
            g.change = max(sig, key=lambda c: abs(c["diff"]))
        else:
            g.no_change_text = f"No significant changes since {g.previous}."
    return g
