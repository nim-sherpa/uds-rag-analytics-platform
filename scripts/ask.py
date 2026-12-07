#!/usr/bin/env python3
"""
Ask the survey a question from the command line (Phase 6 assistant).

    python scripts/ask.py "How do undergrads and grad students compare on co-op?"
    python scripts/ask.py --no-ai "Has criticism increased over time?"
    python scripts/ask.py --json "What share say there is an advantage?"
    python scripts/ask.py                    # interactive; follow-ups keep your filters

The answer can include quotes (response text): it is shown on this computer
only. With AI on, Gemini receives the computed numbers and up to 5 scrubbed,
name-redacted quotes, under the approved paid tier; every request is in the
send log (python scripts/show_send_log.py).
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import db  # noqa: E402
from uds.assistant.answer import Assistant  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="?")
    ap.add_argument("--no-ai", action="store_true", help="template sentence, no AI call")
    ap.add_argument("--json", action="store_true", help="print the full answer as JSON")
    a = ap.parse_args()
    bot = Assistant(db.connect(), use_ai=not a.no_ai)

    def show(q, prev=None):
        ans = bot.ask(q, previous=prev)
        if a.json:
            print(json.dumps(ans.to_dict(), indent=1, default=str))
        else:
            print("\n" + ans.to_markdown() + "\n")
        return ans

    if a.question:
        show(a.question)
        return 0
    prev = None
    while True:
        try:
            q = input("Ask Husky> ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if q.lower() in ("", "quit", "exit"):
            return 0
        prev = show(q, prev.plan if prev else None)


if __name__ == "__main__":
    sys.exit(main())
