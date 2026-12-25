"""
Ask Husky, the local interface. Start it with:

    python scripts/run_app.py          # http://localhost:8502

Screens: the chat (default) and the dashboard (only via Explore). Everything
runs on this computer; with AI on, only the computed numbers and a few
scrubbed quotes go to Gemini, through the data-protection gate.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import streamlit as st  # noqa: E402

from uds.app import chat, dashboard, state, theme  # noqa: E402

st.set_page_config(page_title="Ask Husky", page_icon=theme.mascot(), layout="centered",
                   initial_sidebar_state="collapsed")
state.init()
s = st.session_state
if s.page not in ("chat", "dashboard"):
    s.page = "chat"
st.markdown(theme.css(s.page), unsafe_allow_html=True)
st.markdown(theme.header_html(), unsafe_allow_html=True)
if state.bot().synthetic:
    st.markdown(theme.demo_banner_html(), unsafe_allow_html=True)

if s.page == "dashboard":
    dashboard.screen()
else:
    chat.screen()
