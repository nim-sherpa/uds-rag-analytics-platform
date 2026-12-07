# How the Assistant Responds When the Data Can't Fully Answer

**Status:** implemented in Phase 6 (`src/uds/assistant/`, see
`docs/10_assistant_guide.md`). Revision 2: outside-resource links removed;
tone set to professional and friendly.
**Drafted:** 2026-11-23

## 1. The idea in one paragraph

**Code decides whether a question can be answered. The LLM never does.**
Before the LLM sees anything, deterministic checks (field availability,
year coverage, group size, evidence count, topic scope) give every question
a **status**. The status picks a **fixed five-part response layout**. The LLM
only writes short, friendly sentences *inside* that layout, using facts
handed to it. Suggested alternatives come only from questions the system has
verified it *can* answer, so the LLM can't invent a statistic, a quote or a
source.

---

## 2. Five response statuses

| Status | Badge | When | Example (from the SOW list) |
|---|---|---|---|
| **Answered** | ✅ | Data fully supports the question | "What % mentioned co-op?" |
| **Partly answered** | ⚠️ | Answerable only for some years or groups | "Undergrad vs grad?" (no level data 2016–17) |
| **Limited evidence** | 🔍 | In scope, but too few responses discuss it | "What do students say about housing?" |
| **Can't answer from this data** | ⛔ | Field doesn't exist, topic not asked, or out of scope | "Differences by citizenship status?" |
| **Needs clarification** | ❓ | Ambiguous; can't pick the analysis safely | "Do responses differ?" (by what?) |

---

## 3. How the status is decided (the checks, in order)

```
question
  │
  ▼
① Scope check ─── is this about the survey responses at all?
  │               (not general facts, rankings, salaries, predictions)
  ▼
② Field check ─── does every field it needs exist?        → field_registry
  ▼
③ Coverage check ─ is that field populated for the years asked? → field_coverage
  ▼
④ Group-size check ─ is every group compared ≥ 30 responses?
  ▼
⑤ Evidence check ─ for topic questions: how many responses actually
  │                discuss it? (category labels + search results above
  │                a relevance cutoff)
  ▼
⑥ Claim check ──── does it ask for something the data can't show?
  │                (cause, individual identity, prediction)
  ▼
status + facts packet → layout → LLM writes sentences → answer checker
```

| Check | Outcome → status |
|---|---|
| ① Off-topic (e.g. "What's NU's US News ranking?") | ⛔ out of scope |
| ② Field doesn't exist (citizenship, international status, salary) | ⛔ not in dataset |
| ③ Field partly covered (campus 2016–22, gender 2017, level 2016–17, degree 2016, race 2018, age) | ⚠️ answer for valid years only, and say which years were left out |
| ④ Group < 30 responses | ⚠️ group shown as "too few to report" (statistically unstable, and a small group could identify people) |
| ⑤ Topic in < 10 responses | 🔍 say how many there are; show what exists, with no percentages or trends |
| ⑤ Topic not asked by the survey and essentially absent | ⛔ topic not covered |
| ⑥ "Does co-op *cause* better jobs?" | ⚠️ answer what respondents *said*; explain that the survey can't show cause and effect |
| ⑥ "What did student 12345 say?" / identify a person | ⛔ privacy |
| Several readings possible | ❓ ask one question with 2–4 options |

**Thresholds (30 responses per group, 10 responses of evidence) live in
`config/settings.yaml`** so UDS can change them without a code change.

---

## 4. The five-part response layout

Every answer that isn't ✅ uses the same five parts, always in this order:

```
1. Status line              ← badge + a friendly one-sentence summary
2. What I can tell you      ← whatever the data DOES support (may be empty)
3. Why                      ← the specific, measured limitation, briefly explained
4. What I can do instead    ← 2–3 clickable questions the system verified it can answer
5. Data note                ← n, years, which responses counted (small text)
```

**Placement (decided 2026-12-06):** suggestions are not part of the answer
body. Part 4, and the follow-up questions on answered questions, come
**after** the data note, set apart below the complete answer, as follow-ups
the user can click.

No outside links, contacts or "where else to look" suggestions. The
assistant stays within what this dataset can show.

### Tone: professional and friendly
| Do | Don't |
|---|---|
| Open warmly and get to the point: "Good question. This dataset doesn't include citizenship, so I can't compare on that." | Over-apologize: "I'm so sorry, unfortunately I'm unable to…" |
| Explain the limitation as a helpful fact: "Gender wasn't recorded in 2017, so those 1,411 responses are left out." | Be vague: "Some data may be missing." |
| Offer a way forward: "Here's what I can show you instead:" | End at a dead end: "I can't help with that." |
| Keep findings and interpretation apart; label a summary as "In short:" | Present an interpretation as a finding |
| Use plain language for non-technical readers | Use jargon ("n", "κ", "coverage threshold") without explaining it |
| Stay within the data | Fill gaps with what Northeastern is "generally known for" |

Tone guidance:
- **Professional:** accurate, calm, consistent; no slang, exclamation marks
  or emoji (the status badge is the only symbol).
- **Friendly:** a short, natural opener ("Good question", "Happy to help with
  that", "Sure"), varied so it doesn't feel scripted, and never at the expense
  of a direct answer.
- **Length:** a non-✅ answer fits in about 60–120 words plus any table or
  quotes.

---

## 5. Worked examples

Numbers are from the current database, or marked *illustrative* where they
would be computed live.

### Example A: field doesn't exist (⛔)
**User:** *Are there differences in responses by citizenship status?*

> ⛔ **Good question. Unfortunately this dataset doesn't include citizenship, so I can't compare responses on it.**
>
> **What I can tell you:** The survey data provided by UDS doesn't record
> citizenship or visa status for any respondent.
>
> **Why:** The race/ethnicity field does include a "Non-Resident Alien"
> category, but that's a federal reporting category rather than citizenship,
> so using it as a stand-in would give a misleading answer.
>
> **Here's what I can show you instead:**
> → How do responses differ by race/ethnicity? *(2016–2026, excluding 2018)*
> → How do responses differ by college?
> → How do undergraduate and graduate responses compare?
>
> *Data note: checked against the field list for all 23,286 responses.*

### Example B: partly answered (⚠️)
**User:** *How do responses differ between undergrad and grad students?*

> ⚠️ **Happy to compare these. One thing to know first: student level was only recorded from 2018 onward, so this covers 2018–2026.**
>
> **What I can tell you:** *(stats table: stance and top categories by level,
> computed in SQL)*. Law students are shown as their own group so they don't
> change the graduate figures.
>
> **Why:** 2016 and 2017 responses (2,323 in all) don't have a student level,
> so I've left them out rather than guess.
>
> **Here's what else I can show you:**
> → This comparison year by year
> → Quotes from graduate students about networking
>
> *Data note: n = … undergraduate, … graduate, … law; 2018–2026.*

### Example C: topic not covered by the survey (🔍)
**User:** *What are students saying about academic advising?*

> 🔍 **There's only a little to go on here. This survey asked about Northeastern students' advantages over their peers, not advising specifically.**
>
> **What I can tell you:** **7** of 23,218 responses mention advisors
> *(illustrative)*. Here they are, though with so few I can't give
> percentages or trends:
>
> *(the 7 quotes, each with its response ID)*
>
> **Why:** Advising wasn't part of the question, so it comes up only when a
> respondent mentions it in passing.
>
> **Here's what I can show you instead:**
> → What advantages do students mention most often?
> → Did students mention academics or faculty?
>
> *Data note: search across all analyzable responses, 2016–2026.*

If a topic has zero matching responses, the status is ⛔ and no quotes are
shown. Loosely related comments are **never** presented as evidence.

### Example D: needs clarification (❓)
**User:** *Do responses differ?*

> ❓ **Sure. Which comparison would be most useful?**
> [Year] [College] [Undergrad vs grad] [Gender] [Program]
>
> *(If gender is picked, the answer will note that 2017 is excluded.)*

### Example E: cause-and-effect claim (⚠️)
**User:** *Does co-op make Northeastern students more employable?*

> ⚠️ **I can share what respondents said about co-op and careers, though the survey can't show whether one causes the other.**
>
> **What I can tell you:** 48.5% of all responses mention co-op or
> experiential learning as an advantage, and *(n)* of those also mention
> career or job placement.
>
> **Why:** These are graduates' opinions from a single survey question, with
> no comparison group, so they show what people believe rather than cause and
> effect.
>
> **Here's what I can show you instead:**
> → Example quotes linking co-op to job outcomes
> → How often co-op and career readiness are mentioned together, by year
>
> *Data note: all 23,286 responses, 2016–2026.*

### Example F: out of scope (⛔)
**User:** *What's Northeastern's average starting salary?*

> ⛔ **Thanks for asking. Salary information isn't part of this dataset, so I'm not able to answer that one.**
>
> **What I can tell you:** This dataset contains graduates' open-ended
> answers to one question about whether Northeastern students have
> advantages over their peers.
>
> **Why:** No salary or employment-outcome fields were included.
>
> **Here's what I can show you instead:**
> → Did students mention career readiness or job placement?
> → Example quotes about career advantages

---

## 6. How this blocks hallucination (the safeguards)

| Risk | Safeguard |
|---|---|
| Made-up statistic | Numbers come only from SQL tool output; the answer checker rejects any number not in the facts packet |
| Made-up or altered quote | Quotes are inserted by code from the database by response ID; the LLM refers to IDs and can't type the quote text |
| Answering a question the data can't support | Status is decided by checks ①–⑥ **before** the LLM is called |
| Using a substitute field quietly | `field_registry` blocks known stand-ins (e.g. "Non-Resident Alien" for citizenship) |
| Stretching weak evidence | Evidence threshold; fewer than 10 means no percentages; zero means no quotes |
| Outside knowledge or sources | LLM instructions forbid them; the checker removes any URL or outside source from the prose |
| Unhelpful or off-tone wording | Layout fixes the structure; tone is checked in the answer review |
| LLM failure or rule violation | Retry once, then fall back to a template-only answer (no LLM prose) |

## 7. How we'll test it
- All 25 SOW questions **plus ~25 tricky ones** (citizenship, campus 2019,
  gender 2017, advising, salary, ranking, "student 12345", causal questions,
  vague questions).
- Each has an **expected status**. Pass = status correct for 100% of
  questions, zero invented numbers, every quote ID real, no outside sources.
- Tone is rated in the answer review (`06_human_review_guide.md`, Task 5).

## 8. SOW question coverage (first pass)

| SOW question | Expected status |
|---|---|
| Most common advantages; top themes; % per category; skills; global; alumni; co-op %; networking %; career %; brand %; no-advantage %; advantage vs no-advantage %; disadvantages; sentiment breakdown/summary; short vs detailed %; more than one advantage %; quote requests | ✅ |
| Differ by program | ⚠️ 671 programs: shown after roll-up (pending UDS map) or for the largest programs only |
| Differ by college / year | ✅ (note on the CCIS → Khoury merge) |
| Undergrad vs grad | ⚠️ 2016–17 excluded |
| Male vs female | ⚠️ 2017 excluded; binary field only, which is noted |
| Citizenship status | ⛔ field doesn't exist |

**Sentiment questions always state which definition is used** ("judgment"
vs "tone") until UDS picks one.
