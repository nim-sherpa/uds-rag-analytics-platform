# 11 — Ask Husky guide (Phase 7)

The local web interface for UDS decision-makers. The chat is the product; the
dashboard opens only from **Explore**. Code: `src/uds/app/` (screens) and
`src/uds/assistant/` (answers, charts, At a glance, exports). Settings:
`config/app.yaml`.

```bash
python scripts/run_app.py            # http://localhost:8502
python scripts/run_app.py --no-ai    # template sentences only, no AI call
```

Everything runs on this computer. With AI on, Gemini gets only the computed
numbers and up to 5 scrubbed, name-redacted quotes, through the
data-protection gate (see `docs/10_assistant_guide.md` §3).

---

## 1. Screens (redesign 2026-12-07)

| Screen | How you get there | What it has |
|---|---|---|
| **Chat** (default) | Opens first | Header (logo if provided, round Husky avatar, Ask Husky); Husky's welcome ("Hi, I'm Husky! Explore students' perspectives and discover insights with me."); the conversation (your questions right, in red; Husky's answers left, light grey, with the avatar); small suggestion pills and the question box pinned to the bottom |
| **Dashboard** | "Explore" on an answer | Back to chat · Ask Husky about this; Trend / Compare groups / Quotes; topic, year range and (per view) compare-by or tone; group filters in a fold-out, unusable fields greyed out with the reason; same data note and exports |

Removed in the redesign: the At a glance panel, admin mode and the Data link.
The top-concerns figures now come from asking Husky (the first suggestion).
`src/uds/app/admin.py` is kept but not linked.

**Message layout:** the welcome has the avatar beside its two lines, centred.
Husky's answers put the avatar and the name "Husky" on a top row and the answer
full width below, so the insight and charts start at the bubble's edge. In the
chat, a chart's title and n are page text above the chart (they wrap on any
screen, phone included); the PDF and slides keep them inside the chart image.
Nothing is wider than the bubble.

**Layout fix:** Streamlit's own toolbar sits fixed over the top of the page
and was covering the header. It is turned off (`--client.toolbarMode
minimal` in `scripts/run_app.py`, and hidden in the page CSS) instead of
padding around it. The question box is created at the page's top level, which
is what pins it to the bottom; the conversation scrolls above it.

**Suggested questions** (`config/app.yaml`, `starters`): small pills above the
question box, shown until the first question. The first ("What are graduates'
top three concerns?") always shows; 3 more rotate. Each is checked as
answerable at start-up. There are no facilities or services suggestions: the
survey asked about advantages over peers, so those can't be answered.

## 2. Every answer, in order

1. **Key insight** (1–2 sentences; AI-written and validated, or the template),
   larger than the rest, with its percentages in bold and space before the chart.
   A partial answer adds **Why only part**. Asking about a year with far fewer
   recorded answers adds a caution (2026 today: 1,366 usable answers vs about
   3,000 in 2024 and 2025).
2. **Evidence**: 1–3 charts, only when there are figures, and 2–4 quotes,
   each with year, group (undergraduate/graduate, else college) and response
   ID (R…).
3. **Data note**: one flowing line, items separated by bullets (•), only the
   items that apply (same in the PDF and slides):

   | Line | When |
   |---|---|
   | Based on N answers from [filters], [years] | Always |
   | Filters kept from your last question | A follow-up inherited them |
   | Years left out: 2016 (no undergraduate vs graduate data for that year) | Some years couldn't be used; the reason is given in a few words |
   | 2026 has fewer recorded responses than previous years, so comparisons with earlier years should be interpreted with caution | The years include 2026 AND the data shows it: fewer usable answers than 60% of the median earlier year (`few_responses_ratio`). Says "recorded responses", not response rate (no invitation counts). If the question names 2026, it's said once at the top instead |
   | Not shown (fewer than 30 answers): … | A group was hidden |
   | Accuracy of the measure (e.g. "matched the team's reading 84% of the time, 200 answers checked") | Figures from AI labels. **Read from the latest evaluation** of the active labels (`review.db`, `eval_run`, test set); if none exists, "An accuracy check isn't available for these labels yet." |
   | Each year is a different graduating class | Trends |
   | Quotes are examples, not counts | Figures shown with quotes |
   | Label version: … | Figures from AI labels |

4. **Actions**: Explore in dashboard (with this answer's filters), PDF,
   PowerPoint, Copy.
   **The PDF is always one page and the slide deck one slide** (2026-12-07).
   To fit, quote text steps down (PDF 10.5 → 8 pt, slides 12 → 8 pt) and the
   chart gets shorter (PDF) or narrower (slides); a PDF still too tall is
   scaled down as a whole. Slides split only if the quotes can't fit even at
   8 pt: then the chart has slide 1 and all the quotes go together on slide 2,
   so no slide carries a lone quote. Extra charts get a slide each.
5. **Suggested follow-ups** (2–3), below the complete answer. Clicking one
   keeps the filters.

**Can't answer** (citizenship, salary, a named student, a year not surveyed…)
is one natural message, with no labels, in this order: a short friendly lead,
the reason (left out where the lead already says it), what the survey holds,
who could help ("The UDS survey team at the Office of the Provost may be able
to help…", from `config/app.yaml`), then the closest questions I can answer
(buttons). The question isn't repeated,
since it's on screen. A privacy refusal leaves out who could help.

**Scrolling** (like ChatGPT and Claude): when you send a question it moves to the
top of the screen once and the answer appears below it, starting with the key
insight. Nothing moves after that: no sliding to the bottom while the answer
loads, and none when the cursor returns to the question box. You scroll down
yourself for the rest. The newest question and answer take at least a screen's
height (so the question can sit at the top), and that space goes away when you
ask the next one. How: Streamlit's own pin-to-bottom is switched off for this
app, and every question + answer has a fixed container (`turn_<i>`) so the page
is never rebuilt under you (`src/uds/app/chat.py`).

## 3. Follow-ups and filters

- A follow-up keeps the last answer's filters and years unless it sets its
  own. The bar above the chat box shows the filters in use, with **Clear
  filters**.
- When a follow-up compares the field that was filtered ("graduate students"
  → "compare undergraduates and graduate students"), that filter is dropped,
  since keeping it would leave one group.
- "Can't answer" and "clarify" replies don't change the filters.

## 4. Change wording

"Rose / higher / differs" only when the significance test passes (Holm-
adjusted where several things are tested). Otherwise the template says
**about the same**, and the validator rejects change words in AI text.

## 5. Charts (same rules in chat, dashboard and exports)

| Result | Chart |
|---|---|
| Ranking | sorted horizontal bar |
| Trend | line with 95% band; "Significant upward/downward trend" or "No significant trend" written on the chart; excluded years shaded and never joined across |
| Groups | one bar per group; hidden groups listed as "too few responses" |
| Composition | 100% stacked bar (no pies) |
| Two years | dumbbell; "Significant change" (solid connector) or "About the same" (dotted) |
| One number | stat tile with base size |

**Colours are chosen by meaning, in one place** (`src/uds/assistant/chart_theme.py`),
and deliberately not in the interface's red:

| Meaning | Colours |
|---|---|
| Ranking of advantages | neutral grey bars, one deep-blue highlight on the top item |
| Top concerns | neutral grey bars, one amber highlight |
| Trend | one deep-blue line, light-blue 95% band |
| Groups (≤ 4) | each group its own colour from a fixed order; the same group keeps its colour in every chart |
| Groups (> 4, e.g. colleges) | neutral bars with one highlight, so the chart isn't a rainbow |
| Sentiment | positive green, neutral grey, mixed violet, negative amber (not red, which is the brand) |
| Advantage yes/no | yes blue, no amber, mixed violet, unclear grey |
| Answer length (ordered) | light → dark blue |
| Two years | earlier grey, later deep blue |

The palettes were checked with a colour-vision-deficiency validator. Colour
is never the only signal: values are written on the marks, there's a legend
when there are 2+ series, and significance is also in words and line style.
Every chart has the finding as its title, n under it, a % axis, light
gridlines only, no 3D and no dual axes. Charts are drawn with the shared
theme only (`theme=None`), so Streamlit's chart theme can't change them.

## 6. Top concerns

Asking "What are graduates' top three concerns?" (or "Which areas need the
most improvement?") ranks the categories most often mentioned **negatively**,
as a share of all answers in the **latest complete year** (the newest year
not in `partial_years`; 2025 today). It leaves out summary categories
(disadvantage, no advantage, uncertain), which say *that* someone was
critical, not *what about*, and any area criticised in fewer than 30
answers. Quotes are negative mentions of the top concern; Explore opens those
quotes. Code: `queries.negative_mentions`. `assistant/glance.py` (the old
panel's calculation) is kept and tested but no longer shown.

## 7. Branding

Interface: white background, Northeastern red `#C8102E` for your messages,
primary buttons, the selected view and small accents; charcoal text; light
grey for Husky's messages. The approved files go in `assets/branding/`
(paths in `config/app.yaml`):

| File | Used for | Until it's added |
|---|---|---|
| `logo.png` (or .svg), transparent, ~80 px tall | header, left | left out |
| `husky.png`, square, ≥ 256 × 256 | round avatar on Husky's messages, header, browser tab | a neutral red circle with a paw print |

To preview with **synthetic** data (screenshots, demos):
`python scripts/run_app.py --demo DIR`, where DIR was made by
`scripts/make_demo_data.py`.

## 8. Tests

`tests/test_app.py` (synthetic data, no AI): all answer parts present and in
order; quotes carry year, group and ID; accuracy from the evaluation (and
"not available" without one); at most 3 charts; chart type matches the
result; gaps never joined; groups under the threshold labelled "too few
responses"; threshold is 30; charts never use the interface red; colours
follow meaning (sentiment, stance, concern highlight) and a group keeps its
colour; no change wording without significance; citizenship refused in five
parts; partial years flagged; follow-ups carry filters; top concerns (routing,
latest complete year, negative mentions only, too few → limited, no
per-category labels → can't answer); PDF and PowerPoint build, fit one page /
slide with four long quotes, and never leave a lone quote on a slide; and the
screens (Streamlit AppTest): welcome and suggestion pills show (top concerns
first), no At a glance and no admin switch, suggestions go after the first
question, Explore opens the dashboard with the answer's filters, Back to chat
keeps the conversation, follow-up buttons keep filters, Clear filters.

## 9. Not built (on purpose)

Chart builders, raw tables and custom metrics in the dashboard; loading data
from the app; logins and hosting (out of scope for this project, a future step
for UDS; it runs on one computer).
