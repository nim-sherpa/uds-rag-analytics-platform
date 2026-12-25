"""The hosted demo: only made-up data, no AI, clearly marked."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Own process: the demo entry point sets environment variables for the whole app.
SCRIPT = """
import os, sys
from streamlit.testing.v1 import AppTest
os.environ.update(GEMINI_API_KEY="must-not-be-used", UDS_ASK_HUSKY_AI="1",
                  UDS_DB_PATH="/nonexistent/real.db")
at = AppTest.from_file("demo/streamlit_app.py", default_timeout=120).run()
assert not at.exception, at.exception
assert "GEMINI_API_KEY" not in os.environ
from uds import config
from uds.app import state
assert "ask-husky-demo" in str(config.db_path())
assert state.bot().synthetic and not state.use_ai()
page = lambda: " ".join(m.value for m in at.markdown)
assert "made up" in page()
first = [b for b in at.button if (b.key or "").startswith("st_")][0]
assert "top three concerns" in first.label
first.click().run()
assert not at.exception, at.exception
a = at.session_state.messages[-1]["answer"]
assert a.status == "answered" and len(a.tables[0]["table"]) == 3, a.insight
assert any("Made-up demo data" in l for l in a.note_lines)
from uds.assistant import export
assert export.pdf(a)[:4] == b"%PDF" and export.pptx(a)[:2] == b"PK"
print("demo ok")
"""


def test_demo_uses_only_made_up_data(tmp_path):
    env = dict(os.environ, TMPDIR=str(tmp_path))
    r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=240)
    assert "demo ok" in r.stdout, r.stdout[-1500:] + r.stderr[-3000:]
