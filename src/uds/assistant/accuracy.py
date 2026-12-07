"""
How accurate the labels behind an answer are, read from the evaluation
results (review.db, table eval_run), never hardcoded.

The latest run on the held-out 'test' set for the ACTIVE label version
(config: analytics.label_version) is used: stance and sentiment accuracy
(agreement with the team's own reading) and the weighted F1 for topics.
If no run exists for that version, the data note says the check isn't
available rather than showing an old figure.
"""

from __future__ import annotations

import json
import sqlite3
from functools import lru_cache

from .. import config
from ..analytics import frame as fr


@lru_cache(maxsize=4)
def scores(version: str | None = None) -> dict | None:
    """{'stance': 0.843, 'sentiment': 0.834, 'themes': 0.66, 'n': 200, 'version': ...} or None."""
    version = version or fr.label_version()
    path = config.review_db_path()
    if not path.exists():
        return None
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as c:
            row = c.execute("SELECT scores, n_gold FROM eval_run WHERE set_name = 'test' "
                            "AND model_version = ? ORDER BY eval_id DESC LIMIT 1",
                            (version,)).fetchone()
    except sqlite3.Error:
        return None
    if not row:
        return None
    s = json.loads(row[0])

    def acc(k):
        v = s.get(k)
        return v.get("accuracy") if isinstance(v, dict) else v
    themes = s.get("themes") or {}
    f1 = (themes.get("weighted") or {}).get("f1") if isinstance(themes, dict) else None
    return {"stance": acc("stance"), "sentiment": acc("sentiment"), "themes": f1,
            "aspects": acc("aspects"),
            "n": int(row[1]), "version": version}


def pct(x: float | None) -> str | None:
    return None if x is None else f"{100 * float(x):.0f}%"


def line(kind: str, template: str, version: str | None = None) -> str:
    """
    Fill a reliability template from config/assistant.yaml with the current
    scores: {stance}, {sentiment}, {themes} (as %) and {n}. Falls back to a
    plain 'not available' line.
    """
    s = scores(version)
    key = {"theme_compare": "themes", "theme": "themes", "concerns": "aspects"}.get(kind, kind)
    if not s or s.get(key) is None:
        return "An accuracy check isn't available for these labels yet."
    return template.format(stance=pct(s["stance"]), sentiment=pct(s["sentiment"]),
                           themes=pct(s["themes"]), aspects=pct(s.get("aspects")),
                           n=f"{s['n']:,}")
