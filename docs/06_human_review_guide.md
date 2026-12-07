# Human Review Guide: What You and Your Teammate Will Do, and When

**Drafted:** 2026-11-23. **Updated 2026-11-24:** labeling is now done by
**four annotators** (Halim, Shivanshi, Hai, Noza): calibration by all four,
shared test items by rotating pairs (agreement measured with Fleiss' kappa),
everything else split evenly, about 180 responses each. The team-facing
instructions are in `docs/07_annotator_guide.md`; the two-person split
described below is superseded.

## Before anything: access check
Every reviewer reads real student responses. **Your teammate must be covered
by the same NDA / student confidentiality agreement**, and review happens
either on an authorized machine or through a copy of the data handled under
the same rules. Labels are saved by response ID only, so label files never
contain response text.

---

## Why human review is needed

All classification and sentiment labels today are produced by the project's
own rules. Nobody has checked how often they're right. Human review gives us:
1. **Ground truth**, so we can measure accuracy and pick the best method
   (rules vs VADER vs transformer vs LLM).
2. **A defensible number** for UDS: "labels agree with human reviewers 89%
   of the time" *(illustrative)*.
3. **Corrections** that override the model wherever a human has checked.

---

## The five review tasks at a glance

| # | Task | Phase | When it's needed | Effort per person | Blocks |
|---|---|---|---|---|---|
| 1 | **Calibration round** | 3 (start) | Day 1 of Phase 3 | ~1 h | Task 2 |
| 2 | **Reference set labeling** (lighter plan) | 3 | Right after calibration; ~1 week window | ~2 h | Choosing classification + sentiment methods |
| 3 | ~~Theme discovery review~~ **Closed 2026-12-06: not needed** (no gaps on the Gemini labels; see `docs/04` decisions) | 4 | After clustering runs | ~1–1.5 h | Emerging-themes report |
| 4 | **Search relevance check** | 5 | After the first search index | ~1–1.5 h | Choosing the search setup |
| 5 | **Assistant answer review** | 6 + 8 | After the assistant works end-to-end; again at the final evaluation | ~1.5–2 h each time | Final evaluation report |
| ongoing | **Review queue** (low-confidence labels) | 7 onward | Whenever you have time; optional | open-ended | Nothing; it improves results |

**Total required: about 7–8 hours each**, spread across Phases 3–8 (about 3 hours of it in Phase 3).
**Task 2 is the big one, and it's the only one that holds up the build.**

---

## Task 1: calibration (Phase 3, ~1 hour)
**Goal:** make sure you both apply the coding scheme the same way *before*
the measured labeling starts.

1. Both of you label the **same 30 responses** in the labeling tool.
2. The tool shows where you disagreed.
3. Discuss each disagreement together for ~30 min and write the decision as
   an **edge-case note** in the coding guide (e.g. "'experience' alone with no
   job context → not work experience"). The 14 approved categories don't
   change; only the guidance on applying them does.

These 30 responses are **not** used in the accuracy numbers.

## Task 2: reference set labeling (Phase 3, ~2 hours each), lighter plan
**Goal:** a human-labeled set of **500 responses** to measure every method
against. It has two parts with different rules.

**How the 500 are picked:** a stratified sample spread across years,
colleges, undergrad/grad and answer length. Rare categories (alumni
network, global experience) get extra examples, otherwise there would be too
few to measure. The sampling weights are recorded so overall accuracy can
be corrected for this.

| Set | Size | Who labels | Mode | Purpose | Time each |
|---|---|---|---|---|---|
| **Test set** | **200**: 100 overlap + 50 + 50 | Both of you label the 100 overlap independently; 50 solo each | **Blind:** model labels hidden | The official accuracy numbers, plus agreement between you (Cohen's κ). Never used for tuning. | ~1 h |
| **Tuning set** | 300: 150 each | One of you each | **Quick check:** model labels pre-filled; you fix mistakes (~10 s each) | Training and adjusting methods (e.g. the ML classifier, thresholds) | ~25 min |
| Settle disagreements | the 100 overlap only | Both, together | n/a | Agreed final labels for the overlap | ~30 min |

**Why two modes:** seeing the model's labels speeds people up but pulls them
toward agreeing with it. That's acceptable for tuning data but would inflate
the official score, so the test set is always labeled blind. **Do the blind
test set first**, so the pre-filled labels can't shape how you judge the
test responses.

**Why not let an AI label it:** the LLM is one of the methods being scored,
so AI-written answers would make the evaluation circular. Reading the
responses would also send confidential data to an external service without
UDS approval. Once approved, AI labeling becomes a *candidate method*
scored against your labels.

**For each response you mark:**
1. **Stance:** yes / no / mixed / unclear / no response
2. **Categories:** tick every category that applies (multi-label, as approved)
3. **Sentiment:** positive / neutral / negative / mixed (under the "judgment"
   definition; the tool explains the rule beside the buttons)
4. **Category sentiment (only for long responses, ~150 of them):** for each
   ticked category, positive / negative / neutral
5. Optional: a "hard case" flag and a note

**Rules while labeling:**
- **Test set: you will not see the model's labels.** If you did, you'd tend
  to agree with them, which would inflate the accuracy numbers.
- Tuning set: model labels are pre-filled; change anything that's wrong.
- Don't discuss overlap responses with each other until you've both finished.
- Most responses are short, so expect ~20–30 seconds each when labeling
  blind.

**After labeling (~30 minutes together):** go through the overlap responses
where you disagreed and agree a final label. The tool records both your
original labels (used for κ) and the agreed one (used as ground truth).

**What I produce from it:** accuracy, precision/recall/F1 per category,
macro and weighted averages, confusion matrices and κ, for every method.
Then a recommendation of which method to use where, for your sign-off.

## Task 3: theme discovery review (Phase 4, ~1–1.5 hours)

> **Closed 2026-12-06, not needed.** The re-run on the Gemini labels found no
> category gaps. Kept for reference if a new survey year shows gaps.

Clustering will find ~20–40 groups of similar responses. For each, you see
its top words and 5–10 example responses and pick one:
- **Already covered:** matches an existing category (note which).
- **Emerging theme:** something new worth reporting (give it a name).
- **Noise:** not meaningful.

Emerging themes are reported to UDS as **candidates**. They don't change the
approved scheme unless UDS approves a new version.

## Task 4: search relevance check (Phase 5, ~1–1.5 hours)
For ~30 test queries ("comments about alumni connections"), you mark each of
the top 10 results **relevant / partly / not relevant**: about 300 quick
judgments, split between you. This lets me compare search setups (with and
without keyword search, with and without reranking) using real numbers
instead of a feeling.

## Task 5: assistant answer review (Phases 6 and 8, ~1.5–2 hours each time)
For the ~50-question test set, rate each answer on:
- **Correct status** (answered / partly / limited / can't / clarify)
- **Faithful:** does the prose match the numbers and quotes shown?
- **Relevant quotes:** do the cited responses support the claim?
- **Tone:** direct, neutral, useful next step (per `05_limitation_response_design.md`)

Numbers are checked automatically. You're judging what code can't.

## Ongoing: the review queue (Phase 7 onward, optional)
- About **2,450 responses** are currently flagged as low-confidence for
  stance or sentiment. That's too many to review fully, and you don't need to.
- The Review screen sorts them by priority (lowest confidence first, and
  categories that feed headline numbers first).
- Each correction is saved with your name, the time and a reason. It
  **never overwrites** the model label; it's layered on top and shown as
  **"human-verified"** in the dashboard and in answers.

---

## Timeline view

```
Phase 3 ──┬─ Task 1 calibration (1h) ─┬─ Task 2: blind test set (1h) → quick-check tuning set (25m) ─┬─ agree on disagreements (30m)
          │                           │                                   └─► I compute metrics → you approve method choice
Phase 4 ──┴─ Task 3 theme review (1–1.5h)
Phase 5 ──── Task 4 relevance check (1–1.5h)
Phase 6 ──── Task 5 answer review, round 1 (1.5–2h)
Phase 7 ──── review queue goes live (optional, ongoing)
Phase 8 ──── Task 5 answer review, final (1.5–2h)
```

While you're labeling in Phase 3, I'll keep building the parts that don't
depend on it (VADER/transformer setup, analytics layer), so the labeling
week doesn't stall the project.

## The labeling app (built in Phase 3)

**Start it** (on the authorized machine, from the project folder):

```bash
streamlit run app/labeling.py
```

It opens at http://localhost:8501 and only accepts connections from this
computer. Streamlit's usage statistics are switched off.

**First time only:** put your names in `config/settings.yaml` under
`review: annotators:` (A and B). The stored keys stay `A` / `B`.

**What you'll see**
- Pick who's labeling in the sidebar. Your queue is 330 responses: 30
  calibration → 150 test (blind) → 150 tuning (pre-filled). Blind items
  always come first, and the tuning set never shows until your blind items
  are done.
- One response per screen: stance → categories (hover ⓘ for the
  definition) → overall sentiment → per-category sentiment (only for
  responses of 11+ words). Saved labels can be changed with **← Previous**.
- Labels save to `data/review/review.db` as you go. That database is
  separate from `uds.db`, so rebuilding the analytical database never
  erases your work.
- **Calibration review** opens once you've both finished the 30
  calibration items: it shows your agreement and the items where you
  differed, and lets you record agreed edge-case notes.
- **Adjudicate** opens once you've both finished the 100 shared test items.
  Only fields you both agreed on are pre-selected.
- **Progress & agreement** shows Cohen's κ for stance, sentiment and each
  category.
- **Export / import:** if your teammate labels on another authorized
  machine, they export their labels (IDs and labels only, no response
  text) and you import the file. Both machines need the same source file;
  the sample is drawn with a fixed seed, so it comes out identical.

**Try it safely first:** `python scripts/make_demo_data.py demo` builds a
synthetic demo (made-up responses), then:

```bash
UDS_DB_PATH=demo/uds.db UDS_REVIEW_DB_PATH=demo/review.db streamlit run app/labeling.py
```
