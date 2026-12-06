# 09 — Quote retrieval (RAG) guide

Phase 5. How the system finds real answers to quote for a question, how it
decides it has **no** good answer to quote, and how well it does on a test
set. Code: `src/uds/rag/`. Settings: `rag:` in `config/settings.yaml`.

Retrieval only picks quotes. Counts and percentages always come from the
analytics (`docs/08_analytics_guide.md`); a quote illustrates, it never
counts.

---

## 1. What it does, in order

`retrieve(conn, question, filters=..., years=..., k=10)`:

1. **Guard first.** Filters and years go through the same availability guard
   and scope as the analytics (`queries.scope`). Citizenship is refused;
   UG vs Grad drops 2016–17; a group filter returns exactly the answers the
   analytics would count. Quotes can't come from a scope the numbers can't.
2. **Two searches inside that scope.**
   - **Meaning** — the local embedding model from Phase 4
     (`all-MiniLM-L6-v2`, cached vectors in `data/vectors/`). Finds
     "the career website was useless" for "career services".
   - **Keywords** — SQLite FTS5 with BM25 ranking, a table inside `uds.db`
     (`response_fts`). Finds exact names the meaning model blurs: NUworks,
     Khoury, Toronto, COVID. Request words ("show me quotes about") and the
     survey's own wording are dropped first.
3. **Fusion.** Reciprocal rank fusion (k = 60): each answer scores
   1/(60 + rank) in each list, summed. No weights to tune.
4. **Identical answers collapse** to one quote with a count
   (`n_same_text`), so "Co-op" written 400 times shows once.
5. **Relevance floor.** A quote must have meaning-similarity ≥ 0.55, **or**
   match keywords *and* have similarity ≥ 0.40. A keyword match only counts
   if the answer holds ≥ 40% of the question's word weight, where rare words
   weigh more (IDF). So "parking on campus" is not satisfied by any answer
   that merely says "campus". If nothing passes, the result is
   **`insufficient_evidence`** with a reason, not weak quotes.
6. **Spread.** At most 2 quotes per survey year (relaxed if too few years),
   so quotes aren't all from one cohort.
7. **Scrub.** Quote text goes through the same personal-details scrub as the
   exports; flagged quotes carry `pii_flag` and a caveat.

Result: a `Retrieval` with `status` (`ok`, `insufficient_evidence`,
`unavailable`, `empty`), `quotes` (rank, response_id, year, similarity,
keyword_match, n_same_text, college, level, program group, text), `reason`,
`caveats` and the `config` used.

### Category quotes

`quotes_for_theme(conn, "disadvantage_mentioned", sentiment=None, filters=..., question=...)`
skips search and uses the **Gemini v3 labels**: only answers labelled with
that category that have an evidence phrase, 6–120 words, ranked by closeness
to the category definition (plus the question), deduplicated and spread
across years. `sentiment="negative"` uses the per-category sentiment, e.g.
negative comments about academics.

**Use this for opinion questions** (criticism, "no advantage", unsure,
"why do graduate students see less advantage"). See §3 for why.

### Reference documents (hook only)

`documents.search_documents(question)` searches files in
`data/reference_docs/` (git-ignored): `.md` and `.txt` always, `.pdf` with
`pypdf` installed, `.docx` with `python-docx` installed; anything else is
listed as skipped. Files are split into 200-word chunks with 40 words of
overlap, embedded with the same local model and cached by content hash.
**No documents exist yet, so nothing is indexed.** Tested on a temporary
file only.

---

## 2. No vector database, on purpose

| Need | What we use | Why not a vector DB (ChromaDB etc.) |
|---|---|---|
| Vectors | Phase 4 cache: one NumPy file, ~18k distinct texts × 384 numbers | Fits in memory; comparing a question with every answer takes milliseconds. |
| Metadata filters | The analytics scope (SQL + guard) | A vector DB would keep a *second copy* of the filters that could drift from the analytics. Here they are literally the same code. |
| Keyword search | SQLite FTS5, inside `uds.db` | Built into SQLite; no new service. |
| Privacy | Everything on this computer | One less store of sensitive data to secure and delete. |

`docs/04` originally planned ChromaDB; this supersedes it (see the decisions
log there).

---

## 3. How well it works

Test set: `config/rag_eval.yaml`, 31 questions. The right answers are found by
rules (labels, groups, text patterns), never by reading answers, so the set
contains no response text and anyone can re-run it:

- 12 category questions (relevant = the Gemini labels say so),
- 11 named topics (NUworks, COVID, Toronto, Boston, Khoury, clinical,
  interviews, cost, regional campuses, visas, Ivy League; relevant = text
  pattern),
- 3 "why" questions within a group (graduate, undergraduate co-op, law),
- 5 off-topic questions almost nobody mentions (dining, parking, sports,
  housing, weather), where the right result is "insufficient evidence".

Metrics on the top 10: **recall@10** (relevant quotes ÷ min(10, number
relevant)), **MRR** (1 ÷ rank of the first relevant quote), P@10, false
refusals (said "insufficient" when there was evidence), and off-topic
handled correctly.

Run: `python scripts/run_rag_eval.py` (`--grid` tries 36 threshold
combinations per method). Results with the chosen settings, 2026-12-06:

| Method | recall@10 | MRR | P@10 | False refusals (of 26) | Off-topic correct (of 5) |
|---|---|---|---|---|---|
| Meaning only | 0.68 | 0.83 | 0.75 | 0 | 4 |
| Keywords only | 0.70 | 0.82 | 0.75 | 2 | 5 |
| **Hybrid (chosen)** | **0.76** | **0.86** | **0.79** | **0** | **4** |

Why hybrid: best recall and MRR, and it never refused a question that had
answers. Keywords-only handled all 5 off-topic questions but refused 2 real
ones; refusing a real topic is worse than one stray quote.

What the rare-word rule bought: before it, hybrid handled only 2 of 5
off-topic questions ("parking on campus" returned 10 quotes about the
campus) at recall 0.79. After: 4 of 5 at recall 0.76.

Where each method wins:
- **Keywords** rescue names: Khoury (meaning 0.3 → hybrid 1.0), tuition cost
  (0.3 → 0.9), NUworks (0.7 → 0.9).
- **Meaning** rescues paraphrase: "people who say there is no advantage"
  (keywords 0.0 → hybrid 0.9), Toronto (keywords 0.6, meaning 1.0).

**Opinion questions are the weak spot for search** — criticism 0.1, unsure
0.2, negative comments on academics 0.0, why-grad 0.4, why-law 0.2. Search
finds the *topic*, not the *judgment*. The same questions through
`quotes_for_theme` returned 10 of 10 relevant quotes, from 5–7 years, in
every case. So the Phase 6 router should send category and opinion questions
to `quotes_for_theme`, and named topics to `retrieve`.

The review file `data/processed/reports/rag_eval_review.xlsx` (local only;
contains response text) has every question's top 10 with a
`relevant_by_rule` flag and an empty `your_judgement` column for a human
spot-check.

---

## 4. Limitations

- **The test set favors keyword search.** Named topics are judged relevant
  by text pattern, which is what keyword search matches. Hybrid still wins,
  but the margin over meaning search on those 11 questions is partly built
  in. A human spot-check of the review file is the fix.
- **Relevance by rule is approximate.** "toronto|canad" counts an answer
  that says "I moved to Canada" as about the Toronto campus. Category
  relevance inherits Gemini's label errors (see the method comparison in
  Phase 3).
- **One off-topic miss.** "dorms and student housing" returns 3 quotes,
  1 of them not about housing.
- **Small test set.** 31 questions; differences of a few hundredths
  between configurations are noise. The choice rests on the large gaps.
- **Thresholds are model-specific.** If the embedding model changes, re-run
  `run_rag_eval.py --grid` and re-pick.
- **English only**, like the rest of the pipeline.
- **No reranker.** A cross-encoder reranker could lift precision but is
  another model to download and justify; the current numbers didn't need it.

---

## 5. Using it

```python
from uds import db
from uds.rag import retrieve as R

c = db.connect()
ctx = R.context(c)                       # load vectors once, reuse
r = R.retrieve(c, "What do people say about NUworks?", years=[2023, 2024, 2025, 2026], ctx=ctx)
r.status, r.caveats, r.quotes[["rank", "response_id", "survey_year", "similarity"]]

R.quotes_for_theme(c, "disadvantage_mentioned", filters={"level_group": "Graduate"}, ctx=ctx)
R.retrieve(c, "quotes from international students", filters={"citizenship": "International"}).status
# -> 'unavailable' (no citizenship field)
```

Quotes are response text: keep them in local files under `data/`, never in
commits, issues or chat.
