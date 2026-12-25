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

# This branch's .streamlit/config.toml has no localhost-only setting (a hosting
# service has to reach the demo), so never serve REAL responses from here.
from uds.llm import gate  # noqa: E402

if (st.get_option("server.address") != "localhost"
        and not gate.data_is_synthetic(db.connect())):
    st.error("Real survey answers are only shown on this computer. Restart with: "
             "streamlit run app/labeling.py --server.address localhost")
    st.stop()

# ---------------------------------------------------------------------------
# Static content
# ---------------------------------------------------------------------------
TAX = config.taxonomy()
THEMES = [(t["code"], t["label"], " ".join(str(t.get("definition", "")).split()),
           t.get("examples", [])) for t in TAX["themes"]]
THEME_LABEL = {c: l for c, l, _, _ in THEMES}
NAMES = store.annotators()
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
                    "Everyone labels these same 30. Afterwards, the team compares "
                    "on the Calibration review page and agrees on edge cases."),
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
    who = st.radio("Who's labeling?", list(NAMES),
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
    if q:
        st.caption(f"Sample fingerprint: **{store.sample_fingerprint(rev)}**")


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
        st.success(f"All {len(q)} items labeled. Thank you! Next: export your "
                   "labels (Export / import page) and send the file to the project lead.")
        return
    # Re-opening a finished item via "Previous" is editing; otherwise it's new.
    label_form(item, editing=bool(edit))


# ---------------------------------------------------------------------------
# Agreement helpers
# ---------------------------------------------------------------------------
def name(a: str) -> str:
    return NAMES.get(a, a)


def agreement_block(set_name: str) -> None:
    items = store.shared_items(rev, set_name)
    if not items:
        st.caption("No shared items fully labeled yet.")
        return
    order = lambda it: [it["labels"][r] for r in it["raters"]]   # noqa: E731
    stance = [[l.stance for l in order(it)] for it in items]
    sent = [[l.sentiment for l in order(it)] for it in items]
    themes = [[set(l.themes) for l in order(it)] for it in items]
    full = sum(it["agree_all"] for it in items) / len(items)
    c1, c2, c3 = st.columns(3)
    c1.metric("Shared items done", len(items), f"{full:.0%} fully agree", delta_color="off")
    c2.metric("Stance κ", f"{metrics.fleiss_kappa(stance):.2f}")
    c3.metric("Sentiment κ", f"{metrics.fleiss_kappa(sent):.2f}")
    codes = [c for c, *_ in THEMES]
    pk = metrics.per_theme_fleiss(themes, codes)
    rows = []
    for c in codes:
        n = sum(c in s for item in themes for s in item)
        rows.append({"Category": THEME_LABEL[c], "Times ticked": n,
                     "κ": None if n == 0 else round(pk[c], 2)})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.caption("κ = Fleiss' kappa: agreement beyond chance across all raters. "
               "<0.4 weak · 0.4–0.6 moderate · 0.6–0.8 substantial · >0.8 "
               "near-perfect. Blank = nobody ticked it.")


def page_progress() -> None:
    st.header("Progress & agreement")
    prog = pd.DataFrame(store.progress(rev))
    table = prog.pivot_table(index="name", columns="set", values=["done", "total"],
                             aggfunc="sum", sort=False)
    show = pd.DataFrame({s.title(): table["done"][s].astype(str) + " / " +
                         table["total"][s].astype(str) for s in store.SETS})
    st.dataframe(show, use_container_width=True)
    st.subheader("Calibration (practice, everyone)")
    agreement_block("calibration")
    st.subheader("Shared test items (official agreement)")
    agreement_block("test")


def label_summary(lab: store.Label) -> str:
    t = ", ".join(THEME_LABEL[c] for c in sorted(lab.themes)) or "(none)"
    return f"**{STANCE_TEXT[lab.stance]}** · {SENTIMENT_TEXT[lab.sentiment]}  \n{t}"


def show_raters(item: dict) -> None:
    cols = st.columns(min(len(item["raters"]), 4))
    for n, r in enumerate(item["raters"]):
        cols[n % len(cols)].markdown(f"*{name(r)}*  \n" + label_summary(item["labels"][r]))


def page_calibration() -> None:
    st.header("Calibration review")
    if not store.set_complete(rev, "calibration"):
        st.info("Opens once EVERYONE has finished the 30 calibration items, so "
                "nobody sees anyone else's labels early. If people label on "
                "their own machines, import everyone's export first "
                "(Export / import page).")
        return
    agreement_block("calibration")
    diff = [it for it in store.shared_items(rev, "calibration") if not it["agree_all"]]
    st.subheader(f"{len(diff)} item(s) where people differed")
    for it in diff:
        r = response_text(uds, it["respondent_id"], it["question_id"])
        with st.container(border=True):
            show_text(r["raw_text"] if r else "(missing)")
            show_raters(it)
    st.subheader("Edge-case notes")
    with st.form("note", clear_on_submit=True):
        n = st.text_area("Agreed rule (e.g. “‘experience’ with no job context → not "
                         "work experience”). Don't paste response text.")
        if st.form_submit_button("Add note") and n.strip():
            store.add_note(rev, n.strip(), name(who))
            st.rerun()
    for n in store.notes(rev):
        st.markdown(f"- {html.escape(n['note'])}  \n  <small>{n['author']} · "
                    f"{n['created_at'][:10]}</small>", unsafe_allow_html=True)


def page_adjudicate() -> None:
    st.header("Adjudicate shared test items")
    st.caption("Each shared test item was labeled by two people. Where they "
               "differed, the two of them agree a final label together. An item "
               "appears here once both of its labelers have finished it.")
    diff = [it for it in store.shared_items(rev, "test") if not it["agree_all"]]
    todo = [it for it in diff if store.get_label(
        rev, it["respondent_id"], it["question_id"], store.ADJUDICATED) is None]
    pending = len([it for it in store.shared_items(rev, "test", complete_only=False)
                   if not it["complete"]])
    st.caption(f"{len(diff)} disagreement(s) so far; {len(todo)} still to settle; "
               f"{pending} shared item(s) not yet labeled by both people.")
    if not todo:
        st.success("Nothing to settle right now.")
        return
    it = todo[0]
    labs = [it["labels"][r] for r in it["raters"]]
    r = response_text(uds, it["respondent_id"], it["question_id"])
    show_text(r["raw_text"] if r else "(missing)")
    show_raters(it)
    st.markdown(f"##### Agreed final label ({' & '.join(name(x) for x in it['raters'])})")
    st.caption("Only fields both people agreed on are pre-selected; disputed fields "
               "start blank so neither person's answer is the default.")
    agreed_st = labs[0].stance if all(l.stance == labs[0].stance for l in labs) else None
    agreed_se = labs[0].sentiment if all(l.sentiment == labs[0].sentiment for l in labs) else None
    both = set.intersection(*(set(l.themes) for l in labs))
    disputed = set.union(*(set(l.themes) for l in labs)) - both
    k = f"adj|{it['respondent_id']}"
    stance = st.radio("Stance", store.STANCES, format_func=STANCE_TEXT.get,
                      index=store.STANCES.index(agreed_st) if agreed_st else None,
                      horizontal=True, key=k + "s")
    themes = st.multiselect("Categories", [c for c, *_ in THEMES], default=sorted(both),
                            format_func=THEME_LABEL.get, key=k + "t",
                            help="Pre-selected: categories both ticked. Disputed: "
                                 + (", ".join(THEME_LABEL[c] for c in sorted(disputed)) or "none"))
    sentiment = st.radio("Sentiment", store.SENTIMENTS, format_func=SENTIMENT_TEXT.get,
                         index=store.SENTIMENTS.index(agreed_se) if agreed_se else None,
                         horizontal=True, key=k + "se")
    if st.button("Save agreed label", type="primary"):
        if stance is None or sentiment is None:
            st.warning("Please choose both a stance and a sentiment.")
            return
        store.save_label(rev, it["respondent_id"], it["question_id"], store.ADJUDICATED,
                         store.Label(stance, sentiment, tuple(themes),
                                     note=f"agreed by {' & '.join(name(x) for x in it['raters'])}"),
                         "adjudicated")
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
    st.write("Everyone labels on their own authorized machine, then exports "
             "their labels (IDs and labels only, no response text) and sends the "
             "file to the project lead through an approved channel. The lead "
             "imports all the files here. Every machine must have the same sample: "
             "same source file and same project version, so the same people "
             "get the same items.")
    choices = {who: f"{NAMES.get(who, who)}'s labels",
               store.ADJUDICATED: "Adjudicated (final agreed) labels",
               None: "All labels (everyone + adjudicated)"}
    pick = st.radio("What to export", list(choices), format_func=choices.get,
                    key="export_pick")
    n = rev.execute("SELECT COUNT(*) FROM reference_label" +
                    ("" if pick is None else " WHERE annotator=?"),
                    () if pick is None else (pick,)).fetchone()[0]
    st.caption(f"{n} label(s) to export.")
    if n:
        path = store.export_labels(rev, pick)
        st.download_button("Download CSV", path.read_bytes(), file_name=path.name,
                           mime="text/csv")
        st.caption(f"Also saved on this machine: {path}")
    else:
        st.info("Nothing to export yet for this choice. If adjudication was done "
                "on another computer, export from that computer.")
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
