# Phase 1 — Data Dictionary

**Survey:** Post-Graduation Destination Survey (2016–2026)  
**Generated:** 2026-11-30 (regenerate with `python scripts/run_dictionary.py`)  
**Database:** `data/processed/uds.db`

> Generated from the live schema, so it cannot drift from the database. Contains structure and category names only — no student verbatims.

---

## 1. Source → model mapping

The source workbook has 12 columns in a single sheet. This is where each one goes.

| Source column | Becomes | Treatment |
|---|---|---|
| `Dummy ID` | `respondent.respondent_id` | De-identified key. Unique across all 23,286 rows. |
| `Do you feel Northeastern students…` | `response.raw_text` / `clean_text` | Verbatim preserved exactly; a normalized copy is used for matching. |
| `Year` | `respondent.survey_year` | Parsed to integer. |
| `CAMPUS_DESC` | `respondent.campus` (+ `campus_raw`) | Mapped to canonical campus. Ambiguous bare `CA` kept as its own honest label rather than guessed. |
| `COLLEGE_DESC` | `respondent.college` (+ `college_raw`) | 16 raw spellings reconciled to 9 colleges. |
| `MAJOR_DESC` | `respondent.major` | Whitespace-normalized only. |
| `DEGREE_DESC` | `respondent.degree` | Whitespace-normalized only. |
| `GENDER_DESC` | `respondent.gender` | `Not Available` and `Not Reported` kept distinct — they mean different things. |
| `IPEDS_RACE_NAME` | `respondent.race` | Truncations repaired; code `99` treated as missing. |
| `PROGRAM_DESC` | `respondent.program` | Whitespace-normalized only. |
| `STUDENT_LEVEL_DESC` | `respondent.student_level` + `level_group` | Truncations repaired; rolled up to UG / Grad / Law. |
| `APPROX_AGE_AT_GRADUATION` | `respondent.age_at_graduation` | Integer or NULL. Only 4 of 11 years have it. |

**Derived in this project, not present in the source:** all theme, stance and sentiment labels, every `is_*` response flag, and both coverage tables.

## 2. Conventions

- **Missing data is the literal string `Not Available`**, never NULL and never blank, in every categorical field. Unavailable data stays countable and reportable instead of silently dropping out of a denominator. The one exception is `age_at_graduation`, which is numeric and uses NULL.
- **Nothing is deleted.** Blank responses, non-answers and duplicates are loaded and flagged, so the denominator behind any percentage is an explicit choice made at query time.
- **Raw values are kept beside normalized ones** (`*_raw` columns) so every normalization decision can be audited or reversed.
- **Every derived label carries provenance** — method, model version, run, and the evidence span it came from.

## 3. Tables

### `survey`

*One row per survey instrument. Lets a second survey be added without touching query code.*

**Rows:** 1

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `survey_id` | TEXT | no | PK | Stable key for the survey instrument. |
| `survey_name` | TEXT | no |  | Human-readable survey name. |
| `year_min` | INTEGER | yes |  | Earliest survey year present. |
| `year_max` | INTEGER | yes |  | Latest survey year present. |

### `dataset`

*One row per ingested file: source fingerprint, column mapping and validation result.*

**Rows:** 1

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `dataset_id` | TEXT | no | PK | Key from the dataset config (`config/datasets/*.yaml`). |
| `survey_id` | TEXT | no |  | Parent survey. |
| `source_file` | TEXT | no |  | Path of the file that was ingested. |
| `source_sha256` | TEXT | no |  | Fingerprint of the exact file, so a build can be traced to its input. |
| `source_format` | TEXT | no |  | `xlsx` or `csv`. |
| `config_path` | TEXT | no |  | Dataset config used. |
| `is_synthetic` | INTEGER | no |  | 1 only for made-up demo/test data. Cloud AI providers may receive response text only from synthetic datasets unless written approval is on file. |
| `column_mapping` | TEXT | no |  | JSON: which source column fed each field. |
| `n_rows` | INTEGER | no |  | Data rows read (completely empty rows excluded). |
| `ingested_at` | TEXT | no |  | UTC time of the build. |
| `validation_status` | TEXT | no |  | `passed` / `passed_with_warnings`. A failed validation never reaches the database. |
| `validation_report` | TEXT | no |  | JSON validation report — counts, column names and row numbers only, no response text. |

### `question`

*One row per question within a survey.*

**Rows:** 1

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `question_id` | TEXT | no | PK | Stable key for one question within a survey. |
| `survey_id` | TEXT | no |  | Parent survey. |
| `question_text` | TEXT | no |  | Full question wording as presented to respondents. |
| `question_type` | TEXT | no |  | `open_ended` for free-text questions. |

### `respondent`

*One row per respondent, carrying all demographics. Normalized values sit beside the raw source strings.*

**Rows:** 23,286

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `respondent_id` | TEXT | no | PK | De-identified respondent key — the `Dummy ID` from the source workbook, or a generated `G-…` ID when the source has none. No direct identifiers exist anywhere in this database. |
| `survey_year` | INTEGER | no |  | Survey year (2016–2026). |
| `id_is_generated` | INTEGER | no |  | 1 = the source had no ID for this row, so a stable one was generated from the row's content. |
| `college` | TEXT | no |  | Normalized college name, reconciled across years. |
| `college_raw` | TEXT | yes |  | College exactly as it appeared in the source, kept so every normalization decision is auditable. |
| `campus` | TEXT | no |  | Normalized campus. Unavailable for 2016–2022. |
| `campus_raw` | TEXT | yes |  | Campus as supplied. |
| `major` | TEXT | no |  | Major as supplied (whitespace-normalized only). |
| `degree` | TEXT | no |  | Degree as supplied. All of 2016 is `Not Available`. |
| `program` | TEXT | no |  | Program as supplied. 671 distinct values. |
| `gender` | TEXT | no |  | `Male` / `Female` / `Not Reported` / `Not Available`. Binary only — no non-binary category exists in the source. All of 2017 is `Not Available`. |
| `race` | TEXT | no |  | IPEDS race/ethnicity category, truncations repaired. 98.3% missing in 2018. **Not a citizenship field.** |
| `student_level` | TEXT | no |  | Detailed level, e.g. `Graduate (CPS)`. |
| `student_level_raw` | TEXT | yes |  | Level as supplied, including truncated forms. |
| `level_group` | TEXT | no |  | Coarse roll-up — `Undergraduate` / `Graduate` / `Law` / `Not Available`. Use this for undergrad vs graduate comparisons. Unavailable for 2016 and 2017. |
| `age_at_graduation` | INTEGER | yes |  | Approximate age. NULL where absent — present only in 2017, 2019, 2023, 2026. |

### `response`

*One row per answer to one question. **Nothing is deleted** — blanks, non-answers and duplicates are retained and flagged.*

**Rows:** 23,286

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `response_id` | INTEGER | no | PK | Surrogate key for one answer to one question. |
| `respondent_id` | TEXT | no |  | Who answered. |
| `survey_id` | TEXT | no |  | Parent survey. |
| `question_id` | TEXT | no |  | Which question. |
| `survey_year` | INTEGER | no |  | Denormalized for query convenience. |
| `dataset_id` | TEXT | yes |  | Which ingested file this came from (see `dataset`). |
| `source_row` | INTEGER | yes |  | Row number in the source file (header = row 1), so any answer can be found in the original export. |
| `raw_text` | TEXT | yes |  | **The verbatim exactly as supplied.** Never edited. This is the evidence of record and what gets quoted. NULL when blank. Read with automatic missing-value detection off, so an answer like “None” is kept as typed. |
| `clean_text` | TEXT | yes |  | Whitespace- and unicode-normalized copy used for pattern matching only. |
| `word_count` | INTEGER | no |  | Words in `clean_text`. |
| `char_count` | INTEGER | no |  | Characters in `clean_text`. |
| `is_blank` | INTEGER | no |  | 1 = no text at all. Retained, not deleted. |
| `is_non_answer` | INTEGER | no |  | 1 = text present but carries no content — “none”, “n/a”, “idk”, punctuation only. |
| `is_analyzable` | INTEGER | no |  | 1 = neither blank nor a non-answer. **Standard denominator for theme percentages.** |
| `is_short` | INTEGER | no |  | 1 = ≤3 words. ~24% of analyzable responses. |
| `is_detailed` | INTEGER | no |  | 1 = ≥11 words (the corpus median). |
| `text_hash` | TEXT | yes |  | Case- and punctuation-insensitive fingerprint, for duplicate detection only. |
| `dup_group_n` | INTEGER | no |  | How many responses share this exact text. |
| `is_dup_repeat` | INTEGER | no |  | 1 = a later occurrence of text seen earlier. **Flag only — duplicates are never deleted**, because they are overwhelmingly different people giving the same short answer. |

### `pii_flag`

*Responses that **may** contain personal details, by type only. Pattern-based; a review aid, not proof. The response text is never altered.*

**Rows:** 12

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `response_id` | INTEGER | no | PK | Response that may contain personal details. |
| `pii_type` | TEXT | no | PK | `email` / `url` / `ssn` / `phone` / `id_number` / `social_handle` / `person_name`. |
| `n_matches` | INTEGER | no |  | How many matches of that type. The matched text itself is never stored. |

### `coding_scheme`

*The coding scheme version in force and whether UDS approved it.*

**Rows:** 1

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `scheme_version` | TEXT | no | PK | Version of the coding scheme (categories + stance and sentiment values). |
| `status` | TEXT | no |  | `approved` or `draft`. Computed: an approved scheme whose categories were edited afterwards reports `draft`. |
| `multi_label` | INTEGER | no |  | 1 = a response may carry several categories (approved by UDS). |
| `approved_by` | TEXT | yes |  | Who approved it. |
| `approved_on` | TEXT | yes |  | Approval date. |
| `content_hash` | TEXT | no |  | Fingerprint of codes, labels and definitions. |
| `status_reason` | TEXT | no |  | Plain-English explanation of the status. |
| `recorded_at` | TEXT | no |  | When this build recorded it. |

### `theme`

*The theme taxonomy, loaded from `config/taxonomy.yaml`.*

**Rows:** 14

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `theme_code` | TEXT | no | PK | Stable machine key. Never change once data is labelled. |
| `label` | TEXT | no |  | Display name. |
| `definition` | TEXT | yes |  | The coding rule a human reviewer applies. |
| `version` | TEXT | yes |  | Taxonomy version. |

### `response_theme`

***Many-to-many.** The heart of the model: one response can carry several themes, each with a four-valued presence judgment and its supporting evidence.*

**Rows:** 651,056

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `response_id` | INTEGER | no | PK | Which response. |
| `theme_code` | TEXT | no | PK | Which theme. **One response may have many themes.** |
| `presence` | TEXT | no |  | `explicit` (stated outright) / `implicit` (strongly implied) / `not_mentioned` (checked for, genuinely absent) / `unclear` (ambiguous — needs a human). Four-valued by design: a missing label is never read as proof of absence. |
| `confidence` | REAL | yes |  | 0–1. Absence in a very short answer gets low confidence, because “Yes” tells us little. |
| `evidence` | TEXT | yes |  | The exact span that triggered the label, with context, so every claim traces to the respondent's own words. |
| `method` | TEXT | no |  | `rules` / `llm` / `human`. |
| `model_version` | TEXT | no | PK | Classifier version. Part of the primary key, so a new version lands alongside the old rather than overwriting it. |
| `run_id` | INTEGER | yes |  | Links to `pipeline_run` for full provenance. |
| `needs_review` | INTEGER | no |  | 1 = routed to human review. |
| `reviewed_by` | TEXT | yes |  | Analyst who confirmed or overrode the label. |
| `reviewed_at` | TEXT | yes |  | When reviewed. |

### `response_stance`

*One row per response — does this person perceive an advantage?*

**Rows:** 46,504

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `response_id` | INTEGER | no | PK | Which response. |
| `stance` | TEXT | no |  | `yes` / `no` / `mixed` / `unclear` / `no_response` — does the respondent perceive an advantage? **`unclear` is never folded into `no`**, which would inflate the no-advantage figure. |
| `confidence` | REAL | yes |  | 0–1. Highest for a leading “Yes”/“No”. |
| `evidence` | TEXT | yes |  | Triggering span. |
| `method` | TEXT | no |  | Classifier family. |
| `model_version` | TEXT | no | PK | Classifier version. |
| `run_id` | INTEGER | yes |  | Provenance link. |
| `needs_review` | INTEGER | no |  | 1 = low confidence. |

### `response_sentiment`

*One row per response — evaluative polarity.*

**Rows:** 46,504

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `response_id` | INTEGER | no | PK | Which response. |
| `sentiment` | TEXT | no |  | `positive` / `neutral` / `negative` / `mixed`. **Independent of stance** — a flat “No” is a negative judgment delivered in neutral tone. |
| `score` | REAL | yes |  | +1 / 0 / −1 convenience encoding. |
| `confidence` | REAL | yes |  | 0–1. Lower when inferred from stance rather than observed in the wording. |
| `evidence` | TEXT | yes |  | Triggering span. |
| `method` | TEXT | no |  | Classifier family. |
| `model_version` | TEXT | no | PK | Includes the sentiment *definition* used, so labels produced under different definitions are never pooled. |
| `run_id` | INTEGER | yes |  | Provenance link. |
| `needs_review` | INTEGER | no |  | 1 = low confidence. |

### `field_coverage`

***Anti-hallucination.** Measured coverage per field per year, consulted before answering.*

**Rows:** 121

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `field_name` | TEXT | no | PK | Field being measured. |
| `survey_year` | INTEGER | no | PK | Year measured. |
| `n_total` | INTEGER | no |  | Respondents that year. |
| `n_populated` | INTEGER | no |  | Present AND not `Not Available`. |
| `pct_populated` | REAL | no |  | Percentage populated. |
| `is_usable` | INTEGER | no |  | 1 = at or above the 50% usability threshold. |

### `field_registry`

***Anti-hallucination.** Declared availability, including fields that do not exist at all.*

**Rows:** 15

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `field_name` | TEXT | no | PK | Field name. |
| `available` | INTEGER | no |  | 0 = the system must refuse to analyze this field. |
| `exists_in_source` | INTEGER | no |  | 0 = the field does not exist at all (e.g. citizenship). |
| `is_derived` | INTEGER | no |  | 1 = produced by this project, not supplied by UDS. |
| `note` | TEXT | yes |  | Why, and what to do instead. |

### `pipeline_run`

*Provenance for every ingest and classification run.*

**Rows:** 3

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `run_id` | INTEGER | no | PK | Run key. |
| `stage` | TEXT | no |  | `ingest` or `classify`. |
| `started_at` | TEXT | no |  | UTC start. |
| `finished_at` | TEXT | yes |  | UTC finish. |
| `method` | TEXT | yes |  | Method used. |
| `model_version` | TEXT | yes |  | Version produced. |
| `config_hash` | TEXT | yes |  | Fingerprint of the config files (including the dataset config), so you can always tell whether two label sets were produced under the same rules. |
| `source_file` | TEXT | yes |  | Input file. |
| `n_rows_in` | INTEGER | yes |  | Rows read. |
| `n_rows_out` | INTEGER | yes |  | Rows written. |
| `notes` | TEXT | yes |  | Free text. |

### `response_aspect_sentiment`

*Sentiment toward EACH category a response mentions (e.g. positive about co-op, negative about cost).*

**Rows:** 0

| Column | Type | Null | Key | Description |
|---|---|---|---|---|
| `response_id` | INTEGER | no | PK | Which response. |
| `theme_code` | TEXT | no | PK | Which category the sentiment is about. |
| `sentiment` | TEXT | no |  | `positive` / `neutral` / `negative` toward that category. |
| `method` | TEXT | no |  | Method that produced it (e.g. `llm`). |
| `model_version` | TEXT | no | PK | Method version. |
| `run_id` | INTEGER | yes |  | Provenance link. |

## 4. Views

### `v_response_full`

The analysis-ready join used by most queries: response text, flags, respondent demographics, stance and sentiment in one row. **One row per response:** stance and sentiment come only from the active label version (`analytics.label_version`, stored in the one-row `active_label` table and kept in sync by `db.connect()`). Several label versions are stored side by side, so joining the label tables without a version filter multiplies rows. Themes are **not** joined here, because doing so would multiply rows and silently break counts — join `response_theme` explicitly when you need it.

## 5. Controlled vocabularies

### Theme codes

| Code | Label | Definition |
|---|---|---|
| `academics_curriculum` | Academics / Curriculum / Faculty | References academic rigor, quality of teaching, faculty, coursework or the curriculum itself as the advantage. |
| `alumni_network` | Alumni Network | Specifically references alumni or the alumni network. |
| `brand_reputation` | Brand / Reputation / Prestige | References Northeastern's name recognition, reputation, prestige, rankings or how employers perceive the institution. |
| `career_job_placement` | Career Readiness / Job Placement | References employment outcomes: getting hired, job search, job market competitiveness, employability, resume strength, or being prepared for the workforce. |
| `co_op_experiential` | Co-op / Experiential Learning | Mentions Northeastern's co-op program, experiential learning, or internships as a point of difference. This is the single most common theme in the corpus. |
| `disadvantage_mentioned` | Disadvantage / Criticism Raised | The respondent volunteers a drawback - cost, tuition, debt, burnout, lost time, weaker academics, administrative problems - whether or not they also name an advantage. Supports the client question "Were any disadvantages mentioned alongside the advantages?" |
| `global_international` | Global / Study Abroad Experience | References international experience, study abroad, global programs or Northeastern's Dialogue of Civilizations. |
| `maturity_independence` | Maturity / Confidence / Adaptability | References personal growth outcomes: maturity, independence, confidence, adaptability or self-direction gained through the program. |
| `networking_connections` | Networking / Industry Connections | Mentions professional networks, industry contacts, employer relationships or connections built through the university. |
| `no_advantage` | No Advantage Asserted | The respondent states there is no advantage, or denies a meaningful difference from non-Northeastern peers. Detected primarily by the STANCE classifier rather than keywords; this theme records the substantive claim. |
| `skills_professional_soft` | Professional / Soft Skills | Mentions communication, teamwork, professionalism, workplace etiquette, time management, leadership or other interpersonal capabilities. |
| `skills_technical` | Technical / Hard Skills | Mentions concrete technical or domain skills - programming, lab, engineering, analytical or software proficiency. |
| `uncertain_unknown` | Uncertain / Don't Know | The respondent expresses genuine uncertainty rather than a yes or no. Kept separate so these are never silently counted as "no". |
| `work_experience` | Real-World / Professional Work Experience | Mentions accumulated real-world, professional, industry or full-time work experience as the advantage. Distinct from co_op_experiential: this is the OUTCOME (having experience) rather than the PROGRAM that produced it. Many responses carry both. |

### Presence values (`response_theme.presence`)

| Value | Meaning |
|---|---|
| `explicit` | Stated outright. |
| `implicit` | Strongly implied. |
| `not_mentioned` | Checked for and genuinely absent — **not** the same as “never assessed”. |
| `unclear` | Ambiguous; routed to human review. |

### Stance values (`response_stance.stance`)

| Value | Meaning |
|---|---|
| `yes` | Perceives an advantage. |
| `no` | Perceives no advantage. |
| `mixed` | Qualified — names an advantage and a reservation. |
| `unclear` | Genuine uncertainty (“not sure”, “depends”). **Never counted as `no`.** |
| `no_response` | Blank or non-answer. |

### Category values observed

**`college`** — `Bouvé College of Health Sciences`, `College of Arts, Media and Design`, `College of Engineering`, `College of Professional Studies`, `College of Science`, `College of Social Sciences and Humanities`, `D'Amore-McKim School of Business`, `Khoury College of Computer Sciences`, `School of Law`

**`level_group`** — `Graduate`, `Law`, `Not Available`, `Undergraduate`

**`gender`** — `Female`, `Male`, `Not Available`, `Not Reported`

**`race`** — `American Indian or Alaska Native`, `Asian`, `Black or African American`, `Hispanic or Latino`, `Native Hawaiian or Pacific Islander`, `Non-Resident Alien`, `Not Available`, `Race and Ethnicity Unknown`, `Two or more Races`, `White`

## 6. Query recipes

The denominator is the thing to get right. These are the correct forms.

**Percentage of respondents mentioning a theme**

```sql
SELECT ROUND(100.0 * COUNT(DISTINCT t.response_id)
            / (SELECT COUNT(*) FROM response WHERE is_analyzable = 1),
            1) AS pct
  FROM response_theme t
  JOIN response r ON r.response_id = t.response_id
 WHERE t.theme_code = 'co_op_experiential'
   AND t.presence IN ('explicit','implicit')
   AND r.is_analyzable = 1;
```

**Advantage vs no advantage** — report `unclear` separately rather than folding it into either side.

```sql
SELECT s.stance, COUNT(*) AS n,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct
  FROM response_stance s
  JOIN response r ON r.response_id = s.response_id
 WHERE r.is_analyzable = 1
 GROUP BY s.stance ORDER BY n DESC;
```

**Undergraduate vs graduate** — note the year exclusion.

```sql
SELECT p.level_group, COUNT(DISTINCT t.response_id) AS mentions
  FROM response_theme t
  JOIN response   r ON r.response_id  = t.response_id
  JOIN respondent p ON p.respondent_id = r.respondent_id
 WHERE t.theme_code = 'networking_connections'
   AND t.presence IN ('explicit','implicit')
   AND r.is_analyzable = 1
   AND p.level_group != 'Not Available'
   AND r.survey_year NOT IN (2016, 2017)   -- level unavailable
 GROUP BY p.level_group;
```

**Check a field is usable before analyzing it**

```sql
SELECT survey_year, pct_populated, is_usable
  FROM field_coverage WHERE field_name = 'campus'
 ORDER BY survey_year;
```
