"""
AI (LLM) labeling of stance, categories, overall sentiment and per-category
sentiment.

How it works
  1. gate.check() decides whether this provider may see this data. Real
     responses never go to a cloud provider without written approval.
  2. Identical texts are labeled once (about 23% of responses repeat
     another word for word), and results are cached on disk keyed by
     (model version, text fingerprint). Re-running costs nothing, and
     rebuilding uds.db doesn't lose AI labels.
  3. Responses go to the model in batches with short local ids (r1, r2, ...).
     No respondent IDs or demographics are sent, only the text. For cloud
     providers, guardrails apply first (classification.llm.guardrails):
     responses the personal-details scan flagged are held back, and the rest
     are scrubbed of emails, phones, IDs, links and people's names (a local
     name model). Every request is recorded in a send log (IDs and counts
     only), and --dry-run writes what WOULD be sent to a local file instead.
  4. The model must answer in a fixed JSON shape (enforced by a schema).
     Every result is then checked in code: allowed values only, known
     categories only, and every quote must appear in the response.
     Unverifiable quotes are dropped and confidence is lowered.
  5. Labels are stored beside the rules' labels with method='llm' and a
     model_version that names provider, model and prompt version, so
     methods can be compared and never overwrite each other.
"""

from __future__ import annotations

import json
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from .. import config, db, normalize, pii
from ..llm import gate
from ..llm.providers import Provider, ProviderError, get_provider
from ..review import store

STANCES = ("yes", "no", "mixed", "unclear")
SENTIMENTS = ("positive", "neutral", "negative", "mixed")
ASPECTS = ("positive", "neutral", "negative")
STANCE_DEFS = {
    "yes": "they see an advantage",
    "no": "they see no advantage",
    "mixed": "an advantage stated together with a clear reservation or drawback",
    "unclear": "you cannot tell",
}
SCORE = {"positive": 1.0, "neutral": 0.0, "negative": -1.0, "mixed": 0.0}


# ---------------------------------------------------------------------------
# Prompt and schema
# ---------------------------------------------------------------------------

def themes() -> list[dict]:
    return config.taxonomy()["themes"]


def build_system_prompt(question_text: str, notes: list[str] | None = None) -> str:
    v = config.settings()["classification"]["llm"]["prompt_version"]
    template = (config.PROJECT_ROOT / "config" / "prompts" / f"label_v{v}.md").read_text()
    cats = "\n".join(f"   - {t['code']}: {t['label']}. "
                     f"{' '.join(str(t.get('definition', '')).split())}" for t in themes())
    stances = "\n".join(f"   - {k}: {d}" for k, d in STANCE_DEFS.items())
    note_text = ""
    if notes:
        note_text = "\nAgreed edge-case rules from the human reviewers:\n" + \
                    "\n".join(f"- {n}" for n in notes)
    return template.format(question=question_text, categories=cats,
                           stances=stances, notes=note_text)


def response_schema() -> dict:
    """JSON shape the model must return (works for both Ollama and Gemini)."""
    codes = [t["code"] for t in themes()]
    return {
        "type": "object",
        "properties": {"results": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "stance": {"type": "string", "enum": list(STANCES)},
                "sentiment": {"type": "string", "enum": list(SENTIMENTS)},
                "categories": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string", "enum": codes},
                        "quote": {"type": "string"},
                        "sentiment": {"type": "string", "enum": list(ASPECTS)},
                    },
                    "required": ["code", "quote", "sentiment"],
                }},
                "confidence": {"type": "number"},
            },
            "required": ["id", "stance", "sentiment", "categories", "confidence"],
        }}},
        "required": ["results"],
    }


def build_user_prompt(batch: list[tuple[str, str]]) -> str:
    lines = ["Label these responses. Return JSON matching the schema.", ""]
    for rid, text in batch:
        lines.append(f"[{rid}] {text}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Checking the model's output
# ---------------------------------------------------------------------------

@dataclass
class Result:
    stance: str
    sentiment: str
    categories: dict[str, dict] = field(default_factory=dict)   # code -> {quote, sentiment}
    confidence: float = 0.5
    unverified_quotes: int = 0

    def to_json(self) -> str:
        return json.dumps(self.__dict__, sort_keys=True)

    @staticmethod
    def from_json(s: str) -> "Result":
        return Result(**json.loads(s))


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", normalize.clean_text(s)).strip().lower()


def check_result(raw: dict, text: str, codes: set[str]) -> Result:
    """Validate one item from the model. Raises ValueError if unusable."""
    stance, sentiment = raw.get("stance"), raw.get("sentiment")
    if stance not in STANCES or sentiment not in SENTIMENTS:
        raise ValueError("stance/sentiment outside the allowed values")
    try:
        conf = min(1.0, max(0.0, float(raw.get("confidence", 0.5))))
    except (TypeError, ValueError):
        conf = 0.5
    cats: dict[str, dict] = {}
    bad_quotes = 0
    hay = _norm(text)
    for c in raw.get("categories") or []:
        code = c.get("code")
        if code not in codes:
            continue                                  # unknown category: ignore it
        quote = str(c.get("quote") or "").strip()
        asp = c.get("sentiment") if c.get("sentiment") in ASPECTS else None
        ok = bool(quote) and _norm(quote) in hay
        if not ok:
            bad_quotes += 1
        cats[code] = {"quote": quote if ok else None, "sentiment": asp}
    if bad_quotes:
        conf *= 0.8          # it claimed evidence we can't find in the text
    return Result(stance, sentiment, cats, round(conf, 3), bad_quotes)


def parse_batch(raw_json: str, texts: dict[str, str], codes: set[str]
                ) -> tuple[dict[str, Result], list[str]]:
    """Parse one batch reply. Returns (results by local id, problems)."""
    problems: list[str] = []
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError:
        return {}, ["reply was not valid JSON"]
    items = data.get("results") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return {}, ["reply had no 'results' list"]
    out: dict[str, Result] = {}
    for item in items:
        rid = str(item.get("id", "")).strip("[] ")
        if rid not in texts:
            problems.append(f"unknown id {rid!r}")
            continue
        try:
            out[rid] = check_result(item, texts[rid], codes)
        except ValueError as exc:
            problems.append(f"{rid}: {exc}")
    missing = set(texts) - set(out)
    if missing:
        problems.append(f"{len(missing)} response(s) missing from the reply")
    return out, problems


# ---------------------------------------------------------------------------
# Cache (survives rebuilds of uds.db)
# ---------------------------------------------------------------------------

def cache_path() -> Path:
    import os
    if os.environ.get("UDS_LLM_CACHE_PATH"):
        return Path(os.environ["UDS_LLM_CACHE_PATH"])
    p = config.resolve("data/cache/llm_cache.db")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _cache() -> sqlite3.Connection:
    path = cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path)
    c.execute("""CREATE TABLE IF NOT EXISTS llm_cache (
                   model_version TEXT NOT NULL, text_hash TEXT NOT NULL,
                   result TEXT NOT NULL, created_at TEXT NOT NULL,
                   PRIMARY KEY (model_version, text_hash))""")
    # Send log: one row per request to a model, written BEFORE the request.
    # IDs and counts only, never response text. Kept here (not in uds.db) so
    # it survives rebuilds of the analytical database.
    c.execute("""CREATE TABLE IF NOT EXISTS llm_send_log (
                   log_id INTEGER PRIMARY KEY AUTOINCREMENT,
                   sent_at TEXT NOT NULL, run_id INTEGER, provider TEXT NOT NULL,
                   model TEXT NOT NULL, location TEXT NOT NULL, model_version TEXT NOT NULL,
                   gate_reason TEXT, question_id TEXT, n_texts INTEGER NOT NULL,
                   n_responses INTEGER NOT NULL, response_ids TEXT NOT NULL,
                   names_redacted INTEGER NOT NULL, patterns_redacted INTEGER NOT NULL)""")
    return c


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def model_version_for(provider: Provider) -> str:
    return _version(provider.name, provider.model)


def _version(provider_name: str, model: str) -> str:
    v = config.settings()["classification"]["llm"]["prompt_version"]
    model = re.sub(r"[^A-Za-z0-9.]+", "_", model)
    return f"llm-{provider_name}-{model}-p{v}"


def guardrails() -> dict:
    """Protections applied before text goes to a CLOUD provider (settings, with safe defaults)."""
    g = config.settings()["classification"]["llm"].get("guardrails") or {}
    return {
        "redact_names": bool(g.get("redact_names", True)),
        "name_model": g.get("name_model", "en_core_web_sm"),
        "keep_terms": tuple(g.get("keep_terms") or ()),
        "hold_back_flagged": bool(g.get("hold_back_flagged", True)),
    }


def _flagged_ids(uds: sqlite3.Connection) -> set[int]:
    """Responses the build-time personal-details scan flagged (any type)."""
    return {r[0] for r in uds.execute("SELECT DISTINCT response_id FROM pii_flag")}


def _targets(uds: sqlite3.Connection, scope: str, limit: int | None) -> list[sqlite3.Row]:
    base = ("SELECT r.response_id, r.respondent_id, r.question_id, r.clean_text, "
            "r.text_hash, r.word_count FROM response r WHERE r.is_analyzable=1")
    if scope == "all":
        rows = uds.execute(base + " ORDER BY r.response_id").fetchall()
    elif scope == "reference":
        rev = store.connect()
        keys = {(a, b) for a, b in rev.execute(
            "SELECT respondent_id, question_id FROM reference_item")}
        rows = [r for r in uds.execute(base + " ORDER BY r.response_id")
                if (r["respondent_id"], r["question_id"]) in keys]
        if not rows:
            raise RuntimeError("No reference sample found. Run scripts/run_sample.py first.")
    else:
        raise ValueError("scope must be 'reference' or 'all'")
    rows = rows[:limit] if limit else rows
    # A few analyzable one-word answers (e.g. a missing-value token kept as a
    # real answer) have no stored text_hash; the cache needs one.
    out = []
    for r in rows:
        d = dict(r)
        if not d["text_hash"]:
            d["text_hash"] = normalize.text_hash(d["clean_text"] or "")
        out.append(d)
    return out


def _log_send(cache: sqlite3.Connection, **f) -> int:
    """Record one request BEFORE it is made: IDs and counts only, never text."""
    cur = cache.execute(
        """INSERT INTO llm_send_log (sent_at, run_id, provider, model, location,
               model_version, gate_reason, question_id, n_texts, n_responses,
               response_ids, names_redacted, patterns_redacted)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (db.now_iso(), f["run_id"], f["provider"], f["model"], f["location"],
         f["version"], f["gate"], f["qid"], f["n_texts"], len(f["response_ids"]),
         json.dumps(sorted(f["response_ids"])), f["names"], f["patterns"]))
    cache.commit()
    return cur.lastrowid


def send_log(limit: int | None = None) -> list[dict]:
    """The send log, newest first (for scripts/show_send_log.py)."""
    c = _cache()
    c.row_factory = sqlite3.Row
    sql = "SELECT * FROM llm_send_log ORDER BY log_id DESC"
    rows = c.execute(sql + (f" LIMIT {int(limit)}" if limit else "")).fetchall()
    return [dict(r) for r in rows]


def label(provider_name: str | None = None, scope: str = "reference",
          limit: int | None = None, verbose: bool = True, dry_run: bool = False) -> dict:
    """
    Label responses with the AI model and store the results.

    dry_run=True sends NOTHING: it writes the exact (scrubbed) text that would
    be sent to a local CSV under data/cache/dry_runs/ so it can be checked
    first, and reports whether the data-protection gate would allow a real run.
    """
    llm_cfg = config.settings()["classification"]["llm"]
    name = provider_name or llm_cfg["provider"]
    uds = db.connect()
    location = gate.provider_location(name)
    # Gate FIRST: a refusal must never depend on whether a key happens to exist.
    if dry_run:
        try:
            reason = gate.check(name, uds)
        except gate.DataProtectionError:
            reason = "a real run would be REFUSED by the data-protection gate"
        provider = None
        model = "fake-1" if name == "fake" else llm_cfg["providers"][name]["model"]
    else:
        reason = gate.check(name, uds)                    # raises if not allowed
        provider = get_provider(provider_name)
        model = provider.model
    version = _version(name, model)
    cloud = location == "cloud"
    guards = guardrails()
    if cloud and guards["redact_names"]:
        pii._name_model(guards["name_model"])            # fail closed if missing
    review_threshold = config.settings()["classification"]["review_threshold"]
    codes = {t["code"] for t in themes()}

    qtext = {r[0]: r[1] for r in uds.execute("SELECT question_id, question_text FROM question")}
    try:
        notes = [n["note"] for n in store.notes(store.connect())]
    except sqlite3.Error:
        notes = []

    rows = _targets(uds, scope, limit)
    cache = _cache()
    cached = {h: Result.from_json(r) for h, r in cache.execute(
        "SELECT text_hash, result FROM llm_cache WHERE model_version=?", (version,))}

    # Guardrail: responses the personal-details scan flagged are never sent to
    # a cloud provider. They keep their rules-based labels.
    held = set()
    if cloud and guards["hold_back_flagged"]:
        flagged = _flagged_ids(uds)
        held = {r["response_id"] for r in rows if r["response_id"] in flagged}

    # One model call per distinct text (per question).
    todo: dict[tuple[str, str], str] = {}
    ids_for: dict[tuple[str, str], list[int]] = {}
    for r in rows:
        if r["response_id"] in held:
            continue
        key = (r["question_id"], r["text_hash"])
        if r["text_hash"] not in cached:
            todo.setdefault(key, r["clean_text"])
            ids_for.setdefault(key, []).append(r["response_id"])

    # Guardrail: scrub every text before it may leave this machine.
    keys = list(todo)
    if cloud:
        scrubbed, _ = pii.scrub_for_cloud([todo[k] for k in keys], names=guards["redact_names"],
                                          model=guards["name_model"], keep=guards["keep_terms"])
    else:
        scrubbed = [todo[k] for k in keys]
    sent_text = dict(zip(keys, scrubbed))

    stats = {"model_version": version, "provider": name, "location": location,
             "gate": reason, "dry_run": dry_run, "responses": len(rows),
             "held_back": len(held), "distinct_texts_sent": 0,
             "from_cache": sum(1 for r in rows if r["text_hash"] in cached),
             "names_redacted": 0, "patterns_redacted": 0,
             "failed": 0, "unverified_quotes": 0, "batches": 0, "problems": []}

    bs = int(llm_cfg.get("batch_size", 10))
    batches = []        # (question_id, {local id: key})
    for qid in sorted({k[0] for k in keys}):
        q_keys = [k for k in keys if k[0] == qid]
        for i in range(0, len(q_keys), bs):
            batches.append((qid, {f"r{n + 1}": k for n, k in enumerate(q_keys[i:i + bs])}))
    for k in keys:
        if cloud:
            stats["patterns_redacted"] += sum(pii.scan(todo[k]).values())
            stats["names_redacted"] += sent_text[k].count(pii.PLACEHOLDERS["person_name"]) - \
                pii.scrub(todo[k]).count(pii.PLACEHOLDERS["person_name"])

    if dry_run:
        stats["preview_file"] = str(_write_preview(batches, sent_text, ids_for, version))
        stats["batches"] = len(batches)
        stats["would_send_texts"] = len(keys)
        uds.close()
        if verbose:
            print(f"DRY RUN, nothing sent. {len(keys)} distinct texts in {len(batches)} "
                  f"request(s) would go to {name} ({location}); {len(held)} flagged "
                  f"response(s) held back; {stats['names_redacted']} name(s) and "
                  f"{stats['patterns_redacted']} other detail(s) redacted.\n"
                  f"Gate: {reason}\nPreview (local, contains response text): "
                  f"{stats['preview_file']}")
        return stats

    run_id = db.start_run(uds, stage="classify", method="llm", model_version=version,
                          source_file=str(config.db_path()),
                          notes=f"AI labeling ({scope}); gate: {reason}")
    log = dict(run_id=run_id, provider=name, model=model, location=location,
               version=version, gate=reason)

    workers = max(1, int(llm_cfg.get("parallel_requests", 1)))
    total = len(batches)

    def submit(ex, qid, local, attempt):
        """Log the request (main thread), then send it on a worker thread."""
        send = {rid: sent_text[k] for rid, k in local.items()}
        resp_ids = [i for k in local.values() for i in ids_for[k]]
        _log_send(cache, qid=qid, n_texts=len(send), response_ids=resp_ids,
                  names=sum(s.count(pii.PLACEHOLDERS["person_name"]) for s in send.values())
                  if cloud else 0,
                  patterns=sum(sum(pii.scan(todo[k]).values()) for k in local.values())
                  if cloud else 0, **log)
        system = build_system_prompt(qtext.get(qid, ""), notes)
        fut = ex.submit(_call_and_parse, provider, system, send, codes)
        meta[fut] = (qid, local, attempt)
        return fut

    # attempt 0 = whole batch; 1 = the missing ones resent together; 2 = one at a time.
    queue = [(qid, local, 0) for qid, local in batches]
    meta, pending, aborted = {}, set(), None
    with ThreadPoolExecutor(max_workers=workers) as ex:
        while queue or pending:
            while queue and len(pending) < workers and not aborted:
                pending.add(submit(ex, *queue.pop(0)))
            if not pending:
                break
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for fut in done:
                pending.discard(fut)
                qid, local, attempt = meta.pop(fut)
                results, problems = fut.result()
                for res_id, k in local.items():
                    if res_id in results:
                        res = results[res_id]
                        cache.execute("INSERT OR REPLACE INTO llm_cache VALUES (?,?,?,?)",
                                      (version, k[1], res.to_json(), db.now_iso()))
                        cached[k[1]] = res
                        stats["distinct_texts_sent"] += 1
                cache.commit()
                missing = [r for r in local if r not in results]
                if problems:
                    stats["problems"] += problems[:5]
                    if verbose and missing:
                        print(f"  problem ({qid}, {len(missing)} missing): "
                              f"{'; '.join(problems[:3])}", flush=True)
                if any("HTTP 429" in p or "HTTP 403" in p or "HTTP 401" in p
                       for p in problems) and not results:
                    aborted = problems[0]       # quota/key problem: stop, don't burn requests
                if missing and attempt == 0 and not aborted:
                    queue.append((qid, {r: local[r] for r in missing}, 1))
                elif missing and attempt == 1 and not aborted:
                    queue.extend((qid, {r: local[r]}, 2) for r in missing)
                elif missing:
                    stats["failed"] += len(missing)
                if attempt == 0:
                    stats["batches"] += 1
                    if verbose:
                        print(f"  batch {stats['batches']}/{total}: "
                              f"{len(results)}/{len(local)} ok", flush=True)
    if aborted:
        stats["aborted"] = aborted
        if verbose:
            print(f"STOPPED EARLY: {aborted}. Results so far are cached; re-run to resume.")

    _store(uds, rows, cached, version, run_id, review_threshold, codes, stats)
    labeled = sum(1 for r in rows if r["text_hash"] in cached)
    db.finish_run(uds, run_id, n_rows_in=len(rows), n_rows_out=labeled)
    stats["labeled"] = labeled
    uds.close()
    if verbose:
        print(f"AI labeling done: {labeled}/{len(rows)} labeled with {version} "
              f"({stats['distinct_texts_sent']} new model results, "
              f"{stats['from_cache']} from cache, {stats['failed']} failed, "
              f"{stats['unverified_quotes']} unverifiable quotes dropped, "
              f"{stats['held_back']} flagged response(s) held back, "
              f"{stats['names_redacted']} name(s) redacted). "
              "Every request is in the send log: python scripts/show_send_log.py")
    return stats


def _write_preview(batches, sent_text, ids_for, version) -> Path:
    """Local CSV of exactly what a real run would send. Stays under data/ (git-ignored)."""
    import csv
    from datetime import datetime
    out = cache_path().parent / "dry_runs"
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"llm_dry_run_{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["request", "question_id", "local_id", "response_ids",
                    "model_version", "text_as_sent"])
        for n, (qid, local) in enumerate(batches, 1):
            for rid, k in local.items():
                w.writerow([n, qid, rid, " ".join(map(str, ids_for[k])), version, sent_text[k]])
    return path


def _call_and_parse(provider, system, send, codes):
    try:
        raw = provider.generate_json(system, build_user_prompt(list(send.items())),
                                     response_schema())
    except ProviderError as exc:
        return {}, [str(exc)]
    return parse_batch(raw, send, codes)


def _store(uds, rows, cached, version, run_id, threshold, codes, stats) -> None:
    ids = [r["response_id"] for r in rows]
    for table in ("response_stance", "response_sentiment", "response_theme",
                  "response_aspect_sentiment"):
        uds.executemany(f"DELETE FROM {table} WHERE model_version=? AND response_id=?",
                        [(version, i) for i in ids])
    stance_rows, sent_rows, theme_rows, aspect_rows = [], [], [], []
    for r in rows:
        res = cached.get(r["text_hash"])
        if res is None:
            continue
        rid = r["response_id"]
        review = 1 if res.confidence <= threshold else 0
        stats["unverified_quotes"] += res.unverified_quotes
        stance_rows.append((rid, res.stance, res.confidence, None, "llm", version, run_id, review))
        sent_rows.append((rid, res.sentiment, SCORE[res.sentiment], res.confidence, None,
                          "llm", version, run_id, review))
        for code in sorted(codes):
            c = res.categories.get(code)
            if c:
                theme_rows.append((rid, code, "explicit", res.confidence, c["quote"],
                                   "llm", version, run_id, review))
                if c.get("sentiment"):
                    aspect_rows.append((rid, code, c["sentiment"], "llm", version, run_id))
            else:
                theme_rows.append((rid, code, "not_mentioned", res.confidence, None,
                                   "llm", version, run_id, 0))
    uds.executemany("""INSERT INTO response_stance (response_id, stance, confidence, evidence,
                         method, model_version, run_id, needs_review) VALUES (?,?,?,?,?,?,?,?)""",
                    stance_rows)
    uds.executemany("""INSERT INTO response_sentiment (response_id, sentiment, score, confidence,
                         evidence, method, model_version, run_id, needs_review)
                       VALUES (?,?,?,?,?,?,?,?,?)""", sent_rows)
    uds.executemany("""INSERT INTO response_theme (response_id, theme_code, presence, confidence,
                         evidence, method, model_version, run_id, needs_review)
                       VALUES (?,?,?,?,?,?,?,?,?)""", theme_rows)
    uds.executemany("""INSERT INTO response_aspect_sentiment (response_id, theme_code, sentiment,
                         method, model_version, run_id) VALUES (?,?,?,?,?,?)""", aspect_rows)
    uds.commit()
