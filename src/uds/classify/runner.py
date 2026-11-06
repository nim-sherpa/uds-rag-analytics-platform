"""
Phase 3 orchestration - apply the classifier and persist labels.

Every label written here carries its provenance: the method that produced it,
the model version, the run it came from, and the evidence span in the
respondent's own words. That is what lets the chatbot show its work, and what
lets a UDS analyst audit or override any individual coding decision.

Re-running is safe. Labels are keyed by (response_id, model_version), so a new
model version lands ALONGSIDE the old one rather than overwriting it, and the
two can be compared.
"""

from __future__ import annotations

import sqlite3

from .. import config, db
from .rules import RuleClassifier

BATCH = 5000


def classify_all(method: str | None = None, verbose: bool = True) -> dict:
    cfg = config.settings()
    method = method or cfg["classification"]["method"]

    if method not in ("rules",):
        # The LLM and hybrid tiers are designed for but not enabled: sending
        # NDA-covered verbatims to an external API needs written approval.
        # See config/settings.yaml -> classification.llm.
        raise NotImplementedError(
            f"Classification method {method!r} is not enabled. "
            "Only 'rules' runs today; 'llm'/'hybrid' require data-sharing "
            "approval (see config/settings.yaml)."
        )

    clf = RuleClassifier()
    review_threshold = cfg["classification"]["review_threshold"]

    conn = db.connect()
    run_id = db.start_run(
        conn, stage="classify", method=method, model_version=clf.version,
        source_file=str(config.db_path()), notes="Phase 3 classification",
    )

    # Clear any prior labels for THIS model version so a re-run is idempotent.
    for table in ("response_theme", "response_stance", "response_sentiment"):
        conn.execute(f"DELETE FROM {table} WHERE model_version = ?", (clf.version,))
    conn.commit()

    rows = conn.execute(
        """SELECT response_id, clean_text, word_count, is_analyzable
             FROM response ORDER BY response_id"""
    ).fetchall()

    theme_rows, stance_rows, sent_rows = [], [], []
    n_theme_pos = 0

    for r in rows:
        rid = r["response_id"]
        text = r["clean_text"] or ""
        wc = r["word_count"] or 0
        analyzable = bool(r["is_analyzable"])

        # --- stance ---
        st = clf.stance_for(text, analyzable)
        stance_rows.append((
            rid, st.value, st.confidence, st.evidence, method, clf.version,
            run_id, 1 if st.confidence <= review_threshold else 0,
        ))

        # --- sentiment ---
        # Stance is passed in because 'evaluative' mode uses it as the
        # polarity fallback when no valence vocabulary is present.
        se = clf.sentiment_for(text, analyzable, stance=st.value)
        sent_rows.append((
            rid, se.value, _sent_score(se.value), se.confidence, se.evidence,
            method, clf.version, run_id,
            1 if se.confidence <= review_threshold else 0,
        ))

        # --- themes ---
        if analyzable:
            labels = clf.themes_for(text, wc)
        else:
            # Blank / non-answer: record 'unclear' for every theme rather than
            # 'not_mentioned'. There is no text, so we genuinely cannot say
            # the theme was absent - only that we could not assess it.
            labels = [
                type(lbl)(lbl.code, "unclear", 0.0, None)
                for lbl in clf.themes_for("", 0)
            ]

        for lbl in labels:
            if lbl.presence in ("explicit", "implicit"):
                n_theme_pos += 1
            theme_rows.append((
                rid, lbl.code, lbl.presence, lbl.confidence, lbl.evidence,
                method, clf.version, run_id,
                1 if (lbl.presence == "unclear"
                      or (lbl.presence in ("explicit", "implicit")
                          and lbl.confidence <= review_threshold)) else 0,
            ))

        if len(theme_rows) >= BATCH * 10:
            _flush(conn, theme_rows, stance_rows, sent_rows)
            theme_rows, stance_rows, sent_rows = [], [], []

    _flush(conn, theme_rows, stance_rows, sent_rows)
    db.finish_run(conn, run_id, n_rows_in=len(rows), n_rows_out=n_theme_pos)

    summary = _summarize(conn, clf.version)
    summary.update({"run_id": run_id, "method": method,
                    "model_version": clf.version, "responses": len(rows)})
    conn.close()

    if verbose:
        _print_summary(summary)
    return summary


def _sent_score(value: str) -> float:
    return {"positive": 1.0, "neutral": 0.0, "negative": -1.0, "mixed": 0.0}[value]


def _flush(conn, theme_rows, stance_rows, sent_rows) -> None:
    db.executemany(
        conn,
        """INSERT OR REPLACE INTO response_theme
             (response_id, theme_code, presence, confidence, evidence,
              method, model_version, run_id, needs_review)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        theme_rows,
    )
    db.executemany(
        conn,
        """INSERT OR REPLACE INTO response_stance
             (response_id, stance, confidence, evidence, method,
              model_version, run_id, needs_review)
           VALUES (?,?,?,?,?,?,?,?)""",
        stance_rows,
    )
    db.executemany(
        conn,
        """INSERT OR REPLACE INTO response_sentiment
             (response_id, sentiment, score, confidence, evidence, method,
              model_version, run_id, needs_review)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        sent_rows,
    )


def _summarize(conn: sqlite3.Connection, version: str) -> dict:
    stance = {r["stance"]: r["n"] for r in conn.execute(
        "SELECT stance, COUNT(*) n FROM response_stance WHERE model_version=? "
        "GROUP BY stance", (version,))}
    sentiment = {r["sentiment"]: r["n"] for r in conn.execute(
        "SELECT sentiment, COUNT(*) n FROM response_sentiment WHERE model_version=? "
        "GROUP BY sentiment", (version,))}
    themes = [dict(r) for r in conn.execute(
        """SELECT theme_code,
                  SUM(presence='explicit') AS explicit,
                  SUM(presence='implicit') AS implicit,
                  SUM(presence IN ('explicit','implicit')) AS mentioned
             FROM response_theme WHERE model_version=?
            GROUP BY theme_code ORDER BY mentioned DESC""", (version,))]
    review = db.scalar(
        conn, "SELECT COUNT(*) FROM response_theme WHERE needs_review=1 "
              "AND model_version=?", (version,))
    return {"stance": stance, "sentiment": sentiment,
            "themes": themes, "needs_review": review}


def _print_summary(s: dict) -> None:
    n = s["responses"]
    print("\n" + "=" * 68)
    print(f"PHASE 3 CLASSIFICATION COMPLETE  ({s['model_version']}, "
          f"method={s['method']})")
    print("=" * 68)
    print(f"  responses classified : {n:,}\n")

    print("  STANCE (does the respondent perceive an advantage?)")
    for k in ("yes", "no", "mixed", "unclear", "no_response"):
        v = s["stance"].get(k, 0)
        print(f"    {k:<12} {v:6,}  {v / n * 100:5.1f}%")

    print("\n  SENTIMENT")
    for k in ("positive", "neutral", "negative", "mixed"):
        v = s["sentiment"].get(k, 0)
        print(f"    {k:<12} {v:6,}  {v / n * 100:5.1f}%")

    print("\n  THEMES (explicit + implicit mentions)")
    print(f"    {'theme':<28} {'expl':>6} {'impl':>6} {'total':>7}  {'%':>6}")
    for t in s["themes"]:
        print(f"    {t['theme_code']:<28} {t['explicit']:>6,} "
              f"{t['implicit']:>6,} {t['mentioned']:>7,}  "
              f"{t['mentioned'] / n * 100:5.1f}%")

    print(f"\n  flagged for human review : {s['needs_review']:,}")
    print("=" * 68 + "\n")
