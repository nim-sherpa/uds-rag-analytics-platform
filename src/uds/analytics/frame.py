"""
The analysis frame: one row per response, with the respondent's fields and
the labels from ONE label version (config: analytics.label_version).

Every number in the analytics layer is computed from this frame by code;
nothing is estimated by a language model. Response text is not loaded.
"""

from __future__ import annotations

import sqlite3
from functools import lru_cache

import pandas as pd

from .. import config, programs

STANCES = ["yes", "no", "mixed", "unclear"]
SENTIMENTS = ["positive", "neutral", "negative", "mixed"]
MENTIONED = ("explicit", "implicit")


def settings() -> dict:
    return config.settings()["analytics"]


def label_version() -> str:
    return settings()["label_version"]


@lru_cache(maxsize=1)
def theme_labels() -> dict[str, str]:
    return {t["code"]: t["label"] for t in config.taxonomy()["themes"]}


@lru_cache(maxsize=2048)
def _program(program: str, college: str) -> tuple[str, str]:
    g = programs.classify(program, college)
    return programs.group_label(g.field_group), programs.credential_label(g.credential)


def load(conn: sqlite3.Connection, version: str | None = None) -> pd.DataFrame:
    """All responses (analyzable or not) with fields and labels from `version`."""
    version = version or label_version()
    df = pd.read_sql_query("""
        SELECT r.response_id, r.survey_year, r.word_count,
               r.is_analyzable, r.is_short, r.is_detailed,
               p.college, p.campus, p.major, p.degree, p.program, p.gender,
               p.race, p.level_group, p.age_at_graduation,
               s.stance, se.sentiment
          FROM response r
          JOIN respondent p ON p.respondent_id = r.respondent_id
          LEFT JOIN response_stance s
                 ON s.response_id = r.response_id AND s.model_version = :v
          LEFT JOIN response_sentiment se
                 ON se.response_id = r.response_id AND se.model_version = :v
    """, conn, params={"v": version})

    themes = pd.read_sql_query(f"""
        SELECT response_id, theme_code FROM response_theme
         WHERE model_version = :v AND presence IN {MENTIONED}
    """, conn, params={"v": version})
    sets = themes.groupby("response_id")["theme_code"].agg(frozenset)
    df["themes"] = df["response_id"].map(sets).apply(
        lambda s: s if isinstance(s, frozenset) else frozenset())
    # Labelled = this version produced a stance for the response.
    df["labelled"] = df["stance"].notna()

    pg = [_program(p, c) for p, c in zip(df["program"], df["college"])]
    df["program_group"] = [a for a, _ in pg]
    df["credential"] = [b for _, b in pg]
    df.attrs["label_version"] = version
    return df


def aspects(conn: sqlite3.Connection, version: str | None = None) -> pd.DataFrame:
    """Per-category sentiment rows for `version` (empty for the rules labels)."""
    return pd.read_sql_query(
        "SELECT response_id, theme_code, sentiment FROM response_aspect_sentiment "
        "WHERE model_version = ?", conn, params=(version or label_version(),))
