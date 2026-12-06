"""
Reference documents (optional): search UDS's own background documents - survey
instruments, methodology notes, past reports - alongside the answers.

Nothing is indexed yet: there are no documents. This is the hook. Drop files
into data/reference_docs/ (git-ignored) and call search_documents().

  - Reads .md and .txt always; .pdf if `pypdf` is installed and .docx if
    `python-docx` is installed (neither is required; other files are listed
    as skipped, never guessed at).
  - Splits each file into overlapping chunks of about `chunk_words` words, so
    a search can point at the right passage, not a whole report.
  - Embeds chunks with the same local model as the answers and caches them in
    data/vectors/ keyed by each file's content hash, so an unchanged file is
    never embedded twice and an edited file is re-embedded automatically.
  - Search is cosine similarity with the same min_similarity floor as quotes.

Everything stays on this computer, like the answer search.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .. import config
from ..semantic import embed
from . import retrieve as R

READABLE = {".md", ".txt", ".pdf", ".docx"}


def folder() -> Path:
    return Path(os.environ.get("UDS_DOCUMENTS_DIR") or config.resolve(R.settings()["documents_dir"]))


def read_text(path: Path) -> str | None:
    """Plain text of one file, or None if its format can't be read here."""
    ext = path.suffix.lower()
    if ext in (".md", ".txt"):
        return path.read_text(encoding="utf-8", errors="replace")
    if ext == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError:
            return None
        return "\n".join(p.extract_text() or "" for p in PdfReader(str(path)).pages)
    if ext == ".docx":
        try:
            import docx
        except ImportError:
            return None
        return "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    return None


def chunk(text: str, words: int, overlap: int) -> list[str]:
    """Overlapping windows of `words` words; the last one may be shorter."""
    w = text.split()
    if not w:
        return []
    step = max(1, words - overlap)
    out = []
    for start in range(0, len(w), step):
        out.append(" ".join(w[start:start + words]))
        if start + words >= len(w):
            break
    return out


@dataclass
class DocIndex:
    chunks: pd.DataFrame       # file, chunk_no, text
    vectors: np.ndarray        # (n_chunks, d), unit length
    skipped: list[str]         # files present but not readable here


def _cache_file() -> Path:
    return embed.cache_path().with_name(f"documents_{embed._slug(embed.model_name())}.npz")


def build_index(directory: Path | None = None, *, verbose: bool = False) -> DocIndex:
    s = R.settings()
    d = Path(directory) if directory else folder()
    words, overlap = int(s["chunk_words"]), int(s["chunk_overlap"])
    cache_path = _cache_file()
    cache: dict[str, np.ndarray] = {}
    if cache_path.exists():
        z = np.load(cache_path, allow_pickle=False)
        cache = {k: z[k] for k in z.files}

    files = sorted(p for p in d.rglob("*") if p.is_file()) if d.exists() else []
    rows, vecs, skipped, keep = [], [], [], {}
    model = None
    for p in files:
        if p.name.startswith("."):
            continue
        text = read_text(p) if p.suffix.lower() in READABLE else None
        if text is None:
            skipped.append(p.name)
            continue
        parts = chunk(text, words, overlap)
        if not parts:
            continue
        key = hashlib.sha1(json.dumps([text, words, overlap]).encode()).hexdigest()
        if key not in cache:
            model = model or embed.load_model()
            if verbose:
                print(f"  embedding {p.name}: {len(parts)} chunks")
            cache[key] = np.asarray(model.encode(parts, normalize_embeddings=True,
                                                 show_progress_bar=False), dtype=np.float32)
        keep[key] = cache[key]
        rel = str(p.relative_to(d))
        rows += [{"file": rel, "chunk_no": i, "text": t} for i, t in enumerate(parts)]
        vecs.append(cache[key])
    if keep:
        np.savez(cache_path, **keep)          # only files still present
    dim = vecs[0].shape[1] if vecs else 0
    return DocIndex(pd.DataFrame(rows, columns=["file", "chunk_no", "text"]),
                    np.vstack(vecs) if vecs else np.zeros((0, dim), dtype=np.float32), skipped)


def search_documents(question: str, *, k: int = 5, index: DocIndex | None = None,
                     min_similarity: float | None = None) -> pd.DataFrame:
    """
    Best-matching passages from the reference documents: file, chunk_no,
    similarity, text. Empty if there are no documents or nothing is close
    enough (same floor as quote retrieval).
    """
    index = index or build_index()
    cols = ["file", "chunk_no", "similarity", "text"]
    if index.chunks.empty:
        return pd.DataFrame(columns=cols)
    floor = float(R.settings()["min_similarity"] if min_similarity is None else min_similarity)
    qv = np.asarray(embed.load_model().encode([question], normalize_embeddings=True,
                                              show_progress_bar=False), dtype=np.float32)[0]
    with np.errstate(all="ignore"):
        sim = index.vectors @ qv
    out = index.chunks.assign(similarity=sim.astype(float).round(3))
    out = out[out["similarity"] >= floor].sort_values("similarity", ascending=False).head(k)
    return out[cols].reset_index(drop=True)
