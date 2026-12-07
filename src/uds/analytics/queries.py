"""
Typed analytics functions. Each one:

  1. asks the availability guard about every field it groups or filters by,
  2. states its denominator ("analyzable responses" unless said otherwise),
  3. computes counts, percentages and 95% Wilson intervals in code,
  4. hides groups smaller than analytics.min_cell_size,
  5. runs a significance test when it compares groups,
  6. returns a Result carrying the table AND every caveat that applies.

Nothing here writes, and no response text is read.
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Iterable

import numpy as np
import pandas as pd

from . import frame as fr
from . import guard, stats

NOT_AVAILABLE = "Not Available"

# Standing caveats for fields, shown whenever the field is used.
FIELD_CAVEATS = {
    "gender": "Gender is recorded as Male/Female only, so graduates of other genders "
              "aren't represented.",
    "race": "Race/ethnicity uses federal IPEDS reporting categories. 'Non-Resident Alien' "
            "is one of those categories, not a citizenship field.",
    "program_group": "Programs are grouped into 15 subject areas (UDS-approved roll-up, "
                     "v1.0); combined majors count under their first subject.",
    "credential": "Degree level comes from the program's degree abbreviation.",
    "age_at_graduation": "Age is only recorded in 2017, 2019, 2023 and 2026, so it can't "
                         "show a year-by-year trend.",
    "campus": "Campus is only recorded from 2023 on.",
    "college": "College of Computer & Information Science (CCIS) is counted as Khoury "
               "College of Computer Sciences (UDS-confirmed merge).",
}

DENOMINATOR = "analyzable responses (excludes blank and non-answers such as 'n/a')"


@dataclass
class Result:
    title: str
    status: str                       # ok | unavailable | empty
    table: pd.DataFrame = field(default_factory=pd.DataFrame)
    base_n: int = 0
    denominator: str = DENOMINATOR
    label_version: str = ""
    years: list[int] = field(default_factory=list)
    filters: dict = field(default_factory=dict)
    by: str | None = None
    caveats: list[str] = field(default_factory=list)
    tests: list[dict] = field(default_factory=list)
    reason: str = ""                  # why unavailable / empty
    suppressed: list = field(default_factory=list)   # groups hidden (fewer than min_cell_size)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["table"] = self.table.replace({np.nan: None}).to_dict(orient="records")
        return d


# ---------------------------------------------------------------------------
# Shared preparation
# ---------------------------------------------------------------------------

@dataclass
class _Scope:
    df: pd.DataFrame
    years: list[int]
    caveats: list[str]
    min_n: int
    version: str


def _as_list(v) -> list:
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple, set, frozenset)) else [v]


def _prepare(conn: sqlite3.Connection, title: str, *, by: str | None,
             filters: dict | None, years: Iterable[int] | None,
             df: pd.DataFrame | None, need_labels: bool = True) -> _Scope | Result:
    cfg = fr.settings()
    df = df if df is not None else fr.load(conn)
    version = df.attrs.get("label_version", fr.label_version())
    filters = {guard.canonical(k): v for k, v in (filters or {}).items()}
    by = guard.canonical(by) if by else None
    years = sorted(set(years)) if years else guard.dataset_years(conn)
    caveats: list[str] = []

    def fail(reason: str, status: str = "unavailable") -> Result:
        return Result(title, status, reason=reason, label_version=version,
                      years=years, filters=filters, by=by)

    # 1. Guard every field used, narrowing the years as needed.
    for f in ([by] if by else []) + list(filters):
        if f == "survey_year":
            continue
        a = guard.check(conn, f, years)
        if not a.ok:
            return fail(a.reason)
        if a.excluded_years:
            years = a.years
            caveats.append(a.reason)
        if f in FIELD_CAVEATS:
            caveats.append(FIELD_CAVEATS[f])
    if "survey_year" in filters:
        years = [y for y in years if y in {int(v) for v in _as_list(filters["survey_year"])}]
        if not years:
            return fail("No survey years left after the year filter.", "empty")

    d = df[df["survey_year"].isin(years) & (df["is_analyzable"] == 1)]

    # 2. Filters (case-insensitive exact match on values).
    for f, want in filters.items():
        if f == "survey_year":
            continue
        col = d[f].astype(str)
        wanted = {str(w).strip().lower() for w in _as_list(want)}
        mask = col.str.lower().isin(wanted)
        if not mask.any():
            known = df[f].astype(str).value_counts().index
            known = [k for k in known if k != NOT_AVAILABLE][:12]
            return fail(f"No responses have {guard.LABELS.get(f, f)} = "
                        f"{', '.join(map(str, _as_list(want)))}. Values in the data include: "
                        f"{'; '.join(known)}.", "empty")
        d = d[mask]

    # 3. Drop rows where the grouping field isn't recorded.
    if by and by != "survey_year":
        missing = d[by].isna() | (d[by].astype(str) == NOT_AVAILABLE)
        if missing.any():
            caveats.append(f"{int(missing.sum()):,} responses with no {guard.LABELS[by].lower()} "
                           "recorded are left out.")
            d = d[~missing]

    # 4. Responses this label version hasn't labelled yet.
    if need_labels:
        unl = ~d["labelled"]
        if unl.any():
            caveats.append(f"{int(unl.sum()):,} of {len(d):,} responses in scope have no labels "
                           f"from '{version}' yet and are left out.")
            d = d[~unl]

    if d.empty:
        return fail("No responses match these filters.", "empty")

    short = d["is_short"].mean() * 100
    caveats.append(f"{short:.0f}% of these answers are very short (3 words or fewer).")
    return _Scope(d, years, caveats, int(cfg["min_cell_size"]), version)


def scope(conn: sqlite3.Connection, *, filters: dict | None = None,
          years: Iterable[int] | None = None, df: pd.DataFrame | None = None,
          need_labels: bool = False) -> "_Scope | Result":
    """
    The analyzable responses matching `filters` and `years`, after the
    availability guard. Returns a Result (unavailable/empty) when the guard
    refuses. Used by retrieval so quotes obey exactly the analytics rules.
    """
    return _prepare(conn, "Scope", by=None, filters=filters, years=years, df=df,
                    need_labels=need_labels)


def _small(d: pd.DataFrame, by: str, min_n: int) -> list:
    """Group values with too few responses to show (kept so charts can say so)."""
    sizes = d[by].value_counts()
    return sorted((g for g, n in sizes.items() if n < min_n), key=str)


def _groups(d: pd.DataFrame, by: str, min_n: int) -> tuple[list, list[str]]:
    """Group values to report, and a caveat naming the ones too small to show."""
    sizes = d[by].value_counts()
    if by == "survey_year":
        sizes = sizes.sort_index()
    keep = [g for g, n in sizes.items() if n >= min_n]
    small = [(g, n) for g, n in sizes.items() if n < min_n]
    notes = []
    if small:
        shown = ", ".join(f"{g} (n={n})" for g, n in small[:8])
        more = f" and {len(small) - 8} more" if len(small) > 8 else ""
        notes.append(f"Not shown because fewer than {min_n} responses: {shown}{more}.")
    if len(keep) == 1 and by != "survey_year":
        notes.append("Only one group has enough responses, so no comparison is possible.")
    return keep, notes


def _row(k: int, n: int, conf: float) -> dict:
    lo, hi = stats.wilson(k, n, conf)
    return {"n": int(k), "base": int(n), "pct": round(100 * k / n, 1) if n else math.nan,
            "ci_low": round(lo, 1), "ci_high": round(hi, 1)}


def _finish(title: str, sc: _Scope, table: pd.DataFrame, *, filters, by,
            tests=None, extra_caveats=(), suppressed=None) -> Result:
    extra_caveats = list(extra_caveats)
    if any(t.get("significant") and t.get("effect") == "negligible" for t in tests or []):
        extra_caveats.append(
            "Some differences are statistically significant but negligible in size: with "
            "this many responses, even very small gaps pass the test. Read the effect size, "
            "not just the p-value.")
    return Result(title, "ok", table=table, base_n=len(sc.df), label_version=sc.version,
                  years=sc.years, filters=filters or {}, by=by,
                  caveats=sc.caveats + list(extra_caveats), tests=tests or [],
                  suppressed=list(suppressed or []))


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------

def overview(conn: sqlite3.Connection, filters: dict | None = None,
             years: Iterable[int] | None = None, df: pd.DataFrame | None = None) -> dict:
    """Corpus counts for the scope: responses, analyzable, labelled, length mix."""
    df = df if df is not None else fr.load(conn)
    yrs = sorted(set(years)) if years else guard.dataset_years(conn)
    d = df[df["survey_year"].isin(yrs)]
    for f, want in (filters or {}).items():
        f = guard.canonical(f)
        d = d[d[f].astype(str).str.lower().isin({str(w).lower() for w in _as_list(want)})]
    a = d[d["is_analyzable"] == 1]
    return {"years": yrs, "responses": len(d), "analyzable": len(a),
            "non_answers": int(len(d) - len(a)), "labelled": int(a["labelled"].sum()),
            "label_version": df.attrs.get("label_version"),
            "pct_very_short": round(100 * a["is_short"].mean(), 1) if len(a) else None}


def distribution(conn: sqlite3.Connection, metric: str, *, by: str | None = None,
                 filters: dict | None = None, years: Iterable[int] | None = None,
                 df: pd.DataFrame | None = None) -> Result:
    """Stance or sentiment mix, optionally compared across groups."""
    if metric not in ("stance", "sentiment"):
        raise ValueError("metric must be 'stance' or 'sentiment'")
    values = fr.STANCES if metric == "stance" else fr.SENTIMENTS
    title = f"{metric.title()} breakdown" + (f" by {guard.LABELS.get(guard.canonical(by), by)}" if by else "")
    sc = _prepare(conn, title, by=by, filters=filters, years=years, df=df)
    if isinstance(sc, Result):
        return sc
    conf = float(fr.settings()["confidence_level"])
    by = guard.canonical(by) if by else None
    extra = []
    if metric == "sentiment":
        extra.append("Sentiment is the respondent's judgment of whether NU graduates have an "
                     "advantage (UDS-confirmed definition), not the emotional tone of the writing.")
    if metric == "stance":
        extra.append("'Unclear' is reported separately, not folded into yes or no.")

    rows, tests = [], []
    if not by:
        d = sc.df
        for v in values:
            rows.append({metric: v, **_row(int((d[metric] == v).sum()), len(d), conf)})
        return _finish(title, sc, pd.DataFrame(rows), filters=filters, by=by, extra_caveats=extra)

    keep, notes = _groups(sc.df, by, sc.min_n)
    if not keep:
        return Result(title, "empty", reason=notes[0] if notes else "No groups to compare.",
                      label_version=sc.version, years=sc.years, filters=filters or {}, by=by)
    counts = []
    for g in keep:
        d = sc.df[sc.df[by] == g]
        cs = [int((d[metric] == v).sum()) for v in values]
        counts.append(cs)
        for v, k in zip(values, cs):
            rows.append({by: g, metric: v, **_row(k, len(d), conf)})
    if len(keep) >= 2:
        t = stats.chi_square(np.array(counts))
        alpha = float(fr.settings()["significance_alpha"])
        tests.append({"test": "chi-square", "question": f"Does the {metric} mix differ by "
                      f"{guard.LABELS[by].lower()}?", **t,
                      "significant": bool(t["p_value"] < alpha) if not math.isnan(t["p_value"]) else False})
        if t["small_expected"]:
            extra.append("Some groups have very few responses in a category, so the "
                         "significance test is approximate.")
    return _finish(title, sc, pd.DataFrame(rows), filters=filters, by=by, tests=tests,
                   extra_caveats=notes + extra, suppressed=_small(sc.df, by, sc.min_n))


def theme_share(conn: sqlite3.Connection, *, themes: Iterable[str] | None = None,
                by: str | None = None, filters: dict | None = None,
                years: Iterable[int] | None = None, df: pd.DataFrame | None = None) -> Result:
    """Share of responses mentioning each category, optionally by group."""
    labels = fr.theme_labels()
    codes = list(themes) if themes else list(labels)
    unknown = [c for c in codes if c not in labels]
    if unknown:
        return Result("Category share", "unavailable",
                      reason=f"Unknown category code(s): {', '.join(unknown)}. "
                             f"Known: {', '.join(labels)}.")
    title = "Category share" + (f" by {guard.LABELS.get(guard.canonical(by), by)}" if by else "")
    sc = _prepare(conn, title, by=by, filters=filters, years=years, df=df)
    if isinstance(sc, Result):
        return sc
    conf = float(fr.settings()["confidence_level"])
    alpha = float(fr.settings()["significance_alpha"])
    by = guard.canonical(by) if by else None
    extra = ["A response can mention several categories, so shares don't add up to 100%."]

    rows, tests = [], []
    if not by:
        d = sc.df
        for c in codes:
            k = int(d["themes"].apply(lambda s, c=c: c in s).sum())
            rows.append({"theme_code": c, "theme": labels[c], **_row(k, len(d), conf)})
        table = pd.DataFrame(rows).sort_values("pct", ascending=False, ignore_index=True)
        return _finish(title, sc, table, filters=filters, by=by, extra_caveats=extra)

    keep, notes = _groups(sc.df, by, sc.min_n)
    if not keep:
        return Result(title, "empty", reason=notes[0] if notes else "No groups to compare.",
                      label_version=sc.version, years=sc.years, filters=filters or {}, by=by)
    raw_p = []
    for c in codes:
        table = []
        for g in keep:
            d = sc.df[sc.df[by] == g]
            k = int(d["themes"].apply(lambda s, c=c: c in s).sum())
            table.append([k, len(d) - k])
            rows.append({by: g, "theme_code": c, "theme": labels[c], **_row(k, len(d), conf)})
        t = stats.chi_square(np.array(table)) if len(keep) >= 2 else {"p_value": math.nan}
        raw_p.append(t["p_value"])
        tests.append({"test": "chi-square", "theme_code": c, "theme": labels[c],
                      "question": f"Does mention of '{labels[c]}' differ by "
                                  f"{guard.LABELS[by].lower()}?", **t})
    for t, p in zip(tests, stats.holm(raw_p)):
        t["p_holm"] = p
        t["significant"] = bool(p < alpha) if not math.isnan(p) else False
    if len(codes) > 1:
        extra.append(f"{len(codes)} categories were tested at once; p-values are "
                     "Holm-adjusted so chance differences aren't reported as real.")
    return _finish(title, sc, pd.DataFrame(rows), filters=filters, by=by, tests=tests,
                   extra_caveats=notes + extra, suppressed=_small(sc.df, by, sc.min_n))


def trend(conn: sqlite3.Connection, metric: str, value: str, *,
          filters: dict | None = None, years: Iterable[int] | None = None,
          df: pd.DataFrame | None = None) -> Result:
    """
    Share of responses with `value` per survey year, e.g.
    trend(conn, "theme", "co_op_experiential") or trend(conn, "stance", "yes").
    """
    if metric not in ("stance", "sentiment", "theme"):
        raise ValueError("metric must be 'stance', 'sentiment' or 'theme'")
    labels = fr.theme_labels()
    allowed = {"stance": fr.STANCES, "sentiment": fr.SENTIMENTS, "theme": list(labels)}[metric]
    if value not in allowed:
        return Result(f"Trend of {value}", "unavailable",
                      reason=f"'{value}' isn't a {metric} value. Use one of: {', '.join(allowed)}.")
    name = labels[value] if metric == "theme" else f"{metric} = {value}"
    title = f"Trend by year: {name}"
    sc = _prepare(conn, title, by="survey_year", filters=filters, years=years, df=df)
    if isinstance(sc, Result):
        return sc
    conf = float(fr.settings()["confidence_level"])
    alpha = float(fr.settings()["significance_alpha"])

    hit = (sc.df["themes"].apply(lambda s: value in s) if metric == "theme"
           else sc.df[metric] == value)
    keep, notes = _groups(sc.df, "survey_year", sc.min_n)
    rows, ks, ns = [], [], []
    for y in keep:
        m = sc.df["survey_year"] == y
        k, n = int(hit[m].sum()), int(m.sum())
        ks.append(k), ns.append(n)
        rows.append({"survey_year": int(y), **_row(k, n, conf)})
    tests = []
    if len(keep) >= 3:
        t = stats.trend_test(ks, ns, [float(y) for y in keep])
        c = stats.chi_square(np.array([[k, n - k] for k, n in zip(ks, ns)]))
        tests.append({"test": "Cochran-Armitage trend", "question":
                      f"Is there a steady rise or fall in '{name}' over the years?", **t,
                      "significant": bool(t["p_value"] < alpha) if not math.isnan(t["p_value"]) else False})
        tests.append({"test": "chi-square", "question": f"Does '{name}' differ between years at all?",
                      **c, "significant": bool(c["p_value"] < alpha) if not math.isnan(c["p_value"]) else False})
    extra = notes + ["Each year is a different graduating cohort, not the same people over time."]
    return _finish(title, sc, pd.DataFrame(rows), filters=filters, by="survey_year",
                   tests=tests, extra_caveats=extra,
                   suppressed=_small(sc.df, "survey_year", sc.min_n))


def response_length(conn: sqlite3.Connection, *, by: str | None = None,
                    filters: dict | None = None, years: Iterable[int] | None = None,
                    df: pd.DataFrame | None = None) -> Result:
    """Very short (<=3 words) vs moderate vs detailed (>=11 words) answers."""
    title = "Answer length" + (f" by {guard.LABELS.get(guard.canonical(by), by)}" if by else "")
    sc = _prepare(conn, title, by=by, filters=filters, years=years, df=df, need_labels=False)
    if isinstance(sc, Result):
        return sc
    conf = float(fr.settings()["confidence_level"])
    by = guard.canonical(by) if by else None
    sc.caveats = [c for c in sc.caveats if "very short" not in c]

    def bucket(d):
        return {"very short (3 words or fewer)": int(d["is_short"].sum()),
                "moderate (4-10 words)": int(((d["is_short"] == 0) & (d["is_detailed"] == 0)).sum()),
                "detailed (11+ words)": int(d["is_detailed"].sum())}
    rows, tests, notes = [], [], []
    if not by:
        for k, v in bucket(sc.df).items():
            rows.append({"length": k, **_row(v, len(sc.df), conf)})
    else:
        keep, notes = _groups(sc.df, by, sc.min_n)
        counts = []
        for g in keep:
            d = sc.df[sc.df[by] == g]
            b = bucket(d)
            counts.append(list(b.values()))
            for k, v in b.items():
                rows.append({by: g, "length": k, **_row(v, len(d), conf)})
        if len(keep) >= 2:
            t = stats.chi_square(np.array(counts))
            alpha = float(fr.settings()["significance_alpha"])
            tests.append({"test": "chi-square", "question": f"Does answer length differ by "
                          f"{guard.LABELS[by].lower()}?", **t,
                          "significant": bool(t["p_value"] < alpha) if not math.isnan(t["p_value"]) else False})
    return _finish(title, sc, pd.DataFrame(rows), filters=filters, by=by, tests=tests,
                   extra_caveats=notes, suppressed=_small(sc.df, by, sc.min_n) if by else [])


def category_sentiment(conn: sqlite3.Connection, *, themes: Iterable[str] | None = None,
                       filters: dict | None = None, years: Iterable[int] | None = None,
                       df: pd.DataFrame | None = None) -> Result:
    """How positively each category is talked about (per-category sentiment)."""
    title = "Sentiment within each category"
    df = df if df is not None else fr.load(conn)
    version = df.attrs.get("label_version", fr.label_version())
    asp = fr.aspects(conn, version)
    if asp.empty:
        return Result(title, "unavailable", label_version=version, reason=(
            f"The current labels ('{version}') don't include per-category sentiment. "
            "The Gemini labels do; this becomes available when analytics switches to them."))
    sc = _prepare(conn, title, by=None, filters=filters, years=years, df=df)
    if isinstance(sc, Result):
        return sc
    conf = float(fr.settings()["confidence_level"])
    labels = fr.theme_labels()
    codes = list(themes) if themes else list(labels)
    asp = asp[asp["response_id"].isin(sc.df["response_id"])]
    rows, notes, covered = [], [], []
    for c in codes:
        a = asp[asp["theme_code"] == c]
        mentions = int(sc.df["themes"].apply(lambda s, c=c: c in s).sum())
        if mentions:
            covered.append(len(a) / mentions)
        if len(a) < sc.min_n:
            if len(a):
                notes.append(f"{labels[c]}: only {len(a)} labelled mentions, not shown.")
            continue
        for v in ("positive", "neutral", "negative"):
            rows.append({"theme_code": c, "theme": labels[c], "sentiment": v,
                         **_row(int((a["sentiment"] == v).sum()), len(a), conf)})
    if covered:
        low = min(covered)
        notes.append(f"Per-category sentiment exists for {100 * low:.0f}%-"
                     f"{100 * max(covered):.0f}% of each category's mentions; mentions "
                     "without one are left out." if low < 0.99 else
                     "Per-category sentiment exists for (almost) every mention.")
    notes.append("'Disadvantage' and 'No advantage' are negative by definition, and "
                 "'Uncertain' is neutral by definition.")
    res = _finish(title, sc, pd.DataFrame(rows), filters=filters, by=None, extra_caveats=notes)
    res.denominator = "mentions of the category that have a per-category sentiment label"
    return res


def negative_mentions(conn: sqlite3.Connection, *, filters: dict | None = None,
                      years: Iterable[int] | None = None, df: pd.DataFrame | None = None,
                      exclude: Iterable[str] = ()) -> Result:
    """
    Top concerns: for each category, the share of ALL answers in scope that
    mention it negatively (per-category sentiment = negative). Categories
    in `exclude` (summary codes such as 'disadvantage_mentioned', which say
    THAT someone was critical, not WHAT about) and categories with fewer
    than min_cell_size negative mentions are left out.
    """
    title = "Areas most often criticised"
    df = df if df is not None else fr.load(conn)
    version = df.attrs.get("label_version", fr.label_version())
    asp = fr.aspects(conn, version)
    if asp.empty:
        return Result(title, "unavailable", label_version=version, reason=(
            f"The current labels ('{version}') don't include per-category sentiment, which "
            "is needed to tell what answers criticise."))
    sc = _prepare(conn, title, by=None, filters=filters, years=years, df=df)
    if isinstance(sc, Result):
        return sc
    conf = float(fr.settings()["confidence_level"])
    labels = fr.theme_labels()
    exclude = set(exclude)
    neg = asp[(asp["sentiment"] == "negative") & asp["response_id"].isin(sc.df["response_id"])]
    counts = neg.groupby("theme_code")["response_id"].nunique()
    rows, small = [], []
    for code, k in counts.items():
        if code in exclude or code not in labels:
            continue
        if k < sc.min_n:
            small.append(labels[code])
            continue
        rows.append({"theme_code": code, "theme": labels[code], **_row(int(k), len(sc.df), conf)})
    notes = ["Share of all answers in scope that criticise each area; an answer can "
             "criticise several."]
    if small:
        notes.append(f"Areas criticised in fewer than {sc.min_n} answers aren't shown.")
    if not rows:
        return Result(title, "empty", label_version=version, years=sc.years,
                      filters=filters or {}, reason=(
                          f"No area is criticised in at least {sc.min_n} answers in this scope."))
    table = pd.DataFrame(rows).sort_values("pct", ascending=False, ignore_index=True)
    res = _finish(title, sc, table, filters=filters, by=None, extra_caveats=notes)
    res.denominator = "analyzable responses; a category counts if it is mentioned negatively"
    return res
