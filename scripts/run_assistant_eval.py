#!/usr/bin/env python3
"""
Evaluate the Phase 6 assistant on config/assistant_eval.yaml.

    python scripts/run_assistant_eval.py          # template insights only (no AI call)
    python scripts/run_assistant_eval.py --ai     # Gemini writes the insights (validated)

Prints statuses, analysis choices and validation results (no response text).
Writes data/processed/reports/assistant_eval_review.xlsx with every answer,
including quotes. CONTAINS RESPONSE TEXT: local only, never upload.
"""

import argparse
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402
from uds.assistant.answer import Assistant  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ai", action="store_true", help="use Gemini for the key insight")
    a = ap.parse_args()
    qs = config._load_yaml(config.resolve("config/assistant_eval.yaml"))["questions"]
    conn = db.connect()
    bot = Assistant(conn, use_ai=a.ai)
    rows, answers = [], []
    t0 = time.time()
    for item in qs:
        ans = bot.ask(item["q"])
        p = ans.plan
        checks = {"status_ok": ans.status == item["status"]}
        if "intent" in item:
            checks["intent_ok"] = p.intent == item["intent"]
        if "themes" in item:
            checks["themes_ok"] = p.themes == item["themes"]
        if "by" in item:
            checks["by_ok"] = p.by == item["by"]
        fups_ok = all(bot.can_answer(f) for f in ans.follow_ups + ans.instead)
        rows.append({"question": item["q"], "expected": item["status"], "status": ans.status,
                     "intent": p.intent, "themes": ",".join(p.themes), "by": p.by,
                     "filters": str(p.filters or ""), "years": len(p.years),
                     "insight_source": ans.insight_source,
                     "insight_rejected_for": "; ".join(ans.insight_issues),
                     "n_quotes": len(ans.quotes), "charts": ",".join(c["type"] for c in ans.charts),
                     "follow_ups_answerable": fups_ok, **checks,
                     "pass": all(checks.values()) and fups_ok})
        answers.append({"question": item["q"], "status": ans.status, "markdown": ans.to_markdown(),
                        # Human answer review (docs/06 Task 5): what code can't judge.
                        # Fill each with yes / partly / no, plus a note where useful.
                        "reviewer": "", "status_right": "", "faithful_to_numbers": "",
                        "quotes_support_claim": "", "tone_direct_useful": "", "note": ""})
    df = pd.DataFrame(rows)
    n = len(df)
    print(f"{n} questions, {time.time() - t0:.0f}s, insights: {'Gemini' if a.ai else 'template'}\n")
    with pd.option_context("display.width", 220, "display.max_colwidth", 60):
        print(df[["question", "expected", "status", "intent", "by", "insight_source", "charts",
                  "n_quotes", "pass"]].to_string(index=False))
    print(f"\nStatus correct: {df['status_ok'].sum()}/{n}")
    for c in ("intent_ok", "themes_ok", "by_ok"):
        if c in df:
            sub = df[c].dropna()
            print(f"{c.replace('_ok', '').capitalize()} correct: {int(sub.sum())}/{len(sub)}")
    print(f"Follow-ups answerable: {int(df['follow_ups_answerable'].sum())}/{n}")
    if a.ai:
        num = df[df["insight_source"].isin(["ai", "template"]) & (df["charts"] != "")]
        print(f"AI insight passed validation: {int((num['insight_source'] == 'ai').sum())}/{len(num)} "
              "number answers (the rest fell back to the template)")
    print(f"All checks passed: {int(df['pass'].sum())}/{n}")

    out = config.resolve(config.settings()["paths"]["local_reports_dir"]) / "assistant_eval_review.xlsx"
    out.parent.mkdir(parents=True, exist_ok=True)
    with pd.ExcelWriter(out) as xw:
        df.to_excel(xw, sheet_name="Results", index=False)
        pd.DataFrame(answers).to_excel(xw, sheet_name="Answers", index=False)
    print(f"\nReview file (contains response text, local only): {out}")
    return 0 if df["pass"].all() else 1


if __name__ == "__main__":
    sys.exit(main())
