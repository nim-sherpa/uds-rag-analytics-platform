#!/usr/bin/env python3
"""
Start Ask Husky on this computer:

    python scripts/run_app.py                # http://localhost:8502
    python scripts/run_app.py --no-ai        # template sentences only, no AI call
    python scripts/run_app.py --port 8600
    python scripts/run_app.py --demo DIR     # synthetic demo data (screenshots, demos)
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def demo_label_version(path: Path) -> str:
    """The demo's labels: the newest rule-based version in its database."""
    import sqlite3
    if not path.exists():
        sys.exit(f"No demo database at {path}. Make one: python scripts/make_demo_data.py DIR")
    with sqlite3.connect(path) as c:
        row = c.execute("SELECT model_version FROM response_stance "
                        "GROUP BY model_version ORDER BY MAX(rowid) DESC LIMIT 1").fetchone()
    if not row:
        sys.exit(f"The demo database at {path} has no labels. Re-run make_demo_data.py.")
    return row[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8502)
    ap.add_argument("--no-ai", action="store_true")
    ap.add_argument("--demo", metavar="DIR", help="use a synthetic demo database "
                    "(scripts/make_demo_data.py) instead of the real one")
    a = ap.parse_args()
    env = dict(os.environ)
    if a.no_ai:
        env["UDS_ASK_HUSKY_AI"] = "0"
    if a.demo:
        env["UDS_DB_PATH"] = str(Path(a.demo) / "uds.db")
        env["UDS_REVIEW_DB_PATH"] = str(Path(a.demo) / "review.db")
        env["UDS_VECTORS_DIR"] = str(Path(a.demo) / "vectors")
        env["UDS_ASK_HUSKY_AI"] = "0"
        env["UDS_LABEL_VERSION"] = demo_label_version(Path(a.demo) / "uds.db")
    print(f"Ask Husky: http://localhost:{a.port}")
    return subprocess.call([sys.executable, "-m", "streamlit", "run",
                            str(ROOT / "src" / "uds" / "app" / "main.py"),
                            "--server.port", str(a.port), "--server.address", "localhost",
                            "--server.headless", "true", "--browser.gatherUsageStats", "false",
                            # Ask Husky's theme: white, Northeastern red accents, no Streamlit
                            # toolbar over the header
                            "--client.toolbarMode", "minimal",
                            "--theme.base", "light", "--theme.primaryColor", "#C8102E",
                            "--theme.backgroundColor", "#FFFFFF",
                            "--theme.secondaryBackgroundColor", "#F3F4F6",
                            "--theme.textColor", "#1F2328"],
                           env=env, cwd=ROOT)


if __name__ == "__main__":
    sys.exit(main())
