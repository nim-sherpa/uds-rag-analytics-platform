"""
Local sentence embeddings for every analyzable response, and similar-response
search over them.

Runs entirely on this machine: the embedding model is downloaded once from
Hugging Face, and response text never leaves the computer. Vectors are cached
per distinct text (text_hash) in data/vectors/, which is git-ignored and
treated as sensitive data (vectors can leak content).
"""

from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from .. import config

os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


def settings() -> dict:
    return config.settings()["semantic"]


def model_name() -> str:
    return settings()["embedding_model"]


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").lower()


def cache_path(name: str | None = None) -> Path:
    d = Path(os.environ.get("UDS_VECTORS_DIR") or config.resolve(settings()["vectors_dir"]))
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{_slug(name or model_name())}.npz"


@lru_cache(maxsize=2)
def load_model(name: str | None = None):
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(name or model_name(), device="cpu")


def responses(conn: sqlite3.Connection) -> pd.DataFrame:
    """Analyzable responses: id, year, word count, text and text_hash."""
    from .. import normalize
    df = pd.read_sql_query("""
        SELECT response_id, survey_year, word_count, clean_text, text_hash
          FROM response WHERE is_analyzable = 1 ORDER BY response_id""", conn)
    # A few analyzable one-word answers have no stored hash; compute one.
    missing = df["text_hash"].isna() | (df["text_hash"] == "")
    df.loc[missing, "text_hash"] = df.loc[missing, "clean_text"].fillna("").map(normalize.text_hash)
    return df


@dataclass
class Vectors:
    hashes: np.ndarray        # (H,) text_hash
    vectors: np.ndarray       # (H, d) float32, unit length
    model: str

    def index(self) -> dict[str, int]:
        return {h: i for i, h in enumerate(self.hashes)}


def _read(path: Path, name: str) -> Vectors | None:
    if not path.exists():
        return None
    z = np.load(path, allow_pickle=False)
    return Vectors(z["hashes"], z["vectors"], str(z["model"]))


def embed_all(conn: sqlite3.Connection, name: str | None = None,
              batch_size: int = 128, verbose: bool = True) -> Vectors:
    """Embed every distinct analyzable text not yet in the cache."""
    name = name or model_name()
    path = cache_path(name)
    have = _read(path, name)
    df = responses(conn)
    df = df[df["text_hash"].notna() & (df["text_hash"] != "")]
    texts = df.drop_duplicates("text_hash").set_index("text_hash")["clean_text"]
    known = set(have.hashes) if have is not None else set()
    todo = [h for h in texts.index if h not in known]
    if verbose:
        print(f"{len(texts):,} distinct texts; {len(known & set(texts.index)):,} cached; "
              f"embedding {len(todo):,} with {name} (local)")
    if todo:
        model = load_model(name)
        new = model.encode([texts[h] or "" for h in todo], batch_size=batch_size,
                           normalize_embeddings=True, show_progress_bar=verbose,
                           convert_to_numpy=True).astype(np.float32)
        hashes = np.array(list(have.hashes) + todo if have is not None else todo)
        vectors = np.vstack([have.vectors, new]) if have is not None else new
        np.savez(path, hashes=hashes, vectors=vectors, model=np.array(name))
        have = Vectors(hashes, vectors, name)
    return have


def response_matrix(conn: sqlite3.Connection, vec: Vectors,
                    df: pd.DataFrame | None = None) -> tuple[pd.DataFrame, np.ndarray]:
    """Rows of `df` (default: all analyzable responses) aligned with their vectors."""
    df = responses(conn) if df is None else df
    idx = vec.index()
    keep = df["text_hash"].map(idx)
    df = df[keep.notna()].copy()
    rows = keep.dropna().astype(int).to_numpy()
    return df.reset_index(drop=True), vec.vectors[rows]


def similar(conn: sqlite3.Connection, *, query: str | None = None,
            response_id: int | None = None, k: int = 10, years: list[int] | None = None,
            response_ids: set[int] | None = None, vec: Vectors | None = None) -> pd.DataFrame:
    """
    The k responses closest in meaning to `query` text or to an existing
    response. Identical texts are returned once (with how many people wrote
    it). `years` / `response_ids` restrict the pool (e.g. from analytics
    filters). Returns response_id, survey_year, score, n_same_text, text.
    """
    if (query is None) == (response_id is None):
        raise ValueError("give exactly one of query or response_id")
    vec = vec or embed_all(conn, verbose=False)
    df, m = response_matrix(conn, vec)
    if response_id is not None:
        hit = df.index[df["response_id"] == response_id]
        if not len(hit):
            raise ValueError(f"response {response_id} is not an analyzable response")
        q = m[hit[0]]
    else:
        q = load_model(vec.model).encode([query], normalize_embeddings=True)[0]
    pool = np.ones(len(df), dtype=bool)
    if years:
        pool &= df["survey_year"].isin(years).to_numpy()
    if response_ids is not None:
        pool &= df["response_id"].isin(response_ids).to_numpy()
    if response_id is not None:
        pool &= (df["response_id"] != response_id).to_numpy()
    # numpy on Apple silicon can raise spurious matmul warnings on clean
    # float32 data; the scores were checked against float64 (max diff 1e-7).
    with np.errstate(all="ignore"):
        scores = m @ q
    scores[~pool] = -np.inf
    out = df.assign(score=scores)
    out = out[np.isfinite(out["score"])]
    same = out.groupby("text_hash")["response_id"].transform("count")
    out = (out.assign(n_same_text=same)
              .sort_values("score", ascending=False)
              .drop_duplicates("text_hash").head(k))
    return out[["response_id", "survey_year", "score", "n_same_text", "clean_text"]] \
        .rename(columns={"clean_text": "text"}).reset_index(drop=True)
