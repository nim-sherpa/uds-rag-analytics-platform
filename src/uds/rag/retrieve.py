"""
Retrieval: find the survey answers that best support an answer to a question.

    retrieve(conn, "What do people say about NUworks?", filters={"level_group": "Graduate"})
    quotes_for_theme(conn, "networking_connections", years=[2024, 2025])

Pipeline for retrieve():
  1. scope      the analytics availability guard + filters decide WHICH answers
                may be searched (citizenship is refused here, unrecorded years
                are dropped with a caveat), exactly as in the analytics
  2. search     meaning (local embeddings, cosine) and keywords (FTS5, BM25),
                each inside that scope
  3. fuse       reciprocal rank fusion: score = sum of 1 / (60 + rank)
  4. collapse   identical texts become one quote with a count
  5. threshold  quotes too far from the question are dropped; if none are
                left the result is "insufficient evidence", not weak quotes
  6. spread     at most N quotes per survey year (relaxed if too few)

Everything is local. Quotes are passed through pii.scrub() before they are
returned (emails, phone numbers and similar become placeholders).
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Iterable

import numpy as np
import pandas as pd

from .. import config, pii
from ..analytics import frame as fr
from ..analytics import queries
from ..semantic import embed
from . import fts

OK, INSUFFICIENT, UNAVAILABLE, EMPTY = "ok", "insufficient_evidence", "unavailable", "empty"
GROUP_COLS = ["college", "level_group", "program_group"]


def settings() -> dict:
    return config.settings()["rag"]


@dataclass
class Retrieval:
    question: str
    status: str
    quotes: pd.DataFrame = field(default_factory=pd.DataFrame)
    reason: str = ""
    caveats: list[str] = field(default_factory=list)
    years: list[int] = field(default_factory=list)
    filters: dict = field(default_factory=dict)
    n_searched: int = 0              # answers in scope
    config: dict = field(default_factory=dict)
    n_relevant: int = 0              # answers that passed the relevance floor (all, not just shown)

    @property
    def ok(self) -> bool:
        return self.status == OK

    def to_dict(self) -> dict:
        d = asdict(self)
        d["quotes"] = self.quotes.replace({np.nan: None}).to_dict(orient="records")
        return d


@dataclass
class _Ctx:
    resp: pd.DataFrame                 # analyzable responses aligned with vectors
    vectors: np.ndarray
    row_of: dict[int, int]             # response_id -> row
    model: str


def context(conn: sqlite3.Connection, vec: embed.Vectors | None = None) -> _Ctx:
    """Load the response vectors once; pass it to many retrieve() calls."""
    vec = vec or embed.embed_all(conn, verbose=False)
    resp, m = embed.response_matrix(conn, vec)
    return _Ctx(resp, m, {int(r): i for i, r in enumerate(resp["response_id"])}, vec.model)


def _encode(ctx: _Ctx, text: str) -> np.ndarray:
    return embed.load_model(ctx.model).encode([text], normalize_embeddings=True)[0]


def _scope(conn, filters, years, df) -> tuple[pd.DataFrame, list[int], list[str]] | Retrieval:
    sc = queries.scope(conn, filters=filters, years=years, df=df, need_labels=False)
    if isinstance(sc, queries.Result):
        return Retrieval("", UNAVAILABLE if sc.status == "unavailable" else EMPTY,
                         reason=sc.reason, filters=filters or {})
    cav = [c for c in sc.caveats if "very short" not in c]
    return sc.df, sc.years, cav


def _ranked_unique(ids: Iterable[int], hash_of: dict[int, str]) -> list[str]:
    """Response ids in rank order -> text hashes in rank order, first occurrence."""
    seen, out = set(), []
    for r in ids:
        h = hash_of.get(int(r))
        if h is None or h in seen:
            continue
        seen.add(h)
        out.append(h)
    return out


def _spread(cands: pd.DataFrame, k: int, per_year: int) -> pd.DataFrame:
    """Keep score order but at most `per_year` quotes per year; refill if short."""
    picked, count = [], {}
    for i, row in cands.iterrows():
        y = row["survey_year"]
        if count.get(y, 0) < per_year:
            picked.append(i)
            count[y] = count.get(y, 0) + 1
        if len(picked) == k:
            break
    if len(picked) < k:                                     # not enough years: relax
        picked += [i for i in cands.index if i not in picked][: k - len(picked)]
    return cands.loc[sorted(picked, key=lambda i: cands.index.get_loc(i))]


def _attach(conn, quotes: pd.DataFrame, scope_df: pd.DataFrame) -> pd.DataFrame:
    """Add original text (scrubbed), group fields and the PII flag."""
    ids = [int(i) for i in quotes["response_id"]]
    if not ids:
        return quotes
    q = ",".join("?" * len(ids))
    text = dict(conn.execute(f"SELECT response_id, raw_text FROM response WHERE response_id IN ({q})", ids))
    flagged = {r[0] for r in conn.execute(
        f"SELECT DISTINCT response_id FROM pii_flag WHERE response_id IN ({q})", ids)}
    meta = scope_df.set_index("response_id")[GROUP_COLS]
    quotes = quotes.join(meta, on="response_id")
    quotes["pii_flag"] = quotes["response_id"].isin(flagged)
    quotes["text"] = [pii.scrub(text.get(int(r)) or "") for r in quotes["response_id"]]
    return quotes


def retrieve(conn: sqlite3.Connection, question: str, *, filters: dict | None = None,
             years: Iterable[int] | None = None, k: int | None = None, mode: str | None = None,
             ctx: _Ctx | None = None, df: pd.DataFrame | None = None,
             spread: bool = True, min_similarity: float | None = None,
             keyword_min_similarity: float | None = None,
             keyword_min_weight: float | None = None) -> Retrieval:
    s = settings()
    mode = mode or s["mode"]
    if mode not in ("hybrid", "semantic", "keyword"):
        raise ValueError("mode must be hybrid, semantic or keyword")
    k = int(k or s["k"])
    pool = int(s["candidates"])
    rrf_k = int(s["rrf_k"])
    min_sim = float(s["min_similarity"] if min_similarity is None else min_similarity)
    kw_sim = float(s["keyword_min_similarity"] if keyword_min_similarity is None
                   else keyword_min_similarity)
    kw_w = float(s.get("keyword_min_weight", 0.0) if keyword_min_weight is None
                 else keyword_min_weight)
    cfg = {"mode": mode, "k": k, "candidates": pool, "rrf_k": rrf_k,
           "min_similarity": min_sim, "keyword_min_similarity": kw_sim,
           "keyword_min_weight": kw_w}

    sc = _scope(conn, filters, years, df)
    if isinstance(sc, Retrieval):
        sc.question, sc.config = question, cfg
        return sc
    scope_df, yrs, caveats = sc
    ctx = ctx or context(conn)
    resp = ctx.resp[ctx.resp["response_id"].isin(scope_df["response_id"])]
    rows = np.array([ctx.row_of[int(r)] for r in resp["response_id"]], dtype=int)
    hash_of = dict(zip(resp["response_id"].astype(int), resp["text_hash"]))
    n_same = resp.groupby("text_hash").size().to_dict()
    year_of = dict(zip(resp["response_id"].astype(int), resp["survey_year"]))

    # Cosine similarity of every in-scope answer to the question.
    qv = _encode(ctx, question)
    with np.errstate(all="ignore"):
        cos = ctx.vectors[rows] @ qv
    cos_of = dict(zip(resp["response_id"].astype(int), cos.astype(float)))

    sem_rank: list[str] = []
    if mode in ("hybrid", "semantic"):
        order = np.argsort(-cos)[: pool * 3]
        sem_rank = _ranked_unique(resp["response_id"].to_numpy()[order], hash_of)[:pool]
    kw_rank: list[str] = []
    kw_hit: set[str] = set()
    if mode in ("hybrid", "keyword"):
        hits = fts.search(conn, question, k=pool * 3, allowed=set(hash_of))
        kw_rank = _ranked_unique([r for r, _ in hits], hash_of)[:pool]
        # A keyword match vouches for relevance only if the answer contains
        # enough of the question's selective words (see fts.matched_weight).
        weight = fts.matched_weight(conn, question, {r for r, _ in hits})
        kw_hit = {hash_of[r] for r, _ in hits if weight.get(r, 0.0) >= kw_w}

    fused: dict[str, float] = {}
    for ranking in (sem_rank, kw_rank):
        for i, h in enumerate(ranking):
            fused[h] = fused.get(h, 0.0) + 1.0 / (rrf_k + i + 1)

    # Representative answer per text: the most similar one with that text.
    rep: dict[str, int] = {}
    for r, h in hash_of.items():
        if h in fused and (h not in rep or cos_of[r] > cos_of[rep[h]]):
            rep[h] = r
    cands = pd.DataFrame([{
        "response_id": rep[h], "survey_year": int(year_of[rep[h]]), "score": round(sc_, 5),
        "similarity": round(cos_of[rep[h]], 3), "keyword_match": h in kw_hit,
        "n_same_text": int(n_same[h])} for h, sc_ in fused.items()])
    if cands.empty:
        return Retrieval(question, INSUFFICIENT, reason="No answers in scope match the "
                         "question's words or meaning.", caveats=caveats, years=yrs,
                         filters=filters or {}, n_searched=len(resp), config=cfg)
    cands = cands.sort_values(["score", "similarity"], ascending=False, ignore_index=True)
    relevant = (cands["similarity"] >= min_sim) | (cands["keyword_match"] & (cands["similarity"] >= kw_sim))
    dropped = int((~relevant).sum())
    cands = cands[relevant]
    if cands.empty:
        return Retrieval(question, INSUFFICIENT, years=yrs, filters=filters or {},
                         n_searched=len(resp), config=cfg, caveats=caveats, reason=(
                             "No answer is close enough to the question to quote. The survey "
                             "may not cover this topic, or too few people mentioned it."))
    n_relevant = int(cands["n_same_text"].sum())
    out = _spread(cands, k, int(s["max_per_year"])) if spread else cands.head(k)
    out = _attach(conn, out.reset_index(drop=True), scope_df)
    out.insert(0, "rank", range(1, len(out) + 1))
    if len(out) < k:
        caveats.append(f"Only {len(out)} answers were relevant enough to quote.")
    if out["pii_flag"].any():
        caveats.append("Some quotes contain details flagged as personal; they were masked.")
    caveats.append("Quotes illustrate what people said; they are not a count. Use the "
                   "analytics for how many people said it.")
    return Retrieval(question, OK, quotes=out, caveats=caveats, years=yrs,
                     filters=filters or {}, n_searched=len(resp), config=cfg | {"dropped": dropped},
                     n_relevant=n_relevant)


def quotes_for_theme(conn: sqlite3.Connection, theme: str, *, filters: dict | None = None,
                     years: Iterable[int] | None = None, k: int | None = None,
                     sentiment: str | None = None, question: str | None = None,
                     ctx: _Ctx | None = None, df: pd.DataFrame | None = None) -> Retrieval:
    """
    Representative quotes for one approved category, using the active labels
    (Gemini v3) rather than search: only answers labelled with the category
    and carrying an evidence phrase, of a readable length, ranked by how
    close they are to the category's definition (and the question, if any),
    spread across years. `sentiment` = positive/neutral/negative uses the
    per-category sentiment.
    """
    s = settings()
    k = int(k or s["k"])
    labels = fr.theme_labels()
    title = f"Quotes: {labels.get(theme, theme)}"
    if theme not in labels:
        return Retrieval(title, UNAVAILABLE, reason=f"Unknown category '{theme}'. "
                         f"Known: {', '.join(labels)}.")
    df = df if df is not None else fr.load(conn)
    version = df.attrs.get("label_version", fr.label_version())
    sc = queries.scope(conn, filters=filters, years=years, df=df, need_labels=True)
    if isinstance(sc, queries.Result):
        return Retrieval(title, UNAVAILABLE if sc.status == "unavailable" else EMPTY,
                         reason=sc.reason, filters=filters or {})
    d = sc.df[sc.df["themes"].apply(lambda t: theme in t)]
    d = d[(d["word_count"] >= int(s["quote_min_words"])) & (d["word_count"] <= int(s["quote_max_words"]))]
    ev = pd.read_sql_query(
        "SELECT response_id, evidence, confidence FROM response_theme WHERE model_version = ? "
        "AND theme_code = ? AND presence IN ('explicit','implicit')", conn, params=(version, theme))
    d = d.merge(ev, on="response_id")
    d = d[d["evidence"].fillna("").str.strip() != ""]
    if sentiment:
        asp = fr.aspects(conn, version)
        asp = asp[(asp["theme_code"] == theme) & (asp["sentiment"] == sentiment)]
        d = d[d["response_id"].isin(asp["response_id"])]
    caveats = [c for c in sc.caveats if "very short" not in c]
    if d.empty:
        return Retrieval(title, INSUFFICIENT, years=sc.years, filters=filters or {},
                         caveats=caveats, reason="No labelled answers with this category "
                         "(and evidence phrase) in this scope.")
    ctx = ctx or context(conn)
    t = next(x for x in config.taxonomy()["themes"] if x["code"] == theme)
    anchor = f"{t['label']}. {t.get('definition', '')}" + (f" {question}" if question else "")
    qv = _encode(ctx, anchor)
    d = d[d["response_id"].isin(ctx.row_of)]
    rows = np.array([ctx.row_of[int(r)] for r in d["response_id"]], dtype=int)
    with np.errstate(all="ignore"):
        d = d.assign(similarity=(ctx.vectors[rows] @ qv).astype(float).round(3))
    hashes = ctx.resp.set_index("response_id").loc[d["response_id"], "text_hash"].to_numpy()
    d = d.assign(text_hash=hashes)
    n_same = d.groupby("text_hash").size()
    d = (d.sort_values(["similarity", "confidence"], ascending=False)
          .drop_duplicates("text_hash"))
    cands = pd.DataFrame({"response_id": d["response_id"].astype(int),
                          "survey_year": d["survey_year"].astype(int),
                          "score": d["similarity"], "similarity": d["similarity"],
                          "keyword_match": False,
                          "n_same_text": d["text_hash"].map(n_same).astype(int),
                          "evidence": d["evidence"]}).reset_index(drop=True)
    out = _attach(conn, _spread(cands, k, int(s["max_per_year"])).reset_index(drop=True), sc.df)
    out["evidence"] = out["evidence"].map(pii.scrub)
    out.insert(0, "rank", range(1, len(out) + 1))
    caveats.append(f"Chosen from {len(d):,} answers labelled '{labels[theme]}' "
                   f"({version}); quotes illustrate, they are not a count.")
    return Retrieval(title, OK, quotes=out, caveats=caveats, years=sc.years,
                     filters=filters or {}, n_searched=len(d), n_relevant=len(d),
                     config={"mode": "category", "theme": theme, "sentiment": sentiment, "k": k})
