# 14 — Handover guide: running Ask Husky at UDS

**As of:** 2026-12-07 · for the person at UDS who sets Ask Husky up on a
Northeastern computer

The code is on GitHub, but the survey data never is. To run Ask Husky on the
real survey you need two things: **the code** (this repository) and **the data
folder**, which comes separately through an approved Northeastern channel. This
guide covers both, then how to check it works.

Hosting for several users and a login are not part of this project; they are
future steps for UDS (`docs/13`, "Interface and operations").

---

## 1. What you need

| Item | Where it comes from | Notes |
|---|---|---|
| A Mac, Windows or Linux computer inside Northeastern | UDS | The survey responses live on this machine only. Give the data to this one computer, not to every user |
| Python 3.13 | python.org | The version it was built and tested on |
| Access to the GitHub repository | The project team | `nim-sherpa/uds-rag-analytics-platform` |
| The data folder | The project team, through an approved Northeastern file share | **Never** by email, GitHub, or a personal cloud drive. It holds confidential responses |
| A Gemini API key (optional) | UDS's Google AI Studio account, paid plan | Only for AI-written insight sentences. Without it, start with `--no-ai` |

## 2. Get the code

```bash
git clone https://github.com/nim-sherpa/uds-rag-analytics-platform.git
cd uds-rag-analytics-platform
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

The first install takes a few minutes. The first time Ask Husky searches
quotes it downloads a small embedding model (`all-MiniLM-L6-v2`, about 90 MB)
from Hugging Face once; no survey text is sent, the model runs on the machine.

**Try it on made-up data first** (no real data needed):

```bash
python scripts/make_demo_data.py ~/uds-demo
python scripts/run_app.py --demo ~/uds-demo
```

Open http://localhost:8502. If this works, the install is fine.

## 3. Add the real data

There are two ways. **Option A is recommended.**

### Option A: copy the project team's data folder (recommended)

You get exactly the database the evaluation report (`docs/12`) describes:
the same Gemini labels, the same numbers, nothing re-sent to any AI service.

Copy these into the cloned project, keeping the same paths:

| Path | What it is | Size |
|---|---|---|
| `data/processed/uds.db` | The cleaned responses and all labels. **This is what the app reads** | about 600 MB |
| `data/vectors/` | The quote-search index (rebuilt automatically if missing, which takes several minutes) | about 30 MB |
| `data/review/review.db` | The team's hand labels; the accuracy line in each data note comes from here | under 1 MB |
| `data/cache/llm_cache.db` | Stored Gemini labels and the record of every request ever sent to Gemini | about 11 MB |
| `data/raw/UDS_Project_Clean.xlsx` | The source workbook (UDS already has it) | about 2 MB |

Then make the source workbook read-only (on Windows: right-click → Properties → Read-only):

```bash
chmod 444 data/raw/UDS_Project_Clean.xlsx
```

### Option B: rebuild from the workbook

Use this if you would rather not receive the database. You still need
`data/review/review.db` and `data/cache/llm_cache.db` from the project team:
the first holds the team's hand labels, which can't be recreated; the second
holds the stored Gemini labels, so the AI labelling step reuses them instead
of sending all 23,286 answers to Gemini again.

```bash
chmod 444 data/raw/UDS_Project_Clean.xlsx
python scripts/run_build.py --validate-only        # check the file, write nothing
python scripts/run_build.py                        # build the database
python scripts/run_classify.py                     # rule-based labels
python scripts/run_llm_label.py --scope all --dry-run   # shows how many answers would be sent: should be 0 or close to it
python scripts/run_llm_label.py --scope all        # fills the Gemini labels from the stored copy
python scripts/run_evaluate.py                     # recomputes the accuracy figures
```

If the dry run says many answers would be sent, stop and contact the project
team: the stored labels don't match the workbook (for example, a newer
version of the file).

## 4. Turn on AI insights (optional)

Create a file called `.env` in the project folder with one line:

```
GEMINI_API_KEY=your-key-here
```

Never commit this file (it is already excluded by `.gitignore`). With the key
set, Husky sends Gemini only the computed numbers and at most five
name-scrubbed example comments per answer, through the data-protection gate;
every request is logged (`python scripts/show_send_log.py`). Without the key,
or with `--no-ai`, nothing leaves the machine.

## 5. Start Ask Husky

```bash
python scripts/run_app.py            # with AI insights (needs the key)
python scripts/run_app.py --no-ai    # template sentences only, fully local
python scripts/run_app.py --port 8600   # if port 8502 is taken
```

Users open http://localhost:8502 in a browser **on that computer**. Leave the
terminal window open while it is in use; closing it stops the app.

## 6. Check it works

```bash
python -m pytest tests/ -q
```

All tests should pass, with none skipped: the 5 checks that read the real
database run only when it is in place, and confirm known figures from it.

Then, in the app, click a suggested question. You should get a key insight,
a chart, two to four example comments and a data note that starts "Based on".

## 7. When something goes wrong

| What you see | Likely cause | Fix |
|---|---|---|
| Every answer says the labels are limited or unavailable | The database has no labels for the version in `config/settings.yaml` (`analytics.label_version`) | Use Option A's `uds.db`, or finish Option B's labelling step |
| Errors such as "no such table" | `uds.db` isn't in place, so an empty one was created | Delete the empty `data/processed/uds.db`, then check the paths in §3 match exactly |
| The data note has no accuracy line | `data/review/review.db` is missing | Copy it from the project team |
| The first quote search is slow | The search index is being built | Wait once; copy `data/vectors/` to skip it |
| AI insights never appear | No key, or `--no-ai` | Check `.env`; template sentences are still correct |
| Port already in use | Another app on 8502 | `--port 8600` |

## 8. Each new survey year

1. Put the new workbook in `data/raw/` and update the dataset config if
   columns changed (`README`, "Loading a different survey file").
2. Run the Option B steps. New answers are sent to Gemini for labelling
   through the gate; `--dry-run` first shows exactly how many.
3. Update `partial_years` in `config/app.yaml`, then re-run
   `python scripts/run_assistant_eval.py` and the tests.

## 9. Where to read more

- How to use the app: `docs/11_ask_husky_guide.md`
- How reliable the results are: `docs/12_evaluation_report.md`
- What it can't do: `docs/13_known_limitations.md`
- How it's built: `docs/04_architecture_and_build_plan.md`
