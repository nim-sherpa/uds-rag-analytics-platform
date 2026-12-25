"""
Ask Husky on MADE-UP data, for hosting where anyone can open it.

    streamlit run demo/streamlit_app.py

On first start it writes synthetic answers to a temporary folder and builds a
database from them. It can't show real survey data or call an AI service: the
data paths always point at that folder, AI is off, any API key is dropped, and
it stops if the database isn't marked synthetic.
"""

import os
import runpy
import sys
import tempfile
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(tempfile.gettempdir()) / "ask-husky-demo"

os.environ.update({
    "UDS_DB_PATH": str(OUT / "uds.db"),
    "UDS_REVIEW_DB_PATH": str(OUT / "review.db"),
    "UDS_REPORTS_DIR": str(OUT / "reports"),
    "UDS_VECTORS_DIR": str(OUT / "vectors"),
    "UDS_LLM_CACHE_PATH": str(OUT / "llm_cache.db"),
    "UDS_LABEL_VERSION": "rules-v1.0-sent_evaluative",
    "UDS_ASK_HUSKY_AI": "0",
})
os.environ.pop("GEMINI_API_KEY", None)
sys.path.insert(0, str(ROOT / "src"))


@st.cache_resource(show_spinner=False)
def build() -> bool:
    """Once per server start, however many people open the page."""
    make = runpy.run_path(str(ROOT / "scripts" / "make_demo_data.py"))
    make["main"]([str(OUT), "--showcase"])
    from uds import db
    from uds.llm import gate
    from uds.semantic import embed
    conn = db.connect()
    if not gate.data_is_synthetic(conn):
        raise RuntimeError("The demo only runs on synthetic data.")
    embed.embed_all(conn, verbose=False)       # so the first question isn't slow
    return True


build()
runpy.run_path(str(ROOT / "src" / "uds" / "app" / "main.py"), run_name="__main__")
