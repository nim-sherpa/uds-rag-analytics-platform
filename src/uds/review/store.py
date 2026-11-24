"""
Storage for the human reference set (data/review/review.db).

Why a separate database: uds.db is a derived artifact that is deleted and
rebuilt from the source file. Human labels can't be regenerated, so they
live here, keyed by (respondent_id, question_id), which stays stable across
rebuilds of the same file. response_id (a row counter) is never used as a
key here.

Tables
  reference_item   which responses are in the sample, which set
                   (calibration / test / tuning), who labels them, the
                   sampling stratum and weight, and the queue order.
  reference_label  one row per (response, annotator). annotator is 'A',
                   'B', or 'adjudicated' (the agreed final label for test
                   overlap items where A and B differed).
  coding_note      edge-case guidance agreed during calibration.
  sample_meta      seed, sizes and scheme version used to draw the sample.
"""

from __future__ import annotations

import csv
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .. import config

STANCES = ("yes", "no", "mixed", "unclear")
SENTIMENTS = ("positive", "neutral", "negative", "mixed")
ASPECT_SENTIMENTS = ("positive", "neutral", "negative")
ANNOTATORS = ("A", "B")
ADJUDICATED = "adjudicated"
SETS = ("calibration", "test", "tuning")

SCHEMA = """
CREATE TABLE IF NOT EXISTS reference_item (
    respondent_id TEXT NOT NULL,
    question_id   TEXT NOT NULL,
    set_name      TEXT NOT NULL CHECK (set_name IN ('calibration','test','tuning')),
    stratum       TEXT NOT NULL,
    weight        REAL NOT NULL,   -- population stratum size / sampled stratum size
    assigned_to   TEXT NOT NULL CHECK (assigned_to IN ('both','A','B')),
    mode          TEXT NOT NULL CHECK (mode IN ('blind','prefilled')),
    seq           INTEGER NOT NULL,
    PRIMARY KEY (respondent_id, question_id)
);
CREATE TABLE IF NOT EXISTS reference_label (
    respondent_id TEXT NOT NULL,
    question_id   TEXT NOT NULL,
    annotator     TEXT NOT NULL CHECK (annotator IN ('A','B','adjudicated')),
    stance        TEXT NOT NULL CHECK (stance IN ('yes','no','mixed','unclear')),
    sentiment     TEXT NOT NULL CHECK (sentiment IN ('positive','neutral','negative','mixed')),
    themes        TEXT NOT NULL,   -- JSON list of theme codes (may be empty)
    aspects       TEXT NOT NULL,   -- JSON {theme_code: positive|neutral|negative}
    hard_case     INTEGER NOT NULL DEFAULT 0,
    note          TEXT,
    mode          TEXT NOT NULL,   -- blind | prefilled | adjudicated
    labeled_at    TEXT NOT NULL,
    PRIMARY KEY (respondent_id, question_id, annotator),
    FOREIGN KEY (respondent_id, question_id)
        REFERENCES reference_item(respondent_id, question_id)
);
CREATE TABLE IF NOT EXISTS coding_note (
    note_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,
    author      TEXT,
    note        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sample_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or config.review_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


@dataclass
class Label:
    stance: str
    sentiment: str
    themes: tuple[str, ...] = ()
    aspects: dict[str, str] = field(default_factory=dict)
    hard_case: bool = False
    note: str = ""

    def validate(self, valid_themes: set[str]) -> None:
        problems = []
        if self.stance not in STANCES:
            problems.append(f"stance must be one of {STANCES}")
        if self.sentiment not in SENTIMENTS:
            problems.append(f"sentiment must be one of {SENTIMENTS}")
        bad = set(self.themes) - valid_themes
        if bad:
            problems.append(f"unknown theme(s): {sorted(bad)}")
        for code, val in self.aspects.items():
            if code not in self.themes:
                problems.append(f"aspect for unticked theme {code!r}")
            if val not in ASPECT_SENTIMENTS:
                problems.append(f"aspect sentiment must be one of {ASPECT_SENTIMENTS}")
        if problems:
            raise ValueError("; ".join(problems))


def _theme_codes() -> set[str]:
    return {t["code"] for t in config.taxonomy()["themes"]}


def save_label(conn: sqlite3.Connection, respondent_id: str, question_id: str,
               annotator: str, label: Label, mode: str) -> None:
    label.validate(_theme_codes())
    if annotator not in (*ANNOTATORS, ADJUDICATED):
        raise ValueError(f"unknown annotator {annotator!r}")
    conn.execute(
        """INSERT OR REPLACE INTO reference_label
             (respondent_id, question_id, annotator, stance, sentiment, themes,
              aspects, hard_case, note, mode, labeled_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (respondent_id, question_id, annotator, label.stance, label.sentiment,
         json.dumps(sorted(label.themes)), json.dumps(label.aspects, sort_keys=True),
         int(label.hard_case), label.note or None, mode, now_iso()),
    )
    conn.commit()


def _row_to_label(r: sqlite3.Row) -> Label:
    return Label(stance=r["stance"], sentiment=r["sentiment"],
                 themes=tuple(json.loads(r["themes"])),
                 aspects=json.loads(r["aspects"]),
                 hard_case=bool(r["hard_case"]), note=r["note"] or "")


def get_label(conn, respondent_id, question_id, annotator) -> Label | None:
    r = conn.execute(
        "SELECT * FROM reference_label WHERE respondent_id=? AND question_id=? "
        "AND annotator=?", (respondent_id, question_id, annotator)).fetchone()
    return _row_to_label(r) if r else None


def queue(conn: sqlite3.Connection, annotator: str) -> list[dict]:
    """This annotator's items in labeling order, with a 'done' flag."""
    return [dict(r) for r in conn.execute(
        """SELECT i.*, (l.annotator IS NOT NULL) AS done
             FROM reference_item i
             LEFT JOIN reference_label l
               ON l.respondent_id = i.respondent_id
              AND l.question_id = i.question_id AND l.annotator = ?
            WHERE i.assigned_to IN ('both', ?)
            ORDER BY i.seq""", (annotator, annotator))]


def next_item(conn: sqlite3.Connection, annotator: str) -> dict | None:
    """
    First unlabeled item. Order is calibration -> test (blind) -> tuning
    (pre-filled), so blind judgments always come before an annotator has
    seen any model labels.
    """
    for item in queue(conn, annotator):
        if not item["done"]:
            return item
    return None


def progress(conn: sqlite3.Connection) -> list[dict]:
    """Done / total per annotator per set."""
    out = []
    for a in ANNOTATORS:
        q = queue(conn, a)
        for s in SETS:
            items = [i for i in q if i["set_name"] == s]
            out.append({"annotator": a, "set": s, "total": len(items),
                        "done": sum(i["done"] for i in items)})
    return out


def paired_labels(conn: sqlite3.Connection, set_name: str) -> list[dict]:
    """Items labeled by BOTH annotators in a set, with both labels."""
    rows = conn.execute(
        """SELECT i.respondent_id, i.question_id, i.weight,
                  a.stance AS a_stance, a.sentiment AS a_sentiment, a.themes AS a_themes,
                  b.stance AS b_stance, b.sentiment AS b_sentiment, b.themes AS b_themes
             FROM reference_item i
             JOIN reference_label a ON a.respondent_id=i.respondent_id
                  AND a.question_id=i.question_id AND a.annotator='A'
             JOIN reference_label b ON b.respondent_id=i.respondent_id
                  AND b.question_id=i.question_id AND b.annotator='B'
            WHERE i.set_name=? AND i.assigned_to='both'
            ORDER BY i.seq""", (set_name,)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["a_themes"] = set(json.loads(d["a_themes"]))
        d["b_themes"] = set(json.loads(d["b_themes"]))
        d["agree_all"] = (d["a_stance"] == d["b_stance"]
                          and d["a_sentiment"] == d["b_sentiment"]
                          and d["a_themes"] == d["b_themes"])
        out.append(d)
    return out


def add_note(conn, note: str, author: str | None) -> None:
    conn.execute("INSERT INTO coding_note (created_at, author, note) VALUES (?,?,?)",
                 (now_iso(), author, note))
    conn.commit()


def notes(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM coding_note ORDER BY note_id")]


# ---------------------------------------------------------------------------
# Export / import (for a teammate labeling on another authorized machine)
# ---------------------------------------------------------------------------

EXPORT_FIELDS = ["respondent_id", "question_id", "annotator", "stance", "sentiment",
                 "themes", "aspects", "hard_case", "note", "mode", "labeled_at"]


def export_labels(conn, annotator: str, out_dir: Path | None = None) -> Path:
    """
    Write one annotator's labels to CSV: IDs and labels ONLY, never response
    text. (The free-text 'note' is included; keep notes free of quotes.)
    """
    out_dir = out_dir or config.review_db_path().parent / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = out_dir / f"labels_{annotator}_{stamp}.csv"
    rows = conn.execute(
        f"SELECT {', '.join(EXPORT_FIELDS)} FROM reference_label WHERE annotator=? "
        "ORDER BY respondent_id", (annotator,)).fetchall()
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(EXPORT_FIELDS)
        for r in rows:
            w.writerow([r[f] for f in EXPORT_FIELDS])
    return path


def import_labels(conn, path: Path) -> int:
    """
    Load labels exported by export_labels(). Every row is validated, and
    only items that are in this machine's sample are accepted, so both
    machines must have drawn the same sample (same file + same seed).
    Existing labels for the same (response, annotator) are replaced.
    """
    valid = _theme_codes()
    in_sample = {(r[0], r[1]) for r in conn.execute(
        "SELECT respondent_id, question_id FROM reference_item")}
    n = 0
    with Path(path).open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    missing = [r["respondent_id"] for r in rows
               if (r["respondent_id"], r["question_id"]) not in in_sample]
    if missing:
        raise ValueError(
            f"{len(missing)} label(s) are for responses not in this sample "
            "(was the sample drawn from a different file or seed?)")
    for r in rows:
        label = Label(stance=r["stance"], sentiment=r["sentiment"],
                      themes=tuple(json.loads(r["themes"])),
                      aspects=json.loads(r["aspects"]),
                      hard_case=r["hard_case"] in ("1", "True", "true"),
                      note=r["note"] or "")
        label.validate(valid)
        save_label(conn, r["respondent_id"], r["question_id"], r["annotator"],
                   label, r["mode"])
        n += 1
    return n
