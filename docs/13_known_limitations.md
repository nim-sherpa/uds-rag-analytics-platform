# 13 — Known limitations (Phase 8)

**As of:** 2026-12-07

One place for everything the platform can't do or does only approximately,
and what to do about each. Detail lives in the phase guides linked in the
last column. For a short version for business readers, see the Ask Husky
stakeholder guide.

## Data

| Limitation | Effect | What to do / where |
|---|---|---|
| One survey question (advantages over peers, 2016–2026) | Topics nobody was asked about (facilities, housing, services) can't be answered; Husky says so | Load another survey with a new dataset config (`README`, "Loading a different survey file") |
| Citizenship doesn't exist in the data | Any citizenship or international-student question is refused; "Non-Resident Alien" is a race category and is never used as a stand-in | UDS decision 2026-12-06: report as "Not available" (`docs/04` §7) |
| Fields missing in some years: student level 2016–17, gender 2017, race 2018, degree 2016, campus before 2023, age only in 4 years | Those years are left out of that comparison, and the data note says which and why | Automatic, from `field_coverage` (`docs/02`, §6 of `docs/00`) |
| 2026 is incomplete: 1,366 usable answers vs about 3,000 in 2024 and 2025 | Comparisons that include 2026 carry a caution; "top concerns" use 2025 | `config/app.yaml` `partial_years`, `few_responses_ratio` |
| No salaries, employers or placement rates | Outcome questions are refused | Out of scope for this dataset |
| Respondents chose to answer | Results describe those who replied, not all graduates; no response-rate data | State it when reporting |
| Gender is binary in the source | No non-binary category can be reported | Source data |
| English only | Non-English answers are labelled poorly | All of the pipeline |

## Labels (topics, stance, tone)

| Limitation | Effect | What to do / where |
|---|---|---|
| AI labels match the team's reading about 8 times in 10 (stance 0.84, tone 0.83) | Small differences can be label noise | The accuracy line is in every data note; `docs/12` §1 |
| Some topics are weak: maturity (F1 0.20), brand (0.35), uncertain (0.38), global (0.41), alumni (0.42), soft skills (0.42) | Figures for these are rough; treat gaps between groups with care | Re-label with a better prompt or model, then re-run `run_evaluate.py` |
| People agree only moderately with each other (κ 0.50 stance, 0.48 tone) | No method can be judged much more precisely than this | Short answers are genuinely ambiguous |
| Labels are a snapshot of one model and prompt version | Changing either means re-labelling all 23,286 answers and re-evaluating | `analytics.label_version` in `config/settings.yaml` |
| Low-confidence labels aren't reviewed (about 2,450 at the last count) | Some individual labels are wrong | Optional review queue (`docs/06`) |

## Analysis

| Limitation | Effect | What to do / where |
|---|---|---|
| Significant isn't the same as important | With 20,000+ answers tiny gaps pass the test; templates state the size, AI sentences may not | Read the figures, not only the word "higher" |
| Each year is a different graduating class | Trends compare different people, not the same people over time | Noted on every trend |
| Correlation, not cause | "Why" questions get what people said, never a causal claim | `docs/05` |
| Groups under 30 answers are hidden | Small programs and some year × group cells can't be shown | `analytics.min_cell_size` (privacy and stability; don't lower lightly) |
| 671 programs are rolled up into groups by rule | A program can land in a broad group | `config/program_groups.yaml`; review sheet from `run_program_groups.py` |

## Quote search

| Limitation | Effect | What to do / where |
|---|---|---|
| Tested on 31 questions, judged partly by text rules | Small differences between settings are noise | Human spot-check of `rag_eval_review.xlsx` (`docs/09` §4) |
| One off-topic question in five returns a stray quote | Rarely, a quote is loosely related | The insufficient-evidence floor; `docs/09` |
| Thresholds are tuned to one embedding model | Changing the model needs a re-tune | `run_rag_eval.py --grid` |
| Quotes are examples | They illustrate a finding; they don't measure it | Stated in the data note |

## Assistant

| Limitation | Effect | What to do / where |
|---|---|---|
| The router is rule-based | Unusual wording can be mis-routed, usually to a quote search (safe, less useful) | Add wording in config (`docs/10`) |
| "How do students feel about X?" for an unmeasured X is judged by the quote search | Loose matches ("campus security" ~ job security) can turn a refusal into a clarify reply; never a figure for X | Add the topic to `out_of_scope` in `config/assistant.yaml` (`docs/10` §2) |
| One question per turn | "Co-op by college and year" answers the first part | Ask follow-ups |
| The validator checks numbers, directions and wording, not every meaning | A correct figure tied to the wrong group, without "than", isn't caught | Template sentences only: `--no-ai` or `insight.enabled: false` |
| Up to 5 scrubbed, name-redacted quotes go to Gemini (approved paid plan) | Not fully local while AI is on | `--no-ai` keeps everything on the machine |
| Human answer review skipped by decision (2026-12-07) | Quote fit and tone are judged by code only | Can be run later: `docs/12` §6 |

## Interface and operations

| Limitation | Effect | What to do / where |
|---|---|---|
| Runs on one computer, no login | Anyone with access to that machine can use it; no shared hosting | Out of scope for this project (decided 2026-12-07): a future step for UDS, depending on where they run it |
| No API, by decision (FastAPI not wanted, 2026-12-07) | Other tools can't call the assistant over the network | Python code can call `Assistant.ask` in `src/uds/assistant/answer.py` directly |
| No label-review screen in Ask Husky | Label corrections use the separate labeling app | `app/labeling.py` |
| Dashboard has fixed views only | No custom charts, raw tables or new metrics | By design (`docs/11` §9) |
