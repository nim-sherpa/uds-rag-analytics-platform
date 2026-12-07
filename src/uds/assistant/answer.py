"""
The assistant: question -> answer.

    a = Assistant(conn)
    ans = a.ask("How do undergrads and grad students compare on co-op?")
    print(ans.to_markdown())

Who writes what (hybrid answer writer):
  CODE    status, the numbers, the charts, the quotes, the data note, every
          limitation answer (can't answer / partly / limited / clarify), and
          the fallback sentences
  GEMINI  only the 1-2 sentence key insight and the follow-up questions,
          from the computed facts and the selected quotes, validated against
          the facts (validate.py); template sentence if it fails

Statuses (docs/05_limitation_response_design.md):
  answered  the data fully supports the question
  partial   answered for some years or groups only, or a cause-and-effect
            question answered as "what people said"
  limited   in scope, but fewer than 10 answers discuss it: quotes, no %
  cannot    field missing, topic outside the survey, or identifying a person
  clarify   too vague to pick an analysis
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

import pandas as pd

from .. import config
from ..analytics import frame as fr
from ..analytics import guard
from ..analytics import queries as Q
from ..rag import retrieve as R
from . import charts as CH
from . import facts as FX
from . import insight as INS
from . import router as RT

ANSWERED, PARTIAL, LIMITED, CANNOT, CLARIFY = "answered", "partial", "limited", "cannot", "clarify"
BADGE = {ANSWERED: "✅", PARTIAL: "⚠️", LIMITED: "🔍", CANNOT: "⛔", CLARIFY: "❓"}
EVIDENCE_MIN = 10          # fewer answers than this: quotes only, no percentages (docs/05)

QUOTE_COLS = ["response_id", "survey_year", "college", "level_group", "program_group",
              "text", "n_same_text", "similarity", "pii_flag"]


def answer_settings() -> dict:
    return RT.vocab()["answer"]


@dataclass
class Answer:
    question: str
    status: str
    plan: RT.Plan
    insight: str = ""
    insight_source: str = "template"         # ai | template
    insight_issues: list[str] = field(default_factory=list)
    charts: list[dict] = field(default_factory=list)
    tables: list[dict] = field(default_factory=list)      # Result.to_dict() of each analysis
    quotes: pd.DataFrame = field(default_factory=pd.DataFrame)
    why: str = ""                            # the limitation, for non-answered statuses
    instead: list[str] = field(default_factory=list)      # answerable alternatives
    follow_ups: list[str] = field(default_factory=list)
    options: list[str] = field(default_factory=list)      # clarify choices
    data_note: str = ""
    caveats: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)

    @property
    def badge(self) -> str:
        return BADGE[self.status]

    def to_dict(self) -> dict:
        return {"question": self.question, "status": self.status, "badge": self.badge,
                "plan": self.plan.to_dict(), "insight": self.insight,
                "insight_source": self.insight_source, "insight_issues": self.insight_issues,
                "charts": self.charts, "tables": self.tables,
                "quotes": self.quotes.to_dict(orient="records"), "why": self.why,
                "instead": self.instead, "follow_ups": self.follow_ups, "options": self.options,
                "data_note": self.data_note, "caveats": self.caveats}

    def to_markdown(self, *, show_quotes: bool = True) -> str:
        out = [f"{self.badge} **{self.insight}**"]
        if self.options:
            out.append(" · ".join(f"[{o}]" for o in self.options))
        if self.why:
            out.append(f"**Why:** {self.why}")
        for c in self.charts:
            out.append(f"*Chart ({c['type']}): {c['title']} (n = {c['n']:,})*")
        for t in self.tables:
            df = pd.DataFrame(t["table"])
            if not df.empty:
                keep = [c for c in df.columns if c not in ("theme_code", "ci_low", "ci_high")]
                out.append(df[keep].head(16).to_markdown(index=False))
        if show_quotes and not self.quotes.empty:
            out.append("**What graduates said:**")
            for _, q in self.quotes.iterrows():
                same = f" (×{int(q['n_same_text'])})" if q.get("n_same_text", 1) > 1 else ""
                out.append(f"> {q['text']} — *{int(q['survey_year'])}, R{int(q['response_id'])}*{same}")
        if self.data_note:
            out.append(f"*Data note: {self.data_note}*")
        # Suggestions sit BELOW the finished answer, set apart, as follow-ups.
        suggest = []
        if self.instead:
            suggest.append("**Here's what I can show you instead:**\n"
                           + "\n".join(f"→ {x}" for x in self.instead))
        if self.follow_ups:
            suggest.append("**You could also ask:**\n" + "\n".join(f"→ {x}" for x in self.follow_ups))
        if suggest:
            out.append("---")
            out += suggest
        return "\n\n".join(out)


class Assistant:
    def __init__(self, conn: sqlite3.Connection, *, use_ai: bool = True,
                 provider: str | None = None, ctx=None):
        self.conn = conn
        self.df = fr.load(conn)
        self.years = guard.dataset_years(conn)
        self.use_ai = use_ai
        self.provider = provider
        self._ctx = ctx
        self.labels = fr.theme_labels()
        self.min_n = int(fr.settings()["min_cell_size"])

    # -- helpers ---------------------------------------------------------------

    @property
    def ctx(self):
        if self._ctx is None:
            self._ctx = R.context(self.conn)
        return self._ctx

    def _field_checks(self, plan: RT.Plan) -> tuple[str | None, list[str], list[int]]:
        """(reason it can't be answered, partial-answer notes, excluded years)."""
        fields = [f for f in ([plan.by] if plan.by else []) + list(plan.filters)
                  if f and f != "survey_year"]
        notes, excluded = [], []
        for f in fields:
            a = guard.check(self.conn, f, plan.years or None)
            if a.status == guard.UNAVAILABLE:
                return a.reason, [], []
            if a.status == guard.PARTIAL:
                notes.append(a.reason)
                excluded += a.excluded_years
        if plan.years:
            inside = [y for y in plan.years if y in self.years]
            if not inside:
                return (f"The survey covers {guard._years_text(self.years)}, so there are no "
                        f"answers for {guard._years_text(plan.years)}."), [], []
            if len(inside) < len(plan.years):
                notes.append(f"The survey has no answers for "
                             f"{guard._years_text([y for y in plan.years if y not in inside])}.")
        return None, notes, sorted(set(excluded))

    def can_answer(self, question: str) -> bool:
        """Router + guard only (no computation): used to vet suggested follow-ups."""
        p = RT.route(question, all_years=self.years)
        if p.intent in (RT.CANNOT, RT.CLARIFY):
            return False
        if p.intent == RT.QUOTES and not p.themes and not re.search(
                r"\b(say|said|saying|quotes?|comments?|examples?|mention\w*)\b", question.lower()):
            return False        # vague ("What are the results by college?")
        reason, _, _ = self._field_checks(p)
        return reason is None

    def _clean_quotes(self, quotes: pd.DataFrame, n_scope: int) -> tuple[pd.DataFrame, list[str]]:
        notes = []
        if quotes is None or quotes.empty:
            return pd.DataFrame(columns=QUOTE_COLS), notes
        if n_scope < self.min_n:
            return pd.DataFrame(columns=QUOTE_COLS), [
                f"No quotes shown: fewer than {self.min_n} answers in this group, so quotes "
                "could identify people."]
        q = quotes
        if "pii_flag" in q and q["pii_flag"].any():
            q = q[~q["pii_flag"].astype(bool)]
            notes.append("Answers flagged for personal details are not quoted.")
        k = int(answer_settings()["max_quotes"])
        return q[[c for c in QUOTE_COLS if c in q]].head(k).reset_index(drop=True), notes

    def _theme_quotes(self, themes: list[str], plan: RT.Plan, k: int, question: str | None):
        """Quotes from one or more categories (labels), interleaved."""
        parts, n_scope, n_rel = [], 0, 0
        for t in themes:
            r = R.quotes_for_theme(self.conn, t, filters=plan.filters, years=plan.years or None,
                                   k=k, question=question, ctx=self.ctx, df=self.df)
            if r.ok:
                parts.append(r.quotes.assign(_o=range(len(r.quotes))))
                n_scope = max(n_scope, r.n_searched)
                n_rel += r.n_relevant
        if not parts:
            return pd.DataFrame(), 0, 0, []
        q = pd.concat(parts).sort_values("_o", kind="stable").drop(columns="_o")
        q = q.drop_duplicates("response_id").head(k)
        sc = Q.scope(self.conn, filters=plan.filters, years=plan.years or None, df=self.df)
        ok = not isinstance(sc, Q.Result)
        return q, (len(sc.df) if ok else 0), n_rel, (sc.years if ok else [])

    def _data_note(self, plan: RT.Plan, base_n: int | None, years: list[int], *,
                   hidden: str | None, quote_notes: list[str], quotes_shown: bool,
                   used_labels: bool) -> str:
        """
        Only what helps read THIS answer: what it is based on, groups that
        were hidden (if any), one line on how reliable the measure used is,
        and the trend / quotes reminders where they apply. Years left out
        are explained in "Why", so they aren't repeated here.
        """
        s = answer_settings()
        scope = ""
        if plan.filters:
            scope = " from " + ", ".join(
                ", ".join(map(FX._group_label, v)) if isinstance(v, list) else FX._group_label(v)
                for v in plan.filters.values())
        yrs = guard._years_text(years or self.years)
        if base_n:
            parts = [f"Based on {base_n:,} answers{scope}, {yrs}."]
        else:                                   # quotes only
            who = scope[len(" from "):] if scope else "answers"
            return " ".join([f"Quotes from {who}, {yrs}. They are examples, not counts."]
                            + quote_notes)
        if hidden:
            parts.append(hidden)
        parts += quote_notes
        if used_labels:
            rel = s["reliability"]
            if plan.intent in (RT.SENTIMENT, RT.CATEGORY_SENTIMENT) or plan.metric == "sentiment":
                parts.append(rel["sentiment"])
            elif plan.intent == RT.STANCE or plan.metric == "stance":
                parts.append(rel["stance"])
            elif plan.intent in (RT.RANKING, RT.THEME, RT.TREND):
                single = plan.intent == RT.THEME and not plan.by and len(plan.themes) == 1
                parts.append(rel["theme"] if single else rel["theme_compare"])
        if plan.intent == RT.TREND:
            parts.append(s["trend_note"])
        if quotes_shown:
            parts.append(s["quotes_note"])
        return " ".join(parts)

    def _defaults(self, plan: RT.Plan, top_theme: str | None = None) -> list[str]:
        """Code-made follow-ups, all answerable."""
        code = top_theme or (plan.themes[0] if plan.themes else "")
        name = FX.short(code) if code else ""
        out = []
        if plan.intent == RT.RANKING:
            out = [f"How has {name} changed over time?",
                   f"How do undergraduates and graduate students compare on {name}?",
                   f"What do graduates say about {name}?"]
        elif plan.intent in (RT.THEME, RT.CATEGORY_SENTIMENT) and name:
            out = [] if plan.by == "survey_year" else [f"How has {name} changed over time?"]
            if plan.by != "level_group":
                out.append(f"How do undergraduates and graduate students compare on {name}?")
            if plan.by != "college":
                out.append(f"How do colleges compare on {name}?")
            out.append(f"What do graduates say about {name}?")
        elif plan.intent == RT.TREND and name:
            out = [f"How do colleges compare on {name}?",
                   f"How do undergraduates and graduate students compare on {name}?",
                   f"What do graduates say about {name}?"]
        elif plan.intent == RT.SENTIMENT or plan.metric == "sentiment":
            out = ["How do colleges compare on the share of positive answers?",
                   "How do undergraduates and graduate students compare on positive answers?",
                   "How has the share of positive answers changed over time?"]
        elif plan.intent in (RT.STANCE, RT.TREND):
            out = ["How do undergraduates and graduate students compare on seeing an advantage?",
                   "Has the share saying there is an advantage changed over time?",
                   "Why do some graduates see no advantage?"]
        elif plan.intent == RT.LENGTH:
            out = ["What are the most common advantages graduates mention?",
                   "How does answer length differ by college?"]
        else:
            out = ["What are the most common advantages graduates mention?",
                   "What share of graduates say there is an advantage?",
                   "How has criticism changed over time?"]
        def same(o: str) -> bool:
            p = RT.route(o, all_years=self.years)
            return (p.intent, p.themes, p.by, p.metric) == (plan.intent, plan.themes, plan.by,
                                                           plan.metric)
        return [o for o in out if not same(o)]

    def _instead(self, plan: RT.Plan) -> list[str]:
        if plan.cannot_kind == "missing_field":
            return ["How do responses differ by race/ethnicity?",
                    "How do responses differ by college?",
                    "How do undergraduates and graduate students compare?"]
        if plan.cannot_kind == "out_of_scope":
            return ["What share of graduates mention career readiness or job placement?",
                    "What do graduates say about careers?",
                    "What are the most common advantages graduates mention?"]
        return ["What are the most common advantages graduates mention?",
                "What do graduates say about co-op?",
                "What share of graduates say there is an advantage?"]

    # -- main --------------------------------------------------------------------

    def ask(self, question: str, previous: RT.Plan | None = None) -> Answer:
        plan = RT.route(question, all_years=self.years, previous=previous)

        if plan.intent == RT.CLARIFY:
            return Answer(question, CLARIFY, plan, insight="Sure. Which comparison would be most useful?",
                          options=plan.options)
        if plan.intent == RT.CANNOT:
            return self._cannot(plan)
        reason, partial_notes, excluded = self._field_checks(plan)
        if reason:
            return self._cannot(plan, reason)

        quotes, n_scope_q, n_rel = pd.DataFrame(), 0, 0
        results: list[Q.Result] = []
        f: FX.Facts | None = None
        filt, yrs = plan.filters or None, plan.years or None
        used_labels, limited, topic_label, hidden, q_years = True, False, None, None, []

        if plan.intent == RT.OVERVIEW:
            ov = Q.overview(self.conn, filters=filt, years=yrs, df=self.df)
            f = FX.Facts(kind="overview")
            f.add(ov["responses"], ov["analyzable"], ov["non_answers"], ov["labelled"], ov["pct_very_short"])
            f.years |= set(ov["years"])
            f.lines += [f"Responses: {ov['responses']:,}", f"Usable answers: {ov['analyzable']:,}",
                        f"Years: {guard._years_text(ov['years'])}"]
            f.template = (f"The dataset has {ov['responses']:,} responses from "
                          f"{guard._years_text(ov['years'])}, of which {ov['analyzable']:,} are "
                          f"usable answers.")
            used_labels = False
        elif plan.intent == RT.QUOTES:
            k = int(answer_settings()["max_quotes"])
            if plan.themes:
                quotes, n_scope_q, n_rel, q_years = self._theme_quotes(plan.themes, plan, k, plan.question)
                topic_label = " and ".join(FX.short(t) for t in plan.themes)
                if quotes.empty:
                    return self._cannot(plan, "No labelled answers in this scope talk about "
                                              f"{topic_label}.", kind=LIMITED)
            else:
                r = R.retrieve(self.conn, plan.topic or question, filters=filt, years=yrs,
                               k=k, ctx=self.ctx, df=self.df)
                if r.status in (R.UNAVAILABLE, R.EMPTY):
                    return self._cannot(plan, r.reason)
                if not r.ok:
                    plan.cannot_kind = "not_covered"
                    return self._cannot(plan, "No answers in the survey discuss this closely "
                                              "enough to quote. The survey asked about advantages "
                                              "over peers, so this topic may simply not come up.")
                quotes, n_scope_q, n_rel, q_years = r.quotes, r.n_searched, r.n_relevant, r.years
                topic_label = "this topic"
                used_labels = False
                limited = n_rel < EVIDENCE_MIN
        else:
            r = self._compute(plan)
            if r.status == "unavailable":
                return self._cannot(plan, r.reason)
            if r.status == "empty" or r.table.empty:
                return self._cannot(plan, r.reason or "No answers match these filters.", kind=LIMITED)
            results.append(r)
            theme_label = self.labels.get(plan.themes[0]) if plan.themes else None
            f = FX.for_result(plan, r, theme_label)
            used_labels = plan.intent != RT.LENGTH
            small = next((c for c in r.caveats if c.startswith("Not shown because fewer than")), None)
            if small:
                names = re.sub(r"\s*\(n=\d+\)", "", small.split(":", 1)[1]).strip().rstrip(".")
                hidden = f"Not shown (fewer than {self.min_n} answers): {names}."
            if plan.want_quotes and plan.themes:
                quotes, n_scope_q, _, _ = self._theme_quotes(plan.themes[:1], plan, 3, plan.question)

        quotes, qnotes = self._clean_quotes(quotes, n_scope_q if not quotes.empty else 10 ** 9)
        if f is None:
            n_years = int(quotes["survey_year"].nunique()) if not quotes.empty else 0
            f = FX.quotes_only(len(quotes), n_rel, n_years, topic_label or "this", limited)

        status = ANSWERED
        why = ""
        if limited:
            status = LIMITED
            why = (f"Only {n_rel} answers discuss this, so there are no percentages or trends. "
                   "The survey asked about advantages over peers, so it comes up only in passing.")
        elif partial_notes or plan.causal:
            status = PARTIAL
            bits = list(partial_notes)
            if plan.causal:
                bits.append("These are graduates' opinions from one survey question, with no "
                            "comparison group, so they show what people believe, not cause and effect.")
            why = " ".join(bits)

        caveats = [c for r in results for c in r.caveats]
        ins = INS.Insight(f.template, "template")
        if self.use_ai:
            ins = INS.write(self.conn, question, f, quotes=quotes, caveats=caveats,
                            follow_up_ok=self.can_answer, provider_name=self.provider)
        top = None
        if results and plan.intent == RT.RANKING:
            top = results[0].table.sort_values("pct", ascending=False)["theme_code"].iloc[0]
        fups = list(ins.follow_ups)
        for d in self._defaults(plan, top):
            if len(fups) >= 3:
                break
            if d.lower() not in {x.lower() for x in fups}:
                fups.append(d)

        chart_list = []
        for r in results:
            c = CH.for_result(plan, r, f, self.years)
            if c:
                chart_list.append(c)
        base_n = results[0].base_n if results else None
        yrs_used = results[0].years if results else (q_years or plan.years or self.years)
        note = self._data_note(plan, base_n, yrs_used, hidden=hidden, quote_notes=qnotes,
                               quotes_shown=not quotes.empty, used_labels=used_labels)
        insight = ins.text
        if plan.causal and status == PARTIAL:
            insight = insight + " The survey can't show whether one causes the other."
        return Answer(question, status, plan, insight=insight, insight_source=ins.source,
                      insight_issues=ins.issues, charts=chart_list[: int(answer_settings()["max_charts"])],
                      tables=[r.to_dict() for r in results], quotes=quotes, why=why,
                      follow_ups=fups[:3], data_note=note, caveats=caveats, facts=f.lines)

    def _compute(self, plan: RT.Plan) -> Q.Result:
        kw = dict(filters=plan.filters or None, years=plan.years or None, df=self.df)
        if plan.intent == RT.RANKING:
            return Q.theme_share(self.conn, **kw)
        if plan.intent == RT.THEME:
            return Q.theme_share(self.conn, themes=plan.themes, by=plan.by, **kw)
        if plan.intent == RT.TREND:
            value = {"theme": plan.themes[0] if plan.themes else None, "stance": "yes",
                     "sentiment": "positive"}[plan.metric]
            return Q.trend(self.conn, plan.metric, value, **kw)
        if plan.intent == RT.STANCE:
            return Q.distribution(self.conn, "stance", by=plan.by, **kw)
        if plan.intent == RT.SENTIMENT:
            return Q.distribution(self.conn, "sentiment", by=plan.by, **kw)
        if plan.intent == RT.LENGTH:
            return Q.response_length(self.conn, by=plan.by, **kw)
        if plan.intent == RT.CATEGORY_SENTIMENT:
            return Q.category_sentiment(self.conn, themes=plan.themes, **kw)
        raise ValueError(plan.intent)

    def _cannot(self, plan: RT.Plan, reason: str | None = None, kind: str = CANNOT) -> Answer:
        if plan.cannot_kind == "missing_field" and not reason:
            reason = guard.check(self.conn, plan.missing_field).reason
        reason = reason or plan.reason
        if plan.cannot_kind == "missing_field":
            head = (f"Good question. This dataset doesn't include "
                    f"{plan.missing_field.replace('_', ' ')}, so I can't compare responses on it.")
        elif plan.cannot_kind == "privacy":
            head = "I can't look up or identify individual respondents."
        elif plan.cannot_kind == "out_of_scope":
            head = (f"Thanks for asking. {plan.topic.replace('_', ' ').capitalize()} information "
                    "isn't part of this dataset, so I'm not able to answer that one.")
        elif kind == LIMITED:
            head = "There's too little in the data to answer this."
        else:
            head = "I can't answer that from this survey."
        return Answer(plan.question, kind, plan, insight=head, why=reason,
                      instead=[q for q in self._instead(plan) if self.can_answer(q)])
