# Plan: RAG answering + sentiment & qualitative analysis

**Status:** proposal, not built. **Drafted:** 2026-11-15.
Covers Phase 4 (answering questions) and Phase 5 (chat interface), plus
upgrades to the Phase 3 analysis.

---

## 0. Decision needed before anything real runs: the Gemini free tier

The plan uses Gemini (or another free model hosted in the cloud) as the LLM
that writes answers. With RAG, the retrieved survey responses go **inside the
prompt**, so student responses covered by the confidentiality agreement would
leave the machine.

Under Google's Gemini API terms, **free ("unpaid") usage may be used to
improve Google's products, and human reviewers may read prompts and outputs.**
Google's own guidance is not to send confidential data to the free tier. The
paid tier does not use prompts for training. Other free hosted models
(OpenRouter free tier, Groq, etc.) have similar or vaguer terms.

**How the plan handles this:**

| Stage | What runs | What is sent to the cloud |
|---|---|---|
| Building and testing | Gemini free tier | **Synthetic or paraphrased responses only**, plus question text. No real responses. |
| Real responses, before approval | Local model via Ollama, or template answers (no LLM) | Nothing |
| Real responses, after **written UDS approval** | Gemini paid tier / Vertex AI, or a university-licensed agreement | ~10–20 retrieved responses per question, with personal details removed |

The code is written so this is **one line in `config/settings.yaml`**
(`llm.provider: gemini | ollama | none`). Nothing else changes.

> Action for you: ask UDS whether Northeastern already has a Google Workspace /
> Vertex AI data agreement. If so, that is likely the quickest approved route.

---

## 1. RAG architecture

### Why plain RAG is not enough here
Ordinary RAG retrieves ~10 text chunks and lets the model answer from them.
That fails for questions like "What % mentioned co-op?". The model would be
guessing a percentage of 23,286 responses from the 10 it saw. So this is
**hybrid RAG**: the database supplies the numbers, retrieval supplies the
evidence, and the LLM only writes the answer.

```
question
   │
   ▼
[1 Router] ── what's being asked, which fields, which years
   │
   ▼
[2 Availability guard] ── field missing? stop and say so
   │
   ├──► [3 SQL analytics] ──► stats packet (exact counts, %, n, caveats)
   │
   ├──► [4 Retriever] ─────► evidence packet (relevant responses with IDs)
   │
   └──► [5 Knowledge docs] ► methodology notes (data dictionary, field notes)
                │
                ▼
        [6 LLM writes the answer from the packets only]
                │
                ▼
        [7 Checker] ── every number must appear in the stats packet,
                       every quote must match a real response ID
                │
                ▼
             answer + numbers + quotes + caveats
```

### What gets retrieved ("the documents")
Two collections:

1. **Survey responses** (the main corpus), 23,218 analyzable responses.
   - **One response = one chunk.** The longest is 344 words, so nothing needs
     splitting.
   - Each chunk carries its labels as metadata: year, college, level, gender,
     stance, sentiment, themes, `is_detailed`, `text_hash`.
2. **Project knowledge docs:** `docs/01`, `docs/02`, the field notes in
   `config/settings.yaml`, and theme definitions from `config/taxonomy.yaml`.
   - Split by heading.
   - Lets the bot answer "why is 2017 excluded?" or "what counts as
     networking?" from our own documentation.

### Retrieval design
| Choice | Decision | Why |
|---|---|---|
| Embedding model | **Local** `BAAI/bge-small-en-v1.5` (or `all-MiniLM-L6-v2`) via `sentence-transformers` | Embedding all 23k responses with a cloud API would send the entire corpus out. Run locally, only the handful retrieved per question ever could. |
| Vector store | NumPy matrix + ID list in `data/processed/`, or `sqlite-vec` inside `uds.db` | 17,923 distinct texts × 384 dimensions ≈ 27 MB. Brute-force search takes milliseconds; a vector DB server would be overkill. Already covered by `.gitignore`. |
| Keyword search | SQLite **FTS5** (built in) with BM25 | Catches exact terms ("Khoury", "D'Amore-McKim") that embeddings blur. |
| Combining | Reciprocal rank fusion of vector + keyword results | Standard, simple, no tuning. |
| Filters | Applied in SQL **before** ranking (year, college, level, theme, stance) | "Grad students 2023+" must hold exactly, not approximately. |
| Duplicates | Collapse by `text_hash`; show "×412 respondents" instead of 412 copies of "Co-op" | Keeps the LLM's context useful. |
| Quote quality | Prefer `is_detailed` responses; use MMR to spread quotes across viewpoints | Avoids five near-identical quotes. |
| Re-ranking (optional) | Local cross-encoder `bge-reranker-base` on the top 50 | Worth adding only if evaluation shows weak top results. |
| Privacy scrub | Regex pass removing names, emails, phone numbers and employer names before anything leaves the machine | Minimizes what's sent, even after approval. |

### Prompt contract for the LLM
- It receives: the question, the stats packet, numbered quotes `[R1234]` and
  the caveats.
- Rules: use only the numbers provided; cite a quote ID for every claim about
  what respondents said; say "the data doesn't show this" rather than guess;
  state the caveats.
- **The checker (step 7)** pulls every number out of the answer and compares
  it with the stats packet. If one doesn't match, the answer is regenerated
  once, then falls back to the template answer. This is the safety net that
  makes "the model never produces a statistic" enforceable, not just a hope.
- Free-tier rate limits: cache answers per (question, filters, data version),
  and keep prompts small (~15 quotes).

### New code
```
src/uds/analytics/guard.py      availability checks + default year exclusions
src/uds/analytics/queries.py    theme_share, stance_breakdown, crosstab, trend
src/uds/rag/embed.py            build/refresh the embedding index (local)
src/uds/rag/retrieve.py         hybrid search + filters + dedup + MMR
src/uds/rag/knowledge.py        index the project docs
src/uds/llm/provider.py         gemini | ollama | none, chosen by config
src/uds/llm/compose.py          prompt building, answer checking, fallback
src/uds/router.py               question → structured plan
scripts/run_index.py            builds the indexes after run_build/run_classify
app/streamlit_app.py            Phase 5 chat UI (local)
```
New dependencies: `sentence-transformers`, `numpy`, `google-genai`,
optionally `ollama` and `streamlit`.

### How we'll know RAG works
A file of about 40 test questions with expected outcomes, run as a script:
- **Number accuracy:** must be 100%. Every number in an answer matches SQL.
- **Citation accuracy:** each cited quote exists and supports the claim
  (checked by hand on a sample).
- **Retrieval quality:** for theme questions, the share of top-10 retrieved
  responses actually labeled with that theme.
- **Refusals:** citizenship and campus 2016–2022 must be refused with the
  reason, every time.

---

## 2. Sentiment and qualitative analysis plan

Today's labels come from keyword rules: auditable and private, but likely to
miss implicit mentions, and their accuracy has never been measured. Build in
this order: **measure, improve, then extend.**

### Step 1: Measure what we have (do first)
- Hand-label a **stratified sample of ~400 responses**, spread across years,
  colleges and answer length, for stance, themes and sentiment. Two people
  label the same 100 so we can measure how often they agree.
- Report per-theme **precision and recall**, stance accuracy, and agreement
  between labelers (Cohen's kappa).
- **Why first:** every later upgrade needs this sample to prove it's better.
  "73% see an advantage" also becomes defensible ("labels are 91% accurate on
  a hand-checked sample").
- The labeled sample stays in `data/` and is never committed.

### Step 2: Better sentiment
| Upgrade | How | Runs where |
|---|---|---|
| **Aspect-based sentiment** (sentiment *about each theme*: positive on co-op, negative on cost) | For each theme the response mentions, score the sentence containing the evidence span with a local sentiment model (e.g. `cardiffnlp/twitter-roberta-base-sentiment-latest`) | Local |
| Model-based overall sentiment | The same local model alongside the rules; disagreements go to review | Local |
| LLM sentiment for hard cases | Gemini only for low-confidence or mixed responses | **After approval** |
| Both definitions kept | Keep "judgment" vs "tone" until UDS decides (open question 1) | n/a |

Aspect-based sentiment answers the questions UDS actually cares about, such as
"people who mention cost: how do they feel?", which overall sentiment can't.

### Step 3: Find themes we don't have yet
- **Topic discovery** with BERTopic: cluster the local embeddings and name the
  clusters by their most distinctive words.
- Run it over all years and **per year**, to spot emerging topics (remote
  work, AI, etc.).
- A person reviews the clusters. Good ones become new themes in
  `config/taxonomy.yaml`; the rules stay the system of record.
- Also break down the **"no advantage" reasons** (cost, location, "every
  school has internships", "depends on the person"): the 12.3% "no" group
  has never been looked at closely.

### Step 4: Better theme recall
- Train a small local classifier (logistic regression on embeddings) per
  theme, using the Step 1 sample plus rule labels.
- It catches implicit mentions ("I already had two years at a real company
  when I graduated" → co-op/work experience).
- Its labels are stored with `method='model'` beside the rule labels, never
  replacing them, using the existing `model_version` design.

### Step 5: Comparative and trend analysis (feeds the SQL analytics layer)
- Cohort comparisons with **confidence intervals and significance tests**
  (two-proportion z-test / chi-square), so the bot can say whether a
  difference is real.
- **Minimum group size of 30:** smaller groups aren't reported. They're
  statistically unstable, and tiny groups could identify individuals.
- Year-by-year trends for each theme and stance, with notable changes flagged.
- Theme **co-occurrence** (e.g. co-op + networking) to describe how people
  link advantages.

### Step 6: Summaries and representative quotes
- Per theme: pick quotes closest to the cluster center plus diverse ones
  (MMR), from detailed responses only.
- Per theme: an LLM-written summary of the retrieved quotes. Gemini after
  approval; local model or quotes-only before.
- These pre-computed summaries make common questions fast and cut LLM calls.

---

## 3. Order of work

| # | Work | Needs approval? |
|---|---|---|
| 1 | Commit `run_export.py` + `.gitignore` change | No |
| 2 | Availability guard + SQL analytics layer + tests | No |
| 3 | Local embedding index + hybrid retriever | No |
| 4 | Hand-labeled validation sample (qualitative Step 1) | No (all local) |
| 5 | LLM provider layer + composer + checker, tested with **synthetic data** on the Gemini free tier | No |
| 6 | Router + end-to-end answers on real data with Ollama or templates | No |
| 7 | Aspect sentiment, topic discovery, theme recall model (qualitative Steps 2–4) | No (local) |
| 8 | Significance tests, trends, quote selection (qualitative Steps 5–6) | No |
| 9 | Streamlit chat UI | No |
| 10 | Switch to Gemini (paid / Vertex) on real data | **Yes: written UDS approval** |

Everything except step 10 can be built and demoed without sending a single
real response to the cloud.

---

## 4. Open questions this adds for UDS
- Approval to send retrieved responses to an external LLM, and which provider
  or agreement is acceptable. Does Northeastern have Google Workspace /
  Vertex AI terms?
- Can a student or analyst spend a few hours hand-labeling the 400-response
  validation sample, or should UDS staff do it?
- Minimum reportable group size: is 30 acceptable, or does UDS have a policy?
