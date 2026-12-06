"""
Keyword search over the answers with SQLite FTS5 (built into SQLite, so no
extra service). Catches exact names that meaning-based search blurs:
"NUworks", "Khoury", "Toronto", "COVID".

The index is a table inside uds.db (response_fts). It is derived and
rebuildable: build() drops and refills it from the response table.
Ranking is BM25 (FTS5's built-in relevance score). The Porter stemmer makes
"interview", "interviews" and "interviewing" match each other.
"""

from __future__ import annotations

import math
import re
import sqlite3

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

from ..semantic.topics import DOMAIN_STOP

TABLE = "response_fts"

# Words that describe the REQUEST, not the topic ("show me quotes about...").
REQUEST_WORDS = {"show", "quote", "quotes", "comment", "comments", "answer", "answers",
                 "response", "responses", "say", "said", "says", "mention", "mentioned",
                 "mentions", "talk", "talked", "talking", "people", "respondents", "grad",
                 "example", "examples", "find", "give", "tell", "list", "why", "what", "how",
                 "do", "does", "did", "about", "regarding", "related"}
STOP = set(ENGLISH_STOP_WORDS) | set(DOMAIN_STOP) | REQUEST_WORDS


def exists(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (TABLE,)).fetchone() is not None


def is_current(conn: sqlite3.Connection) -> bool:
    """The index holds exactly the current analyzable responses."""
    if not exists(conn):
        return False
    n_idx = conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0]
    n_src = conn.execute("SELECT COUNT(*) FROM response WHERE is_analyzable = 1").fetchone()[0]
    return n_idx == n_src


def build(conn: sqlite3.Connection) -> int:
    """(Re)build the keyword index from the analyzable responses."""
    conn.execute(f"DROP TABLE IF EXISTS {TABLE}")
    conn.execute(f"CREATE VIRTUAL TABLE {TABLE} USING fts5(text, tokenize='porter unicode61')")
    conn.execute(f"INSERT INTO {TABLE} (rowid, text) SELECT response_id, COALESCE(raw_text, '') "
                 "FROM response WHERE is_analyzable = 1")
    conn.commit()
    return conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0]


def ensure(conn: sqlite3.Connection) -> None:
    if not is_current(conn):
        build(conn)


def terms(question: str) -> list[str]:
    """Topic words from a question, lower-cased, request words dropped."""
    words = re.findall(r"[a-z0-9]+", question.lower().replace("-", ""))
    seen, out = set(), []
    for w in words:
        if len(w) < 2 or w in STOP or w in seen:
            continue
        seen.add(w)
        out.append(w)
    return out


def match_expr(question: str) -> str | None:
    """FTS5 query: any topic word (OR), each quoted so punctuation can't break it."""
    t = terms(question)
    return " OR ".join(f'"{w}"' for w in t) if t else None


def search(conn: sqlite3.Connection, question: str, k: int = 200,
           allowed: set[int] | None = None) -> list[tuple[int, float]]:
    """
    Up to k (response_id, bm25) pairs, best first. bm25 is negative in FTS5
    (more negative = better); it is returned as a positive score here.
    `allowed` restricts the search to those response_ids.
    """
    ensure(conn)
    expr = match_expr(question)
    if not expr:
        return []
    if allowed is None:
        rows = conn.execute(f"SELECT rowid, bm25({TABLE}) FROM {TABLE} WHERE {TABLE} MATCH ? "
                            f"ORDER BY bm25({TABLE}) LIMIT ?", (expr, k)).fetchall()
    else:
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS rag_allowed (id INTEGER PRIMARY KEY)")
        conn.execute("DELETE FROM rag_allowed")
        conn.executemany("INSERT INTO rag_allowed VALUES (?)", ((int(i),) for i in allowed))
        rows = conn.execute(f"SELECT f.rowid, bm25({TABLE}) FROM {TABLE} f "
                            f"JOIN rag_allowed a ON a.id = f.rowid WHERE {TABLE} MATCH ? "
                            f"ORDER BY bm25({TABLE}) LIMIT ?", (expr, k)).fetchall()
    return [(int(r), -float(s)) for r, s in rows]


def term_weights(conn: sqlite3.Connection, question: str) -> dict[str, float]:
    """
    How selective each topic word is: IDF = log(N / answers containing it),
    over the whole index. "parking" (1 answer) weighs far more than "campus"
    (178) or "experience" (7,000). Words no answer contains are kept: they
    still count in the total, so an answer missing the question's rarest
    word gets little keyword credit.
    """
    ensure(conn)
    n = conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0] or 1
    out = {}
    for t in terms(question):
        df = conn.execute(f"SELECT COUNT(*) FROM {TABLE} WHERE {TABLE} MATCH ?",
                          (f'"{t}"',)).fetchone()[0]
        out[t] = math.log((n + 1) / (df + 1))
    return out


def matched_weight(conn: sqlite3.Connection, question: str,
                   ids: set[int]) -> dict[int, float]:
    """
    For each answer in `ids`: the share of the question's word weight it
    contains (0 to 1). An answer about "parking on campus" that only says
    "campus" scores about 0.3; one that says "parking" scores about 0.7.
    """
    w = term_weights(conn, question)
    total = sum(w.values())
    if not total or not ids:
        return {}
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS rag_allowed (id INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM rag_allowed")
    conn.executemany("INSERT INTO rag_allowed VALUES (?)", ((int(i),) for i in ids))
    got: dict[int, float] = {}
    for t, wt in w.items():
        for (r,) in conn.execute(f"SELECT f.rowid FROM {TABLE} f JOIN rag_allowed a "
                                 f"ON a.id = f.rowid WHERE {TABLE} MATCH ?", (f'"{t}"',)):
            got[int(r)] = got.get(int(r), 0.0) + wt / total
    return got
