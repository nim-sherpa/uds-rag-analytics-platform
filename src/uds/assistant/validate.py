"""
Check an AI-written key insight against the computed facts.

An insight passes only if:
  1. every number in it is one of the computed numbers (exact, or that
     number rounded to 0 or 1 decimal place), or a year in scope;
  2. it uses no number words or fractions ("two", "half", "doubled"): the
     model must use the exact computed figures;
  3. every change-word is allowed by the facts: rose/increased only for a
     significant upward trend, fell/declined only for a significant
     downward one, higher/lower/more/less only where a comparison is
     supported, "significant" only if a test was significant, "stable / no
     change" only if no significant change;
  4. a comparison between two named groups points the right way (A "higher
     than" B needs A's figure above B's);
  5. no cause-and-effect wording, quotation marks, links or outside sources;
  6. at most 2 sentences and the configured number of words.

Anything else -> the answer uses the template sentence instead.
"""

from __future__ import annotations

import re

from .facts import Facts

UP = r"rose|rise[sn]?|rising|increas\w*|grew|grow(?:s|n|ing)?|climb\w*|gain\w*|jump\w*|surg\w*|upward"
DOWN = r"fell|fall(?:s|en|ing)?|decreas\w*|declin\w*|drop\w*|dipped|dips?|shr[aiu]nk\w*|downward"
COMPARE = r"higher|lower|more|less|fewer|greater|larger|smaller|bigger|exceed\w*|outpac\w*|ahead|behind|than"
MULT = r"doubl\w*|tripl\w*|quadrupl\w*|twice|thrice|half|halved|halves|third|thirds|quarter|quarters|times"
NUMWORDS = (r"two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|"
            r"forty|fifty|sixty|seventy|eighty|ninety|hundred|hundreds|thousand|thousands|dozen|"
            r"dozens|million|majority|minority")
SIG = r"significant(?:ly)?"
STABLE = r"about the same|similar|stable|steady|unchanged|flat|consistent|no (?:clear |real |significant )?change"
CAUSAL = (r"because|caus\w*|due to|leads? to|led to|result(?:s|ed)? in|driven by|drives?|"
          r"impact\w*|effect of|thanks to|attribut\w*")
# Words that misread what the survey measured (it records what people wrote).
MISREAD = r"participat\w*|enrol\w*|agree\w*|agreement|satisf\w*|employment rate|placement rate|outcomes?"
ALLOWED_CAPS = {"NU", "COVID", "CPS", "CSSH", "CAMD", "MIT", "US", "UG", "STEM", "AI", "IT", "MBA",
                "MS", "BS", "PHD", "PhD", "CCIS", "NUWORKS", "OK"}
OUTSIDE = r"https?://|www\.|according to|research shows|studies show|nationally|national average|peers at other"


def _words(rx: str, text: str) -> list[str]:
    return re.findall(rf"(?<![a-z-])(?:{rx})(?![a-z])", text.lower())


def numbers_in(text: str) -> list[tuple[str, float]]:
    out = []
    for m in re.finditer(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?![\w])", text):
        raw = m.group(1)
        out.append((raw, float(raw.replace(",", ""))))
    return out


def number_ok(x: float, raw: str, facts: Facts) -> bool:
    if x.is_integer() and int(x) in facts.years:
        return True
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    for v in facts.numbers:
        if abs(v - x) < 1e-9:
            return True
        if decimals <= 1 and abs(round(v + 1e-9, decimals) - x) < 1e-9:
            return True
        if decimals == 0 and abs(v - x) < 0.5 + 1e-9 and abs(v) >= 1:   # 47.5 -> 48 or 47
            return True
    return False


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def _direction_issues(text: str, facts: Facts) -> list[str]:
    """'A ... higher/more ... than B' must match the computed order."""
    issues = []
    labels = sorted(facts.order, key=len, reverse=True)
    if len(labels) < 2:
        return issues
    for s in sentences(text):
        low = s.lower()
        if " than " not in low:
            continue
        pos = []
        for lab in labels:
            for m in re.finditer(r"(?<![a-z])" + re.escape(lab.lower()) + r"s?(?![a-z])", low):
                i, j = m.start(), m.end()
                if not any(i < e and b < j for b, e, _ in pos):
                    pos.append((i, j, lab))
                    break
        pos.sort()
        if len(pos) != 2:
            continue
        a, b = pos[0][2], pos[1][2]
        between = low[pos[0][1]:pos[1][0]]
        up = re.search(r"\b(higher|more|greater|larger|bigger|above|ahead|outpac\w*|exceed\w*)\b", between)
        down = re.search(r"\b(lower|less|fewer|smaller|below|behind)\b", between)
        if up and not facts.order[a] > facts.order[b]:
            issues.append(f"says {a} is higher than {b}, but {facts.order[a]} vs {facts.order[b]}")
        if down and not facts.order[a] < facts.order[b]:
            issues.append(f"says {a} is lower than {b}, but {facts.order[a]} vs {facts.order[b]}")
    return issues


def check_insight(text: str, facts: Facts, max_words: int = 60) -> list[str]:
    """Problems with an AI-written insight; empty list = it passes."""
    issues: list[str] = []
    t = (text or "").strip()
    if not t:
        return ["empty"]
    if len(sentences(t)) > 2:
        issues.append("more than 2 sentences")
    if len(t.split()) > max_words:
        issues.append(f"longer than {max_words} words")
    for raw, x in numbers_in(t):
        if not number_ok(x, raw, facts):
            issues.append(f"number {raw} is not in the computed results")
    for name, rx in (("number word", NUMWORDS), ("multiplier", MULT)):
        for w in _words(rx, t):
            issues.append(f"{name} '{w}': use the exact computed figures")
    if _words(UP, t) and not facts.allow_up:
        issues.append(f"increase word {_words(UP, t)} without a significant upward change")
    if _words(DOWN, t) and not facts.allow_down:
        issues.append(f"decrease word {_words(DOWN, t)} without a significant downward change")
    cmp_words = [w for w in _words(COMPARE, t) if w != "than" or not facts.allow_compare]
    if cmp_words and not facts.allow_compare:
        issues.append(f"comparison word {cmp_words} where no comparison is supported")
    sig = _words(SIG, t)
    if sig and not facts.allow_significant and not re.search(r"\bnot (statistically )?significant", t.lower()) \
            and not re.search(r"\bno (statistically )?significant", t.lower()):
        issues.append("says 'significant' but no test was significant")
    if _words(STABLE, t) and not facts.allow_stable:
        issues.append(f"claims no change {_words(STABLE, t)} but the change is significant")
    if _words(CAUSAL, t):
        issues.append(f"cause-and-effect wording {_words(CAUSAL, t)}")
    if re.search(r"[\"“”]", t):
        issues.append("quotation marks (quotes are shown by code, not in the insight)")
    if re.search(OUTSIDE, t.lower()):
        issues.append("outside source or link")
    caps = [w for w in re.findall(r"\b[A-Z]{2,}\b", t) if w not in ALLOWED_CAPS]
    if caps:
        issues.append(f"shouting or copied instructions {caps}")
    for inner in re.findall(r"\(([^)]*)\)", t):
        # figures in brackets are fine ("(11,020 of 23,207)"); worded asides are not
        if re.sub(r"[\d.,%\s]|\b(of|vs|in|and|to|answers|points?|percentage)\b", "", inner.lower()).strip():
            issues.append("worded brackets: write it as a plain sentence")
            break
    if _words(MISREAD, t):
        issues.append(f"misreads the measure {_words(MISREAD, t)}: the survey records what people wrote")
    if facts.must_mention and not any(re.search(r"(?<![a-z])" + re.escape(w.lower()), t.lower())
                                      for w in facts.must_mention):
        issues.append("doesn't say what was measured")
    issues += _direction_issues(t, facts)
    return issues


def check_follow_up(q: str, dataset_years: set[int]) -> list[str]:
    issues = []
    q = (q or "").strip()
    if not q or len(q.split()) > 14:
        issues.append("empty or too long")
    if not q.endswith("?"):
        issues.append("not a question")
    for raw, x in numbers_in(q):
        if not (x.is_integer() and int(x) in dataset_years):
            issues.append(f"number {raw} in a follow-up")
    if re.search(OUTSIDE, q.lower()):
        issues.append("outside source")
    if re.search(r"\b[A-Z]{3,}\b", q) or "/" in q:
        issues.append("copied labels or shouting")
    return issues
