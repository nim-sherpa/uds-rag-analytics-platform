"""
Facts: what an answer is allowed to say, computed by code.

For each analysis result this module produces
  - the numbers an answer may quote (every count, %, base, confidence limit,
    year, plus a few derived differences),
  - which change-words are allowed (rose/fell only for a significant trend
    in that direction; higher/lower only where the comparison is supported),
  - the TEMPLATE key-insight sentence (used when no AI is used, or when the
    AI's sentence fails validation),
  - the chart title (a finding, per the Ask Husky chart rules).

Nothing here calls an AI model.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from ..analytics import guard
from ..analytics.queries import Result
from . import router as RT


@dataclass
class Facts:
    lines: list[str] = field(default_factory=list)     # human-readable facts sent to the writer
    numbers: set[float] = field(default_factory=set)   # every number an answer may use
    years: set[int] = field(default_factory=set)
    allow_up: bool = False          # rose / increased ...
    allow_down: bool = False        # fell / declined ...
    allow_compare: bool = False     # higher / lower / more / less ...
    allow_significant: bool = False
    allow_stable: bool = False      # steady / no clear change
    order: dict[str, float] = field(default_factory=dict)   # label -> value, for direction checks
    template: str = ""
    chart_title: str = ""
    measure: str = ""               # what the numbers are, in words (sent to the writer)
    must_mention: list[str] = field(default_factory=list)   # the insight must name the measure
    kind: str = ""                  # ranking | single | groups | trend | two_years | composition

    def add(self, *vals) -> None:
        for v in vals:
            if v is None or (isinstance(v, float) and pd.isna(v)):
                continue
            self.numbers.add(float(v))

    def merge(self, other: "Facts") -> None:
        self.lines += other.lines
        self.numbers |= other.numbers
        self.years |= other.years
        for k in ("allow_up", "allow_down", "allow_compare", "allow_significant", "allow_stable"):
            setattr(self, k, getattr(self, k) or getattr(other, k))
        self.order.update(other.order)


def _pct(x) -> str:
    return f"{float(x):.1f}%"


def _n(x) -> str:
    return f"{int(x):,}"


DISPLAY = {"Undergraduate": "undergraduates", "Graduate": "graduate students",
           "Law": "law students", "Female": "women", "Male": "men"}


def _group_label(value) -> str:
    """How a group reads in a sentence ("undergraduates", not "Undergraduate")."""
    return DISPLAY.get(str(value), str(value))


def _sig(tests: list[dict], test_name: str | None = None) -> dict | None:
    for t in tests or []:
        if (test_name is None or t.get("test") == test_name) and t.get("significant"):
            return t
    return None


def _table_numbers(f: Facts, r: Result) -> None:
    f.add(r.base_n)
    for col in ("n", "base", "pct", "ci_low", "ci_high"):
        if col in r.table:
            f.add(*r.table[col].tolist())
    f.years |= set(int(y) for y in r.years)


def _effect_words(t: dict) -> str:
    eff = t.get("effect")
    return f" ({eff} effect)" if eff else ""


# --- per result shape -----------------------------------------------------------

def ranking(r: Result) -> Facts:
    f = Facts(kind="ranking", allow_compare=True)
    _table_numbers(f, r)
    t = r.table.sort_values("pct", ascending=False)
    for _, row in t.iterrows():
        f.lines.append(f"{short(row['theme_code'])}: {_pct(row['pct'])} of answers "
                       f"({_n(row['n'])} of {_n(row['base'])})")
        f.order[row["theme"]] = float(row["pct"])
        f.order[short(row["theme_code"])] = float(row["pct"])
    top = t.head(3).to_dict("records")
    if len(top) >= 3:
        f.template = (f"The most common advantage mentioned is {top[0]['theme']} "
                      f"({_pct(top[0]['pct'])} of {_n(r.base_n)} answers), followed by "
                      f"{top[1]['theme']} ({_pct(top[1]['pct'])}) and {top[2]['theme']} "
                      f"({_pct(top[2]['pct'])}).")
    elif top:
        f.template = f"{top[0]['theme']} is mentioned in {_pct(top[0]['pct'])} of {_n(r.base_n)} answers."
    f.chart_title = (f"{top[0]['theme']} is the most mentioned advantage ({_pct(top[0]['pct'])})"
                     if top else r.title)
    return f


def concerns(r: Result) -> Facts:
    f = Facts(kind="ranking", allow_compare=True)
    _table_numbers(f, r)
    t = r.table.sort_values("pct", ascending=False)
    for _, row in t.iterrows():
        f.lines.append(f"{short(row['theme_code'])}: criticised in {_pct(row['pct'])} of answers "
                       f"({_n(row['n'])} of {_n(row['base'])})")
        f.order[row["theme"]] = float(row["pct"])
        f.order[short(row["theme_code"])] = float(row["pct"])
    top = t.head(3).to_dict("records")
    yrs = guard._years_text(sorted(set(int(y) for y in r.years)))
    names = [f"{x['theme']} ({_pct(x['pct'])})" for x in top]
    lead = (", ".join(names[:-1]) + f" and {names[-1]}") if len(names) > 1 else names[0]
    f.template = (f"Among {yrs} graduates, the areas most often criticised are {lead} of "
                  f"{_n(r.base_n)} answers.")
    f.chart_title = f"{top[0]['theme']} is the most common concern ({_pct(top[0]['pct'])})"
    return f


def single_theme(r: Result) -> Facts:
    f = Facts(kind="single", allow_compare=True)
    _table_numbers(f, r)
    row = r.table.iloc[0]
    f.lines.append(f"{short(row['theme_code'])}: {_pct(row['pct'])} of answers ({_n(row['n'])} of {_n(row['base'])}); "
                   f"95% confidence range {row['ci_low']}–{row['ci_high']}%")
    f.order[row["theme"]] = float(row["pct"])
    f.template = (f"{_pct(row['pct'])} of answers ({_n(row['n'])} of {_n(row['base'])}) mention "
                  f"{row['theme']}.")
    f.chart_title = f"{_pct(row['pct'])} mention {row['theme']}"
    return f


def groups(r: Result, value_col: str, value: str, label: str) -> Facts:
    """One value (a category, or stance = yes) compared across groups."""
    by = r.by
    name = guard.LABELS.get(by, by)
    f = Facts(kind="groups")
    _table_numbers(f, r)
    t = r.table[r.table[value_col] == value] if value_col in r.table else r.table
    t = t.sort_values("pct", ascending=False)
    for _, row in t.iterrows():
        f.lines.append(f"{_group_label(row[by])}: {_pct(row['pct'])} ({_n(row['n'])} of {_n(row['base'])})")
        f.order[str(row[by])] = float(row["pct"])
        f.order[_group_label(row[by])] = float(row["pct"])
    sig = None
    for tt in r.tests:
        if tt.get("significant") and (tt.get("theme_code") in (None, value)):
            sig = tt
            break
    hi, lo = t.iloc[0], t.iloc[-1]
    if len(t) >= 2:
        diff = round(float(hi["pct"]) - float(lo["pct"]), 1)
        f.add(diff)
        f.lines.append(f"Gap between highest and lowest: {diff} percentage points")
    if sig and len(t) >= 2:
        f.allow_compare = f.allow_significant = True
        f.lines.append(f"The difference between groups is statistically significant{_effect_words(sig)}.")
        f.template = (f"{label} is highest among {_group_label(hi[by])} ({_pct(hi['pct'])}) and "
                      f"lowest among {_group_label(lo[by])} ({_pct(lo['pct'])}); the difference by {name.lower()} is "
                      f"statistically significant{_effect_words(sig)}.")
        f.chart_title = f"{label}: highest among {_group_label(hi[by])} ({_pct(hi['pct'])})"
    elif len(t) >= 2:
        f.allow_stable = True
        f.lines.append("The difference between groups is not statistically significant.")
        f.template = (f"{label} is about the same across {name.lower()} groups "
                      f"({_pct(lo['pct'])} to {_pct(hi['pct'])}); the gap is not statistically "
                      f"significant.")
        f.chart_title = f"{label}: about the same by {name.lower()}"
    else:
        f.template = (f"{label}: {_pct(hi['pct'])} among {_group_label(hi[by])} (the only group "
                      "large enough to report).")
        f.chart_title = f"{label} among {_group_label(hi[by])}"
    return f


def trend(r: Result, label: str) -> Facts:
    f = Facts(kind="trend")
    _table_numbers(f, r)
    t = r.table.sort_values("survey_year")
    for _, row in t.iterrows():
        f.lines.append(f"{int(row['survey_year'])}: {_pct(row['pct'])} ({_n(row['n'])} of {_n(row['base'])})")
        f.order[str(int(row["survey_year"]))] = float(row["pct"])
    first, last = t.iloc[0], t.iloc[-1]
    diff = round(float(last["pct"]) - float(first["pct"]), 1)
    f.add(diff, abs(diff))
    y0, y1 = int(first["survey_year"]), int(last["survey_year"])
    lo, hi = t["pct"].min(), t["pct"].max()
    tr = _sig(r.tests, "Cochran-Armitage trend")
    if len(t) == 2:
        return two_years(f, r, label, first, last)
    if tr:
        up = tr.get("direction") == "up"
        f.allow_up, f.allow_down = up, not up
        f.allow_significant = f.allow_compare = True
        word = "rose" if up else "fell"
        f.lines.append(f"There is a statistically significant {'upward' if up else 'downward'} trend.")
        f.template = (f"{label} {word} from {_pct(first['pct'])} in {y0} to {_pct(last['pct'])} in "
                      f"{y1}; the {'upward' if up else 'downward'} trend is statistically significant.")
        f.chart_title = f"{label} {word} from {_pct(first['pct'])} to {_pct(last['pct'])} ({y0}–{y1})"
    else:
        f.allow_stable = True
        anydiff = _sig(r.tests, "chi-square")
        f.lines.append("There is no statistically significant steady trend"
                       + (" (years do differ, but without a steady direction)." if anydiff else "."))
        if anydiff:
            # lo / hi are the lowest and highest YEARLY values, not the first and last
            f.template = (f"{label} varied from year to year between {y0} and {y1} (yearly "
                          f"values between {_pct(lo)} and {_pct(hi)}), with no statistically "
                          f"significant steady direction.")
            f.chart_title = f"{label}: no steady direction, {y0}–{y1}"
        else:
            f.template = (f"{label} stayed about the same from {y0} to {y1} (yearly values "
                          f"between {_pct(lo)} and {_pct(hi)}); there is no statistically "
                          f"significant trend.")
            f.chart_title = f"{label}: about the same, {y0}–{y1}"
    return f


def two_years(f: Facts, r: Result, label: str, first, last) -> Facts:
    from ..analytics import stats
    import numpy as np
    f.kind = "two_years"
    y0, y1 = int(first["survey_year"]), int(last["survey_year"])
    c = stats.chi_square(np.array([[first["n"], first["base"] - first["n"]],
                                   [last["n"], last["base"] - last["n"]]]))
    p = c.get("p_value")
    if p is not None and not pd.isna(p) and p < 0.05:
        up = float(last["pct"]) > float(first["pct"])
        f.allow_up, f.allow_down = up, not up
        f.allow_compare = f.allow_significant = True
        f.lines.append(f"The change from {y0} to {y1} is statistically significant.")
        f.template = (f"{label} {'rose' if up else 'fell'} from {_pct(first['pct'])} in {y0} to "
                      f"{_pct(last['pct'])} in {y1}, a statistically significant change.")
        f.chart_title = f"{label}: {_pct(first['pct'])} in {y0} vs {_pct(last['pct'])} in {y1}"
    else:
        f.allow_stable = True
        f.lines.append(f"The change from {y0} to {y1} is not statistically significant.")
        f.template = (f"{label} was about the same in {y0} ({_pct(first['pct'])}) and {y1} "
                      f"({_pct(last['pct'])}); the difference is not statistically significant.")
        f.chart_title = f"{label}: about the same in {y0} and {y1}"
    return f


def composition(r: Result, col: str, what: str) -> Facts:
    """Stance / sentiment / length mix for one scope."""
    f = Facts(kind="composition", allow_compare=True)
    _table_numbers(f, r)
    t = r.table.sort_values("pct", ascending=False)
    for _, row in t.iterrows():
        f.lines.append(f"{row[col]}: {_pct(row['pct'])} ({_n(row['n'])} of {_n(row['base'])})")
        f.order[str(row[col])] = float(row["pct"])
    p = dict(zip(r.table[col], r.table["pct"]))
    if what == "stance":
        f.template = (f"{_pct(p.get('yes', 0))} of answers say Northeastern graduates have an "
                      f"advantage, {_pct(p.get('no', 0))} say they don't, and "
                      f"{_pct(p.get('mixed', 0))} give a mixed view.")
        f.chart_title = f"{_pct(p.get('yes', 0))} say graduates have an advantage"
    elif what == "sentiment":
        f.template = (f"{_pct(p.get('positive', 0))} of answers are positive about Northeastern, "
                      f"{_pct(p.get('neutral', 0))} neutral and {_pct(p.get('negative', 0))} negative.")
        f.chart_title = f"{_pct(p.get('positive', 0))} of answers are positive"
    else:
        d = next((v for k, v in p.items() if str(k).startswith("detailed")), 0)
        s = next((v for k, v in p.items() if str(k).startswith("very short")), 0)
        f.template = (f"{_pct(d)} of answers are detailed (11 or more words) and {_pct(s)} are "
                      f"very short (3 words or fewer).")
        f.chart_title = f"{_pct(d)} of answers are detailed"
    return f


def category_sentiment(r: Result) -> Facts:
    f = Facts(kind="composition", allow_compare=True)
    _table_numbers(f, r)
    for code, g in r.table.groupby("theme_code", sort=False):
        p = dict(zip(g["sentiment"], g["pct"]))
        f.lines.append(f"{short(code)}: {_pct(p.get('positive', 0))} positive, {_pct(p.get('neutral', 0))} "
                       f"neutral, {_pct(p.get('negative', 0))} negative (of {_n(g['base'].iloc[0])})")
    first = r.table["theme"].iloc[0]
    g = r.table[r.table["theme"] == first]
    p = dict(zip(g["sentiment"], g["pct"]))
    f.template = (f"Answers that mention {first} are {_pct(p.get('positive', 0))} positive and "
                  f"{_pct(p.get('negative', 0))} negative about it.")
    f.chart_title = f"{first}: {_pct(p.get('positive', 0))} positive"
    return f


def quotes_only(n_shown: int, n_relevant: int, n_years: int, topic: str, limited: bool) -> Facts:
    f = Facts(kind="quotes")
    f.add(n_shown, n_relevant, n_years)
    if limited:
        f.lines.append(f"Only {n_relevant} answers mention this (too few for percentages or trends).")
        f.template = (f"Only {_n(n_relevant)} answers mention {topic}, so there are no percentages "
                      f"or trends; here {'is' if n_shown == 1 else 'are'} {n_shown} of them.")
    else:
        f.lines.append(f"{n_shown} representative answers shown, from {n_years} survey years.")
        f.template = (f"Here are {n_shown} representative answers about {topic}, from {n_years} "
                      f"survey year{'s' if n_years != 1 else ''}.")
    return f


def short(code: str) -> str:
    """Short everyday name of a category, for sentences ("co-op", "criticism")."""
    return RT.vocab().get("short_names", {}).get(code, code.replace("_", " "))


def _measure(plan: RT.Plan, f: Facts) -> Facts:
    """Say what the numbers measure, and which words must appear in an insight."""
    v = RT.vocab()
    phrase = ""
    if plan.intent in (RT.THEME, RT.TREND) and plan.metric == "theme" and plan.themes:
        code = plan.themes[0]
        phrase = f"the share of answers mentioning {short(code)}"
        f.measure = (f"how many answers mention {short(code)} ({fr_label(code)}). It counts what "
                     "graduates wrote, not participation, outcomes or agreement")
        f.must_mention = [short(code)] + list(v["themes"].get(code, [])) + fr_label(code).lower().split(" / ")
    elif plan.metric == "stance" or plan.intent == RT.STANCE:
        phrase = "the share of answers saying graduates have an advantage"
        f.measure = "how many answers say Northeastern graduates have an advantage over their peers"
        f.must_mention = ["advantage", "advantages"]
    elif plan.intent == RT.CATEGORY_SENTIMENT:
        code = plan.themes[0] if plan.themes else ""
        phrase = f"how positively answers talk about {short(code)}"
        f.measure = (f"among answers that mention {short(code)}, how many are positive, neutral or "
                     "negative about it")
        f.must_mention = ["positive", "negative", "neutral"]
    elif plan.metric == "sentiment" or plan.intent == RT.SENTIMENT:
        phrase = "the share of positive answers"
        f.measure = "how many answers view Northeastern positively, neutrally or negatively"
        f.must_mention = ["positive", "negative", "neutral"]
    elif plan.intent == RT.LENGTH:
        phrase = "the share of detailed answers"
        f.measure = "how long the answers are (very short, moderate, detailed)"
        f.must_mention = ["detailed", "short", "length"]
    elif plan.intent == RT.CONCERNS:
        phrase = "the share of answers criticising each area"
        f.measure = ("how many answers criticise each area (a negative mention), as a share of "
                     "all answers; an answer can criticise several")
        f.must_mention = ["concern", "concerns", "criticised", "criticized", "criticise",
                          "criticize", "criticism", "criticisms", "negative"]
    elif plan.intent == RT.RANKING:
        phrase = "the share of answers mentioning each advantage"
        f.measure = "how many answers mention each category (an answer can mention several)"
    if f.measure:
        f.lines.insert(0, f"What the numbers are: {f.measure}. Call it: {phrase}.")
    return f


def fr_label(code: str) -> str:
    from ..analytics import frame as fr
    return fr.theme_labels().get(code, code)


def for_result(plan: RT.Plan, r: Result, theme_label: str | None = None) -> Facts:
    """Pick the right builder for a result, and say what it measures."""
    return _measure(plan, _for_result(plan, r, theme_label))


def _for_result(plan: RT.Plan, r: Result, theme_label: str | None = None) -> Facts:
    if plan.intent == RT.CONCERNS:
        return concerns(r)
    if plan.intent == RT.RANKING:
        return ranking(r)
    if plan.intent == RT.TREND:
        label = theme_label or {"stance": "The share saying graduates have an advantage",
                                "sentiment": "The share of positive answers"}.get(plan.metric, r.title)
        if plan.metric == "theme":
            label = f"The share mentioning {short(plan.themes[0])}"
        return trend(r, label)
    if plan.intent == RT.THEME:
        if r.by:
            code = plan.themes[0]
            return groups(r, "theme_code", code, f"The share mentioning {short(code)}")
        if len(plan.themes) == 1:
            return single_theme(r)
        return ranking(r)
    if plan.intent == RT.STANCE:
        if r.by:
            return groups(r, "stance", "yes", "The share saying graduates have an advantage")
        return composition(r, "stance", "stance")
    if plan.intent == RT.SENTIMENT:
        if r.by:
            return groups(r, "sentiment", "positive", "The share of positive answers")
        return composition(r, "sentiment", "sentiment")
    if plan.intent == RT.LENGTH:
        if r.by:
            return groups(r, "length", "detailed (11+ words)", "The share of detailed answers")
        return composition(r, "length", "length")
    if plan.intent == RT.CATEGORY_SENTIMENT:
        return category_sentiment(r)
    raise ValueError(f"no facts builder for {plan.intent}")
