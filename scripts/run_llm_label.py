#!/usr/bin/env python3
"""
Label responses with the AI model (Phase 3b).

    python scripts/run_llm_label.py                    # reference sample, provider from settings
    python scripts/run_llm_label.py --provider gemini  # cloud: synthetic data only, unless approved
    python scripts/run_llm_label.py --scope all        # every analyzable response
    python scripts/run_llm_label.py --limit 20         # quick trial
    python scripts/run_llm_label.py --dry-run          # send NOTHING; write what would be
                                                       # sent to data/cache/dry_runs/

The data-protection gate refuses to send REAL responses to a cloud provider
without written UDS approval (config/settings.yaml -> classification.llm).
Cloud runs apply guardrails first (flagged responses held back, personal
details and names scrubbed) and record every request in a send log
(python scripts/show_send_log.py). Prints counts only, never response text.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds.classify import llm_labeler  # noqa: E402
from uds.llm.gate import DataProtectionError  # noqa: E402
from uds.llm.providers import ProviderError  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--provider", default=None)
    ap.add_argument("--scope", choices=["reference", "all"], default="reference")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--dry-run", action="store_true",
                    help="send nothing; write the exact text that would be sent to a local file")
    a = ap.parse_args()
    try:
        llm_labeler.label(a.provider, a.scope, a.limit, dry_run=a.dry_run)
    except (DataProtectionError, ProviderError, RuntimeError) as exc:
        print(f"STOPPED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
