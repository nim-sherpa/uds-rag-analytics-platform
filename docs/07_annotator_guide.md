# Annotator Guide: Labeling Survey Responses

**For:** Halim, Shivanshi, Hai, Noza · **Time:** about 1–1.5 hours of labeling each, plus two short team meetings · **Questions:** ask the project lead

---

## 1. The project in one paragraph

We're building an AI assistant for Northeastern's Office of the Provost
(University Decision Support, UDS). Staff will be able to ask plain-English
questions about open-ended survey answers, such as *"What % of graduates
mentioned co-op?"* or *"Show me comments about networking"*, and get answers
backed by real numbers and real quotes. The first dataset is the
Post-Graduation Destination Survey (2016–2026): **23,286 graduates answering
"Do you feel Northeastern students have any advantages over
non-Northeastern peers? Please explain."**

## 2. What's done so far

| Step | In one line |
|---|---|
| Data audit | Checked the survey file and found what's missing (for example, no citizenship field, and gender is missing for 2017). |
| Cleaning + database | Loaded all 23,286 answers into a database. Nothing is deleted; blanks and duplicates are flagged instead. |
| Validation | Every new file is checked automatically before loading, and responses that may contain personal details are flagged. |
| Automatic labeling | Keyword rules gave every response a **stance** (does the person see an advantage?), **categories** (co-op, networking, alumni, …) and a **sentiment**. |
| Coding scheme | UDS approved the 14 categories, with several allowed per response. |
| **Human labeling ← you are here** | People label a sample, so we can measure how accurate the automatic labels are. |
| Next | Compare AI methods against your labels, then build search and the chatbot. |

## 3. What you're doing, and why it matters

The automatic labels have **never been checked by a person**. You'll each
read about 180 real responses and label them by hand. Your labels become the
**answer key** that every automatic method is scored against. That's how we
pick the best method and can tell UDS, with evidence, how accurate the
chatbot's numbers are.

This only works if your labels are **independent and careful**: for most of
your items, the app deliberately hides what the computer thought.

## 4. Rules (please read; they're non-negotiable)

- **The responses are confidential student data covered by an NDA.** You must
  be covered by the project's NDA / confidentiality agreement before you see
  any of them.
- **Never** copy, screenshot, photograph or paste response text anywhere:
  not in chat, email, notes, documents or **any AI tool (ChatGPT, Claude,
  Copilot and so on)**.
- Get the survey file **only** from the project lead, through the channel
  they tell you, and keep it inside the project's `data/` folder.
- When you're done, send back **only** your exported labels file (IDs and
  labels, no response text).

## 5. Your assignment

| Person | Calibration (everyone) | Test set (blind) | Tuning set (pre-filled) | Total |
|---|---:|---:|---:|---:|
| Halim | 30 | 74 | 75 | 179 |
| Shivanshi | 30 | 75 | 75 | 180 |
| Hai | 30 | 75 | 75 | 180 |
| Noza | 30 | 76 | 75 | 181 |

- **Calibration:** all four of you label the same 30, for practice. These aren't scored.
- **Test set:** about 50 of your test items are each shared with one other
  person (pairs rotate, so everyone is compared with everyone), and about 25
  are yours alone. The app hides the computer's labels. **These produce the
  official accuracy numbers.**
- **Tuning set:** the computer's labels are filled in. Check them and fix
  mistakes. This part is quick, about 10 seconds each.

The app shows your items in this order automatically.

## 6. One-time setup (about 15 minutes)

You need Python 3.11 or newer and git.

```bash
git clone https://github.com/nim-sherpa/uds-rag-analytics-platform.git
cd uds-rag-analytics-platform
git checkout phase-3-labeling
pip install -r requirements.txt
```

Put the survey file from the project lead at
`data/raw/UDS_Project_Clean.xlsx`, then run these one at a time:

```bash
python scripts/run_build.py
python scripts/run_classify.py
python scripts/run_sample.py
```

**Check:** the last command must print `Sample fingerprint: 102D9E2A`. If you
see a different code, **stop and tell the project lead**: your labels
wouldn't line up with everyone else's.

Start the app (it only opens on your own computer):

```bash
streamlit run app/labeling.py
```

It opens at http://localhost:8501. Pick **your name** in the sidebar.

*No setup, or not authorized to hold the file? You can label on the project
lead's machine instead.*

## 7. How to label

Each response gets three questions (four for longer answers):

1. **Does the respondent see an advantage?** Yes / No / Mixed (an advantage
   with a reservation, such as *"Yes, but the cost…"*) / Unclear.
2. **Which categories apply?** Tick **every** one that's mentioned. Hover
   the ⓘ for each definition. Ticking none is fine.
3. **Overall sentiment:** their overall *judgment* about NU students'
   advantage, not just their word choice. A plain *"Yes, co-op"* is
   **Positive**; a plain *"No"* is **Negative**.
4. *(Responses of 11+ words only)* **Sentiment toward each ticked category.**

Rules of thumb:
- **Label what's written, not what you assume.** Don't fill in meaning the
  person didn't express.
- **Unclear is a valid answer.** Use it when you genuinely can't tell; don't
  guess.
- Use **← Previous** to fix a saved answer. Tick **Hard case** (inside the
  "Hard case / note" box) when you're unsure, so we discuss it.
- Notes: describe the issue in your own words. **Never paste response text.**
- Everything saves when you click **Save & next**. You can stop and resume
  anytime.

## 8. Steps and timeline

| # | What you do | Then |
|---|---|---|
| 1 | Label your **30 calibration** items, then stop. | **Export / import** page → *Export*. Send the file to the project lead. |
| 2 | **Team meeting 1 (~45 min):** go through the items where people disagreed and agree edge-case rules. | The lead records the rules in the app; you can see them under **Coding guide**. |
| 3 | Label your **test set** (blind). | Keep going straight into step 4. |
| 4 | Check your **tuning set** (pre-filled). | **Export** again and send the file to the lead. |
| 5 | **Meeting 2 (~20–30 min, with each partner):** settle the shared test items where you and your partner disagreed. | Done. Thank you! |

Please keep to the order. **Don't discuss specific test items with your
teammates until meeting 5**, or the agreement scores stop meaning anything.

## 9. Quick reference: the 14 categories

Co-op / Experiential Learning · Real-World / Professional Work Experience ·
Career Readiness / Job Placement · Networking / Industry Connections ·
Alumni Network · Brand / Reputation / Prestige · Technical / Hard Skills ·
Professional / Soft Skills · Global / Study Abroad · Academics / Curriculum /
Faculty · Maturity / Confidence / Adaptability · No Advantage Asserted ·
Disadvantage / Criticism Raised · Uncertain / Don't Know

Full definitions are on the app's **Coding guide** page.
