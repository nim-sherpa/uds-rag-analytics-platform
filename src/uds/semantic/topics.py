"""
Theme discovery: find groups of similar answers WITHOUT the approved
categories, to see what the 14-category scheme might be missing.

Two methods, compared on the same local embeddings:
  bertopic  UMAP (reduce) -> HDBSCAN (find dense groups; leftovers become
            "outliers", topic -1) -> class-based TF-IDF keywords
  kmeans    a fixed number of clusters (simpler baseline), same keywords

Results go to discovered_theme / response_cluster / discovery_run. They NEVER
change response_theme or the taxonomy: a person reviews each discovered
theme, and only a reviewed proposal goes to UDS.
"""

from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter
from datetime import datetime

import numpy as np
import pandas as pd

from .. import config, db
from ..analytics import frame as fr
from ..analytics import stats
from . import embed

# Words that appear in nearly every answer to this question and say nothing
# about the theme.
# The question compares NU graduates with "non-Northeastern colleagues", so
# many answers echo that wording; those words are dropped from keywords too.
DOMAIN_STOP = ["northeastern", "northeasterns", "nonnortheastern", "neu", "neus", "nonneu", "nu",
               "nus", "nonnu", "university", "school", "students", "student", "graduates",
               "graduate", "grads", "colleagues", "peers", "advantage", "advantages", "yes",
               "think", "believe", "feel", "definitely", "really", "just", "like", "lot", "did",
               "does", "dont", "didnt", "doesnt", "im", "ive", "say", "id"]


def _settings() -> dict:
    return config.settings()["semantic"]


def _ensure_tables(conn: sqlite3.Connection) -> None:
    sql = embed.Path(db.SCHEMA_PATH).read_text(encoding="utf-8")
    start = sql.index("CREATE TABLE IF NOT EXISTS discovered_theme")
    conn.executescript(sql[start:])


def _vectorizer():
    from sklearn.feature_extraction.text import CountVectorizer, ENGLISH_STOP_WORDS
    # BERTopic fits this on one joined document PER GROUP, so min_df counts
    # groups, not answers: anything above 1 would drop the distinctive words
    # that appear in only a few groups.
    return CountVectorizer(stop_words=list(ENGLISH_STOP_WORDS.union(DOMAIN_STOP)),
                           ngram_range=(1, 2), min_df=1)


def _model(method: str):
    from bertopic import BERTopic
    from bertopic.vectorizers import ClassTfidfTransformer
    s = _settings()
    seed = int(s["seed"])
    common = dict(vectorizer_model=_vectorizer(), top_n_words=10, calculate_probabilities=False,
                  ctfidf_model=ClassTfidfTransformer(reduce_frequent_words=True), verbose=False)
    if method == "bertopic":
        from hdbscan import HDBSCAN
        from umap import UMAP
        b = s["bertopic"]
        umap = UMAP(n_neighbors=int(b["umap_neighbors"]), n_components=int(b["umap_components"]),
                    min_dist=0.0, metric="cosine", random_state=seed)
        hdb = HDBSCAN(min_cluster_size=int(b["min_topic_size"]), metric="euclidean",
                      cluster_selection_method=b.get("cluster_selection", "eom"),
                      prediction_data=True)
        return BERTopic(umap_model=umap, hdbscan_model=hdb, **common)
    if method == "kmeans":
        from bertopic.dimensionality import BaseDimensionalityReduction
        from sklearn.cluster import KMeans
        km = KMeans(n_clusters=int(s["kmeans"]["k"]), random_state=seed, n_init=10)
        return BERTopic(umap_model=BaseDimensionalityReduction(), hdbscan_model=km, **common)
    raise ValueError("method must be 'bertopic' or 'kmeans'")


def documents(conn: sqlite3.Connection, vec: embed.Vectors) -> tuple[pd.DataFrame, np.ndarray]:
    """Analyzable answers long enough to carry a theme, with their vectors."""
    df = embed.responses(conn)
    df = df[df["word_count"] >= int(_settings()["topic_min_words"])]
    return embed.response_matrix(conn, vec, df)


def _silhouette(x: np.ndarray, labels: np.ndarray, seed: int) -> float:
    from sklearn.metrics import silhouette_score
    keep = labels >= 0
    if len(set(labels[keep])) < 2:
        return math.nan
    n = min(5000, int(keep.sum()))
    with np.errstate(all="ignore"):
        return float(silhouette_score(x[keep], labels[keep], metric="cosine",
                                      sample_size=n, random_state=seed))


def discover(conn: sqlite3.Connection, method: str = "bertopic", verbose: bool = True) -> str:
    """Run one discovery method over the local embeddings; store and return run_id."""
    _ensure_tables(conn)
    s = _settings()
    vec = embed.embed_all(conn, verbose=verbose)
    docs, x = documents(conn, vec)
    if verbose:
        print(f"{method}: clustering {len(docs):,} answers of {s['topic_min_words']}+ words")
    model = _model(method)
    topics, probs = model.fit_transform(docs["clean_text"].fillna("").tolist(), embeddings=x)
    topics = np.asarray(topics)
    run_id = f"{method}-{datetime.now():%Y%m%d-%H%M%S}"

    # Compare each discovered group with the approved categories.
    labels = fr.load(conn)
    themes_of = dict(zip(labels["response_id"], labels["themes"]))
    docs = docs.assign(topic_id=topics,
                       probability=(np.asarray(probs, dtype=float) if probs is not None
                                    else np.full(len(topics), np.nan)))
    years = sorted(docs["survey_year"].unique())
    year_n = docs.groupby("survey_year").size()
    alpha = float(s["emerging_alpha"])

    rows = []
    for t in sorted(set(topics)):
        d = docs[docs["topic_id"] == t]
        cats = Counter(c for rid in d["response_id"] for c in themes_of.get(rid, ()))
        uncoded = sum(1 for rid in d["response_id"] if not themes_of.get(rid))
        closest, share = (cats.most_common(1)[0] if cats else (None, 0))
        k = [int((d["survey_year"] == y).sum()) for y in years]
        tr = stats.trend_test(k, [int(year_n[y]) for y in years], [float(y) for y in years])
        trend = tr["direction"] if (not math.isnan(tr["p_value"]) and tr["p_value"] < alpha) else "flat"
        words = [w for w, _ in (model.get_topic(t) or [])][:10]
        rows.append((run_id, method, int(t), len(d), json.dumps(words), closest,
                     round(share / len(d), 3) if len(d) else None,
                     round(uncoded / len(d), 3) if len(d) else None, trend,
                     None if math.isnan(tr["p_value"]) else tr["p_value"]))

    metrics = {"n_topics": int(len(set(topics) - {-1})),
               "outlier_share": round(float((topics == -1).mean()), 3),
               "silhouette_cosine": round(_silhouette(x, topics, int(s["seed"])), 3)}
    conn.execute("INSERT INTO discovery_run VALUES (?,?,?,?,?,?,?,?)",
                 (run_id, method, vec.model, labels.attrs["label_version"],
                  json.dumps({k: s[k] for k in ("topic_min_words", "seed")} | {method: s.get(method)}),
                  len(docs), json.dumps(metrics), db.now_iso()))
    conn.executemany("INSERT INTO discovered_theme (run_id, method, topic_id, size, keywords, "
                     "closest_theme, closest_share, uncoded_share, trend, trend_p) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    conn.executemany("INSERT INTO response_cluster VALUES (?,?,?,?)",
                     [(run_id, int(r), int(t), None if p != p else float(p))
                      for r, t, p in zip(docs["response_id"], docs["topic_id"], docs["probability"])])
    conn.commit()
    if verbose:
        print(f"{run_id}: {metrics}")
    return run_id


def latest_run(conn: sqlite3.Connection, method: str) -> str | None:
    r = conn.execute("SELECT run_id FROM discovery_run WHERE method = ? "
                     "ORDER BY created_at DESC, run_id DESC LIMIT 1", (method,)).fetchone()
    return r[0] if r else None


def agreement(conn: sqlite3.Connection, run_a: str, run_b: str) -> float:
    """Adjusted Rand index between two runs on answers both assigned (not outliers)."""
    from sklearn.metrics import adjusted_rand_score
    a = dict(conn.execute("SELECT response_id, topic_id FROM response_cluster WHERE run_id=?", (run_a,)))
    b = dict(conn.execute("SELECT response_id, topic_id FROM response_cluster WHERE run_id=?", (run_b,)))
    common = [r for r in a if r in b and a[r] >= 0 and b[r] >= 0]
    if len(common) < 10:
        return math.nan
    return float(adjusted_rand_score([a[r] for r in common], [b[r] for r in common]))


def representatives(conn: sqlite3.Connection, run_id: str, n: int = 5) -> pd.DataFrame:
    """The n answers nearest each discovered group's centre (LOCAL use only: text)."""
    vec = embed.embed_all(conn, verbose=False)
    docs, x = documents(conn, vec)
    assign = pd.read_sql_query("SELECT response_id, topic_id FROM response_cluster WHERE run_id=?",
                               conn, params=(run_id,))
    docs = docs.merge(assign, on="response_id")
    x = x[docs.index] if len(x) == len(docs) else embed.response_matrix(conn, vec, docs)[1]
    out = []
    for t, d in docs.groupby("topic_id"):
        if t < 0:
            continue
        xi = x[d.index]
        c = xi.mean(axis=0)
        c /= np.linalg.norm(c) or 1
        with np.errstate(all="ignore"):
            order = np.argsort(-(xi @ c))
        seen = set()
        for i in order:
            row = d.iloc[i]
            if row["text_hash"] in seen:
                continue
            seen.add(row["text_hash"])
            out.append({"topic_id": int(t), "response_id": int(row["response_id"]),
                        "survey_year": int(row["survey_year"]), "text": row["clean_text"]})
            if len(seen) >= n:
                break
    return pd.DataFrame(out)
