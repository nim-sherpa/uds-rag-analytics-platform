"""
Retrieval evaluation against config/rag_eval.yaml.

Metrics per question (on the top k = 10 quotes actually returned):
  recall@10  relevant quotes / min(10, number of relevant answers). Capped so a
             topic with 5,000 relevant answers can still score 1.0.
  MRR        1 / rank of the first relevant quote (0 if none).
  P@10       share of returned quotes that are relevant.
  For "insufficient" questions: correct if the result is "insufficient
  evidence" or every returned quote is relevant.

Relevance is computed by rules (labels, metadata, text patterns), never by
reading answers. Identical texts count as relevant if any copy is.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

import pandas as pd

from .. import config
from ..analytics import frame as fr
from ..analytics import guard
from . import retrieve as R


def questions(path: str = "config/rag_eval.yaml") -> list[dict]:
    return config._load_yaml(config.resolve(path))["questions"]


def relevant_ids(conn: sqlite3.Connection, q: dict, df: pd.DataFrame,
                 text: pd.Series, aspects: pd.DataFrame) -> set[int]:
    d = df[df["is_analyzable"] == 1]
    for f, v in (q.get("filters") or {}).items():
        f = guard.canonical(f)
        vals = {str(x).lower() for x in (v if isinstance(v, list) else [v])}
        d = d[d[f].astype(str).str.lower().isin(vals)]
    if q.get("years"):
        d = d[d["survey_year"].isin(q["years"])]
    masks = []
    if q.get("themes_any"):
        want = set(q["themes_any"])
        masks.append(d["themes"].apply(lambda s: bool(want & s)))
    if q.get("stance_in"):
        masks.append(d["stance"].isin(q["stance_in"]))
    if q.get("aspect"):
        a = aspects[(aspects["theme_code"] == q["aspect"]["theme"])
                    & (aspects["sentiment"] == q["aspect"]["sentiment"])]
        masks.append(d["response_id"].isin(a["response_id"]))
    if q.get("regex"):
        rx = re.compile(q["regex"], re.I)
        masks.append(d["response_id"].map(text).fillna("").apply(lambda t: bool(rx.search(t))))
    if not masks:
        return set()
    m = masks[0]
    for x in masks[1:]:
        m = (m & x) if q.get("combine") == "all" else (m | x)
    return set(d.loc[m, "response_id"].astype(int))


@dataclass
class Score:
    id: str
    expect: str
    status: str
    n_relevant: int
    n_returned: int
    recall: float
    mrr: float
    precision: float
    correct: bool              # for "insufficient" questions; True/False refusal for others
    returned_ids: list[int]


def score_one(q: dict, res: R.Retrieval, rel: set[int], k: int) -> Score:
    ids = [int(i) for i in res.quotes["response_id"]] if res.ok else []
    hits = [i in rel for i in ids]
    first = next((n + 1 for n, h in enumerate(hits) if h), None)
    expect = q.get("expect", "results")
    if expect == "insufficient":
        correct = (not res.ok) or all(hits)
    else:
        correct = res.ok
    denom = min(k, len(rel))
    return Score(q["id"], expect, res.status, len(rel), len(ids),
                 recall=(sum(hits) / denom) if denom else (1.0 if not ids else 0.0),
                 mrr=(1 / first) if first else 0.0,
                 precision=(sum(hits) / len(ids)) if ids else 0.0,
                 correct=correct, returned_ids=ids)


def run(conn: sqlite3.Connection, *, modes=("semantic", "keyword", "hybrid"),
        grid: list[tuple[float, float, float]] | None = None, spread: bool = True,
        qs: list[dict] | None = None) -> pd.DataFrame:
    """Score every question for every mode and threshold pair; one row each."""
    qs = qs or questions()
    df = fr.load(conn)
    text = pd.Series(dict(conn.execute("SELECT response_id, raw_text FROM response "
                                       "WHERE is_analyzable = 1")))
    aspects = fr.aspects(conn)
    ctx = R.context(conn)
    k = int(R.settings()["k"])
    s = R.settings()
    grid = grid or [(float(s["min_similarity"]), float(s["keyword_min_similarity"]),
                     float(s.get("keyword_min_weight", 0.0)))]
    rel = {q["id"]: relevant_ids(conn, q, df, text, aspects) for q in qs}
    rows = []
    for mode in modes:
        for min_sim, kw_sim, kw_w in grid:
            for q in qs:
                res = R.retrieve(conn, q["question"], filters=q.get("filters"),
                                 years=q.get("years"), mode=mode, ctx=ctx, df=df, spread=spread,
                                 min_similarity=min_sim, keyword_min_similarity=kw_sim,
                                 keyword_min_weight=kw_w)
                sc = score_one(q, res, rel[q["id"]], k)
                rows.append({"mode": mode, "min_similarity": min_sim,
                             "keyword_min_similarity": kw_sim, "keyword_min_weight": kw_w,
                             **sc.__dict__})
    return pd.DataFrame(rows)


def summarize(scores: pd.DataFrame) -> pd.DataFrame:
    """Per configuration: mean recall@10, MRR, P@10 on answerable questions,
    plus false refusals and correct handling of off-topic questions."""
    keys = ["mode", "min_similarity", "keyword_min_similarity", "keyword_min_weight"]
    ans = scores[scores["expect"] == "results"]
    off = scores[scores["expect"] == "insufficient"]
    out = ans.groupby(keys).agg(recall_at_10=("recall", "mean"), mrr=("mrr", "mean"),
                                precision_at_10=("precision", "mean"),
                                false_refusals=("correct", lambda c: int((~c).sum())))
    out["off_topic_correct"] = off.groupby(keys)["correct"].mean()
    out["n_answerable"] = ans.groupby(keys).size()
    out["n_off_topic"] = off.groupby(keys).size()
    return out.reset_index().round(3)
