"""
Screen 2: the dashboard, a quieter extension of the chat. Opened only from
"Explore" on an answer, with that answer's filters already applied.

Views: trend (95% band, significant change marked), compare groups (hidden
groups shown as "too few responses"), quotes browser. Filters: year,
group, topic; fields the data can't use for the chosen years are greyed
out with the reason. Same data note, suppression, significance, chart and
export rules as the chat, because it calls the same code.

Not built on purpose: chart builders, raw tables, custom metrics.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from ..analytics import frame as fr
from ..analytics import guard
from ..analytics import queries as Q
from ..assistant import charts as CH
from ..assistant import facts as FX
from ..assistant import router as RT
from ..assistant.answer import ANSWERED, Answer
from ..rag import retrieve as R
from . import chat, state

FILTER_FIELDS = ["college", "level_group", "program_group", "gender", "race", "campus"]
GROUP_PLURAL = {"college": "colleges", "level_group": "undergraduates and graduate students",
                "gender": "men and women", "race": "race/ethnicity groups",
                "program_group": "program groups", "campus": "campuses"}
STANCE_KEY, SENT_KEY = "stance:yes", "sentiment:positive"
VIEWS = {"trend": "Trend over time", "groups": "Compare groups", "quotes": "Quotes"}


def topics() -> dict[str, str]:
    """key -> label for the topic filter."""
    out = {STANCE_KEY: "Says graduates have an advantage",
           SENT_KEY: "Positive about Northeastern"}
    out |= {f"theme:{c}": l for c, l in fr.theme_labels().items()}
    return out


def _as_list(v) -> list:
    return [] if v in (None, "", []) else (list(v) if isinstance(v, (list, tuple, set)) else [v])


def _values(df: pd.DataFrame, f: str) -> list[str]:
    v = df[f].dropna().astype(str)
    return sorted(x for x in v.unique() if x != Q.NOT_AVAILABLE)


def filters_panel(d: dict, view: str) -> tuple[dict, list[int], str, str | None, str | None]:
    b = state.bot()
    t = topics()
    key0 = (f"theme:{d['value']}" if d.get("metric") == "theme" else
            STANCE_KEY if d.get("metric") == "stance" else SENT_KEY)
    c1, c2, c3 = st.columns([2.2, 2.6, 1.4], gap="medium")
    topic = c1.selectbox("Topic", list(t), index=list(t).index(key0) if key0 in t else 0,
                         format_func=t.get, key="dash_topic")
    chosen = [y for y in (d.get("years") or b.years) if y in b.years] or b.years
    lo, hi = c2.select_slider("Years", options=b.years, value=(min(chosen), max(chosen)),
                              key="dash_years")
    years = [y for y in b.years if lo <= y <= hi]
    sentiment = None
    if view == "quotes" and topic.startswith("theme:"):
        sentiment = c3.selectbox("Tone of the mention", [None, "positive", "negative", "neutral"],
                                 index=[None, "positive", "negative", "neutral"].index(
                                     d.get("sentiment")),
                                 format_func=lambda x: "Any" if x is None else x.capitalize(),
                                 key="dash_sent")
    by = None
    if view == "groups":
        usable = [f for f in FILTER_FIELDS
                  if guard.check(b.conn, f, years).status != guard.UNAVAILABLE]
        by0 = d.get("by") if d.get("by") in usable else (usable[0] if usable else None)
        by = c3.selectbox("Compare by", usable, index=usable.index(by0) if by0 else 0,
                          format_func=lambda f: guard.LABELS.get(f, f), key="dash_by")
    active = bool(d.get("filters"))
    box = st.expander("Group filters" + (" (from your answer)" if active else ""), expanded=active)
    cols = box.columns(3, gap="small")
    filters = {}
    for i, f in enumerate(FILTER_FIELDS):
        a = guard.check(b.conn, f, years)
        current = [str(v) for v in _as_list((d.get("filters") or {}).get(f))]
        label = guard.LABELS.get(f, f)
        col = cols[i % 3]
        if a.status == guard.UNAVAILABLE:
            col.multiselect(label, [], disabled=True, key=f"dash_f_{f}", help=a.reason,
                            placeholder="Not available for these years")
            col.caption(f"Greyed out: {a.reason}")
            continue
        chosen = col.multiselect(label, _values(b.df, f), default=[v for v in current
                                                                    if v in _values(b.df, f)],
                                 key=f"dash_f_{f}",
                                 help=a.reason if a.status == guard.PARTIAL else None)
        if chosen:
            filters[f] = chosen if len(chosen) > 1 else chosen[0]
    return filters, years, topic, sentiment, by


def _plan(view: str, topic: str, filters: dict, years: list[int], by: str | None) -> RT.Plan:
    kind, value = topic.split(":", 1)
    themes = [value] if kind == "theme" else []
    if view == "trend":
        return RT.Plan(question="", intent=RT.TREND, metric=kind, themes=themes,
                       filters=filters, years=years)
    intent = {"theme": RT.THEME, "stance": RT.STANCE, "sentiment": RT.SENTIMENT}[kind]
    return RT.Plan(question="", intent=intent, metric=kind, themes=themes, by=by,
                   filters=filters, years=years)


def _compute(plan: RT.Plan, view: str) -> Q.Result:
    b = state.bot()
    if view == "trend":
        value = plan.themes[0] if plan.themes else ("yes" if plan.metric == "stance" else "positive")
        return Q.trend(b.conn, plan.metric, value, filters=plan.filters or None,
                       years=plan.years or None, df=b.df)
    return b._compute(plan)


def _hidden(r: Q.Result) -> str | None:
    if not r.suppressed:
        return None
    return f"Not shown (fewer than {state.bot().min_n} answers): {', '.join(map(str, r.suppressed))}."


def ask_question(view: str, topic: str, by: str | None) -> str:
    kind, value = topic.split(":", 1)
    what = (FX.short(value) if kind == "theme" else
            "seeing an advantage" if kind == "stance" else "positive answers")
    if view == "groups" and by in GROUP_PLURAL:
        return f"How do {GROUP_PLURAL[by]} compare on {what}?"
    if view == "quotes" and kind == "theme":
        return f"What do graduates say about {what}?"
    return f"How has {what} changed over time?"


def numbers_view(view: str, topic: str, filters: dict, years: list[int], by: str | None) -> Answer | None:
    b = state.bot()
    plan = _plan(view, topic, filters, years, by)
    reason, _, _, left_out = b._field_checks(plan)
    if reason:
        st.warning(reason)
        return None
    r = _compute(plan, view)
    if not r.ok or r.table.empty:
        st.info(r.reason or "No answers match these filters.")
        return None
    theme_label = b.labels.get(plan.themes[0]) if plan.themes else None
    f = FX.for_result(plan, r, theme_label)
    spec = CH.for_result(plan, r, f, b.years)
    st.markdown(f'<div class="ah-insight">{chat.insight_html(f.template)}</div>', unsafe_allow_html=True)
    if spec:
        chat.chart(spec, key=f"dash_{view}")
    lines = b._data_note(plan, r.base_n, r.years, hidden=_hidden(r), quote_notes=[],
                         quotes_shown=False, used_labels=True, left_out=left_out)
    chat.data_note(lines)
    return Answer(question=spec["title"] if spec else r.title, status=ANSWERED, plan=plan,
                  insight=f.template, charts=[spec] if spec else [], note_lines=lines,
                  data_note=" • ".join(lines), label_version=r.label_version)


def quotes_view(topic: str, filters: dict, years: list[int], sentiment: str | None) -> Answer | None:
    b = state.bot()
    kind, value = topic.split(":", 1)
    if kind != "theme":
        st.info("Choose a topic to browse quotes.")
        return None
    plan = RT.Plan(question="", intent=RT.QUOTES, themes=[value], filters=filters, years=years)
    reason, _, _, left_out = b._field_checks(plan)
    if reason:
        st.warning(reason)
        return None
    r = R.quotes_for_theme(b.conn, value, filters=filters or None, years=years, k=10,
                           sentiment=sentiment, ctx=b.ctx, df=b.df)
    if not r.ok or r.quotes.empty:
        st.info(r.reason or "No quotes match these filters.")
        return None
    notes = []
    if r.n_searched < b.min_n:
        st.info(f"Fewer than {b.min_n} answers match these filters, so quotes aren't shown: "
                "they could identify people.")
        return None
    q = r.quotes
    if "pii_flag" in q and q["pii_flag"].any():
        q = q[~q["pii_flag"].astype(bool)]
        notes.append("Answers flagged for personal details are not quoted.")
    tone = f" ({sentiment} mentions)" if sentiment else ""
    title = f"What graduates say about {FX.short(value)}{tone}"
    st.markdown(f'<div class="ah-insight">{chat.esc(title)}</div>', unsafe_allow_html=True)
    a = Answer(question=title, status=ANSWERED, plan=plan, insight=title,
               quotes=q.reset_index(drop=True))
    chat.quotes(a)
    a.note_lines = b._data_note(plan, None, r.years, hidden=None, quote_notes=notes,
                                quotes_shown=True, used_labels=False, left_out=left_out)
    a.data_note = " ".join(a.note_lines)
    chat.data_note(a.note_lines)
    return a


def screen() -> None:
    s = st.session_state
    d = s.dash or {"view": "trend", "metric": "stance", "value": "yes", "filters": {}, "years": []}
    with st.container(key="act_dashtop"):
        if st.button("Back to chat", key="back_to_chat", icon=":material/arrow_back:"):
            s.page = "chat"
            st.rerun()
        ask_slot = st.empty()
    st.markdown('<div class="ah-name" style="font-size:1.15rem;margin:6px 0 2px 0">'
                'Explore the data</div><div class="ah-tag" style="margin-bottom:10px">'
                'Same figures, rules and notes as the chat; change the filters to look '
                'closer.</div>', unsafe_allow_html=True)
    views = list(VIEWS)
    view = st.radio("View", views, index=views.index(d.get("view", "trend")),
                    format_func=VIEWS.get, horizontal=True, key="dash_view",
                    label_visibility="collapsed")
    filters, years, topic, sentiment, by = filters_panel(d, view)
    if view == "quotes":
        ans = quotes_view(topic, filters, years, sentiment)
    else:
        ans = numbers_view(view, topic, filters, years, by)
    if ans is not None:
        chat.actions(Answer(**{**ans.__dict__, "explore": None}), "dash")
    q = ask_question(view, topic, by)
    if ask_slot.button("Ask Husky about this", key="ask_about", type="primary",
                       icon=":material/chat:", help=f"Asks: {q}"):
        state.queue(q, previous=RT.Plan(question=q, intent=RT.THEME, filters=filters,
                                        years=years if years != state.bot().years else []))
        st.rerun()
