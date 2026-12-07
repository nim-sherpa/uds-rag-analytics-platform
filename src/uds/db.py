"""
Database access.

Thin wrapper over sqlite3. Kept deliberately small - the value is in the
schema (src/uds/schema.sql), not in an ORM layer.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import config

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def connect(path: Path | None = None, *, check_same_thread: bool = True) -> sqlite3.Connection:
    """check_same_thread=False lets the web app share one connection across its
    worker threads (local, read-mostly use)."""
    path = path or config.db_path()
    conn = sqlite3.connect(path, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    sync_active_label(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()
    sync_active_label(conn)


def sync_active_label(conn: sqlite3.Connection) -> None:
    """
    Point v_response_full at the configured label version
    (analytics.label_version), upgrading an older database whose view joined
    every version (one row per response per version). No-op on an empty file.
    """
    has = lambda name: conn.execute(  # noqa: E731
        "SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None
    if not has("response"):
        return
    view = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'v_response_full'").fetchone()
    if not has("active_label") or not view or "active_label" not in view[0]:
        init_schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        conn.executescript(init_schema_sql)
    version = config.settings().get("analytics", {}).get("label_version")
    if version:
        cur = conn.execute("SELECT model_version FROM active_label WHERE id = 1").fetchone()
        if not cur or cur[0] != version:
            conn.execute("INSERT OR REPLACE INTO active_label (id, model_version) VALUES (1, ?)",
                         (version,))
    conn.commit()


def reset_database(path: Path | None = None) -> sqlite3.Connection:
    """
    Drop and rebuild from scratch.

    Safe because the database is a derived artifact: everything in it is
    reproducible from data/raw + config. The raw workbook is never touched.
    """
    path = path or config.db_path()
    if path.exists():
        path.unlink()
    conn = connect(path)
    init_schema(conn)
    return conn


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def start_run(
    conn: sqlite3.Connection,
    stage: str,
    method: str | None = None,
    model_version: str | None = None,
    source_file: str | None = None,
    notes: str | None = None,
) -> int:
    cur = conn.execute(
        """INSERT INTO pipeline_run
             (stage, started_at, method, model_version, config_hash,
              source_file, notes)
           VALUES (?,?,?,?,?,?,?)""",
        (stage, now_iso(), method, model_version,
         config.config_hash(), source_file, notes),
    )
    conn.commit()
    return int(cur.lastrowid)


def finish_run(
    conn: sqlite3.Connection,
    run_id: int,
    n_rows_in: int | None = None,
    n_rows_out: int | None = None,
) -> None:
    conn.execute(
        """UPDATE pipeline_run
              SET finished_at = ?, n_rows_in = ?, n_rows_out = ?
            WHERE run_id = ?""",
        (now_iso(), n_rows_in, n_rows_out, run_id),
    )
    conn.commit()


def executemany(conn: sqlite3.Connection, sql: str, rows: Iterable[tuple]) -> int:
    rows = list(rows)
    if not rows:
        return 0
    conn.executemany(sql, rows)
    conn.commit()
    return len(rows)


def query(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def scalar(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> Any:
    row = conn.execute(sql, params).fetchone()
    return None if row is None else row[0]
