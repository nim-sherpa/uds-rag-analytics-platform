"""
Score every labeling method against the team's human labels.

The answer key ("gold" labels) comes from the BLIND TEST SET only:
  * an item labeled by one person: that person's label;
  * a shared item: for each field (stance, sentiment, categories), the
    value both people gave, or the adjudicated value where they differed.
    Disputes not yet adjudicated are left out of that field's score and
    counted as "pending".
Calibration items (practice) and the tuning set (which annotators saw
pre-filled with the rules' labels) are never used for scoring.

Each method is any model_version stored in uds.db: the rules, an AI run
(llm-*), the ML classifier (ml-*). Scores use the sampling weights, so they
estimate accuracy over all responses rather than over the oversampled
reference set. The human agreement (Fleiss' kappa) is reported alongside
as the realistic ceiling: no method can be expected to agree with people
more than people agree with each other.

Outputs a Markdown report with numbers only (no response text) and saves
each score set to review.db -> eval_run, so scores survive rebuilds.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .. import config, db
from ..review import store
from . import metrics

EVAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS eval_run (
    eval_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at     TEXT NOT NULL,
    set_name       TEXT NOT NULL,
    model_version  TEXT NOT NULL,
    method         TEXT NOT NULL,
    n_gold         INTEGER NOT NULL,
    scores         TEXT NOT NULL      -- JSON
);
"""


@dataclass
class Gold:
    respondent_id: str
    question_id: str
    response_id: int
    weight: float
    stance: str | None = None
    sentiment: str | None = None
    themes: set | None = None
    aspects: dict | None = None


@dataclass
class GoldSet:
    items: list[Gold] = field(default_factory=list)
    pending: dict = field(default_factory=lambda: {"stance": 0, "sentiment": 0, "themes": 0})
    unlabeled: int = 0
    agreement: dict = field(default_factory=dict)


def _agree(values: list):
    return values[0] if values and all(v == values[0] for v in values[1:]) else None


def gold_labels(uds: sqlite3.Connection, rev: sqlite3.Connection,
                set_name: str = "test") -> GoldSet:
    rid = {(a, b): c for a, b, c in uds.execute(
        "SELECT respondent_id, question_id, response_id FROM response")}
    out = GoldSet()
    items = [dict(r) for r in rev.execute(
        "SELECT * FROM reference_item WHERE set_name=? ORDER BY seq", (set_name,))]
    for it in items:
        key = (it["respondent_id"], it["question_id"])
        raters = [r[0] for r in rev.execute(
            "SELECT annotator FROM reference_assignment WHERE respondent_id=? AND question_id=?",
            key)]
        labs = [store.get_label(rev, *key, r) for r in raters]
        if any(l is None for l in labs) or key not in rid:
            out.unlabeled += 1
            continue
        adj = store.get_label(rev, *key, store.ADJUDICATED)
        g = Gold(*key, rid[key], it["weight"])
        for fld, get in (("stance", lambda l: l.stance),
                         ("sentiment", lambda l: l.sentiment),
                         ("themes", lambda l: frozenset(l.themes))):
            v = _agree([get(l) for l in labs])
            if v is None and adj is not None:
                v = get(adj)
            if v is None:
                out.pending[fld] += 1
            setattr(g, fld, set(v) if fld == "themes" and v is not None else v)
        if len(labs) == 1:
            g.aspects = dict(labs[0].aspects) or None
        else:
            g.aspects = _agree([json.dumps(l.aspects, sort_keys=True) for l in labs])
            g.aspects = json.loads(g.aspects) or None if g.aspects else None
        out.items.append(g)

    shared = store.shared_items(rev, set_name)
    if shared:
        order = lambda x: [x["labels"][r] for r in x["raters"]]  # noqa: E731
        out.agreement = {
            "n_shared": len(shared),
            "stance": metrics.fleiss_kappa([[l.stance for l in order(x)] for x in shared]),
            "sentiment": metrics.fleiss_kappa([[l.sentiment for l in order(x)] for x in shared]),
        }
    return out


def predictions(uds: sqlite3.Connection, version: str) -> dict[int, dict]:
    p: dict[int, dict] = {}
    for r in uds.execute("SELECT response_id, stance FROM response_stance WHERE model_version=?",
                         (version,)):
        p.setdefault(r[0], {})["stance"] = r[1]
    for r in uds.execute("SELECT response_id, sentiment FROM response_sentiment "
                         "WHERE model_version=?", (version,)):
        p.setdefault(r[0], {})["sentiment"] = r[1]
    for r in uds.execute("SELECT response_id, theme_code FROM response_theme WHERE model_version=? "
                         "AND presence IN ('explicit','implicit')", (version,)):
        p.setdefault(r[0], {}).setdefault("themes", set()).add(r[1])
    for r in uds.execute("SELECT response_id, theme_code, sentiment FROM response_aspect_sentiment "
                         "WHERE model_version=?", (version,)):
        p.setdefault(r[0], {}).setdefault("aspects", {})[r[1]] = r[2]
    return p


def score(gold: GoldSet, pred: dict[int, dict]) -> dict:
    codes = [t["code"] for t in config.taxonomy()["themes"]]
    out: dict = {"coverage": sum(1 for g in gold.items if g.response_id in pred) / len(gold.items)
                 if gold.items else 0.0}
    for fld, labels in (("stance", list(store.STANCES) + ["no_response"]),
                        ("sentiment", list(store.SENTIMENTS))):
        gs = [g for g in gold.items if getattr(g, fld) is not None]
        t = [getattr(g, fld) for g in gs]
        p = [pred.get(g.response_id, {}).get(fld, "(none)") for g in gs]
        w = [g.weight for g in gs]
        rep = metrics.classification_report(t, p, labels, w)
        rep["unweighted_accuracy"] = metrics.percent_agreement(t, p)
        rep["confusion"] = {"labels": labels,
                            "matrix": metrics.confusion_matrix(t, p, labels)}
        out[fld] = rep
    gs = [g for g in gold.items if g.themes is not None]
    out["themes"] = metrics.multilabel_report(
        [g.themes for g in gs], [pred.get(g.response_id, {}).get("themes", set()) for g in gs],
        codes, [g.weight for g in gs])
    # Per-category sentiment: only where the human and the method both
    # ticked the category and both gave a sentiment for it.
    pairs = [(g.aspects[c], pred[g.response_id]["aspects"][c], g.weight)
             for g in gold.items if g.aspects and g.response_id in pred
             for c in g.aspects if c in pred[g.response_id].get("aspects", {})]
    if pairs:
        out["aspects"] = metrics.classification_report(
            [a for a, _, _ in pairs], [b for _, b, _ in pairs],
            ["positive", "neutral", "negative"], [w for *_, w in pairs])
    return out


def available_versions(uds: sqlite3.Connection) -> list[tuple[str, str]]:
    """(model_version, method) for every finished classification run, newest per version."""
    seen, out = set(), []
    for v, m in uds.execute("SELECT model_version, method FROM pipeline_run WHERE stage='classify' "
                            "AND finished_at IS NOT NULL ORDER BY run_id DESC"):
        if v not in seen:
            seen.add(v)
            out.append((v, m))
    return out[::-1]


def evaluate(set_name: str = "test", versions: list[str] | None = None,
             save: bool = True) -> dict:
    uds, rev = db.connect(), store.connect()
    rev.executescript(EVAL_SCHEMA)
    gold = gold_labels(uds, rev, set_name)
    methods = [(v, m) for v, m in available_versions(uds) if not versions or v in versions]
    results = {}
    for v, m in methods:
        s = score(gold, predictions(uds, v)) if gold.items else {}
        results[v] = {"method": m, "scores": s}
        if save and gold.items:
            rev.execute("INSERT INTO eval_run (created_at, set_name, model_version, method, "
                        "n_gold, scores) VALUES (?,?,?,?,?,?)",
                        (store.now_iso(), set_name, v, m, len(gold.items), json.dumps(s)))
    rev.commit()
    return {"set": set_name, "gold": gold, "results": results}


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def _f(x) -> str:
    return "–" if x is None else f"{x:.2f}"


def render(ev: dict) -> str:
    gold: GoldSet = ev["gold"]
    codes = [(t["code"], t["label"]) for t in config.taxonomy()["themes"]]
    res = ev["results"]
    L = [f"# Method evaluation: {ev['set']} set", "",
         f"_Generated {date.today().isoformat()} by `python scripts/run_evaluate.py`. "
         "Numbers only; no response text._", "",
         "## Answer key", "",
         f"- Items with complete human labels: **{len(gold.items)}**"
         f" (not yet labeled: {gold.unlabeled})",
         f"- Disputes awaiting adjudication: stance {gold.pending['stance']}, "
         f"sentiment {gold.pending['sentiment']}, categories {gold.pending['themes']}"]
    if gold.agreement:
        a = gold.agreement
        L.append(f"- Human agreement on {a['n_shared']} shared items (Fleiss' κ): "
                 f"stance **{_f(a['stance'])}**, sentiment **{_f(a['sentiment'])}**. "
                 "This is the realistic ceiling for any method.")
    if not gold.items:
        L += ["", "No scored items yet: the team hasn't finished labeling the test set."]
        return "\n".join(L)
    L += ["", "Scores are weighted by the sampling weights, so they estimate accuracy over "
          "all responses. Macro-F1 treats every category equally (rare ones count as much "
          "as common ones).", "",
          "## Summary", "",
          "| Method | Coverage | Stance acc. | Stance macro-F1 | Sentiment acc. | "
          "Sentiment macro-F1 | Categories macro-F1 | Categories weighted-F1 | "
          "Category sentiment acc. |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for v, r in res.items():
        s = r["scores"]
        L.append(f"| `{v}` | {s['coverage']:.0%} | {_f(s['stance']['accuracy'])} | "
                 f"{_f(s['stance']['macro']['f1'])} | {_f(s['sentiment']['accuracy'])} | "
                 f"{_f(s['sentiment']['macro']['f1'])} | {_f(s['themes']['macro']['f1'])} | "
                 f"{_f(s['themes']['weighted']['f1'])} | "
                 f"{_f(s['aspects']['accuracy']) if 'aspects' in s else '–'} |")
    L += ["", "## Categories: F1 per method", "",
          "| Category | Human support | " + " | ".join(f"`{v}`" for v in res) + " |",
          "|---|---:|" + "---:|" * len(res)]
    first = next(iter(res.values()))["scores"]["themes"]["per_class"]
    for c, label in codes:
        L.append(f"| {label} | {first[c]['support']:.0f} | " +
                 " | ".join(_f(r['scores']['themes']['per_class'][c]['f1'])
                            for r in res.values()) + " |")
    L += ["", "_Support is the weighted number of responses the humans tagged with the "
          "category. Small support means a noisy F1._", "",
          "## Stance confusion matrices", ""]
    for v, r in res.items():
        cm = r["scores"]["stance"]["confusion"]
        L += [f"**`{v}`** (rows = human, columns = method)", "",
              "| | " + " | ".join(cm["labels"]) + " |",
              "|---|" + "---:|" * len(cm["labels"])]
        for lab, row in zip(cm["labels"], cm["matrix"]):
            L.append(f"| {lab} | " + " | ".join(map(str, row)) + " |")
        L.append("")
    return "\n".join(L)


def write_report(ev: dict) -> Path:
    import os
    out = Path(os.environ["UDS_REPORTS_DIR"]) if os.environ.get("UDS_REPORTS_DIR") \
        else config.resolve(config.settings()["paths"]["local_reports_dir"])
    out.mkdir(parents=True, exist_ok=True)
    p = out / f"evaluation_{ev['set']}.md"
    p.write_text(render(ev), encoding="utf-8")
    return p
