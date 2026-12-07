"""
Session state for Ask Husky, kept in st.session_state so moving between the
chat and the dashboard never loses the conversation.

  messages   the conversation: {"role": "user", "text"} / {"role": "assistant", "answer"}
  prev_plan  the last answered plan; follow-ups inherit its filters and years.
             "Clear filters" sets it to None.
  pending    a question queued by a button (starter, follow-up, suggestion)
  page       chat | dashboard
  dash       the dashboard's view and filters (set by Explore)
"""

from __future__ import annotations

import os
import random

import streamlit as st

from .. import db
from ..assistant.answer import Assistant, app_settings


def use_ai() -> bool:
    env = os.environ.get("UDS_ASK_HUSKY_AI")
    if env is not None:
        return env.lower() in ("1", "true", "yes")
    return bool(app_settings().get("use_ai", True))


@st.cache_resource(show_spinner=False)
def assistant(ai: bool) -> Assistant:
    return Assistant(db.connect(check_same_thread=False), use_ai=ai)


def bot() -> Assistant:
    return assistant(use_ai())


@st.cache_resource(show_spinner=False)
def starter_pool() -> list[str]:
    """Starter questions from config that the data can answer."""
    b = bot()
    return [q for q in app_settings().get("starters", []) if b.can_answer(q)]


def init() -> None:
    s = st.session_state
    s.setdefault("messages", [])
    s.setdefault("prev_plan", None)
    s.setdefault("pending", None)
    s.setdefault("page", "chat")
    s.setdefault("dash", {})
    if "starters" not in s:
        # The first configured question (top concerns) always shows; 3 more rotate.
        pool = starter_pool()
        first, rest = pool[:1], pool[1:]
        s.starters = first + random.sample(rest, min(3, len(rest)))


def queue(question: str, previous="keep") -> None:
    """Ask a question on the next run. previous: 'keep' (follow-up), None, or a Plan."""
    st.session_state.pending = {"q": question, "previous": previous}
    st.session_state.page = "chat"


def clear_filters() -> None:
    st.session_state.prev_plan = None


def open_dashboard(explore: dict) -> None:
    """Open the dashboard with an answer's view and filters (resetting old widget choices)."""
    for k in [k for k in st.session_state if str(k).startswith("dash_")]:
        del st.session_state[k]
    st.session_state.dash = dict(explore)
    st.session_state.page = "dashboard"
