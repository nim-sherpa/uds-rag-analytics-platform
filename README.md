# UDS Analytics AI Chatbot - ASK HUSKY

An AI-powered conversational analytics platform for Northeastern University's
Office of the Provost — **University Decision Support (UDS)**.

It lets authorized users ask natural-language questions about open-ended survey
responses and get **evidence-based** answers: real counts computed in SQL, real
quotes pulled from the actual verbatims, and an explicit "that data isn't
available" when the dataset genuinely cannot answer the question.

**Initial use case:** Post-Graduation Destination Survey, 2016–2026
(23,286 responses) — *"Do you feel Northeastern students have any advantages
over non-Northeastern peers? Please explain."*

**Try the demo:** <https://ask-husky-demo.streamlit.app>
Every answer, quote and figure in it is made up; it contains no real survey
data. If it has gone to sleep, give it a minute to wake up.

> **Confidential data.** The survey verbatims are student data covered by an
> NDA and the NU Student Confidentiality Agreement. **No survey data is tracked
> in this repository.** See [Data handling](#data-handling).

---

## Why this isn't "just a chatbot"

A language model asked *"what percentage of respondents mentioned co-op?"* will
read a handful of retrieved comments and produce a confident, wrong number.
That failure mode is unacceptable for institutional reporting.

So this system splits the work in two:

| The model does | The database does |
|---|---|
| Understand the question | Compute every count and percentage |
| Decide which analysis to run | Select which verbatims are evidence |
| Explain findings in prose | Enforce what data actually exists |

**Statistics are never estimated from a sample of retrieved text.** They are
computed with SQL over the full dataset, every time.

---

## Architecture

```
question ─► router (rules) ─► availability guard ── no ──► "can't answer" + closest questions
                                     │ yes
                                     ▼
                  analytics: SQL over every answer (counts, ranges, significance)
                                     ▼
                  quotes: hybrid search (SQLite FTS5 + local embeddings) or by label
                                     ▼
                  insight: Gemini via the data-protection gate, validated
                           against the computed facts, else a template sentence
                                     ▼
                  Ask Husky: insight · charts · quotes · data note · PDF / slides
```

The router sorts each question into a kind of analysis (a ranking, one
topic's share, a trend, a group comparison, tone, quotes), checks that the
fields and years can answer it, and only then runs anything. Details:
[`docs/04_architecture_and_build_plan.md`](docs/04_architecture_and_build_plan.md) §0.

### Three independent axes

A response is labelled on three axes that are deliberately *not* collapsed
into one, because they answer different client questions:

- **Stance** — does this person think there's an advantage? (`yes` / `no` /
  `mixed` / `unclear` / `no_response`)
- **Theme** — what do they credit? (co-op, networking, reputation, …) —
  **many themes per response**
- **Sentiment** — emotional valence (`positive` / `neutral` / `negative` / `mixed`)

A flat `"No"` is `stance=no, sentiment=neutral`. *"No, and I resent paying for
it"* is `stance=no, sentiment=negative`. Collapsing these would make both the
sentiment breakdown and the advantage/no-advantage split wrong.

### Theme presence is four-valued, not boolean

```
explicit      stated outright
implicit      strongly implied
not_mentioned checked for, genuinely absent
unclear       ambiguous — routed to human review
```

A missing label is never read as proof a theme was absent. This is a direct
requirement from the SOW and it changes how denominators are computed.

---

## Quickstart

```bash
pip install -r requirements.txt
```

**Try it without the real data** (synthetic answers, nothing sent anywhere):

```bash
python scripts/make_demo_data.py ~/uds-demo   # 1,200 made-up answers, built and labelled (outside the repo)
python scripts/run_app.py --demo ~/uds-demo   # Ask Husky on them: http://localhost:8502
python -m pytest tests/ -q                    # 5 checks skip until the real database is built
```

**With the real data:**

Setting it up at UDS? Follow [`docs/14_handover_guide.md`](docs/14_handover_guide.md).

Place the source workbook at `data/raw/UDS_Project_Clean.xlsx` (see
[`data/README.md`](data/README.md)), then:

```bash
python scripts/run_build.py --validate-only   # check the file, write nothing
python scripts/run_build.py                   # build the database
python scripts/run_classify.py                # label stance, themes, sentiment
python scripts/run_ml.py                      # ML classifier (TF-IDF + logistic regression)
python scripts/run_llm_label.py --dry-run     # preview exactly what would be sent; sends nothing
python scripts/run_llm_label.py               # AI labeling (Gemini Flash-Lite; see data gate)
python scripts/show_send_log.py               # record of every request sent to an AI model
python scripts/run_evaluate.py                # score every method against the team's labels
python scripts/run_sample.py                  # draw the human reference sample
streamlit run app/labeling.py                 # label it (local only)
python scripts/run_program_groups.py          # program roll-up review sheet
python scripts/run_analytics_report.py        # core results with caveats (local report)
python scripts/run_theme_discovery.py         # local embeddings + theme discovery review sheet
python scripts/run_rag_eval.py                # quote retrieval: semantic vs keyword vs hybrid (local review file)
python scripts/ask.py "What share mention co-op?"   # ask the assistant (add --no-ai for a fully local answer)
python scripts/run_app.py                            # Ask Husky in the browser: http://localhost:8502
python scripts/run_assistant_eval.py          # 48-question assistant check (add --ai to test Gemini insights)
python -m pytest tests/ -q
```

This rebuilds `data/processed/uds.db` from scratch. Safe to re-run — the
database is a derived artifact, fully reproducible from `data/raw` + `config/`.
The source file is opened **read-only and never modified**.

### Loading a different survey file

Which file is read, and which column means what, lives in a **dataset
config** (`config/datasets/pgds.yaml` for the current survey), not in code.
For a new export (Excel or CSV), copy that file, change the path and column
names, and run:

```bash
python scripts/run_build.py config/datasets/<your_file>.yaml --validate-only
```

Validation stops the build on problems that would corrupt the data (a
required column missing, rows with no year, duplicate respondent IDs) and
warns about the rest (unmapped category values, low coverage, possible
personal details). The report is saved to `data/processed/reports/` and
contains counts and row numbers only, never response text. Rows without a
respondent ID get a stable generated ID (`G-…`) based on their content.

---

## Project layout

```
config/
  settings.yaml        paths, thresholds, FIELD AVAILABILITY CONTRACT
  datasets/pgds.yaml   source file + column mapping for this survey
  normalization.yaml   cross-year name reconciliation maps
  taxonomy.yaml        theme definitions, stance and sentiment rules
src/uds/
  schema.sql           the analytical data model
  config.py            config loading + fingerprinting
  dataset.py           dataset config loading and checks
  sources.py           reading Excel/CSV without losing text
  validate.py          pre-flight validation report
  pii.py               personal-details scan and scrub
  normalize.py         text and field normalization
  ingest.py            Phase 2 pipeline
  db.py                SQLite access
  classify/            Phase 3 theme/stance/sentiment classification
  scheme.py            coding scheme version + approval check
  review/              reference sampling + label storage
  evaluation/          agreement/accuracy metrics + method scoring
  llm/                 AI providers (Ollama, Gemini) + data-protection gate
  analytics/           availability guard, counts, statistics (Phase 4)
  semantic/            local embeddings, similar answers, theme discovery (Phase 4)
  rag/                 keyword index, hybrid quote retrieval, evaluation (Phase 5)
  assistant/           router, facts, charts, validated AI insight, answers (Phase 6);
                       figures, exports (Phase 7)
  app/                 Ask Husky screens: chat, Explore dashboard (Phase 7)
app/
  labeling.py          Streamlit app for the human reference set
scripts/
  run_build.py         validate + build the database
  run_sample.py        draw the reference sample (data/review/review.db)
  make_demo_data.py    synthetic demo environment for safe testing
  run_classify.py      label every response
  run_export.py        local Excel export (stays in data/)
docs/
  01–02                          data readiness report, data dictionary
  04_architecture_and_build_plan architecture as built (§0) and decisions (§7)
  05–11                          design and guides per phase (labels, analytics, quotes, assistant, Ask Husky)
  12_evaluation_report.md        final evaluation results
  13_known_limitations.md        what it can't do, and what to do about it
  14_handover_guide.md           setting it up at UDS with the real data
data/                  NEVER COMMITTED — see data/README.md
```

Logic lives in `config/*.yaml`, not in the code. Adding a theme, retuning a
threshold or fixing a name mapping is a config edit, not a code change — which
is what makes this reusable across surveys rather than welded to one
spreadsheet.

---

## What the data can and cannot answer

The build measures per-field, per-year coverage and stores it in
`field_coverage`. `field_registry` records declared availability. The query
layer consults both **before** answering.

Known limits in the current dataset:

| Field | Status |
|---|---|
| `citizenship` | **Does not exist.** Client question 27 cannot be answered as written. The IPEDS value *"Non-Resident Alien"* is a race/ethnicity reporting category, **not** a citizenship indicator, and is not substituted for one. |
| `age_at_graduation` | Present only in 2017, 2019, 2023, 2026 — 100% missing in the other seven years. |
| `campus` | 38% populated. 0% usable for 2016–2020, ~4% in 2021, ~1% in 2022, then 100% for 2023–2026. Unusable across 2016–2022; usable within 2023–2026. |
| `student_level` | Unavailable for all of 2016 and all of 2017 — exclude both from undergrad/grad splits. |
| `race` | 98.3% missing in 2018 — exclude 2018 from race comparisons. |
| `gender` | Binary only (no non-binary category); all of 2017 unavailable. |
| themes, sentiment | **Not supplied by UDS.** Generated by this project's Phase 3 pipeline; every label is traceable to a method and model version. |

When a question targets an unavailable field, the system says so. It does not
substitute a proxy and it does not estimate.

---

## Data handling

- `data/` is **deny-by-default** in `.gitignore` — everything is excluded, then
  only `.gitkeep` and `README.md` are allowed back.
- Data file types (`.xlsx`, `.csv`, `.pkl`, `.db`, …) are excluded repo-wide as
  a second layer, catching stray exports outside `data/`.
- Vector stores and embeddings are treated as **sensitive**, not as build
  output — they are derived from the verbatims and can leak their content.
- Example quotes in `config/taxonomy.yaml` are **hand-written paraphrases**,
  not real student responses.
- Each build scans responses for **possible personal details** (emails,
  phone numbers, ID-like numbers, titled names) and records them by response
  ID and type in `pii_flag`. The text is not changed; `pii.scrub()` produces
  a redacted copy for anything that must leave the machine.
- AI labeling uses **Gemini Flash-Lite** (key in `.env`, never committed).
  A code-level gate (`src/uds/llm/gate.py`) refuses to send real responses
  to Gemini unless written UDS approval is recorded in settings; until then
  it runs only on datasets marked `synthetic: true`. Real data also needs a
  billing-enabled (paid) Google project: the free tier may use prompts to
  improve Google's products.
- Before anything goes to a cloud model, **guardrails** apply
  (`classification.llm.guardrails`): responses flagged by the personal-details
  scan are held back; the rest are scrubbed of emails, phones, IDs, links and
  people's names (a local spaCy model; organisations and places are kept);
  and every request is written to a send log with IDs and counts only. Name
  detection needs `spacy` and its `en_core_web_sm` model (see
  `requirements.txt`); without them a cloud run stops instead of sending.
- LLM-based classification is **off by default**. Sending verbatims to an
  external API requires written approval from UDS; see `classification.llm`
  in `config/settings.yaml`.

---

## Status

| Phase | State |
|---|---|
| 1 — Data readiness audit | Complete — see `docs/01_data_readiness_report.md` |
| 2 — Preprocessing + data model | Complete — `scripts/run_build.py` (dataset configs, CSV/Excel, validation, PII scan) |
| 3 — Theme & sentiment analytics | Complete: team labels and adjudication in; rules, ML and Gemini scored; Gemini v3 chosen and run on all responses |
| 4 — Quantitative + semantic analytics | Built: availability guard, analytics, local embeddings, similar-answer search, theme discovery (`src/uds/analytics/`, `src/uds/semantic/`; see `docs/08_analytics_guide.md`). Analytics use the Gemini v3 labels. Theme discovery review closed: no category gaps on the Gemini labels |
| 5 — Quote retrieval (RAG) | Built: SQLite FTS5 keyword index + local embeddings, hybrid fusion, "insufficient evidence" floor, category quotes from the labels, reference-document hook; no vector database (`src/uds/rag/`; see `docs/09_rag_guide.md`). Hybrid recall@10 0.76, MRR 0.86 on 31 test questions |
| 6 — Assistant (router + answers) | Built: rule-based router, availability checks, code-written numbers/charts/data note/limitation answers, Gemini writes only the key insight and follow-ups, validated against the computed results with a template fallback (`src/uds/assistant/`; see `docs/10_assistant_guide.md`). 48/48 test questions correct |
| 7 — Interface (Ask Husky) | Built: Streamlit chat + Explore dashboard, Plotly charts, PDF and PowerPoint exports (`src/uds/app/`; see `docs/11_ask_husky_guide.md`) |
| 8 — Test, evaluate, document | Done: end-to-end tests on synthetic data (411 tests pass), fresh-clone check, `docs/12_evaluation_report.md`, `docs/13_known_limitations.md`. Human answer review skipped by decision |

**Future steps for UDS (out of scope for this project):** shared hosting and sign-in. Ask Husky runs on one computer today; where and how it's hosted depends on where UDS runs it.
