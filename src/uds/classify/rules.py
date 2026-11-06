"""
Phase 3 - rule-based classification of theme, stance and sentiment.

WHY RULES FIRST (and not an LLM first)

  1. The verbatims are NDA-covered student data. A deterministic local
     classifier sends nothing anywhere.
  2. It is auditable. Every label points at the exact words that triggered it,
     so a UDS analyst can check the coding rule rather than trusting a model.
  3. It is reproducible. The same input always yields the same label, which
     matters when a number appears in an institutional report.
  4. It is free and instant over 23k responses.

Its weakness is recall on implicit mentions - someone describing the benefit
of co-op without using the word. That is exactly what the optional LLM tier
is for (see runner.py and config.classification.method), layered on top of
this baseline rather than replacing it.

THE THREE AXES ARE INDEPENDENT
  stance    - does this person think there is an advantage?
  theme     - what do they credit or criticise? (many per response)
  sentiment - emotional valence of the comment
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .. import config

# Confidence constants. Deliberately named rather than inlined so the
# calibration is visible and adjustable in one place.
CONF_EXPLICIT = 0.90
CONF_EXPLICIT_MULTI = 0.95   # several distinct explicit cues
CONF_IMPLICIT = 0.55
CONF_ABSENT_DETAILED = 0.85  # long answer, theme genuinely not raised
CONF_ABSENT_SHORT = 0.40     # answer too brief to conclude much
CONF_STANCE_LEAD = 0.95      # "No ..." / "Yes ..." at the start
CONF_STANCE_INFERRED = 0.60


@dataclass(frozen=True)
class Label:
    code: str
    presence: str          # explicit | implicit | not_mentioned | unclear
    confidence: float
    evidence: str | None


@dataclass(frozen=True)
class Verdict:
    value: str
    confidence: float
    evidence: str | None


def _compile(pattern: str | None):
    if not pattern:
        return None
    return re.compile(pattern, re.IGNORECASE)


class RuleClassifier:
    """Compiles the taxonomy once, then classifies many responses cheaply."""

    def __init__(self, taxonomy: dict | None = None, settings: dict | None = None):
        tax = taxonomy or config.taxonomy()
        cfg = settings or config.settings()

        self.sentiment_mode = cfg["classification"].get("sentiment_mode", "evaluative")
        # The mode is part of the version string: labels produced under
        # different definitions must never be silently pooled.
        self.version = (
            f"rules-v{tax.get('version', '1.0')}-sent_{self.sentiment_mode}"
        )
        self.short_max = cfg["response_rules"]["short_max_words"]

        self.themes = []
        for t in tax["themes"]:
            self.themes.append({
                "code": t["code"],
                "explicit": _compile(t.get("explicit")),
                "implicit": _compile(t.get("implicit")),
                "exclude": _compile(t.get("exclude")),
            })

        st = tax["stance"]
        self.neg_lead = _compile(st["negation_lead"])
        self.aff_lead = _compile(st["affirmation_lead"])
        self.unc_lead = _compile(st["uncertain_lead"])
        self.contrast = _compile(st["contrast"])

        sn = tax["sentiment"]
        self.pos = _compile(sn["positive"])
        self.neg = _compile(sn["negative"])
        self.intens = _compile(sn["intensifier"])

        self._theme_by_code = {t["code"]: t for t in self.themes}

    # -- evidence -----------------------------------------------------------
    @staticmethod
    def _evidence(text: str, match: re.Match, window: int = 40) -> str:
        """The matched span plus a little context, so a reviewer sees why."""
        start = max(0, match.start() - window)
        end = min(len(text), match.end() + window)
        snippet = text[start:end].strip()
        return f"{'…' if start > 0 else ''}{snippet}{'…' if end < len(text) else ''}"

    # -- themes -------------------------------------------------------------
    def themes_for(self, text: str, word_count: int | None = None) -> list[Label]:
        """
        Classify every theme for one response.

        Returns a label for EVERY theme in the taxonomy, including
        'not_mentioned'. That is deliberate: the SOW requires that a missing
        label is never read as proof of absence, so absence is recorded as an
        explicit, confidence-weighted judgment that we checked and found
        nothing - distinguishable from "this response was never classified".
        """
        wc = word_count if word_count is not None else len(text.split())
        is_brief = wc <= self.short_max
        absent_conf = CONF_ABSENT_SHORT if is_brief else CONF_ABSENT_DETAILED

        out: list[Label] = []
        for t in self.themes:
            veto = t["exclude"].search(text) if t["exclude"] else None

            m = t["explicit"].search(text) if t["explicit"] else None
            if m and not veto:
                # Several distinct explicit cues raise confidence.
                n_hits = len(t["explicit"].findall(text)) if t["explicit"] else 1
                conf = CONF_EXPLICIT_MULTI if n_hits > 1 else CONF_EXPLICIT
                out.append(Label(t["code"], "explicit", conf, self._evidence(text, m)))
                continue

            mi = t["implicit"].search(text) if t["implicit"] else None
            if mi and not veto:
                out.append(Label(t["code"], "implicit", CONF_IMPLICIT,
                                 self._evidence(text, mi)))
                continue

            if m and veto:
                # A cue fired but an exclusion vetoed it - genuinely ambiguous,
                # so hand it to a human rather than guessing either way.
                out.append(Label(t["code"], "unclear", 0.30,
                                 self._evidence(text, m)))
                continue

            out.append(Label(t["code"], "not_mentioned", absent_conf, None))
        return out

    # -- stance -------------------------------------------------------------
    def stance_for(self, text: str, is_analyzable: bool = True) -> Verdict:
        """
        Does this respondent believe there is an advantage?

        Order matters. This is a yes/no question with an explain prompt, so a
        leading "No" or "Yes" is the strongest available signal. A leading
        affirmation followed by a contrast marker ("Yes, but the cost...")
        becomes 'mixed' rather than a clean yes.
        """
        if not is_analyzable or not text.strip():
            return Verdict("no_response", 1.0, None)

        m_unc = self.unc_lead.match(text) if self.unc_lead else None
        if m_unc:
            return Verdict("unclear", CONF_STANCE_LEAD, self._evidence(text, m_unc))

        m_neg = self.neg_lead.match(text) if self.neg_lead else None
        if m_neg:
            # "No, but they do get co-op experience" - a qualified negative.
            tail = text[m_neg.end():]
            if self.contrast and self.contrast.search(tail) and len(tail.split()) > 3:
                return Verdict("mixed", 0.65, self._evidence(text, m_neg))
            return Verdict("no", CONF_STANCE_LEAD, self._evidence(text, m_neg))

        m_aff = self.aff_lead.match(text) if self.aff_lead else None
        if m_aff:
            tail = text[m_aff.end():]
            if self.contrast and self.contrast.search(tail) and len(tail.split()) > 3:
                return Verdict("mixed", 0.70, self._evidence(text, m_aff))
            return Verdict("yes", CONF_STANCE_LEAD, self._evidence(text, m_aff))

        # No leading marker: infer from content. A response that names a
        # concrete advantage is an implicit yes.
        neg_theme = self._theme_by_code.get("no_advantage")
        if neg_theme and neg_theme["explicit"] and neg_theme["explicit"].search(text):
            mm = neg_theme["explicit"].search(text)
            return Verdict("no", CONF_STANCE_INFERRED, self._evidence(text, mm))

        positive_themes = (
            "co_op_experiential", "work_experience", "career_job_placement",
            "networking_connections", "alumni_network", "brand_reputation",
            "skills_technical", "skills_professional_soft",
            "global_international", "academics_curriculum", "maturity_independence",
        )
        for code in positive_themes:
            t = self._theme_by_code.get(code)
            if t and t["explicit"]:
                mm = t["explicit"].search(text)
                if mm and not (t["exclude"] and t["exclude"].search(text)):
                    return Verdict("yes", CONF_STANCE_INFERRED, self._evidence(text, mm))

        return Verdict("unclear", 0.35, None)

    # -- sentiment ----------------------------------------------------------
    def sentiment_for(
        self,
        text: str,
        is_analyzable: bool = True,
        stance: str | None = None,
    ) -> Verdict:
        """
        Sentiment, under one of two documented definitions.

        THIS IS A METHODOLOGICAL CHOICE, NOT A TECHNICAL ONE, and it changes
        the headline number the client sees. It is set by
        classification.sentiment_mode in config/settings.yaml.

        mode 'tone' - emotional valence of the writing only.
            A flat "No" is neutral: the respondent expresses no feeling, they
            just answered the question. Measures how warmly people wrote.
            On this corpus that yields ~83% neutral, because most people write
            matter-of-factly ("co-op gave me two years of experience").

        mode 'evaluative' (default) - polarity of the judgment being made
            about whether Northeastern students have an advantage.
            Valence vocabulary still decides when present; when absent, the
            respondent's stance supplies the polarity, because affirming an
            advantage IS a positive assessment even when stated flatly.
            This is the reading that matches the client's question
            "summarize the overall sentiment about NU students' advantages".

        'evaluative' is the default because it answers the question actually
        asked. 'tone' is retained because it is the stricter, more literal
        construct and some analysts will prefer it. Whichever is used is
        recorded in the model version, and the UI must state which.
        """
        if not is_analyzable or not text.strip():
            return Verdict("neutral", 0.50, None)

        n_pos = len(self.pos.findall(text)) if self.pos else 0
        n_neg = len(self.neg.findall(text)) if self.neg else 0
        m_pos = self.pos.search(text) if self.pos else None
        m_neg = self.neg.search(text) if self.neg else None

        # Explicit valence vocabulary wins under both modes.
        if n_pos and n_neg:
            return Verdict("mixed", 0.65, self._evidence(text, m_neg or m_pos))
        if n_pos:
            conf = 0.80 if (self.intens and self.intens.search(text)) else 0.70
            return Verdict("positive", conf, self._evidence(text, m_pos))
        if n_neg:
            conf = 0.80 if (self.intens and self.intens.search(text)) else 0.70
            return Verdict("negative", conf, self._evidence(text, m_neg))

        if self.sentiment_mode == "tone":
            return Verdict("neutral", 0.60, None)

        # --- evaluative mode: fall back to the stance's polarity ---
        # Confidence is deliberately lower than a lexicon match, because this
        # is inferred from the judgment rather than observed in the wording.
        mapping = {
            "yes": ("positive", 0.60),
            "no": ("negative", 0.60),
            "mixed": ("mixed", 0.55),
            "unclear": ("neutral", 0.45),
            "no_response": ("neutral", 0.50),
        }
        value, conf = mapping.get(stance or "unclear", ("neutral", 0.45))
        return Verdict(value, conf, None)
