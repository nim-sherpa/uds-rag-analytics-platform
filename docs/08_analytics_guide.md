# Analytics guide (Phase 4)

The analytics layer turns the labeled database into numbers that are safe to
report. Code computes every number; a language model never produces a
statistic. Code lives in `src/uds/analytics/`.

## The pieces

| File | What it does |
|---|---|
| `guard.py` | **Availability guard.** Before any field is used: does it exist, and for which years is it recorded? Returns `usable`, `partial` (some years dropped, with the reason) or `unavailable` (with the reason). Never substitutes another field. |
| `frame.py` | Loads one row per response with the respondent's fields and the labels from **one** label version. Adds program group and degree level from the approved roll-up. No response text. |
| `queries.py` | The analysis functions (below). Every one returns a `Result` with the table, the base, the years used, significance tests and every caveat that applies. |
| `stats.py` | Wilson confidence intervals, chi-square with Cramér's V effect size, Cochran-Armitage trend test, Holm adjustment. |

## Functions

| Function | Answers | Example |
|---|---|---|
| `distribution(conn, "stance" \| "sentiment", by=...)` | Stance or sentiment mix, optionally by group | `distribution(conn, "stance", by="level_group")` |
| `theme_share(conn, themes=..., by=...)` | % of responses mentioning each category | `theme_share(conn, by="college")` |
| `trend(conn, metric, value)` | Share per survey year, with a trend test | `trend(conn, "theme", "co_op_experiential")` |
| `response_length(conn, by=...)` | Very short / moderate / detailed answers | `response_length(conn, by="gender")` |
| `category_sentiment(conn)` | How positively each category is discussed | Gemini labels only |
| `overview(conn)` | Corpus counts for a scope | |

All take `filters={"college": "College of Science"}` (case-insensitive exact
values) and `years=[2023, 2024]`.

Fields that can be grouped or filtered: survey year, college, major, program,
**program group**, **degree level**, degree, gender, race, undergraduate vs
graduate (`level_group`, aliases `ug_vs_grad`, `student_level`), campus, age
at graduation.

## Rules built in

| Rule | Where |
|---|---|
| Denominator is **analyzable responses** (blank and non-answers excluded) unless stated | every `Result.denominator` |
| Years where a field isn't recorded are dropped, and the result says so (UG/Grad: no 2016-17; gender: no 2017; race: no 2018; degree: no 2016; campus: 2023-26 only; age: 2017, 2019, 2023, 2026 only) | `guard.check` reads `field_coverage` |
| Citizenship and international status are refused; nothing stands in for them | `guard.check` reads `field_registry` |
| Groups under **30 responses** are not shown (unstable, and could identify people) | `analytics.min_cell_size` |
| Every percentage has a 95% Wilson interval | `stats.wilson` |
| Group comparisons get a chi-square test **and an effect size**; with ~20,000 responses a negligible gap is still "significant", so the result warns when that happens | `stats.chi_square`, `stats.effect_size` |
| Several categories tested at once are Holm-adjusted | `stats.holm` |
| Only **one label version** is ever counted (the database also holds ML and AI runs) | `analytics.label_version` |

## Which labels are used

`config/settings.yaml`:

```yaml
analytics:
  label_version: "llm-gemini-gemini_3.5_flash_lite-p3"
```

Switched from the rules labels on 2026-12-06 after the full Gemini v3 run was
verified (23,207 of 23,218 analyzable responses; 11 held back on purpose and
left out with a caveat). Gemini also provides per-category sentiment, which
the rules labels don't. To go back, set it to `rules-v1.0-sent_evaluative`.
Ignore `...-p3-b40check` (a batch-size check on the test set only).

## Report

```bash
python scripts/run_analytics_report.py
```

Writes `data/processed/reports/analytics_report.md`: the core questions with
tables, tests and caveats. It stays local (aggregate results from NDA-covered
data go to UDS through their channel, not GitHub).

## Semantic layer: similar answers and theme discovery

Code in `src/uds/semantic/`. **Everything runs on this computer**: a small
embedding model (`sentence-transformers/all-MiniLM-L6-v2`, downloaded once)
turns each answer into a vector of 384 numbers that captures its meaning.
No response text goes to any service. Vectors are cached per distinct text in
`data/vectors/` (git-ignored; vectors can leak content, so they're treated as
sensitive data).

| Piece | What it does |
|---|---|
| `embed.embed_all(conn)` | Embeds every distinct analyzable answer not yet cached (~30 s for all 17,925 the first time) |
| `embed.similar(conn, query="...", k=10)` | The answers closest in meaning to a phrase, or to an existing answer (`response_id=`). Identical texts are returned once with how many people wrote them. Optional `years=` and `response_ids=` restrict the pool. This is the starting point for Phase 5 (RAG). |
| `topics.discover(conn, "bertopic" \| "kmeans")` | Groups similar answers **without** the approved categories, to show what the scheme might miss |

### How theme discovery works

1. Only answers of 4+ words are used: "Co-op" or "No" carry no theme structure,
   and the labels already cover them.
2. **BERTopic** squeezes the vectors to 5 dimensions (UMAP), finds dense
   groups (HDBSCAN, "leaf" mode, at least 50 answers), and leaves loose answers
   unassigned. **K-means** (20 groups, everything assigned) is the simpler
   comparison. Keywords for each group come from class-based TF-IDF: the words
   most distinctive of that group.
3. Each group is compared with the approved labels: its closest category, and
   the **share of its answers with no category at all**. A high share means
   either a theme the scheme is missing or a labeling weakness.
4. Each group's share per year gets a trend test (rising/falling at p < 0.01).

Results go to `discovered_theme`, `response_cluster` and `discovery_run`.
They **never** change the approved labels.

```bash
python scripts/run_theme_discovery.py
```

writes `data/processed/reports/theme_discovery_review.xlsx` (start with the
"Candidate gaps" tab). The Examples tab contains response text, so the file
stays local.

### Settings chosen (2026-12-06)

| Setting | Groups | Unassigned | Largest group | Silhouette |
|---|---:|---:|---:|---:|
| HDBSCAN "eom", min 40 | 19 | 1% | 5,201 | 0.015 |
| HDBSCAN "leaf", min 40 | 71 | 51% | 435 | 0.083 |
| **HDBSCAN "leaf", min 50 (chosen)** | **55** | **53%** | 460 | **0.103** |
| K-means, k = 20 | 20 | 0% | 1,786 | 0.091 |

"eom" produced two catch-all groups of ~5,000 answers. "Leaf" gives tight,
distinct groups, which is what discovery needs; the unassigned half are
answers that don't sit in any dense group. The two methods agree moderately
(adjusted Rand index 0.41). Short survey answers overlap heavily, so low
silhouette values are expected.

## Findings to report carefully

### Criticism rose in 2024–26 (checked 2026-12-06)

Share of answers labelled "criticism / disadvantage mentioned" (Gemini v3):
5–8% a year in 2019–23, then 15–16% in 2024–26.

| | 2019–23 | 2024–26 |
|---|---|---|
| Raw share | 5–8% | 15–16% |
| Adjusted to the 2019–23 mix of level, answer length and college | 5–8% | 10–11% |
| Stance "no", Gemini labels | 11–16% | 25–28% |
| Stance "no", rules labels (independent of Gemini) | 9–13% | 18–20% |

- **About half the jump is who answered and how much they wrote.** From
  2024, answers got longer (median 9–11 words before, 14–15 after; 21+ words
  went from about a quarter to over a third) and graduate students became a
  larger share (41–49% in 2019–22, 53–61% after). Longer answers and
  graduate students mention criticism more.
- **The other half looks real.** After adjusting, the share still roughly
  doubles, criticism is up within every length band of 11+ words and within both
  undergraduates and graduates, and the rules labels show the same rise in
  "no" answers, so it isn't a Gemini labelling artifact.
- **Ask UDS what changed in 2024.** The question wording in the data is the
  same every year, but the sudden jump in answer length suggests the survey
  itself changed (required field, placement, platform, invitation wording).
  Until that's known, report the rise with both the raw and adjusted figures
  and this caveat.
- 2016–18 aren't comparable: no level field in 2016–17, and 2018 is almost
  all graduate students.

## Checks

`tests/test_semantic.py` checks the embedding cache, search and discovery
with a fake offline model (no download). `tests/test_analytics.py` runs the guard and every function on a synthetic
database with known answers, and checks the real database against the
handoff figures (23,286 responses; stance 17,004 / 2,869 / 944 / 2,401;
length mix 24.2 / 23.4 / 52.3%).
