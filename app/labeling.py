"""
Reference-set labeling app (Phase 3).

    streamlit run app/labeling.py

Runs locally only (see .streamlit/config.toml: bound to localhost, usage
statistics off). Labels are saved to data/review/review.db as you go, so
you can stop and resume at any time.

Order for each annotator: calibration (practice) -> test set (BLIND: model
labels hidden) -> tuning set (model labels pre-filled, fix mistakes).
See docs/06_human_review_guide.md.
"""

from __future__ import annotations

import html
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db, scheme  # noqa: E402
from uds.evaluation import metrics  # noqa: E402
from uds.review import sampling, store  # noqa: E402

st.set_page_config(page_title="UDS Labeling", page_icon="🏷️", layout="centered")

# ---------------------------------------------------------------------------
# Static content
# ---------------------------------------------------------------------------
TAX = config.taxonomy()
THEMES = [(t["code"], t["label"], " ".join(str(t.get("definition", "")).split()),
           t.get("examples", [])) for t in TAX["themes"]]
THEME_LABEL = {c: l for c, l, _, _ in THEMES}
NAMES = config.settings()["review"]["annotators"]
ASPECT_MIN = int(config.settings()["review"].get("aspect_min_words", 11))

STANCE_TEXT = {
    "yes": "Yes: sees an advantage",
    "no": "No: sees no advantage",
    "mixed": "Mixed: advantage with a reservation",
    "unclear": "Unclear / can't tell",
}
SENTIMENT_TEXT = {"positive": "Positive", "neutral": "Neutral",
                  "negative": "Negative", "mixed": "Mixed"}
SET_BANNER = {
    "calibration": ("Calibration · practice round, not scored",
                    "You and your teammate both label these. Afterwards, compare "
                    "on the Calibration review page and agree on edge cases."),
    "test": ("Test set · blind",
             "Model labels are hidden on purpose. Label from the text alone; "
             "these produce the official accuracy numbers."),
    "tuning": ("Tuning set · model labels pre-filled",
               "The rules' labels are filled in. Check each one and fix "
               "anything that's wrong."),
}


def conns():
    return db.connect(), store.connect()


def response_text(uds, rid: str, qid: str) -> dict | None:
    r = uds.execute(
        "SELECT response_id, raw_text, word_count FROM response "
        "WHERE respondent_id=? AND question_id=?", (rid, qid)).fetchone()
    return dict(r) if r else None


def model_labels(uds, response_id: int) -> store.Label:
    """The rules' labels, for pre-filling the tuning set only."""
    version = sampling.latest_model_version(uds)
    st_ = uds.execute("SELECT stance FROM response_stance WHERE response_id=? "
                      "AND model_version=?", (response_id, version)).fetchone()
    se = uds.execute("SELECT sentiment FROM response_sentiment WHERE response_id=? "
                     "AND model_version=?", (response_id, version)).fetchone()
    th = [r[0] for r in uds.execute(
        "SELECT theme_code FROM response_theme WHERE response_id=? AND model_version=? "
        "AND presence IN ('explicit','implicit')", (response_id, version))]
    stance = st_[0] if st_ and st_[0] in store.STANCES else "unclear"
    return store.Label(stance=stance, sentiment=se[0] if se else "neutral",
                       themes=tuple(th))


def show_text(text: str) -> None:
    st.markdown(
        f"<div style='font-size:1.15rem;line-height:1.6;padding:1rem 1.1rem;"
        f"border:1px solid rgba(128,128,128,.35);border-radius:.5rem;"
        f"white-space:pre-wrap'>{html.escape(text)}</div>",
        unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
uds, rev = conns()
sch = scheme.status()

with st.sidebar:
    st.header("UDS labeling")
    who = st.radio("Who's labeling?", list(store.ANNOTATORS),
                   format_func=lambda a: NAMES.get(a, a), key="who")
    page = st.radio("Page", ["Label", "Progress & agreement", "Calibration review",
                             "Adjudicate", "Coding guide", "Export / import"],
                    key="page")
    st.divider()
    q = store.queue(rev, who)
    done = sum(i["done"] for i in q)
    st.caption(f"{NAMES.get(who, who)}: {done} of {len(q)} labeled")
    st.progress(done / len(q) if q else 0.0)
    for s in store.SETS:
        items = [i for i in q if i["set_name"] == s]
        if items:
            st.caption(f"{s.title()}: {sum(i['done'] for i in items)}/{len(items)}")
    st.divider()
    st.caption(f"Coding scheme v{sch.version}: **{sch.status}**. {sch.reason}")


# ---------------------------------------------------------------------------
# Label page
# ---------------------------------------------------------------------------
def label_form(item: dict, editing: bool) -> None:
    rid, qid = item["respondent_id"], item["question_id"]
    k = f"{who}|{rid}|{qid}"
    resp = response_text(uds, rid, qid)
    title, help_ = SET_BANNER[item["set_name"]]
    pos = next(n for n, i in enumerate(q, 1) if i["respondent_id"] == rid
               and i["question_id"] == qid)
    st.subheader(title)
    st.caption(f"{help_}  ·  Item {pos} of {len(q)}"
               + ("  ·  **editing a saved label**" if editing else ""))
    if resp is None or resp["raw_text"] is None:
        st.error("This response isn't in the current database. Was uds.db "
                 "rebuilt from a different file? The sample must match the data.")
        return
    show_text(resp["raw_text"])

    existing = store.get_label(rev, rid, qid, who)
    if existing:
        default = existing
    elif item["mode"] == "prefilled":
        default = model_labels(uds, resp["response_id"])
    else:
        default = None

    st.markdown("##### 1. Does the respondent see an advantage?")
    stance = st.radio("Stance", store.STANCES, format_func=STANCE_TEXT.get,
                      index=store.STANCES.index(default.stance) if default else None,
                      horizontal=True, label_visibility="collapsed", key=k + "|stance")

    st.markdown("##### 2. Which categories apply? *(tick all that apply)*")
    ticked = []
    cols = st.columns(2)
    for n, (code, label, definition, examples) in enumerate(THEMES):
        ex = f"\n\nExample (paraphrase): “{examples[0]}”" if examples else ""
        with cols[n % 2]:
            if st.checkbox(label, value=bool(default and code in default.themes),
                           help=definition + ex, key=f"{k}|t|{code}"):
                ticked.append(code)

    st.markdown("##### 3. Overall sentiment")
    sentiment = st.radio(
        "Sentiment", store.SENTIMENTS, format_func=SENTIMENT_TEXT.get,
        index=store.SENTIMENTS.index(default.sentiment) if default else None,
        horizontal=True, label_visibility="collapsed", key=k + "|sent")
    st.caption("Judge the respondent's overall assessment of NU students' "
               "advantage, not just word choice. A plain “Yes, co-op” is positive; "
               "a plain “No” is negative.")

    aspects: dict[str, str] = {}
    if ticked and (resp["word_count"] or 0) >= ASPECT_MIN:
        st.markdown("##### 4. Sentiment toward each ticked category")
        for code in ticked:
            prev = default.aspects.get(code) if default else None
            v = st.radio(THEME_LABEL[code], store.ASPECT_SENTIMENTS,
                         index=store.ASPECT_SENTIMENTS.index(prev) if prev else None,
                         horizontal=True, format_func=str.title, key=f"{k}|a|{code}")
            if v:
                aspects[code] = v

    with st.expander("Hard case / note"):
        hard = st.checkbox("Flag as a hard case", value=bool(default and default.hard_case),
                           key=k + "|hard")
        note = st.text_input("Note (don't copy response text here)",
                             value=default.note if default else "", key=k + "|note")

    c1, c2, _ = st.columns([1, 1, 2])
    back = c1.button("← Previous", disabled=pos == 1, key=k + "|back")
    save = c2.button("Save & next →", type="primary", key=k + "|save")

    if back:
        prev_items = [i for i in q if i["seq"] < item["seq"]]
        if prev_items:
            p = prev_items[-1]
            st.session_state["edit"] = (p["respondent_id"], p["question_id"])
            st.rerun()
    if save:
        missing = []
        if stance is None:
            missing.append("stance")
        if sentiment is None:
            missing.append("sentiment")
        if ticked and (resp["word_count"] or 0) >= ASPECT_MIN and len(aspects) < len(ticked):
            missing.append("sentiment for every ticked category")
        if missing:
            st.warning("Please choose: " + ", ".join(missing) + ".")
            return
        mode = item["mode"]
        store.save_label(rev, rid, qid, who,
                         store.Label(stance, sentiment, tuple(ticked), aspects,
                                     hard, note.strip()), mode)
        st.session_state.pop("edit", None)
        st.rerun()


def page_label() -> None:
    if not q:
        st.info("No sample yet. Run `python scripts/run_sample.py`, then reload.")
        return
    edit = st.session_state.get("edit")
    item = None
    if edit:
        item = next((i for i in q if (i["respondent_id"], i["question_id"]) == tuple(edit)), None)
    if item is None:
        item = store.next_item(rev, who)
    if item is None:
        st.success(f"All {len(q)} items labeled. Thank you! Next: check "
                   "Progress & agreement, then Adjudicate with your teammate.")
        return
    # Re-opening a finished item via "Previous" is editing; otherwise it's new.
    label_form(item, editing=bool(edit))


# ---------------------------------------------------------------------------
# Agreement helpers
# ---------------------------------------------------------------------------
def agreement_block(set_name: str) -> None:
    pairs = store.paired_labels(rev, set_name)
    if not pairs:
        st.caption("No items labeled by both of you yet.")
        return
    a_st, b_st = [p["a_stance"] for p in pairs], [p["b_stance"] for p in pairs]
    a_se, b_se = [p["a_sentiment"] for p in pairs], [p["b_sentiment"] for p in pairs]
    codes = [c for c, *_ in THEMES]
    c1, c2, c3 = st.columns(3)
    c1.metric("Items both labeled", len(pairs))
    c2.metric("Stance κ", f"{metrics.cohen_kappa(a_st, b_st):.2f}",
              f"{metrics.percent_agreement(a_st, b_st):.0%} agree", delta_color="off")
    c3.metric("Sentiment κ", f"{metrics.cohen_kappa(a_se, b_se):.2f}",
              f"{metrics.percent_agreement(a_se, b_se):.0%} agree", delta_color="off")
    pk = metrics.per_theme_kappa([p["a_themes"] for p in pairs],
                                 [p["b_themes"] for p in pairs], codes)
    rows = []
    for c in codes:
        a_n = sum(c in p["a_themes"] for p in pairs)
        b_n = sum(c in p["b_themes"] for p in pairs)
        rows.append({"Category": THEME_LABEL[c], "A ticked": a_n, "B ticked": b_n,
                     "κ": None if (a_n == 0 and b_n == 0) else round(pk[c], 2)})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption("κ (kappa) = agreement beyond chance. <0.4 weak · 0.4–0.6 moderate · "
               "0.6–0.8 substantial · >0.8 near-perfect. Blank = neither ticked it.")


def page_progress() -> None:
    st.header("Progress & agreement")
    st.dataframe(pd.DataFrame(store.progress(rev)).assign(
        annotator=lambda d: d["annotator"].map(lambda a: NAMES.get(a, a))),
        hide_index=True, use_container_width=True)
    st.subheader("Calibration (practice)")
    agreement_block("calibration")
    st.subheader("Test set overlap (official agreement)")
    agreement_block("test")


def both_done(set_name: str, overlap_only: bool = True) -> bool:
    for a in store.ANNOTATORS:
        items = [i for i in store.queue(rev, a) if i["set_name"] == set_name
                 and (i["assigned_to"] == "both" or not overlap_only)]
        if not items or not all(i["done"] for i in items):
            return False
    return True


def label_summary(stance, sentiment, themes) -> str:
    t = ", ".join(THEME_LABEL[c] for c in sorted(themes)) or "(none)"
    return f"**{STANCE_TEXT[stance]}** · {SENTIMENT_TEXT[sentiment]}  \n{t}"


def page_calibration() -> None:
    st.header("Calibration review")
    if not both_done("calibration"):
        st.info("Opens once you've BOTH finished the 30 calibration items, so "
                "neither of you sees the other's labels early.")
        return
    agreement_block("calibration")
    pairs = [p for p in store.paired_labels(rev, "calibration") if not p["agree_all"]]
    st.subheader(f"{len(pairs)} item(s) where you differed")
    for p in pairs:
        r = response_text(uds, p["respondent_id"], p["question_id"])
        with st.container(border=True):
            show_text(r["raw_text"] if r else "(missing)")
            c1, c2 = st.columns(2)
            c1.markdown(f"*{NAMES['A']}*  \n" + label_summary(
                p["a_stance"], p["a_sentiment"], p["a_themes"]))
            c2.markdown(f"*{NAMES['B']}*  \n" + label_summary(
                p["b_stance"], p["b_sentiment"], p["b_themes"]))
    st.subheader("Edge-case notes")
    with st.form("note", clear_on_submit=True):
        n = st.text_area("Agreed rule (e.g. “‘experience’ with no job context → not "
                         "work experience”). Don't paste response text.")
        if st.form_submit_button("Add note") and n.strip():
            store.add_note(rev, n.strip(), NAMES.get(who, who))
            st.rerun()
    for n in store.notes(rev):
        st.markdown(f"- {html.escape(n['note'])}  \n  <small>{n['author']} · "
                    f"{n['created_at'][:10]}</small>", unsafe_allow_html=True)


def page_adjudicate() -> None:
    st.header("Adjudicate test overlap")
    if not both_done("test"):
        st.info("Opens once you've BOTH finished the 100 shared test items.")
        return
    pairs = [p for p in store.paired_labels(rev, "test") if not p["agree_all"]]
    todo = [p for p in pairs if store.get_label(
        rev, p["respondent_id"], p["question_id"], store.ADJUDICATED) is None]
    st.caption(f"{len(pairs)} disagreement(s); {len(todo)} still to settle. Items "
               "you agreed on need no adjudication; your shared label is final.")
    if not todo:
        st.success("All disagreements settled.")
        return
    p = todo[0]
    r = response_text(uds, p["respondent_id"], p["question_id"])
    show_text(r["raw_text"] if r else "(missing)")
    c1, c2 = st.columns(2)
    c1.markdown(f"*{NAMES['A']}*  \n" + label_summary(p["a_stance"], p["a_sentiment"], p["a_themes"]))
    c2.markdown(f"*{NAMES['B']}*  \n" + label_summary(p["b_stance"], p["b_sentiment"], p["b_themes"]))
    st.markdown("##### Agreed final label")
    k = f"adj|{p['respondent_id']}"
    st.caption("Only fields you both agreed on are pre-selected; disputed fields "
               "start blank so neither person's answer is the default.")
    agreed_st = p["a_stance"] if p["a_stance"] == p["b_stance"] else None
    agreed_se = p["a_sentiment"] if p["a_sentiment"] == p["b_sentiment"] else None
    stance = st.radio("Stance", store.STANCES, format_func=STANCE_TEXT.get,
                      index=store.STANCES.index(agreed_st) if agreed_st else None,
                      horizontal=True, key=k + "s")
    union = p["a_themes"] | p["b_themes"]
    themes = st.multiselect("Categories", [c for c, *_ in THEMES],
                            default=sorted(p["a_themes"] & p["b_themes"]),
                            format_func=THEME_LABEL.get, key=k + "t",
                            help="Pre-selected: categories you both ticked. Disputed: "
                                 + ", ".join(THEME_LABEL[c] for c in sorted(union - (p['a_themes'] & p['b_themes']))))
    sentiment = st.radio("Sentiment", store.SENTIMENTS, format_func=SENTIMENT_TEXT.get,
                         index=store.SENTIMENTS.index(agreed_se) if agreed_se else None,
                         horizontal=True, key=k + "se")
    if st.button("Save agreed label", type="primary"):
        if stance is None or sentiment is None:
            st.warning("Please choose both a stance and a sentiment.")
            return
        store.save_label(rev, p["respondent_id"], p["question_id"], store.ADJUDICATED,
                         store.Label(stance, sentiment, tuple(themes)), "adjudicated")
        st.rerun()


def page_guide() -> None:
    st.header("Coding guide")
    st.caption(f"Coding scheme v{sch.version}: {sch.status}. {sch.reason} "
               "Multiple categories per response: "
               f"{'allowed' if sch.multi_label else 'not allowed'}.")
    st.subheader("Stance")
    for c in store.STANCES:
        st.markdown(f"- **{STANCE_TEXT[c]}**")
    st.subheader("Categories")
    for code, label, definition, examples in THEMES:
        with st.expander(label):
            st.write(definition)
            for e in examples:
                st.caption(f"Example (hand-written paraphrase): “{e}”")
    st.subheader("Sentiment")
    st.write("Overall assessment of whether NU students have an advantage "
             "(the “judgment” definition). Positive / Neutral / Negative / Mixed.")
    notes = store.notes(rev)
    if notes:
        st.subheader("Agreed edge-case notes")
        for n in notes:
            st.markdown(f"- {html.escape(n['note'])}")


def page_export() -> None:
    st.header("Export / import")
    st.write("For a teammate labeling on another authorized machine: export "
             "your labels (IDs and labels only, no response text), send the "
             "file through an approved channel, and import it on the other side. "
             "Both machines must have the same sample (same source file, same seed).")
    if st.button(f"Export {NAMES.get(who, who)}'s labels"):
        path = store.export_labels(rev, who)
        st.success(f"Saved {path}")
        st.download_button("Download CSV", path.read_bytes(), file_name=path.name)
    up = st.file_uploader("Import a labels CSV", type=["csv"])
    if up is not None and st.button("Import"):
        tmp = config.review_db_path().parent / "exports" / f"import_{up.name}"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(up.getvalue())
        try:
            n = store.import_labels(rev, tmp)
            st.success(f"Imported {n} label(s).")
        except ValueError as exc:
            st.error(str(exc))


{"Label": page_label, "Progress & agreement": page_progress,
 "Calibration review": page_calibration, "Adjudicate": page_adjudicate,
 "Coding guide": page_guide, "Export / import": page_export}[page]()
