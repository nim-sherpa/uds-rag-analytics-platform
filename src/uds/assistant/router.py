"""
Router: a plain-English question -> a structured plan, by rules in
config/assistant.yaml. No AI model is involved, so the same question always
gets the same analysis, and every decision can be tested.

The plan says WHAT to compute (intent, metric, categories, grouping,
filters, years) and flags anything that changes the answer's status
(privacy, out of scope, missing field, cause-and-effect wording, vague
comparison). Whether the data can support it is checked afterwards by the
availability guard, in answer.py.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from functools import lru_cache

from .. import config
from ..analytics import guard

# Intents
RANKING = "ranking"            # which categories are most common
THEME = "theme"                # share mentioning given categories (optionally by group)
TREND = "trend"                # share per year
STANCE = "stance"              # advantage yes / no / mixed
SENTIMENT = "sentiment"        # positive / neutral / negative
CATEGORY_SENTIMENT = "category_sentiment"
LENGTH = "length"              # short vs detailed answers
QUOTES = "quotes"              # examples only
CONCERNS = "concerns"          # areas most often criticised (negative mentions)
OVERVIEW = "overview"          # how many responses etc.
CANNOT = "cannot"              # privacy / out of scope / missing field
CLARIFY = "clarify"            # too vague to pick an analysis


@dataclass
class Plan:
    question: str
    intent: str
    metric: str | None = None             # stance | sentiment | theme (for trends)
    themes: list[str] = field(default_factory=list)
    by: str | None = None                 # group field (canonical)
    filters: dict = field(default_factory=dict)
    years: list[int] = field(default_factory=list)
    topic: str | None = None              # free-text topic for search quotes
    want_quotes: bool = False
    causal: bool = False
    why: bool = False
    reason: str = ""                      # for CANNOT / CLARIFY
    cannot_kind: str = ""                 # privacy | out_of_scope | missing_field
    missing_field: str | None = None
    options: list[str] = field(default_factory=list)   # CLARIFY choices
    inherited: list[str] = field(default_factory=list) # what came from the previous question
    subject: str | None = None            # "feel about X" where X is no category or group

    def to_dict(self) -> dict:
        return asdict(self)


@lru_cache(maxsize=1)
def vocab() -> dict:
    return config._load_yaml(config.resolve("config/assistant.yaml"))


def _norm(q: str) -> str:
    q = q.lower().replace("’", "'").replace("–", "-").replace("—", "-")
    return " " + re.sub(r"\s+", " ", q).strip() + " "


def _find(q: str, phrases) -> list[str]:
    """Phrases present as whole words (longest first; overlapping shorter ones dropped)."""
    hits, taken = [], []
    for p in sorted(set(phrases), key=len, reverse=True):
        for m in re.finditer(r"(?<![a-z0-9])" + re.escape(p.lower()) + r"(?![a-z0-9])", q):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append((m.start(), m.end()))
            hits.append(p)
            break
    return hits


def _has(q: str, phrases) -> bool:
    return bool(_find(q, phrases))


# --- years --------------------------------------------------------------------

def _years(q: str, all_years: list[int]) -> list[int]:
    lo, hi = min(all_years), max(all_years)
    m = (re.search(r"\b(20\d\d)\s*(?:-|to|through|until)\s*(20\d\d)\b", q)
         or re.search(r"\bbetween\s+(20\d\d)\s+and\s+(20\d\d)\b", q))
    if m and not re.search(r"\b(compare|comparing|versus|vs)\b", q):
        a, b = sorted((int(m.group(1)), int(m.group(2))))
        return [y for y in all_years if a <= y <= b]
    m = re.search(r"\b(?:since|after|from|starting)\s+(20\d\d)\b", q)
    if m:
        a = int(m.group(1)) + (1 if "after" in m.group(0) else 0)
        return [y for y in all_years if y >= a]
    m = re.search(r"\b(?:before|until|up to|through)\s+(20\d\d)\b", q)
    if m:
        b = int(m.group(1)) - (1 if "before" in m.group(0) else 0)
        return [y for y in all_years if y <= b]
    m = re.search(r"\b(?:last|past|recent)\s+(\d+|three|two|five|four)\s+years\b", q)
    if m:
        n = {"two": 2, "three": 3, "four": 4, "five": 5}.get(m.group(1)) or int(m.group(1))
        return all_years[-n:]
    if re.search(r"\b(this|latest|most recent|current) (year|survey|cohort)\b", q):
        return [hi]
    if re.search(r"\blast year\b", q):
        return [hi]
    found = sorted({int(y) for y in re.findall(r"\b(20\d\d)\b", q)})
    found = [y for y in found if lo - 20 <= y <= hi + 20]
    return found


# --- subject of an opinion question ------------------------------------------------

_OPINION = re.compile(
    r"\b(?:feel|feels|felt|feeling|feelings|think|thinks|thought|opinion|opinions|views?|"
    r"satisfied|satisfaction|happy|unhappy|positive|positively|negative|negatively|tone|"
    r"sentiment)\b.*?\b(?:about|of|with|on|regarding|toward|towards|for)\s+(.+)$", re.I)
_FILLER = {"the", "a", "an", "their", "its", "his", "her", "our", "my", "your", "this",
           "that", "these", "those", "at", "in", "of", "with", "on", "for", "and", "or",
           "to", "from", "since", "after", "before", "between", "over", "by", "across",
           "each", "per", "there", "here", "is", "are", "was", "were", "be", "been", "has",
           "have", "had", "do", "does", "did", "how", "what", "who", "students", "student",
           "graduates", "graduate", "grads", "people", "respondents", "they", "them",
           "generally", "general", "whole", "all", "years", "year", "time", "trend",
           "trends", "changed", "change", "now", "recently", "last", "past", "recent",
           "compare", "compared", "versus", "vs", "differ", "split", "breakdown"}


def _trim(x: str) -> str:
    """ "comments about the library changed over time?" -> "the library" """
    x = re.sub(r"\s+", " ", x).strip(" ?.!")
    x = re.sub(r"^(?:the )?(?:comments|answers|responses)\s+(?:about|on|regarding)\s+", "",
               x, flags=re.I)
    x = re.split(r"\s+(?:changed|change|changing|over time|over the years|since|in (?:19|20)\d\d|"
                 r"by|across|compared|between|before|after|from|among|vs|versus)\b", x,
                 maxsplit=1, flags=re.I)[0]
    return x.strip(" ?.!,")


def _subject(q: str, v: dict, question: str) -> str | None:
    """
    The X in "How do students feel about X?", if X is something the plan
    doesn't already cover: no category, group, filter value or general word
    ("Northeastern", "their time here"). None = nothing left over.
    """
    m = _OPINION.search(q)
    if not m:
        return None
    rest = " " + _trim(m.group(1)) + " "
    known = (list(v["general_subjects"]) + list(v["values"].keys())
             + [w for ws in v["groups"].values() for w in ws]
             + [w for ws in v["themes"].values() for w in ws] + list(v["all_themes"]))
    for p in _find(rest, known):
        rest = re.sub(r"(?<![a-z0-9])" + re.escape(p.lower()) + r"(?![a-z0-9])", " ", rest)
    words = [w for w in re.findall(r"[a-z][a-z'-]*", re.sub(r"\b(19|20)\d\d\b", " ", rest))
             if w not in _FILLER]
    if not words:
        return None
    shown = _OPINION.search(re.sub(r"\s+", " ", question.replace("\u2019", "'")).strip())
    return _trim((shown or m).group(1))


# --- main -----------------------------------------------------------------------

def route(question: str, *, all_years: list[int], previous: Plan | None = None) -> Plan:
    v = vocab()
    q = _norm(question)
    plan = Plan(question=question, intent=OVERVIEW)

    # 1. Privacy: asking who said something, or about one respondent.
    if any(re.search(p, q) for p in v["privacy_patterns"]):
        return Plan(question, CANNOT, cannot_kind="privacy",
                    reason="Answers are confidential, so I can't identify or look up an "
                           "individual respondent.")

    # 2. Topics outside the survey.
    for topic, words in v["out_of_scope"].items():
        if _has(q, words):
            return Plan(question, CANNOT, cannot_kind="out_of_scope", topic=topic,
                        reason=f"This dataset has no {topic.replace('_', ' ')} information: it "
                               "holds graduates' answers to one question about whether "
                               "Northeastern students have advantages over their peers.")

    # 3. Fields that don't exist (the guard words the reason).
    for fld, words in v["missing_fields"].items():
        if _has(q, words):
            return Plan(question, CANNOT, cannot_kind="missing_field", missing_field=fld)

    # 4. Years, filters, grouping, categories, flags.
    yrs = _years(q, all_years)
    plan.years = yrs
    filters: dict[str, list] = {}
    value_hits = _find(q, v["values"].keys())
    # "What do people say ABOUT the Toronto campus" is a topic to search for,
    # not a filter on where respondents studied.
    about = re.search(r"\b(about|regarding|mention|mentions|mentioned)\b", q)
    topic_values = [p for p in value_hits if about and q.find(p.lower()) > about.start()]
    for phrase in value_hits:
        if phrase in topic_values:
            continue
        f, val = v["values"][phrase]
        filters.setdefault(f, [])
        if val not in filters[f]:
            filters[f].append(val)

    group_hits = {g: _find(q, words) for g, words in v["groups"].items()}
    compare = _has(q, ["compare", "comparison", "differ", "difference", "differences", "vs",
                       "versus", "by", "across", "between", "each", "breakdown", "split"])
    # Two or more values of one field = compare across that field.
    by = None
    for f, vals in filters.items():
        if len(vals) >= 2:
            by = f
    if by:
        filters.pop(by)
    trend_words = _has(q, ["over time", "trend", "trends", "over the years", "each year",
                           "by year", "per year", "year over year", "changed", "change",
                           "changes", "changing", "rise", "rising", "risen",
                           "falling", "increase", "increased", "decrease", "decreased",
                           "grown", "growing", "decline", "declined", "declining"])
    if not by and trend_words:
        by = "survey_year"
    if not by and compare:
        cand = [g for g, hits in group_hits.items() if hits and g != "survey_year"
                and not (g in filters)]
        # a filtered value ("women") isn't a grouping; the field word ("gender") is
        if cand:
            by = cand[0]
    if not by and len(yrs) == 2 and compare:
        by = "survey_year"
    plan.by = guard.canonical(by) if by else None
    plan.filters = {k: (vals[0] if len(vals) == 1 else vals) for k, vals in filters.items()}

    plan.causal = _has(q, v["causal_words"])
    plan.why = bool(re.search(r"\bwhy\b", q))
    asks_quotes = _has(q, v["quote_words"]) or plan.why
    asks_numbers = _has(q, v["number_words"]) or "%" in question
    sentiment_q = _has(q, ["sentiment", "positive", "positively", "negatively", "feel",
                           "feelings", "tone", "satisfied", "satisfaction"])
    length_q = _has(q, ["short answers", "detailed answers", "answer length", "long answers",
                        "very short", "detailed", "how long", "word count", "one-word"])
    stance_q = _has(q, ["see an advantage", "see advantages", "have an advantage",
                        "think there is an advantage", "say there is an advantage",
                        "believe", "agree", "stance", "say yes", "said yes", "an advantage",
                        "advantage or not", "advantage vs no advantage",
                        "advantage versus no advantage", "less advantage", "more advantage",
                        "overall"])
    overview_q = _has(q, ["how many responses", "how many people", "how many answers",
                          "how many respondents", "sample size", "response count"])

    # One pass over every category phrase, longest first, so "alumni
    # network" counts as alumni only, not also as networking.
    owner = {}
    for code, words in v["themes"].items():
        for w in words:
            if not (sentiment_q and w == "negative"):
                owner.setdefault(w, code)
    themes = []
    for w in _find(q, owner):
        if owner[w] not in themes:
            themes.append(owner[w])
    # "no advantage" is a category, not the stance question
    if "no_advantage" in themes and not _has(q, ["advantage vs no advantage",
                                                 "advantage versus no advantage",
                                                 "advantage or not"]):
        stance_q = False
    plan.themes = themes
    ranking_q = (not themes and _has(q, v["all_themes"]) and
                 _has(q, ["most common", "top", "main", "most", "which", "what are", "rank",
                          "ranking", "list", "biggest", "leading", "common", "frequent",
                          "mentioned", "mention", "categories", "themes", "each category",
                          "each theme", "breakdown"]))

    # 5. Vague comparison: "Do responses differ?" with nothing to compare by.
    if compare and not plan.by and not themes and not stance_q and not sentiment_q \
            and not length_q and not ranking_q and not asks_quotes:
        return Plan(question, CLARIFY, years=yrs, filters=plan.filters,
                    reason="Which comparison would be most useful?",
                    options=["By year", "By college", "Undergraduate vs graduate",
                             "By gender", "By program group"])

    # Top concerns / areas needing improvement: categories ranked by how
    # often answers criticise them (not a trend, not one named category).
    concerns_q = (_has(q, ["concerns", "concern", "complaints", "criticisms", "pain points",
                           "weaknesses", "improvement", "improve", "improving"])
                  and _has(q, ["top", "biggest", "main", "most", "which", "what are", "three",
                               "3", "areas", "common", "leading", "key"])
                  and plan.by != "survey_year"
                  and set(themes) <= {"disadvantage_mentioned"})

    # 6. Intent.
    if concerns_q:
        plan.intent, plan.themes, plan.by = CONCERNS, [], None
    elif overview_q and not themes:
        plan.intent = OVERVIEW
    elif length_q:
        plan.intent = LENGTH
    elif sentiment_q and themes:
        plan.intent = CATEGORY_SENTIMENT
    elif sentiment_q:
        plan.intent, plan.metric = (TREND, "sentiment") if plan.by == "survey_year" else (SENTIMENT, "sentiment")
    elif asks_quotes and not asks_numbers and (themes or plan.why or not (stance_q or ranking_q)):
        plan.intent = QUOTES
        plan.want_quotes = True
        if plan.why and not themes:
            # "why do X see less advantage" -> the critical categories
            if _has(q, ["less advantage", "no advantage", "not see", "don't see", "negative",
                        "disadvantage", "criticism", "critical", "fewer", "less"]):
                plan.themes = ["no_advantage", "disadvantage_mentioned"]
        if not plan.themes:
            plan.topic = question
    elif ranking_q:
        plan.intent = RANKING
    elif themes:
        plan.intent = TREND if plan.by == "survey_year" else THEME
        plan.metric = "theme"
    elif stance_q or _has(q, ["advantage", "advantages"]):
        plan.intent, plan.metric = (TREND, "stance") if plan.by == "survey_year" else (STANCE, "stance")
    elif plan.by and not asks_quotes:
        # "How do responses differ by college?": compare the headline measure,
        # the share saying graduates have an advantage.
        plan.intent, plan.metric = (TREND, "stance") if plan.by == "survey_year" else (STANCE, "stance")
    elif asks_quotes or _find(q, ["about", "regarding", "mention", "mentions", "mentioned"]):
        plan.intent, plan.want_quotes, plan.topic = QUOTES, True, question
    else:
        plan.intent, plan.want_quotes, plan.topic = QUOTES, True, question

    # "How do students feel about the weather?": tone or stance of ALL answers
    # would silently drop the subject. answer.py checks it against the answers.
    if plan.intent in (SENTIMENT, STANCE) or (plan.intent == TREND and
                                              plan.metric in ("sentiment", "stance")):
        plan.subject = _subject(q, v, question)

    # Numbers for a single category also get a few supporting quotes.
    if plan.intent in (THEME, CATEGORY_SENTIMENT) and len(plan.themes) == 1 and not plan.by:
        plan.want_quotes = True

    # 7. Follow-up: keep the previous filters and years unless the new
    # question sets its own (Ask Husky rule).
    if previous is not None and previous.intent not in (CANNOT, CLARIFY):
        # (a filter on the field being compared is dropped: comparing
        # undergraduates with graduates can't keep "undergraduates only")
        kept = {k: v for k, v in (previous.filters or {}).items() if k != plan.by}
        if not plan.filters and kept:
            plan.filters = kept
            plan.inherited.append("filters")
        if not plan.years and previous.years:
            plan.years = list(previous.years)
            plan.inherited.append("years")
        if plan.intent in (QUOTES,) and not plan.themes and plan.topic and \
                len(re.findall(r"[a-z]+", q)) <= 4 and previous.themes:
            plan.themes, plan.topic = list(previous.themes), None
            plan.inherited.append("categories")
    return plan
