"""
Drawing the human reference sample.

Design (docs/06_human_review_guide.md, lighter plan):

  calibration  30   every annotator, blind          practice; NOT scored
  test        200   blind: 100 shared by a PAIR     the official accuracy set
                    (pairs rotate through every
                    combination) + 100 solo, split
                    evenly
  tuning      300   pre-filled, split evenly        for tuning methods

Population: analyzable responses (non-answers have nothing to label).

Stratification. Every response falls in exactly one stratum:
  * "rare": the rules tag it with any rare category (alumni, global, ...).
    Each set takes `rare_share` (20%) of its items from here, so rare
    categories have enough examples to measure.
  * otherwise "<period>|<length>": 4 survey periods x 3 answer lengths,
    sampled in proportion to their size.

Because the rare stratum is over-sampled, every item stores a WEIGHT =
(stratum size in population) / (items drawn from that stratum in this set).
Overall accuracy is reported with these weights, so the over-sampling
doesn't distort it. Responses the rules MISSED still land in the ordinary
strata with their weight, which is what keeps recall estimates honest.

The draw is deterministic (fixed seed), so two machines with the same
source file draw the same sample.
"""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from itertools import combinations

import numpy as np

from .. import config, scheme
from . import store

PERIODS = ((2016, 2018), (2019, 2021), (2022, 2024), (2025, 2030))


def _period(year: int) -> str:
    for lo, hi in PERIODS:
        if lo <= year <= hi:
            return f"{lo}-{min(hi, 2026)}" if hi == 2030 else f"{lo}-{hi}"
    return "other"


def _length(wc: int) -> str:
    rules = config.settings()["response_rules"]
    if wc <= rules["short_max_words"]:
        return "short"
    if wc >= rules["detailed_min_words"]:
        return "detailed"
    return "moderate"


def latest_model_version(uds: sqlite3.Connection, method: str = "rules") -> str:
    """
    Latest finished classification run of `method` (default: the rules).
    The sample's rare-category stratum and the pre-filled tuning labels
    always come from the RULES, never from an AI or ML run, so adding a
    new method can't change the sample or what annotators see.
    """
    r = uds.execute("SELECT model_version FROM pipeline_run WHERE stage='classify' "
                    "AND method=? AND finished_at IS NOT NULL ORDER BY run_id DESC LIMIT 1",
                    (method,)).fetchone()
    if not r:
        raise RuntimeError("No classification run found. Run scripts/run_classify.py first.")
    return r[0]


def population(uds: sqlite3.Connection, rare_themes: list[str]) -> list[dict]:
    """Analyzable responses with their stratum."""
    version = latest_model_version(uds)
    rare = {r[0] for r in uds.execute(
        f"""SELECT DISTINCT response_id FROM response_theme
             WHERE model_version=? AND presence IN ('explicit','implicit')
               AND theme_code IN ({','.join('?' * len(rare_themes))})""",
        (version, *rare_themes))}
    out = []
    for r in uds.execute(
        """SELECT response_id, respondent_id, question_id, survey_year, word_count
             FROM response WHERE is_analyzable=1 ORDER BY response_id"""
    ):
        stratum = "rare" if r[0] in rare else f"{_period(r[3])}|{_length(r[4])}"
        out.append({"respondent_id": r[1], "question_id": r[2], "stratum": stratum})
    return out


def _allocate(n: int, sizes: dict[str, int]) -> dict[str, int]:
    """Split n across strata in proportion to size (largest remainder), capped."""
    total = sum(sizes.values())
    if total == 0 or n == 0:
        return {k: 0 for k in sizes}
    raw = {k: n * v / total for k, v in sizes.items()}
    alloc = {k: min(int(raw[k]), sizes[k]) for k in sizes}
    # hand out the remainder by largest fractional part, then to any spare room
    for k in sorted(sizes, key=lambda k: raw[k] - int(raw[k]), reverse=True):
        if sum(alloc.values()) >= n:
            break
        if alloc[k] < sizes[k]:
            alloc[k] += 1
    for k in sorted(sizes, key=lambda k: sizes[k] - alloc[k], reverse=True):
        while sum(alloc.values()) < n and alloc[k] < sizes[k]:
            alloc[k] += 1
    return alloc


def _assign(set_name: str, n: int, people: list[str], cfg: dict,
            rng: np.random.Generator) -> list[tuple[str, ...]]:
    """
    Who labels each of the n items (already in random order).

    calibration  everyone
    test         first `test_overlap` items: a PAIR each, cycling through
                 every possible pair (in shuffled order) so each person is
                 compared with every other person; the rest: one person
                 each, round-robin
    tuning       one person each, round-robin
    Round-robin starts at a different person per set so totals even out.
    """
    if set_name == "calibration":
        return [tuple(people)] * n
    out: list[tuple[str, ...]] = []
    solo_n = n
    if set_name == "test":
        pairs = list(combinations(people, 2))
        pairs = [pairs[i] for i in rng.permutation(len(pairs))]
        k = min(cfg["test_overlap"], n)
        out += [pairs[i % len(pairs)] for i in range(k)]
        solo_n = n - k
    start = {"test": 0, "tuning": len(people) // 2}.get(set_name, 0)
    out += [(people[(start + i) % len(people)],) for i in range(solo_n)]
    return out


def draw(uds: sqlite3.Connection, review: sqlite3.Connection, force: bool = False) -> dict:
    """Draw and store the sample. Refuses to redraw once anyone has labeled."""
    cfg = config.settings()["review"]["sample"]
    n_labels = review.execute("SELECT COUNT(*) FROM reference_label").fetchone()[0]
    n_items = review.execute("SELECT COUNT(*) FROM reference_item").fetchone()[0]
    if n_items and not force:
        return {"status": "exists", "items": n_items}
    if n_labels:
        raise RuntimeError(
            f"{n_labels} labels already exist; the sample can't be redrawn without "
            "discarding human work. Delete data/review/review.db deliberately if "
            "you really mean to start over.")

    rng = np.random.default_rng(int(cfg["seed"]))
    pop = population(uds, cfg["rare_themes"])
    by_stratum: dict[str, list[dict]] = defaultdict(list)
    for p in pop:
        by_stratum[p["stratum"]].append(p)
    for k in by_stratum:                      # shuffle each stratum once
        idx = rng.permutation(len(by_stratum[k]))
        by_stratum[k] = [by_stratum[k][i] for i in idx]
    N = {k: len(v) for k, v in by_stratum.items()}
    taken = {k: 0 for k in by_stratum}

    people = list(store.annotators())
    plan = [
        ("calibration", cfg["calibration"]),
        ("test", cfg["test_overlap"] + cfg["test_solo"]),
        ("tuning", cfg["tuning"]),
    ]
    rows, assignments, seq = [], [], 0
    for set_name, n in plan:
        avail = {k: N[k] - taken[k] for k in N}
        n_rare = min(round(n * cfg["rare_share"]), avail.get("rare", 0))
        base = {k: v for k, v in avail.items() if k != "rare"}
        alloc = _allocate(n - n_rare, base)
        alloc["rare"] = n_rare
        picked = []
        for k, m in alloc.items():
            chosen = by_stratum[k][taken[k]: taken[k] + m]
            taken[k] += m
            w = N[k] / m if m else 0.0
            picked += [dict(p, weight=w) for p in chosen]
        order = rng.permutation(len(picked))
        picked = [picked[i] for i in order]

        assign = _assign(set_name, len(picked), people, cfg, rng)
        mode = "prefilled" if set_name == "tuning" else "blind"
        for p, who in zip(picked, assign):
            rows.append((p["respondent_id"], p["question_id"], set_name,
                         p["stratum"], p["weight"], len(who), mode, seq))
            assignments += [(p["respondent_id"], p["question_id"], a) for a in who]
            seq += 1

    review.execute("DELETE FROM reference_assignment")
    review.execute("DELETE FROM reference_item")
    review.executemany(
        """INSERT INTO reference_item (respondent_id, question_id, set_name,
               stratum, weight, n_raters, mode, seq) VALUES (?,?,?,?,?,?,?,?)""",
        rows)
    review.executemany(
        "INSERT INTO reference_assignment (respondent_id, question_id, annotator) "
        "VALUES (?,?,?)", assignments)
    sch = scheme.status()
    meta = {"seed": cfg["seed"], "drawn_at": store.now_iso(),
            "population": len(pop), "scheme_version": sch.version,
            "scheme_status": sch.status, "sizes": json.dumps(dict(plan)),
            "rules_model_version": latest_model_version(uds),
            "annotators": json.dumps(people)}
    review.executemany("INSERT OR REPLACE INTO sample_meta (key, value) VALUES (?,?)",
                       [(k, str(v)) for k, v in meta.items()])
    review.commit()
    per_person = {a: sum(1 for x in assignments if x[2] == a) for a in people}
    return {"status": "drawn", "items": len(rows), "population": len(pop),
            "per_person": per_person,
            "by_set": {s: sum(1 for r in rows if r[2] == s) for s, _ in plan},
            "rare_items": sum(1 for r in rows if r[3] == "rare")}
