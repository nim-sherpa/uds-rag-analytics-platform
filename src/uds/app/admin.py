"""
Data page (admins only, behind the minimal admin switch). Links to the
existing tools; no new ingestion here.
"""

from __future__ import annotations

import streamlit as st

from ..analytics import guard
from ..assistant import accuracy as ACC
from . import state


def screen() -> None:
    s = st.session_state
    if st.button("← Back to chat", key="admin_back"):
        s.page = "chat"
        st.rerun()
    st.markdown("### Data")
    b = state.bot()
    version = b.df.attrs.get("label_version", "")
    d = b.df[b.df["is_analyzable"] == 1]
    c = st.columns(3)
    c[0].metric("Usable answers", f"{len(d):,}")
    c[1].metric("Labelled", f"{int(d['labelled'].sum()):,}")
    c[2].metric("Survey years", guard._years_text(b.years))
    st.markdown(f"**Active label version:** `{version}` (config/settings.yaml, "
                "analytics.label_version)")
    sc = ACC.scores(version)
    if sc:
        st.markdown(f"**Accuracy on {sc['n']} team-checked answers:** advantage yes/no "
                    f"{ACC.pct(sc['stance'])}, positive/negative {ACC.pct(sc['sentiment'])}, "
                    f"topics {ACC.pct(sc['themes'])} (weighted F1).")
    else:
        st.warning("No evaluation found for the active label version.")
    per_year = d.groupby("survey_year").size().rename("answers").to_frame()
    st.bar_chart(per_year, color="#C8102E", height=220)

    st.markdown("#### Tools")
    st.markdown(
        "- **Label review** (check and correct labels): run "
        "`streamlit run app/labeling.py --server.port 8501`, then open "
        "[http://localhost:8501](http://localhost:8501).\n"
        "- **Load a new survey year:** `python scripts/run_build.py` (README: 'Loading a different survey file'); "
        "not done from this app.\n"
        "- **What was sent to the AI:** `python scripts/show_send_log.py` (IDs and counts only).")
