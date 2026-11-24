# Phase 1 — Data Readiness Report

**Survey:** Post-Graduation Destination Survey  
**Question:** *“Do you feel Northeastern students have any advantages over non-Northeastern peers? Please explain.”*  
**Generated:** 2026-11-23 (regenerate with `python scripts/run_profile.py`)  
**Source:** `data/raw/UDS_Project_Clean.xlsx` — opened read-only, never modified

> This report is generated directly from the database. It contains counts and category names only — **no student verbatims**.

---

## 1. Headline

| Measure | Value |
|---|---|
| Responses | 23,286 |
| Survey years | 2016–2026 (11 years) |
| Analyzable responses | 23,218 (99.7%) |
| Blank | 0 (0.0%) |
| Non-answers (“n/a”, “idk”) | 68 (0.3%) |
| Distinct response texts | 17,923 |
| Longest response | 344 words |

**The dataset is in good condition.** Only 68 of 23,286 rows (0.3%) carry no analyzable content. The problems in this dataset are not dirt in the verbatims — they are **metadata inconsistency across years**, covered in §5.

### Scope correction: the data covers 2016–2026, not 2016–2025

The Statement of Work describes the Post-Graduation Destination Survey as covering **2016–2025**. The delivered workbook actually contains **11 years, 2016–2026**, including 1,373 responses for 2026.

Per client confirmation, **2026 is included** in all analysis. Any figure quoted against “the 2016–2025 survey” will therefore differ from figures produced by this system unless the year filter is stated explicitly.

## 2. Response volume by year

| Year | Responses | Analyzable | Blank | Non-answer | Very short (≤3w) | Detailed (≥11w) | Avg words |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2016 | 912 | 912 | 0 | 0 | 130 | 599 | 19.9 |
| 2017 | 1,411 | 1,410 | 0 | 1 | 281 | 764 | 14.6 |
| 2018 | 687 | 682 | 0 | 5 | 221 | 279 | 12.1 |
| 2019 | 3,061 | 3,056 | 0 | 5 | 770 | 1,473 | 14.6 |
| 2020 | 3,188 | 3,182 | 0 | 6 | 818 | 1,498 | 15.7 |
| 2021 | 2,524 | 2,521 | 0 | 3 | 687 | 1,170 | 13.6 |
| 2022 | 2,776 | 2,772 | 0 | 4 | 784 | 1,295 | 14.0 |
| 2023 | 1,254 | 1,252 | 0 | 2 | 316 | 656 | 15.8 |
| 2024 | 2,989 | 2,968 | 0 | 21 | 678 | 1,768 | 21.5 |
| 2025 | 3,111 | 3,097 | 0 | 14 | 637 | 1,861 | 23.0 |
| 2026 | 1,373 | 1,366 | 0 | 7 | 305 | 788 | 21.4 |

Volume is uneven — 2018 has 687 responses against 3,188 in the largest year. **Year-over-year comparisons must report counts alongside percentages**, because a 1-point shift in a small year is noise and in a large year may be real.

## 3. Response length

| Length | Responses | % of analyzable |
|---|---:|---:|
| 1 word | 3,657 | 15.8% |
| 2 words | 1,138 | 4.9% |
| 3 words | 832 | 3.6% |
| 4-5 words | 1,714 | 7.4% |
| 6-10 words | 3,726 | 16.0% |
| 11-25 words | 7,032 | 30.3% |
| 26-50 words | 3,864 | 16.6% |
| 51-100 words | 1,045 | 4.5% |
| 100+ words | 210 | 0.9% |

This directly answers client question 22. Using the thresholds in `config/settings.yaml` (very short ≤ 3 words, detailed ≥ 11 words):

| Category | Responses | % of analyzable |
|---|---:|---:|
| Very short | 5,627 | 24.2% |
| Moderate | 5,440 | 23.4% |
| Detailed | 12,151 | 52.3% |

**Implication for the chatbot.** Roughly a quarter of responses are three words or fewer. These are genuine answers but carry almost no thematic content, so theme percentages are necessarily computed over a population in which many people simply said “Yes”. The system records lower confidence for theme *absence* in short answers for exactly this reason, and the interface should surface the short-answer share whenever it reports a theme percentage.

## 4. Duplicates — flagged, never deleted

5,349 responses repeat text that appears elsewhere. That sounds alarming until you look at where they sit:

| Response length | Repeated texts |
|---|---:|
| 1-3 words | 4,834 |
| 4-7 words | 510 |
| 8+ words | 5 |

**Only 5 repeated responses are 8 words or longer.** The duplication is almost entirely different people giving the same short canonical answer — “No”, “Yes”, “Co-op”. These are distinct respondents with distinct IDs and demographics.

**Deleting them would destroy real data and bias every percentage.** The pipeline therefore flags duplicates (`is_dup_repeat`) and retains them. A reviewer can inspect the handful of long duplicates to decide whether any are genuine double-submissions.

## 5. Metadata quality — the real problem

### 5.1 Overall field coverage

| Field | Populated | Coverage | Years below 50% |
|---|---:|---:|---:|
| college | 23,286 / 23,286 | 100.0% | — |
| program | 23,286 / 23,286 | 100.0% | — |
| response_text | 23,218 / 23,286 | 99.7% | — |
| major | 22,868 / 23,286 | 98.2% | — |
| degree | 22,374 / 23,286 | 96.1% | 1 |
| race | 22,040 / 23,286 | 94.6% | 1 |
| gender | 21,875 / 23,286 | 93.9% | 1 |
| level_group | 20,963 / 23,286 | 90.0% | 2 |
| student_level | 20,963 / 23,286 | 90.0% | 2 |
| campus | 8,848 / 23,286 | 38.0% | 7 |
| age_at_graduation | 7,099 / 23,286 | 30.5% | 7 |

### 5.2 Coverage by year (% populated)

| Field | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| age_at_graduation | **0** | 100 | **0** | 100 | **0** | **0** | **0** | 100 | **0** | **0** | 100 |
| campus | **0** | **0** | **0** | **0** | **0** | 4 | 1 | 100 | 100 | 100 | 100 |
| college | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 |
| degree | **0** | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 |
| gender | 100 | **0** | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 |
| level_group | **0** | **0** | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 |
| major | 100 | 100 | 100 | 100 | 100 | 100 | 85 | 100 | 100 | 100 | 100 |
| program | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 |
| race | 100 | 99 | 2 | 100 | 100 | 100 | 100 | 97 | 92 | 93 | 96 |
| response_text | 100 | 100 | 99 | 100 | 100 | 100 | 100 | 100 | 99 | 100 | 99 |
| student_level | **0** | **0** | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 | 100 |

Bold zeros are the fields that make cross-year comparison unsafe.

### 5.3 Cross-year naming inconsistencies (resolved)

The same real-world category is spelled differently in different years. Three distinct problems were found and reconciled in `config/normalization.yaml`:

1. **The 2025 export uses long-form college names**; every other year uses abbreviations — `Khoury Coll of Comp Sciences` vs `Khoury College of Computer Sciences`. Left unreconciled, 2025 would appear as a set of brand-new colleges and every college trend line would break at 2025.
2. **Several years are truncated mid-string**, apparently by an export character limit: `Black or African A`, `Race and Ethnicity`, `Native Hawaiian or`, `Undergrad Spe`. These are not separate categories; they are the same value cut short.
3. **A stray numeric code `99`** appears in the race field and is treated as missing.

After reconciliation the data resolves to 9 colleges (from 16 raw spellings).

> **One judgment call needing client sign-off.** `Coll of Computer & Info Sci` (CCIS, 105 responses in 2016–2019) is the predecessor name of Khoury College of Computer Sciences. The pipeline merges it into Khoury so the college has a continuous history. If UDS reports these separately, set `merge_ccis_into_khoury: false` in `config/normalization.yaml` and rebuild.

### 5.4 Respondent population after normalization

**College**

| College | Respondents | % |
|---|---:|---:|
| College of Engineering | 6,085 | 26.1% |
| D'Amore-McKim School of Business | 3,452 | 14.8% |
| College of Science | 2,909 | 12.5% |
| Bouvé College of Health Sciences | 2,730 | 11.7% |
| Khoury College of Computer Sciences | 2,518 | 10.8% |
| College of Professional Studies | 2,200 | 9.4% |
| College of Social Sciences and Humanities | 1,674 | 7.2% |
| College of Arts, Media and Design | 1,112 | 4.8% |
| School of Law | 606 | 2.6% |

**Student level**

| Student level | Respondents | % |
|---|---:|---:|
| Graduate | 10,876 | 46.7% |
| Undergraduate | 9,481 | 40.7% |
| Not Available | 2,323 | 10.0% |
| Law | 606 | 2.6% |

**Gender**

| Gender | Respondents | % |
|---|---:|---:|
| Female | 11,482 | 49.3% |
| Male | 10,367 | 44.5% |
| Not Available | 1,411 | 6.1% |
| Not Reported | 26 | 0.1% |

Free-text fields: **478 majors**, **671 programs**, **74 degrees**. These are high-cardinality and not curated into groupings — program-level analysis will need either a roll-up map from UDS or a minimum-count threshold to stay statistically meaningful.

## 6. What is missing, and what it costs

### 6.1 No theme or sentiment labels were delivered

The SOW states that UDS has an internal script assigning categories and sentiment. **The delivered workbook contains neither.** Its 12 columns are one ID, one verbatim, one year, and nine demographic fields.

This is the single largest gap, because the majority of the client's questions depend on themes. The project therefore had to **build** a classification layer (Phase 3) rather than reuse one.

**Action for UDS:** if the existing classification script or any previously coded output exists, sharing it would let us align to your established methodology instead of introducing a parallel one. The taxonomy in `config/taxonomy.yaml` is a documented, replaceable starting point — not a replacement for your method.

### 6.2 Citizenship does not exist in the dataset

**Client question 27 — “Are there differences in responses by citizenship status?” — cannot be answered.** There is no citizenship, visa or international-student field.

The IPEDS race field contains the value `Non-Resident Alien` (7,221 respondents). **This is a race/ethnicity reporting category, not a citizenship indicator**, and the system does not substitute it for one. It excludes international students who are permanent residents and says nothing about the citizenship of anyone in another category.

**Options:** (a) UDS supplies a citizenship or visa field; (b) UDS approves `Non-Resident Alien` in writing as a documented proxy, reported with that caveat attached; or (c) the question is withdrawn. Until one is chosen the system answers *“not available in this dataset.”*

### 6.3 Fields that exist but cannot carry the weight

| Field | Problem | Consequence |
|---|---|---|
| `age_at_graduation` | Present in only 4 of 11 years — 2017, 2019, 2023, 2026 (100% missing in the other seven) | No age analysis across years |
| `campus` | 0% usable for 2016–2020, ~4% in 2021, ~1% in 2022, then 100% for 2023–2026 | Unusable for 2016–2022; **usable within 2023–2026**, with the year range stated |
| `student_level` | Unavailable for all of 2016 and all of 2017 | **Exclude 2016 and 2017** from undergrad vs graduate comparisons |
| `race` | 98.3% missing in 2018 | **Exclude 2018** from race-based comparisons |
| `degree` | All 912 responses from 2016 are “Not Available” | Exclude 2016 from degree-level analysis |
| `gender` | Binary only; all of 2017 unavailable, plus 26 “Not Reported” | **Exclude 2017** from gender comparisons; non-binary respondents are not represented at all |
| `program` | Complete, but 671 distinct values | Needs a roll-up map from UDS to be meaningful |

Per client instruction, **none of these are dropped or imputed**. Missing values are stored as the explicit category `Not Available` so they remain countable, and the system reports them rather than quietly excluding them from a denominator.

## 7. How the system avoids inventing answers

Two mechanisms, both consulted before any question is answered:

- **`field_coverage`** — measured from the data: for every field, in every year, what fraction is actually populated.
- **`field_registry`** — declared in `config/settings.yaml`: covers fields that do not exist at all, which coverage statistics alone cannot express.

If a question targets an unavailable field, the system states that the data is unavailable. It does **not** substitute a proxy field, and it does **not** estimate. Separately, **no statistic is ever produced by the language model** — every count and percentage is computed in SQL over the full dataset.

| Field | Available | Exists in source | Note |
|---|---|---|---|
| `college` | yes | yes | Complete in every year after name normalization. |
| `degree` | yes | yes | 96.1% populated. All 912 responses from 2016 carry the literal value 'Not Available' - exclude 2016 from degree-level analysis. |
| `gender` | yes | yes | Binary Male/Female only - no non-binary category exists, so those respondents are not represented. All 1,411 responses from 2017 are 'Not Available':  |
| `major` | yes | yes | 98.2% populated; 15% missing in 2022 only. |
| `program` | yes | yes | Complete in every year. 671 distinct values - needs a roll-up map for meaningful grouping. |
| `race` | yes | yes | IPEDS reporting categories, 94.6% populated overall. 98.3% MISSING IN 2018 - exclude 2018 from any race-based comparison. Several years arrive truncat |
| `response_text` | yes | yes | No blank cells; 68 non-answers ('None', 'idk', 'n/a'...); flagged, not dropped. |
| `sentiment` | yes | yes | Same as theme - derived here, not supplied by UDS. |
| `student_level` | yes | yes | 90.0% populated. Unavailable for ALL of 2016 (literal 'Not Available') and ALL of 2017 (blank). EXCLUDE 2016 AND 2017 from undergraduate vs graduate c |
| `theme` | yes | yes | NOT present in the source workbook. Generated by this project's classification pipeline (Phase 3). Every label is traceable to a method and model vers |
| `year` | yes | yes | Complete for all 23,286 rows. |
| `age_at_graduation` | **no** | yes | Present ONLY in 2017, 2019, 2023 and 2026 (100% missing in the other seven years). Not usable for cross-year analysis. |
| `campus` | **no** | yes | 38% populated overall, and the gap is structural rather than random: 0% usable for every year 2016-2020, ~4% in 2021 and ~1% in 2022, then 100% for 20 |
| `citizenship` | **no** | **no** | There is NO citizenship field in the delivered dataset. Client question 27 ("Are there differences in responses by citizenship status?") CANNOT be ans |
| `international_status` | **no** | **no** | No visa/international-student flag exists. Same caveat as citizenship. |

## 8. Derived classification (Phase 3)

Produced by `rules-v1.0-sent_evaluative`. These labels are **generated by this project**, not supplied by UDS. Every one records its method, model version and the evidence span that triggered it.

**Stance — does the respondent perceive an advantage?** (client questions 13 and 16)

| Stance | Responses | % |
|---|---:|---:|
| yes | 17,004 | 73.0% |
| no | 2,869 | 12.3% |
| unclear | 2,401 | 10.3% |
| mixed | 944 | 4.1% |
| no_response | 68 | 0.3% |

**Sentiment** (client question 21) — reported under the `evaluative` definition; see §9.

| Sentiment | Responses | % |
|---|---:|---:|
| positive | 17,315 | 74.4% |
| negative | 2,945 | 12.6% |
| neutral | 2,314 | 9.9% |
| mixed | 712 | 3.1% |

**Themes** (client questions 1, 14, 15, 17, 18, 19, 20) — a response may carry several.

| Theme | Explicit | Implicit | Total | % of all responses |
|---|---:|---:|---:|---:|
| Co-op / Experiential Learning | 10,879 | 411 | 11,290 | 48.5% |
| Career Readiness / Job Placement | 6,419 | 211 | 6,630 | 28.5% |
| Real-World / Professional Work Experience | 3,270 | 725 | 3,995 | 17.2% |
| No Advantage Asserted | 3,032 | 36 | 3,068 | 13.2% |
| Networking / Industry Connections | 1,961 | 78 | 2,039 | 8.8% |
| Academics / Curriculum / Faculty | 1,048 | 8 | 1,056 | 4.5% |
| Brand / Reputation / Prestige | 713 | 12 | 725 | 3.1% |
| Uncertain / Don't Know | 496 | 1 | 497 | 2.1% |
| Maturity / Confidence / Adaptability | 352 | 1 | 353 | 1.5% |
| Professional / Soft Skills | 319 | 24 | 343 | 1.5% |
| Alumni Network | 261 | 0 | 261 | 1.1% |
| Disadvantage / Criticism Raised | 190 | 0 | 190 | 0.8% |
| Global / Study Abroad Experience | 184 | 2 | 186 | 0.8% |
| Technical / Hard Skills | 71 | 55 | 126 | 0.5% |

**8,149 responses (35.0%) carry more than one theme** — client question 23. This is why themes are stored in a separate table rather than as a single column, and why theme percentages do not sum to 100%.

**94 responses are flagged for human review** (ambiguous or low-confidence labels).

## 9. Limitations you should know about

1. **Sentiment is a definitional choice, not a measurement.** Under the `evaluative` definition (polarity of the judgment about whether NU students have an advantage) the corpus is ~74% positive. Under the stricter `tone` definition (emotional valence of the writing only) it is ~83% *neutral*, because most respondents write matter-of-factly. Both are defensible; they answer different questions. **This needs a decision from UDS** — set `classification.sentiment_mode`.
2. **The rule-based classifier under-detects implicit mentions.** It finds someone who writes “co-op”; it may miss someone who describes the benefit of co-op without naming it. Theme percentages should be read as *“mentioned this”*, not *“believes this”*.
3. **Theme detection records mention, not endorsement.** A complaint about the alumni network still counts as mentioning it. Stance and sentiment carry the direction — always read themes alongside them.
4. **Short answers dominate.** 24.2% of analyzable responses are ≤3 words and contribute almost nothing thematically.
5. **No inter-rater reliability baseline exists yet.** Accuracy is currently evidenced by a 60-case unit test suite, not by agreement with human coders. A labelled sample from UDS would let us measure precision and recall properly.

## 10. Which client questions can be answered today

| # | Question | Status | Notes |
|---|---|---|---|
| 1 | Most common advantages | **Yes** | Theme frequency |
| 2 | Specific skills mentioned | **Yes** | Technical and soft-skill themes are sparse (<2%) — real finding, low base |
| 3 | Overall sentiment | **Yes** | Confirm sentiment definition first (§9.1) |
| 4 | Top themes | **Yes** | — |
| 5 | Global / study abroad | **Yes** | Low base (0.8%) |
| 6 | Alumni network | **Yes** | Low base (1.1%) |
| 7 | Disadvantages mentioned | **Yes** | Dedicated theme |
| 8 | Career readiness / placement | **Yes** | — |
| 9 | Verbatim career quotes | **Yes** | Retrieval with evidence |
| 10 | Brand / reputation | **Yes** | — |
| 11 | Networking quotes | **Yes** | — |
| 12 | Co-op quotes | **Yes** | — |
| 13 | % advantage vs no advantage | **Yes** | Stance axis; “unclear” reported separately, never folded into “no” |
| 14 | % co-op / experiential | **Yes** | — |
| 15 | % networking | **Yes** | — |
| 16 | % no advantage | **Yes** | — |
| 17 | % career / job placement | **Yes** | — |
| 18 | % brand / reputation | **Yes** | — |
| 19 | % per theme | **Yes** | Will not sum to 100% — multi-label |
| 20 | Count for a given theme | **Yes** | — |
| 21 | Sentiment breakdown | **Yes** | Depends on §9.1 decision |
| 22 | % short vs detailed | **Yes** | §3 |
| 23 | % with >1 advantage | **Yes** | §8 |
| 24 | Differs by program / college / year | **Partly** | College and year: complete. Program is complete but has 671 values — needs a roll-up map from UDS |
| 25 | Undergrad vs graduate | **Partly** | **Exclude 2016 and 2017** — student level unavailable in both |
| 26 | Male vs female | **Partly** | Binary only — no non-binary category. **Exclude 2017** (all unavailable) |
| 27 | By citizenship status | **No** | **Field does not exist** — see §6.2 |

**25 of 27 answerable now**, 3 with stated caveats, 1 blocked on data that does not exist.

## 11. Recommended next steps

**For UDS:**

1. Decide the **sentiment definition** (§9.1) — affects the headline number.
2. Resolve **citizenship** (§6.2) — supply the field, approve a documented proxy, or withdraw question 27.
3. Share the **existing classification script or coded output**, if any (§6.1).
4. Confirm the **CCIS → Khoury merge** (§5.3).
5. Supply a **program → category roll-up** for question 24, or accept a minimum-count threshold.
6. Decide whether LLM-assisted classification is permitted — it needs written data-sharing approval and would materially improve implicit-mention recall (§9.2).

**For the build:**

7. Produce a stratified sample for human coding to establish precision and recall (§9.5).
8. Build the retrieval and routing layer (Phase 4).
9. Build the conversational interface (Phase 5).
