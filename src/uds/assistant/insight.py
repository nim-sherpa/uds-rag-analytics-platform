"""
The AI-written part of an answer: a 1-2 sentence key insight and up to 3
follow-up questions, written by Gemini from numbers and quotes that code
has already computed and chosen.

Safety, in order:
  1. The data-protection gate (src/uds/llm/gate.py) must allow the provider.
  2. Only computed facts and at most `max_quotes_sent` quotes are sent.
     Quotes flagged by the personal-details scan are never sent; the rest
     are scrubbed and, for a cloud provider, names are replaced by [NAME].
     No respondent IDs or demographics are sent; quotes are numbered Q1..Qn.
  3. The request is recorded in the send log (IDs and counts, never text)
     before it is made.
  4. The reply is validated (validate.py). One retry with the problems
     listed, then the template sentence. Follow-ups that fail validation,
     or that the router can't answer, are replaced by code-made ones.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field

import pandas as pd

from .. import config, pii
from ..llm import gate
from ..llm.providers import ProviderError, get_provider
from . import validate as V
from .facts import Facts

VERSION = "assistant-insight-v1"

SYSTEM = """You write the key insight for an answer about a university survey.
The survey asked Northeastern University graduates whether they think Northeastern
students have advantages over their peers. Code has already computed the results.

Write:
- "insight": 1 or 2 short sentences (at most {max_words} words) that state the most
  useful finding for a university decision-maker, in plain professional English.
- "follow_ups": up to {max_follow_ups} short follow-up questions the user could ask
  next about this same survey data (by year, college, undergraduate vs graduate,
  program group, gender, or a category), each ending with "?".

Rules (an answer that breaks any rule is discarded):
- Use ONLY numbers that appear in FACTS, written exactly as given (e.g. 47.5%).
  Never compute new numbers, never round differently, never use words like
  "half", "two", "doubled", "majority".
- Words like rose, fell, increased, declined: only if FACTS says the trend or
  change is statistically significant in that direction.
- Words like higher, lower, more, less: only if FACTS allows a comparison
  ({compare_rule}).
- Never claim cause and effect (because, due to, leads to, impact, drives).
- Do not quote the answers or use quotation marks. You may describe what the
  quotes have in common in your own words.
- No outside knowledge, sources, links, or comparisons with other universities.
- Always say what was measured, using the MEASURE line in FACTS (e.g. "the share of
  answers mentioning co-op"). It counts what graduates wrote: never call it
  participation, agreement, satisfaction or outcomes.
- Each follow-up must name a specific measure or category (e.g. "How do colleges
  compare on criticism?"), never just "the results" or "the responses".
- Do not repeat the caveats; they are shown separately."""

SCHEMA = {"type": "object",
          "properties": {"insight": {"type": "string"},
                         "follow_ups": {"type": "array", "items": {"type": "string"}}},
          "required": ["insight", "follow_ups"]}


def settings() -> dict:
    return config._load_yaml(config.resolve("config/assistant.yaml"))["insight"]


@dataclass
class Insight:
    text: str
    source: str                       # ai | template
    follow_ups: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)   # why the AI text was rejected, if it was
    attempts: int = 0
    provider: str = ""


def _prepare_quotes(conn: sqlite3.Connection, quotes: pd.DataFrame, cloud: bool,
                    limit: int) -> tuple[list[str], list[int], int]:
    if quotes is None or quotes.empty:
        return [], [], 0
    q = quotes
    if "pii_flag" in q:
        q = q[~q["pii_flag"].astype(bool)]
    q = q.head(limit)
    texts = [pii.scrub(t or "") for t in q["text"]]
    names = 0
    if cloud and texts:
        from ..classify.llm_labeler import guardrails
        g = guardrails()
        if g["redact_names"]:
            texts, names = pii.redact_names(texts, g["name_model"], g["keep_terms"])
    return texts, [int(i) for i in q["response_id"]], names


def _log(provider, gate_reason: str, ids: list[int], names: int) -> None:
    from ..classify import llm_labeler as L
    cache = L._cache()
    L._log_send(cache, run_id=None, provider=provider.name, model=provider.model,
                location=provider.location, version=VERSION, gate=gate_reason,
                qid="assistant", n_texts=len(ids), response_ids=ids, names=names, patterns=0)


def _user_message(question: str, facts: Facts, caveats: list[str], quotes: list[str],
                  issues: list[str] | None) -> str:
    body = {
        "question": question,
        "FACTS": facts.lines,
        "comparison_allowed": facts.allow_compare,
        "increase_words_allowed": facts.allow_up,
        "decrease_words_allowed": facts.allow_down,
        "quotes": [f"Q{i + 1}: {t}" for i, t in enumerate(quotes)],
    }
    msg = json.dumps(body, ensure_ascii=False, indent=1)
    if issues:
        msg += ("\n\nYour previous answer was rejected for these reasons; fix them:\n- "
                + "\n- ".join(issues))
    return msg


def write(conn: sqlite3.Connection, question: str, facts: Facts, *,
          quotes: pd.DataFrame | None = None, caveats: list[str] | None = None,
          follow_up_ok=None, provider_name: str | None = None) -> Insight:
    """
    The key insight and follow-ups. `follow_up_ok(question) -> bool` says
    whether the assistant can answer a suggested follow-up (from the router).
    Falls back to the template on any problem; never raises for AI errors.
    """
    s = settings()
    template = Insight(facts.template, "template")
    if not s.get("enabled", True) or not facts.template:
        return template
    try:
        provider = get_provider(provider_name or s.get("provider"))
        reason = gate.check(provider.name, conn)
    except (gate.DataProtectionError, ProviderError, ValueError) as exc:
        return Insight(facts.template, "template", issues=[f"AI not used: {exc}"])

    try:
        texts, ids, names = _prepare_quotes(conn, quotes, provider.location == "cloud",
                                            int(s.get("max_quotes_sent", 5)))
    except Exception as exc:           # e.g. name model missing: send nothing
        return Insight(facts.template, "template", issues=[f"quotes not prepared: {exc}"])

    system = SYSTEM.format(
        max_words=s.get("max_words", 60), max_follow_ups=s.get("max_follow_ups", 3),
        compare_rule="comparison_allowed is true" if facts.allow_compare
        else "here it is false, so do not compare")
    issues: list[str] = []
    years = set(facts.years)
    from ..analytics import guard
    try:
        years |= set(guard.dataset_years(conn))
    except Exception:
        pass
    for attempt in range(1 + int(s.get("retries", 1))):
        try:
            _log(provider, reason, ids, names)
            raw = provider.generate_json(system, _user_message(question, facts, caveats or [],
                                                               texts, issues or None), SCHEMA)
            out = json.loads(raw)
        except (ProviderError, json.JSONDecodeError, TypeError) as exc:
            return Insight(facts.template, "template", issues=[f"AI call failed: {exc}"],
                           attempts=attempt + 1, provider=provider.name)
        text = " ".join(str(out.get("insight", "")).split())
        issues = V.check_insight(text, facts, int(s.get("max_words", 60)))
        fups = []
        for f in out.get("follow_ups") or []:
            f = " ".join(str(f).split())
            if V.check_follow_up(f, years):
                continue
            if follow_up_ok is not None and not follow_up_ok(f):
                continue
            fups.append(f)
        fups = fups[: int(s.get("max_follow_ups", 3))]
        if not issues:
            return Insight(text, "ai", fups, attempts=attempt + 1, provider=provider.name)
    return Insight(facts.template, "template", fups, issues=issues, attempts=attempt + 1,
                   provider=provider.name)
