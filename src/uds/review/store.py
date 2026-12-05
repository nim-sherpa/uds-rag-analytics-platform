"""
Storage for the human reference set (data/review/review.db).

Why a separate database: uds.db is a derived artifact that is deleted and
rebuilt from the source file. Human labels can't be regenerated, so they
live here, keyed by (respondent_id, question_id), which stays stable across
rebuilds of the same file. response_id (a row counter) is never used as a
key here.

Tables
  reference_item        which responses are in the sample, which set
                        (calibration / test / tuning), sampling stratum and
                        weight, mode and queue order.
  reference_assignment  who labels which item. Calibration items go to
                        everyone, shared test items to a pair, the rest to
                        one person.
  reference_label       one row per (response, annotator). annotator is a
                        key from settings.yaml (review.annotators) or
                        'adjudicated' (the agreed final label for a shared
                        test item where its two labelers differed).
  coding_note           edge-case guidance agreed during calibration.
  sample_meta           seed, sizes and scheme version used for the sample.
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
ADJUDICATED = "adjudicated"
SETS = ("calibration", "test", "tuning")

SCHEMA = """
CREATE TABLE IF NOT EXISTS reference_item (
    respondent_id TEXT NOT NULL,
    question_id   TEXT NOT NULL,
    set_name      TEXT NOT NULL CHECK (set_name IN ('calibration','test','tuning')),
    stratum       TEXT NOT NULL,
    weight        REAL NOT NULL,   -- population stratum size / sampled stratum size
    n_raters      INTEGER NOT NULL,
    mode          TEXT NOT NULL CHECK (mode IN ('blind','prefilled')),
    seq           INTEGER NOT NULL,
    PRIMARY KEY (respondent_id, question_id)
);
CREATE TABLE IF NOT EXISTS reference_assignment (
    respondent_id TEXT NOT NULL,
    question_id   TEXT NOT NULL,
    annotator     TEXT NOT NULL,
    PRIMARY KEY (respondent_id, question_id, annotator),
    FOREIGN KEY (respondent_id, question_id)
        REFERENCES reference_item(respondent_id, question_id)
);
CREATE TABLE IF NOT EXISTS reference_label (
    respondent_id TEXT NOT NULL,
    question_id   TEXT NOT NULL,
    annotator     TEXT NOT NULL,   -- settings key, or 'adjudicated'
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


def annotators() -> dict[str, str]:
    """Configured annotators: key -> display name (settings.yaml)."""
    a = config.settings()["review"]["annotators"]
    if len(a) < 2:
        raise ValueError("review.annotators needs at least two people")
    return {str(k): str(v) for k, v in a.items()}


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

    def same_as(self, other: "Label") -> bool:
        return (self.stance == other.stance and self.sentiment == other.sentiment
                and set(self.themes) == set(other.themes))


def _theme_codes() -> set[str]:
    return {t["code"] for t in config.taxonomy()["themes"]}


def save_label(conn: sqlite3.Connection, respondent_id: str, question_id: str,
               annotator: str, label: Label, mode: str) -> None:
    label.validate(_theme_codes())
    if annotator not in (*annotators(), ADJUDICATED):
        raise ValueError(f"unknown annotator {annotator!r}; add them under "
                         "review.annotators in config/settings.yaml")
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
             JOIN reference_assignment a
               ON a.respondent_id = i.respondent_id
              AND a.question_id = i.question_id AND a.annotator = ?
             LEFT JOIN reference_label l
               ON l.respondent_id = i.respondent_id
              AND l.question_id = i.question_id AND l.annotator = ?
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
    for a, name in annotators().items():
        q = queue(conn, a)
        for s in SETS:
            items = [i for i in q if i["set_name"] == s]
            out.append({"annotator": a, "name": name, "set": s, "total": len(items),
                        "done": sum(i["done"] for i in items)})
    return out


def shared_items(conn: sqlite3.Connection, set_name: str,
                 complete_only: bool = True) -> list[dict]:
    """
    Items labeled by more than one person in a set, with every rater's label.

    complete_only=True returns only items that ALL their assigned raters have
    finished, which is what agreement statistics need.
    """
    items = [dict(r) for r in conn.execute(
        "SELECT * FROM reference_item WHERE set_name=? AND n_raters > 1 ORDER BY seq",
        (set_name,))]
    out = []
    for it in items:
        key = (it["respondent_id"], it["question_id"])
        raters = [r[0] for r in conn.execute(
            "SELECT annotator FROM reference_assignment WHERE respondent_id=? "
            "AND question_id=? ORDER BY annotator", key)]
        labels = {r["annotator"]: _row_to_label(r) for r in conn.execute(
            "SELECT * FROM reference_label WHERE respondent_id=? AND question_id=? "
            "AND annotator != ?", (*key, ADJUDICATED))}
        complete = all(r in labels for r in raters)
        if complete_only and not complete:
            continue
        it.update(raters=raters, labels=labels, complete=complete)
        vals = list(labels.values())
        it["agree_all"] = complete and all(v.same_as(vals[0]) for v in vals[1:])
        out.append(it)
    return out


def set_complete(conn: sqlite3.Connection, set_name: str, shared_only: bool = True) -> bool:
    """True when every assigned (shared) item in the set has been labeled."""
    n_rater_filter = "AND i.n_raters > 1" if shared_only else ""
    missing = conn.execute(
        f"""SELECT COUNT(*) FROM reference_assignment a
              JOIN reference_item i ON i.respondent_id=a.respondent_id
               AND i.question_id=a.question_id
              LEFT JOIN reference_label l ON l.respondent_id=a.respondent_id
               AND l.question_id=a.question_id AND l.annotator=a.annotator
             WHERE i.set_name=? {n_rater_filter} AND l.annotator IS NULL""",
        (set_name,)).fetchone()[0]
    total = conn.execute(
        f"SELECT COUNT(*) FROM reference_item i WHERE set_name=? {n_rater_filter}",
        (set_name,)).fetchone()[0]
    return total > 0 and missing == 0


def add_note(conn, note: str, author: str | None) -> None:
    conn.execute("INSERT INTO coding_note (created_at, author, note) VALUES (?,?,?)",
                 (now_iso(), author, note))
    conn.commit()


def notes(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM coding_note ORDER BY note_id")]


# ---------------------------------------------------------------------------
# Export / import (each annotator labels on their own authorized machine)
# ---------------------------------------------------------------------------

EXPORT_FIELDS = ["respondent_id", "question_id", "annotator", "stance", "sentiment",
                 "themes", "aspects", "hard_case", "note", "mode", "labeled_at"]


def export_labels(conn, annotator: str | None, out_dir: Path | None = None) -> Path:
    """
    Write one annotator's labels to CSV: IDs and labels ONLY, never response
    text. (The free-text 'note' is included; keep notes free of quotes.)
    annotator='adjudicated' exports the final agreed labels; None exports all.
    """
    out_dir = out_dir or config.review_db_path().parent / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = out_dir / f"labels_{annotator or 'all'}_{stamp}.csv"
    sql = f"SELECT {', '.join(EXPORT_FIELDS)} FROM reference_label"
    args: tuple = ()
    if annotator is not None:
        sql += " WHERE annotator=?"
        args = (annotator,)
    rows = conn.execute(sql + " ORDER BY annotator, respondent_id", args).fetchall()
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(EXPORT_FIELDS)
        for r in rows:
            w.writerow([r[f] for f in EXPORT_FIELDS])
    return path


def import_labels(conn, path: Path) -> int:
    """
    Load labels exported by export_labels(). Every row is validated, and
    only items that are in this machine's sample AND assigned to that
    annotator are accepted, so both machines must have drawn the same
    sample (same source file, same settings, same seed).
    Existing labels for the same (response, annotator) are replaced.
    """
    valid = _theme_codes()
    assigned = {(r[0], r[1], r[2]) for r in conn.execute(
        "SELECT respondent_id, question_id, annotator FROM reference_assignment")}
    in_sample = {(r[0], r[1]) for r in conn.execute(
        "SELECT respondent_id, question_id FROM reference_item")}
    with Path(path).open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    foreign = [r for r in rows if (r["respondent_id"], r["question_id"]) not in in_sample]
    if foreign:
        raise ValueError(
            f"{len(foreign)} label(s) are for responses not in this sample "
            "(was the sample drawn from a different file, seed or annotator list?)")
    wrong = [r for r in rows if r["annotator"] != ADJUDICATED and
             (r["respondent_id"], r["question_id"], r["annotator"]) not in assigned]
    if wrong:
        raise ValueError(
            f"{len(wrong)} label(s) are for items not assigned to that annotator "
            "(check that both machines use the same annotator list).")
    n = 0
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


def sample_fingerprint(conn: sqlite3.Connection) -> str:
    """
    Short code identifying the exact sample and who-labels-what. Every
    annotator's machine must show the same code, otherwise their labels
    won't line up with everyone else's.
    """
    import hashlib
    rows = conn.execute(
        """SELECT a.respondent_id, a.question_id, a.annotator, i.set_name, i.seq
             FROM reference_assignment a JOIN reference_item i
               USING (respondent_id, question_id) ORDER BY i.seq, a.annotator""").fetchall()
    blob = "\n".join("|".join(map(str, r)) for r in rows)
    return hashlib.sha256(blob.encode()).hexdigest()[:8].upper()
