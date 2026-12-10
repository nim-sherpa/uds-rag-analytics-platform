# 10 — Assistant guide (Phase 6)

How a plain-English question becomes an answer, who writes which part, and
how the AI-written part is checked. Code: `src/uds/assistant/`. Settings and
vocabulary: `config/assistant.yaml`. Response rules:
`docs/05_limitation_response_design.md`.

```bash
python scripts/ask.py "How do undergrads and grad students compare on co-op?"
python scripts/ask.py --no-ai "Has criticism increased over time?"   # no AI call
python scripts/ask.py                                                # interactive
python scripts/run_assistant_eval.py [--ai]                          # 42-question check
```

---

## 1. The pipeline

```
question
  │
  ▼
Router (code, rules in config/assistant.yaml)
  privacy? outside the survey? missing field? vague?   → cannot / clarify
  otherwise a plan: intent, categories, grouping, filters, years, flags
  │
  ▼
Availability guard (Phase 4)  field missing or not in those years → cannot
                              some years dropped → partial
  │
  ├─► Analytics (Phase 4): counts, %, confidence ranges, significance tests
  ├─► Quotes (Phase 5): by label for categories and opinions, by search for topics
  │
  ▼
Facts (code): the numbers, what they measure, which change-words are allowed,
              the template sentence and the chart title
  │
  ├─► Charts (code): type chosen from the result's shape
  ├─► Data note, limitation text, alternatives (code)
  └─► Key insight + follow-ups (Gemini) ──► Validator ──► pass: use it
                                                     └──► fail: retry once,
                                                          then template sentence
```

### Who writes what

| Part | Written by |
|---|---|
| Status (answered / partial / limited / cannot / clarify) | Code |
| Numbers, tables, charts, chart titles | Code |
| Quotes (chosen and inserted by ID) | Code |
| Data note (only what helps read this answer; see §4b) | Code |
| Every limitation answer: why, and what I can show instead | Code |
| **Key insight (1–2 sentences)** | **Gemini**, validated; template if it fails |
| **Follow-up questions** | **Gemini**, validated and checked answerable; code fills the rest |

Gemini never decides what is computed, whether a question can be answered,
or which quotes are shown.

### Statuses

| Status | When | Example |
|---|---|---|
| ✅ answered | data fully supports it | "What % mention co-op?" |
| ⚠️ partial | some years dropped (field not recorded), or a cause-and-effect question answered as "what people said" | "Undergrads vs grads on co-op" (no level in 2016–17) |
| 🔍 limited | in scope but fewer than 10 answers: quotes only, no % | a rarely mentioned topic |
| ⛔ cannot | field missing, outside the survey, identifying a person, no evidence | citizenship, salary, "student 12345", dining |
| ❓ clarify | too vague | "Do responses differ?" → choose a comparison |

---

## 2. The router

Rules, not AI, so the same question always gets the same analysis and
every routing decision is testable. `config/assistant.yaml` holds the
words for each category, group field, filter value, missing field and
out-of-scope topic.

- Longest phrase wins: "alumni network" is the alumni category, not
  networking.
- Two values of one field ("women … men") = compare by that field; one value
  ("graduate students") = a filter.
- A place after "about" is a topic to search, not a filter: "What did people
  say about the Toronto campus?" searches for Toronto.
- Years: "since 2020", "2019–2022", "before 2018", "last 3 years", "last
  year", "compare 2019 and 2024" (two years → before/after chart).
- A comparison with no measure ("How do responses differ by college?")
  compares the headline measure: the share saying graduates have an advantage.
- Follow-ups keep the previous question's filters and years unless the new
  question sets its own.
- **Opinions about something unmeasured** (added 2026-12-07). "How do
  students feel about X?" used to be answered with the tone of *all*
  answers when X wasn't a category, silently dropping X. Now:
  - Campus-life topics the survey doesn't cover (weather, dining, parking,
    housing, athletics) are in `out_of_scope` and refused straight away.
  - Otherwise the router picks out X. If X is a category, group or one of the
    `general_subjects` ("Northeastern", "overall", "their time here"), the
    question is answered as before.
  - If not, the quote search checks how many answers discuss X: fewer than 10
    → can't answer (with "What do graduates say about X?" offered when there
    are some); 10 or more → clarify, offering the quotes about X or the
    overall tone. No figure is given for X either way.
  - If that check can't run, the overall answer is given and the data note
    says X isn't one of the categories.

---

## 3. What Gemini gets, and what's checked

**Sent:** the question, the computed facts (what the numbers measure,
the figures, whether tests are significant, which change-words are
allowed) and up to 5 quotes, with no IDs and no demographics. Before a
quote is sent:

- answers flagged for personal details are dropped;
- the rest are scrubbed, and names are replaced with [NAME].

Every request goes through the data-protection gate (`src/uds/llm/gate.py`)
and is recorded in the send log, which holds IDs and counts only.

**Validator** (`validate.py`); an insight passes only if:

| Check | Rule |
|---|---|
| Numbers | every number is a computed figure (exact, or rounded to 0–1 decimals) or a year in scope |
| No derived arithmetic | no number words or fractions ("half", "two", "doubled", "majority") |
| Change words | rose/increased only for a significant upward trend; fell/declined only for a significant downward one |
| Comparisons | higher/lower/more/less only where supported; "A more than B" must match the figures |
| Significance | "significant" only if a test was significant; "no change" only if none was |
| Measure | must name what was measured; "participation", "agreement", "satisfaction", "outcomes" are rejected (the survey records what people wrote) |
| Style | ≤ 2 sentences, ≤ 60 words, no quotation marks, no all-caps, no worded brackets |
| Scope | no cause-and-effect wording, links or outside sources |

Follow-ups must be short questions with no new numbers. The router must be
able to answer them: anything about citizenship, salary or a vague "the
results by college" is dropped, and code-made follow-ups fill the gap.

---

## 4. Charts (code-chosen, Ask Husky rules)

| Result shape | Chart |
|---|---|
| Ranking of categories | sorted horizontal bar |
| Share per year | line with confidence band, gaps for excluded years |
| One measure across groups | grouped bar |
| A mix (stance, sentiment, length) | 100% stacked bar |
| Two years compared | dumbbell |
| One number | stat tile |

Charts are specifications (type, finding as title, n, rows); `figures.py`
draws them in the NU palette (see `docs/11_ask_husky_guide.md` §5).

---

## 4b. Data note: only what helps (decided 2026-12-06, updated 2026-12-07)

The data note is short and specific to the answer: one line each, shown only
when it applies (base and filters, filters kept from the last question,
years left out, a partial year, hidden groups, the accuracy of the measure,
the trend and quotes reminders, the label version). The full table is in
`docs/11_ask_husky_guide.md` §2.

The accuracy figures are **read from the latest evaluation of the active
labels** (`review.db`, `eval_run`, test set) by `assistant/accuracy.py`, not
written into config; the wording is in `config/assistant.yaml`
(`answer.reliability`, with `{stance}`, `{sentiment}`, `{themes}`, `{n}`).

There is no data note on "can't answer" or "clarify" replies.

## 5. Results (2026-12-06, re-run 2026-12-07)

`python scripts/run_assistant_eval.py`: 48 questions (the SOW list plus tricky
ones: citizenship, international students, salary, ranking, student IDs,
campus in 2019, 2012, dining, causal and vague questions, and since
2026-12-07 six "how do students feel about X" questions). The Gemini column
is from the 42-question run of 2026-12-06.

| Check | Template only | With Gemini |
|---|---|---|
| Status correct | 48/48 | 42/42 |
| Analysis chosen correctly (intent / categories / grouping) | 28/28, 10/10, 6/6 | 26/26, 10/10, 6/6 |
| Follow-ups and alternatives answerable | 48/48 | 42/42 |
| AI insight passed validation | — | 26/26 number answers (an earlier run had 24/26; both failures were harmless bracketed figures, which are now allowed) |

What validation caught during development, all now rejected automatically:
- an insight calling criticism figures "agreement regarding student advantages";
- an insight calling co-op mentions "participation in co-op";
- vague wording ("the survey results");
- copied instruction text in capitals.

---

## 6. Limitations

- **The router is rule-based.** It covers the SOW questions and common
  wording; unusual phrasing can be mis-routed (usually to a quote search,
  which is safe but less useful). New wording is a config edit.
- **"Feel about X" relies on the quote search's floor.** A loosely related
  match can count as evidence ("campus security" matches answers about job
  security), so a few off-topic subjects get a clarify reply instead of a
  refusal. Neither gives a figure for X.
- **The validator checks numbers, directions and wording, not every
  meaning.** A correct figure attached to the wrong group in a sentence that
  doesn't say "than" isn't caught; nor is a subtle paraphrase. The template
  is always available as the safe answer (`insight.enabled: false`).
- **Significant is not the same as important.** With 20,000+ answers, tiny
  gaps pass the test. Templates state the effect size; the AI may omit it.
- **One question per turn.** Multi-part questions ("co-op by college and
  year") answer the first part.
- **Quotes go to Gemini** (scrubbed, names redacted, flagged ones held back)
  under the approved paid tier. Turn the AI off with `--no-ai` or
  `insight.enabled: false` for a fully local assistant.
- **Each answer takes about 1 second with Gemini**, and about 0.1 seconds
  without (after the first question loads the embeddings).
