"""
Machine-learning classifier: TF-IDF features + logistic regression.

What it is, in plain terms
  Each response becomes a vector of word and two-word-phrase weights
  (TF-IDF: words that are frequent in this response but rare overall get
  high weight). A logistic regression then learns, from labeled examples,
  how those words map to each label:
    * stance     - one 4-way model (yes / no / mixed / unclear)
    * sentiment  - one 4-way model
    * categories - one yes/no model PER category (multi-label)
  It runs entirely on this machine, is fast, and each decision can be
  explained by the words that pushed it.

Where its training labels come from (`source`)
  rules        - the rules' labels on all responses OUTSIDE the reference
                 sample. Available now; it learns to imitate the rules,
                 smoothing over some of their gaps. A baseline, not the goal.
  human        - the team's labels on the TUNING set (and calibration).
                 Available once labeling is done. This is the real test:
                 can it learn the humans' judgment?
  rules+human  - both, with human labels taking precedence.
  The blind TEST set is never used for training under any source, so
  scoring stays honest.

Requires scikit-learn (imported only when this runs).
"""

from __future__ import annotations

import sqlite3

from .. import config, db
from ..review import sampling, store

SOURCES = ("rules", "human", "rules+human")
SCORE = {"positive": 1.0, "neutral": 0.0, "negative": -1.0, "mixed": 0.0}


def _sklearn():
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression
    except ImportError:
        raise RuntimeError("The ML classifier needs scikit-learn: "
                           "pip install scikit-learn") from None
    return TfidfVectorizer, LogisticRegression


def _training_rows(uds: sqlite3.Connection, rev: sqlite3.Connection, source: str) -> list[dict]:
    """Labeled examples: {response_id, text, stance, sentiment, themes}."""
    in_sample = {(a, b): s for a, b, s in rev.execute(
        "SELECT respondent_id, question_id, set_name FROM reference_item")}
    texts = {(r[0], r[1]): (r[2], r[3]) for r in uds.execute(
        "SELECT respondent_id, question_id, response_id, clean_text FROM response "
        "WHERE is_analyzable=1")}
    rows: dict[int, dict] = {}

    if source in ("rules", "rules+human"):
        v = sampling.latest_model_version(uds, "rules")
        stance = dict(uds.execute("SELECT response_id, stance FROM response_stance "
                                  "WHERE model_version=?", (v,)))
        sent = dict(uds.execute("SELECT response_id, sentiment FROM response_sentiment "
                                "WHERE model_version=?", (v,)))
        themes: dict[int, set] = {}
        for rid, code in uds.execute("SELECT response_id, theme_code FROM response_theme "
                                     "WHERE model_version=? AND presence IN ('explicit','implicit')",
                                     (v,)):
            themes.setdefault(rid, set()).add(code)
        for key, (rid, text) in texts.items():
            if key in in_sample:                  # keep the whole sample out of rule training
                continue
            st = stance.get(rid)
            rows[rid] = {"response_id": rid, "text": text, "human": False,
                         "stance": st if st in store.STANCES else "unclear",
                         "sentiment": sent.get(rid, "neutral"),
                         "themes": themes.get(rid, set())}

    if source in ("human", "rules+human"):
        for key, set_name in in_sample.items():
            if set_name == "test" or key not in texts:
                continue                          # NEVER train on the blind test set
            labs = [store.get_label(rev, *key, a) for (a,) in rev.execute(
                "SELECT annotator FROM reference_assignment WHERE respondent_id=? AND question_id=?",
                key)]
            labs = [l for l in labs if l is not None]
            if not labs:
                continue
            # calibration items have several labels: majority vote per field
            def vote(vals):
                return max(set(vals), key=vals.count)
            rid, text = texts[key]
            rows[rid] = {"response_id": rid, "text": text, "human": True,
                         "stance": vote([l.stance for l in labs]),
                         "sentiment": vote([l.sentiment for l in labs]),
                         "themes": {c for c in {c for l in labs for c in l.themes}
                                    if sum(c in l.themes for l in labs) * 2 > len(labs)}}
    return list(rows.values())


def train_and_predict(source: str = "rules", verbose: bool = True,
                      human_weight: float = 1.0) -> dict:
    """
    human_weight: how much each team-labeled example counts relative to a
    rule-labeled one (rules+human only). 330 human examples are otherwise
    drowned out by ~22,700 rule-labeled ones.
    """
    if source not in SOURCES:
        raise ValueError(f"source must be one of {SOURCES}")
    Tfidf, LogReg = _sklearn()
    uds, rev = db.connect(), store.connect()
    train = _training_rows(uds, rev, source)
    if len(train) < 50:
        raise RuntimeError(f"Only {len(train)} training examples for source={source!r}. "
                           "For 'human', the team needs to finish the tuning set first.")
    codes = [t["code"] for t in config.taxonomy()["themes"]]
    version = f"ml-tfidf-lr-v1-{source.replace('+', '_')}"
    if source == "rules+human" and human_weight != 1:
        version += f"-w{human_weight:g}"
    weights = [human_weight if r.get("human") else 1.0 for r in train]

    vec = Tfidf(ngram_range=(1, 2), min_df=2, sublinear_tf=True, lowercase=True)
    X = vec.fit_transform([r["text"] for r in train])

    def fit(y):
        if len(set(y)) < 2:
            return None                           # can't learn from one class
        return LogReg(max_iter=2000, class_weight="balanced").fit(X, y, sample_weight=weights)

    m_stance = fit([r["stance"] for r in train])
    m_sent = fit([r["sentiment"] for r in train])
    m_theme = {c: fit([c in r["themes"] for r in train]) for c in codes}

    targets = uds.execute("SELECT response_id, clean_text FROM response WHERE is_analyzable=1 "
                          "ORDER BY response_id").fetchall()
    Xp = vec.transform([t[1] for t in targets])
    ids = [t[0] for t in targets]
    threshold = config.settings()["classification"]["review_threshold"]

    run_id = db.start_run(uds, stage="classify", method="ml", model_version=version,
                          source_file=str(config.db_path()),
                          notes=f"TF-IDF + logistic regression; trained on {source} "
                                f"({len(train)} examples)")
    for table in ("response_stance", "response_sentiment", "response_theme"):
        uds.execute(f"DELETE FROM {table} WHERE model_version=?", (version,))

    def predict(model, fallback):
        if model is None:
            return [(fallback, 1.0)] * len(ids)
        proba = model.predict_proba(Xp)
        return [(model.classes_[row.argmax()], float(row.max())) for row in proba]

    st = predict(m_stance, "unclear")
    se = predict(m_sent, "neutral")
    uds.executemany("""INSERT INTO response_stance (response_id, stance, confidence, evidence,
                         method, model_version, run_id, needs_review) VALUES (?,?,?,?,?,?,?,?)""",
                    [(i, s, round(p, 3), None, "ml", version, run_id, int(p <= threshold))
                     for i, (s, p) in zip(ids, st)])
    uds.executemany("""INSERT INTO response_sentiment (response_id, sentiment, score, confidence,
                         evidence, method, model_version, run_id, needs_review)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    [(i, s, SCORE[s], round(p, 3), None, "ml", version, run_id,
                      int(p <= threshold)) for i, (s, p) in zip(ids, se)])
    theme_rows = []
    for c in codes:
        m = m_theme[c]
        probs = m.predict_proba(Xp)[:, list(m.classes_).index(True)] if m is not None \
            else [0.0] * len(ids)
        for i, p in zip(ids, probs):
            present = p >= 0.5
            theme_rows.append((i, c, "explicit" if present else "not_mentioned",
                               round(float(p if present else 1 - p), 3), None, "ml",
                               version, run_id, int(present and p <= 0.6)))
    uds.executemany("""INSERT INTO response_theme (response_id, theme_code, presence, confidence,
                         evidence, method, model_version, run_id, needs_review)
                       VALUES (?,?,?,?,?,?,?,?,?)""", theme_rows)
    db.finish_run(uds, run_id, n_rows_in=len(train), n_rows_out=len(ids))
    uds.close()
    out = {"model_version": version, "trained_on": len(train), "predicted": len(ids)}
    if verbose:
        print(f"ML classifier {version}: trained on {len(train):,} examples, "
              f"labeled {len(ids):,} responses")
    return out
