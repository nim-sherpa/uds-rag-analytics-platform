# Architecture & Build Plan: UDS Survey Analysis + RAG Platform

**Status:** Final (Phase 8, 2026-12-07). Drafted 2026-11-23 as the Phase 1
plan; §2 and §6 are kept as that plan, and **§0 below is how it was built**.
Replaces the build order in `docs/03_rag_and_qualitative_plan.md`.

---

## 0. As built (2026-12-07)

```
question ─► router (rules, config/assistant.yaml)
              │
              ▼
        availability guard ── no ──► "can't answer": why, what the data holds,
              │ yes                   who could help, closest questions
              ▼
        analytics (SQL over all answers: counts, 95% ranges, significance,
              │    groups under 30 hidden)
              ▼
        quotes (hybrid search: SQLite FTS5 + local embeddings, or by label)
              │
              ▼
        insight (Gemini through the data-protection gate, validated
              │    against the computed facts; else the template sentence)
              ▼
        answer: insight · 1–3 charts · 2–4 quotes · data note · follow-ups
              │
              ▼
        Ask Husky (Streamlit chat + Explore dashboard) · PDF · PowerPoint
```

| Stage | Built | Where | Guide |
|---|---|---|---|
| 1. Ingestion | Dataset configs (Excel/CSV), validation report, PII scan, stable IDs | `src/uds/ingest.py`, `config/datasets/` | README |
| 2–3. Labels | 14 approved categories, stance, judgment sentiment; rules, ML and Gemini compared against 200 team labels; Gemini v3 in use | `src/uds/classify/`, `src/uds/evaluation/` | `docs/06`, `docs/07`, `docs/12` |
| 4. Analytics + semantic | Guard, analysis functions, local embeddings, theme discovery | `src/uds/analytics/`, `src/uds/semantic/` | `docs/08` |
| 5. Quote retrieval | Hybrid search, no vector database, insufficient-evidence floor | `src/uds/rag/` | `docs/09` |
| 6. Assistant | Rule router, code-written answers, validated AI insight | `src/uds/assistant/` | `docs/10` |
| 7. Interface | Ask Husky chat, Explore dashboard, PDF/PowerPoint export | `src/uds/app/` | `docs/11` |
| 8. Test, evaluate, document | 411 tests incl. end-to-end on synthetic data; evaluation report; limitations; fresh-clone check | `tests/` | `docs/12`, `docs/13` |

**Changed from the plan:** no ChromaDB (FTS5 + NumPy vectors were enough);
no VADER or transformer sentiment (dropped 2026-11-30); Gemini instead of a
local Ollama model (approved 2026-12-05); the router is rules, not an AI
agent with tools; no FastAPI layer (not wanted, decided 2026-12-07), and
Streamlit calls the assistant directly; the 7-section app became one chat plus an Explore dashboard, with
labels reviewed in `app/labeling.py`.

> **Phase numbering.** From here on, phases follow the master prompt's
> numbering (1–8). The repo's earlier "Phase 1–3" work maps onto the new
> Phases 1–3 as shown in §2.

---

## 1. What we're working with

### Data (inspected, not assumed)
| Fact | Implication |
|---|---|
| One dataset: Post-Graduation Destination Survey, 2016–2026, **23,286 responses to one open-ended question** ("Do NU students have advantages over non-NU peers?") | The platform must be generic, but the only real evidence is about *perceived advantages*. |
| **No category or sentiment labels in the source.** The statement of work mentions a UDS classification script; it was never delivered. | Every label is project-generated and must be marked as such (`field_registry.is_derived`). |
| Metadata: year, college, major, degree, program, gender, race, student level; campus (2023–26 only) and age (4 years only). **No citizenship.** | The availability guard is mandatory, not optional. |
| IDs are "Dummy IDs": de-identified at the respondent level. **Free text may still contain names or employers.** | Add a PII scan (Phase 2) and scrub text before any external LLM call. |
| Responses are short (median ≈ 11 words; 24% are ≤ 3 words). | One response = one chunk for retrieval; aspect sentiment is limited; short answers are reported separately. |

**Important mismatch:** the master prompt's example questions ("academic
advising", "campus facilities", "student services") **are not covered by this
survey question.** The assistant must answer those with *"this dataset
doesn't contain evidence on advising"*, never with loosely related quotes.
These questions become **refusal tests** in the evaluation set. They only
become answerable if UDS supplies a survey that asks about them.

### Environment
- Apple M4, 16 GB RAM, ~38 GB free disk, Python 3.13.5.
- Already installed: pandas, numpy, plotly, pytest, streamlit.
- **Enough** to run small embedding and sentiment models and a 3–8B local LLM
  (Ollama). **Not enough** to train large models; we won't need to.
- Recommend a project virtual environment (`.venv/`, already in
  `.gitignore`). Some ML packages (UMAP/HDBSCAN for BERTopic) lag behind new
  Python versions, so if 3.13 causes install failures we'll pin Python 3.12
  in the venv.

---

## 2. Requirements vs what's built (gap analysis)

✅ done · 🟡 partly done · ⬜ not started

| Master-prompt requirement | Status | What exists | What's missing |
|---|---|---|---|
| **Stage 1. Ingestion & preprocessing** | 🟡 | Excel ingest, normalization maps, `Not Available` placeholder for missing values, duplicate/blank/non-answer flags, raw text preserved, field coverage, 60 tests | CSV input; **configurable column mapping** (source column names are hard-coded in `ingest.py`); upload validation report; generated stable IDs when the source has none; PII scan; multiple datasets side by side |
| **Stage 2. Coding scheme & classification** | 🟡 | 14-category taxonomy in YAML with definitions, include (`explicit`/`implicit`) and exclude patterns, paraphrased examples; 4-valued presence; confidence; needs-review flag; evidence span | Scheme **version + approval status** (currently implicitly treated as final; must be *draft* until UDS approves); multi-label marked as a *pending methodology decision*; human correction workflow; an ML classifier to compare with the rules |
| **Stage 3. Sentiment** | 🟡 | Rule lexicon with two documented definitions ("judgment" vs "tone"), confidence | VADER baseline, transformer model, LLM method, **comparison against a human reference set**, aspect-based sentiment, review status |
| **Stage 4. Quantitative/EDA** | 🟡 | Data model; verified SQL recipes in `docs/02` §6; readiness report | Reusable analytics functions with filters, explicit denominators, cohort exclusions, confidence intervals, minimum group size; charts |
| **Stage 5. Semantic analysis & theme discovery** | ⬜ | (none) | Embeddings, similar-response search, clustering/BERTopic, emerging themes stored **separately** from approved categories |
| **Stage 6. RAG** | ⬜ | Design in `docs/03` | Vector DB, hybrid search, reranking, metadata filters, grounded answers with quote IDs, "not enough evidence" behavior, retrieval evaluation |
| **Stage 7. Conversational assistant** | ⬜ | (none) | Tool-routing agent, follow-ups, clarifying questions, fact vs interpretation labeling |
| **Stage 8. Human-in-the-loop validation** | ⬜ | Schema has `method='human'`, `reviewed_by`, `needs_review` | Reference-set tooling, metrics (P/R/F1, confusion matrices, macro/weighted, Cohen's κ), review queue, audit log, "human-verified" vs "model" labels |
| **Stage 9. Frontend** | ⬜ | (none) | 7 sections: dashboard, data management, classification & sentiment, analytics, assistant, review, export |
| **Export** | 🟡 | `scripts/run_export.py` (uncommitted, never run) | Export from the UI; analytical summaries; quote packs |
| **Governance** | 🟡 | Data folder blocked from git by default, raw file opened read-only, LLM off, `.env` ignored | PII scrub, no raw text in logs, API keys via env vars, provider gate requiring an approval flag |
| **Docs & tests** | 🟡 | README, readiness report, data dictionary, unit tests | Architecture doc (this file → final), integration tests, evaluation results, limitations *(all done in Phase 8: see §0)* |

---

## 3. Target architecture

```
┌──────────────────────────── Streamlit UI (Phase 7) ─────────────────────────────┐
│ Dashboard │ Data mgmt │ Classify & Sentiment │ Analytics │ Assistant │ Review │ Export │
└──────────────────────────────────────┬──────────────────────────────────────────┘
                                       │ HTTP (JSON)
┌──────────────────────────────── FastAPI backend ────────────────────────────────┐
│ /datasets  /responses  /analytics  /themes  /search  /chat  /review  /export     │
└──────┬───────────┬────────────┬────────────┬────────────┬────────────┬──────────┘
       │           │            │            │            │            │
  ingest/     classify/     analytics/    semantic/      rag/        agent/
  validate    sentiment     (SQL/pandas)  (embeddings,   (hybrid     (tool routing,
  preprocess  coding scheme  guard        BERTopic)      search,     LLM provider,
                                                          rerank)     answer checker)
       │           │            │            │            │            │
       └───────────┴──────┬─────┴────────────┴─────┬──────┴────────────┘
                          ▼                          ▼
              SQLite  data/processed/uds.db    ChromaDB  data/vectors/
              (records, labels, reviews,       (embeddings + metadata,
               coverage, runs, eval)            keyed by response_id)
```

**One rule ties it together:** `response_id` is the join key everywhere:
SQL rows, vector entries, labels, reviews, quotes in answers and exports.
Anything shown in the UI can be traced back to the original comment.

### Technology choices (and why)
| Layer | Choice | Why this over the alternatives |
|---|---|---|
| Storage | **SQLite** via the existing `db.py` | Already built; one file; real SQL. Keep queries standard SQL so PostgreSQL is a later connection swap, not a rewrite. No ORM for now: it would mean rewriting working code for no current benefit. |
| Embeddings | **sentence-transformers**, local. Compare `all-MiniLM-L6-v2` vs `BAAI/bge-small-en-v1.5`, keep the better one on retrieval evaluation | Local means the corpus never leaves the machine. Both are small (~100 MB) and fast on M4. |
| Vector DB | **ChromaDB** (persistent, local, in `data/vectors/`) | Built-in metadata filtering (year, college, category, sentiment) and simple Python API. FAISS is faster but has no metadata filtering; at 18k vectors speed isn't the constraint. |
| Keyword search | **SQLite FTS5 (BM25)** | Built into SQLite, so no new service. Catches exact names ("Khoury") that embeddings blur. |
| Hybrid + rerank | Reciprocal rank fusion; optional local cross-encoder (`ms-marco-MiniLM-L-6-v2`) | Kept only if the retrieval evaluation shows it helps. |
| Classification | Keep the **rules** as the baseline. Compare: embeddings + logistic regression (scikit-learn), zero-shot NLI, LLM | Pick per category on F1 against the human reference set. The rules stay as the auditable fallback. |
| Sentiment | Compare **VADER**, **transformer** (`cardiffnlp/twitter-roberta-base-sentiment-latest`), **LLM** prompt, plus the existing rules | Exactly what the master prompt asks for; the winner is chosen by macro-F1 on the reference set. |
| Theme discovery | **BERTopic** (UMAP + HDBSCAN + c-TF-IDF), with KMeans as a simpler comparison | Results go in a separate `discovered_theme` table and never change the coding scheme automatically. |
| LLM (runtime) | **Provider layer** in config: `gemini`, `ollama`, `anthropic` or `none` | See §5: **which data may go to which provider is controlled by config**, not by habit. |
| Orchestration | **No LangChain/LlamaIndex.** Plain Python tools + the provider's native function calling | ~6 tools don't justify a framework. Without one, every prompt sent out is visible and auditable (governance) and easier to learn from. Revisit if the tool count grows a lot. |
| Backend | **FastAPI** | Typed endpoints, auto-generated docs, testable; leaves React possible later. |
| Frontend | **Streamlit** + Plotly (confirmed) | Python-only and already installed; the fastest route to all 7 screens. React would add a second language and a build step for a prototype. |
| Tests | pytest: unit + integration + evaluation scripts | Extends the existing suite. |

---

## 4. Data model additions

New tables (existing tables stay unchanged):

| Table | Purpose |
|---|---|
| `dataset` | One row per uploaded file: name, hash, column mapping used, upload time, validation result |
| `coding_scheme` | Version, **status (`draft` / `approved`)**, approved_by, approved_at, multi-label allowed (y/n) |
| `category` (extends `theme`) | + inclusion criteria, exclusion criteria, example paraphrases, scheme version |
| `reference_label` | Human labels for the validation set: annotator, label type, value, timestamp |
| `label_review` | Every correction: response, label type, old → new, reviewer, reason, time. **Never overwrites.** |
| `v_effective_label` (view) | Human label if present, else the model label, **with a `source` column** so the UI can show "human-verified" vs "model" |
| `discovered_theme`, `response_cluster` | BERTopic output, kept separate from the approved categories |
| `eval_run` | Saved metrics for each classifier/sentiment comparison and each retrieval evaluation |

---

## 5. Data governance: which data goes where

| Data | Local models | Gemini free tier | Paid/enterprise LLM |
|---|---|---|---|
| User's question text | ✅ | ✅ | ✅ |
| Computed statistics (counts, %) | ✅ | ✅ (aggregates only) | ✅ |
| **Real survey responses** | ✅ | ❌ **never** (Google may use free-tier prompts to improve its products, and human reviewers may read them) | ✅ **only with written UDS approval**, scrubbed of personal details |
| Synthetic / paraphrased test responses | ✅ | ✅ | ✅ |

Enforcement in code, not just policy:
- `llm.provider` and `llm.approval_on_file` in config. The provider refuses to
  send response text unless that provider is marked `allows_verbatims: true`
  **and** approval is on file. Tested.
- A logging filter removes response text from logs.
- `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` come only from environment variables
  (`.env`, already in `.gitignore`).
- The evaluation and development data for the cloud LLM is a **synthetic
  dataset** (generated paraphrase-style responses), stored in `tests/fixtures/`
  and safe to commit.

---

## 6. Build plan

Each phase ends with a demo and your sign-off before the next one starts.

| Phase | Build | Exit criteria (how we know it works) |
|---|---|---|
| **1. Inspect & architect** | This document | You confirm the architecture and the open decisions in §7 |
| **2. Ingestion hardening** | Commit `run_export.py`; dataset config file with **column mapping** (`config/datasets/pgds.yaml`); CSV + Excel; validation report (required fields, types, duplicates, missing); generated stable IDs; PII scan report; `dataset` table | Rebuild reproduces today's numbers exactly; a synthetic CSV with different column names ingests via mapping alone; bad files produce clear errors; all tests pass |
| **3. Coding scheme, classification, sentiment** | Scheme versioning + draft/approved status; **reference set** (stratified ~500 responses; 2 annotators label the same 100); labeling tool; VADER, transformer and LLM sentiment; ML classifier; comparison report; aspect sentiment for the chosen method | Metrics table per method (accuracy, P/R/F1, macro/weighted, confusion matrices, κ); chosen methods justified in writing; low-confidence items go to review |
| **4. Quantitative + semantic** | `analytics/` (guard, distributions, cross-tabs, trends, CIs, significance tests, min group size, filters); embeddings; similar-response search; BERTopic + KMeans; emerging themes per year | Analytics numbers match handoff §3 exactly; guard refusal tests pass; discovered themes reviewed by hand and stored separately |
| **5. RAG** | ChromaDB index; FTS5; hybrid fusion; optional rerank; metadata filters; dedup + diverse quote selection; retrieval evaluation set | Retrieval metrics (recall@10, MRR) on a labeled query set; chosen config justified; **"insufficient evidence"** returned when it should be |
| **6. Assistant** | LLM provider layer + governance gate; tools: `check_availability`, `get_stats`, `search_comments`, `get_category_breakdown`, `get_sentiment`, `find_themes`, `similar_responses`; router; follow-up memory; clarifying questions; answer checker (every number must exist in tool output; every quote ID must be real) | Evaluation set of ~50 questions: **100% numeric faithfulness**, refusal tests pass (citizenship, advising, campus 2016–22), cited quotes verified |
| **7. Frontend** | FastAPI endpoints; Streamlit 7-section app; Plotly charts; review screen writes to `label_review`; exports | End-to-end walkthrough of every screen; review edits appear in analytics as "human-verified" |
| **8. Test, evaluate, document** | Integration tests; final evaluation report; architecture doc; setup guide; known limitations | Fresh-clone setup works from the README; all tests pass; evaluation results documented |

### Dependencies to add (per phase, not all at once)
- **Phase 2:** none new.
- **Phase 3:** `vaderSentiment`, `transformers`, `torch`, `scikit-learn`.
- **Phase 4:** `sentence-transformers`, `bertopic`, `umap-learn`, `hdbscan`, `scipy`.
- **Phase 5:** `chromadb`.
- **Phase 6:** `google-genai` (and/or `anthropic`), `python-dotenv`; `ollama` (app + package) for local runs on real data.
- **Phase 7:** `fastapi`, `uvicorn`, `httpx`.

Model downloads (~0.1–0.5 GB each; an Ollama LLM ~2–5 GB) will be confirmed with you before each one.

---

## 7. Open decisions and dependencies

### Decided 2026-12-07 (Phase 8)
- **No FastAPI layer** (project lead): not wanted. Ask Husky (Streamlit)
  calls the assistant directly (`Assistant.ask` in
  `src/uds/assistant/answer.py`). Supersedes the "on a FastAPI backend" part
  of the 2026-11-23 frontend decision and the FastAPI parts of §3 and §6.
- **Hosting and login are out of scope** (project lead): this project
  delivers a version that runs on one computer. Shared hosting and sign-in
  are future steps for UDS, depending on where they run it.
- **Exports checked in PowerPoint** (project lead): the exported decks open
  and lay out correctly, one slide per answer.

### Decided 2026-12-07 (Phase 7, Ask Husky)
- **Interface:** Streamlit + Plotly, local only (`src/uds/app/`, port 8502).
  The chat is the product; the dashboard opens only from Explore.
- **Latest complete year** = newest year not in `config/app.yaml`
  `partial_years` (2026 today). At a glance uses it, so it updates on its own;
  any answer that includes a partial year says so.
- **Top concerns** = categories most often mentioned negatively, as a share of
  all answers in that year, excluding the summary categories.
- **Accuracy line** comes from the evaluation results for the active labels,
  never hardcoded.
- **Data note:** the spec's list, one short line each, only when it applies.
- **Can't answer:** one natural message (reason, what the data has, closest
  questions, then "The UDS survey team at the Office of the Provost may be
  able to help…"); no "You asked / Why not / Who to ask" labels (2026-12-07).
- **Scroll:** a new answer opens at its question and key insight, not the end.
- **Exports:** PDF (reportlab) and PowerPoint (python-pptx) with the same
  Plotly figures (kaleido 0.2.1, which works with Plotly 5).
- **Branding:** the approved logo and mascot go in `assets/branding/`; a
  neutral placeholder is shown until then.

### Decided 2026-12-06
- **Program roll-up approved by UDS** (v1.0).
- **Gemini runs on a paid (billing-enabled) tier.**
- **Analytics switched to the Gemini v3 labels**
  (`llm-gemini-gemini_3.5_flash_lite-p3`) after the full run was verified:
  23,207 of 23,218 analyzable responses labeled; 11 held back on purpose.
  The handoff checks in `tests/test_analytics.py` still verify the rules
  labels explicitly.
- **Theme discovery review closed, not needed** (project lead). Re-run on the
  Gemini labels: **no candidate gaps remain** (no discovered group has 25%+
  of its answers without a category; the earlier gaps were mostly
  rules-label misses), so the approved categories stand. **No location
  category:** UDS doesn't want one (Boston mentions stay split across co-op,
  career and networking). Re-run `scripts/run_theme_discovery.py` when a new
  survey year is added, to check for new topics (no full review needed unless
  gaps appear).
- **2024–26 criticism rise accepted by UDS** as reported in
  `docs/08_analytics_guide.md` (raw and adjusted figures); no follow-up.
- **Phase 5: no vector database** (supersedes ChromaDB in §3 and §6). The
  Phase 4 vector cache (NumPy, ~18k texts) is searched directly, and keyword
  search is SQLite FTS5 inside `uds.db`. Filters reuse the analytics scope,
  so quotes can never come from a group the numbers exclude. Everything
  local; no response text leaves the computer during retrieval.
- **Retrieval config: hybrid** (meaning + keywords, reciprocal rank fusion),
  similarity floor 0.55, keyword floor 0.40 with a rare-word rule (an answer
  must hold 40% of the question's IDF weight). On the 31-question set
  (`config/rag_eval.yaml`): hybrid recall@10 0.76 / MRR 0.86 / 0 false
  refusals / 4 of 5 off-topic refused; meaning-only 0.68 / 0.83 / 0 / 4;
  keyword-only 0.70 / 0.82 / 2 / 5. The set judges named topics by text
  pattern, which favors keyword search. Opinion questions (criticism,
  "no advantage") retrieve poorly by search (recall 0.0–0.4) but 10 of 10 via
  the labels (`quotes_for_theme`): the Phase 6 router must use the labels for
  those. Details: `docs/09_rag_guide.md`.

- **Phase 6: hybrid answer writer.** Code writes the numbers, charts,
  data note and every limitation answer; Gemini writes only the 1–2
  sentence key insight and follow-ups, from computed facts and up to 5
  scrubbed, name-redacted quotes. Each insight is validated (every number,
  change-word, comparison direction, named measure, no causal wording);
  one retry, then the template sentence. Follow-ups must be answerable by
  the router. The router is rules in `config/assistant.yaml`, not AI.
  Details: `docs/10_assistant_guide.md`.
- **`v_response_full` fixed to one label version.** It joined every stored
  label version (1,515,951 rows for 23,286 responses). It now joins only
  `analytics.label_version`, via the one-row `active_label` table that
  `db.connect()` keeps in sync. `run_export.py` was already fixed.

### Decided 2026-12-05
- **AI model: Gemini Flash-Lite** (`gemini-3.5-flash-lite`), replacing the
  local Ollama plan. Real responses go to it only after UDS's written
  approval, on a billing-enabled (paid) Google project; until then it runs
  on synthetic data only. The data-protection gate enforces this.
- **AI processing approved by UDS** (confirmed by the project lead): Gemini
  may receive real responses (`approval_on_file: true`,
  `approved_cloud_providers: ["gemini"]`).
- **Citizenship:** reported as **"Not available"**. No stand-in field (such
  as the IPEDS "Non-Resident Alien" category) is used. Question 27 gets the
  "can't answer from this data" response.
- **Existing classification script:** UDS has none, so there is nothing to
  compare against; the rules labeler is the baseline.
- **CCIS → Khoury merge: confirmed.** `merge_ccis_into_khoury: true` stays.
- **Sentiment = judgment ("evaluative")**: the polarity of the respondent's
  view of whether NU students have an advantage, not the emotional tone of
  the writing. `sentiment_mode: "evaluative"` stays.
- **Program roll-up: approved by UDS on 2026-12-06** (version 1.0). The 671 programs map
  to 15 field groups plus a credential level (`config/program_groups.yaml`,
  `src/uds/programs.py`). Combined majors go to their first named subject.
  Groups or group-by-year cells under 30 responses are not reported. Review
  sheet for UDS: `python scripts/run_program_groups.py` (written to
  `data/processed/reports/`, local only).
- **Guardrails before anything goes to a cloud model** (project lead). On top
  of the gate and "text only, no IDs or demographics": (1) people's names are
  replaced with [NAME] by a local spaCy model, in addition to the existing
  pattern scrub (emails, phones, IDs, links, titled names); organisations and
  places are kept because they carry meaning for the Brand category; if the
  name model is missing the run stops instead of sending. (2) Responses the
  personal-details scan flagged are held back and keep their rules labels.
  (3) Every request is recorded in a send log (IDs and counts, never text;
  `scripts/show_send_log.py`). (4) `--dry-run` writes the exact text that
  would be sent to a local file and sends nothing. Not adopted: a per-run
  cap and length trimming.

### Decided 2026-11-30 (Phase 3b)
- **VADER and transformer sentiment baselines dropped** (project lead). The
  methods compared against the team's labels are: rules (baseline), the AI
  model (candidate), and the ML classifier. VADER can be added later as a
  ~10-line baseline if a reviewer asks for the comparison the master prompt
  describes.
- **AI model on real data runs locally (Ollama).** Gemini (free tier) is used
  only on synthetic data until UDS approves a cloud provider in writing.

### Decided 2026-11-23
1. **Frontend:** Streamlit + Plotly, on a FastAPI backend.
2. **Reference set labelers:** the project lead and a teammate, both labeling the same 100 responses so agreement (Cohen's κ) can be measured.
3. **Coding scheme:** UDS has approved the 14-category scheme (v1) **and** multi-label coding. The scheme is recorded as `approved` in the `coding_scheme` table. Any later edit creates a new **draft** version that needs approval again.

### Needed from UDS (see `00_PROJECT_STATE.md` §7)
- Nothing open; all decisions recorded above.
- Any additional survey that covers advising/facilities/services, if those questions are in scope.

### Credentials (needed by Phase 6)
- A Gemini API key (free tier is fine for synthetic-data development), set as `GEMINI_API_KEY` in `.env`.
