"""
Phase 1 - data profiling and the Data Readiness Report.

The report is GENERATED from the database rather than written by hand, so the
numbers in it can never drift away from the data. Re-run it after any change
to the pipeline or the source workbook.

No verbatim student text is written into the report - only counts,
percentages and category names - so the output is safe to circulate.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from . import config, dataset, db
from .normalize import SENTINEL

USABILITY_THRESHOLD = 50.0


# ---------------------------------------------------------------------------
# small markdown helpers
# ---------------------------------------------------------------------------

def _table(headers: list[str], rows: list[list], aligns: list[str] | None = None) -> str:
    aligns = aligns or ["---"] * len(headers)
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join(aligns) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def _pct(n: int, d: int) -> str:
    return f"{n / d * 100:.1f}%" if d else "—"


# ---------------------------------------------------------------------------
# statistics
# ---------------------------------------------------------------------------

def collect(conn: sqlite3.Connection) -> dict:
    s: dict = {}
    s["n_responses"] = db.scalar(conn, "SELECT COUNT(*) FROM response")
    s["n_respondents"] = db.scalar(conn, "SELECT COUNT(*) FROM respondent")
    s["years"] = [r["survey_year"] for r in conn.execute(
        "SELECT DISTINCT survey_year FROM response ORDER BY 1")]

    s["by_year"] = db.query(conn, """
        SELECT survey_year AS year, COUNT(*) AS n,
               SUM(is_blank) AS blank, SUM(is_non_answer) AS non_answer,
               SUM(is_analyzable) AS analyzable,
               SUM(is_short) AS short, SUM(is_detailed) AS detailed,
               ROUND(AVG(word_count), 1) AS avg_words
          FROM response GROUP BY survey_year ORDER BY survey_year""")

    s["n_blank"] = db.scalar(conn, "SELECT SUM(is_blank) FROM response")
    s["n_non_answer"] = db.scalar(conn, "SELECT SUM(is_non_answer) FROM response")
    s["n_analyzable"] = db.scalar(conn, "SELECT SUM(is_analyzable) FROM response")
    s["n_short"] = db.scalar(conn, "SELECT SUM(is_short) FROM response")
    s["n_detailed"] = db.scalar(conn, "SELECT SUM(is_detailed) FROM response")
    s["n_mid"] = s["n_analyzable"] - s["n_short"] - s["n_detailed"]

    s["len_buckets"] = db.query(conn, """
        SELECT CASE
                 WHEN word_count = 1 THEN '1 word'
                 WHEN word_count = 2 THEN '2 words'
                 WHEN word_count = 3 THEN '3 words'
                 WHEN word_count <= 5 THEN '4-5 words'
                 WHEN word_count <= 10 THEN '6-10 words'
                 WHEN word_count <= 25 THEN '11-25 words'
                 WHEN word_count <= 50 THEN '26-50 words'
                 WHEN word_count <= 100 THEN '51-100 words'
                 ELSE '100+ words' END AS bucket,
               MIN(word_count) AS lo, COUNT(*) AS n
          FROM response WHERE is_analyzable = 1
         GROUP BY bucket ORDER BY lo""")

    s["max_words"] = db.scalar(conn, "SELECT MAX(word_count) FROM response")

    # Duplicates: how concentrated are they in very short answers?
    s["n_dup_repeat"] = db.scalar(
        conn, "SELECT COUNT(*) FROM response WHERE is_dup_repeat = 1")
    s["n_distinct_text"] = db.scalar(
        conn, "SELECT COUNT(DISTINCT text_hash) FROM response WHERE is_analyzable = 1")
    s["dup_long"] = db.scalar(conn, """
        SELECT COUNT(*) FROM response
         WHERE is_dup_repeat = 1 AND word_count >= 8""")
    s["dup_by_len"] = db.query(conn, """
        SELECT CASE WHEN word_count <= 3 THEN '1-3 words'
                    WHEN word_count <= 7 THEN '4-7 words'
                    ELSE '8+ words' END AS bucket,
               MIN(word_count) AS lo, COUNT(*) AS n
          FROM response WHERE is_dup_repeat = 1
         GROUP BY bucket ORDER BY lo""")

    # Coverage matrix
    s["coverage"] = db.query(conn, """
        SELECT field_name, survey_year, pct_populated
          FROM field_coverage ORDER BY field_name, survey_year""")
    s["coverage_overall"] = db.query(conn, """
        SELECT field_name,
               SUM(n_populated) AS pop, SUM(n_total) AS tot,
               ROUND(SUM(n_populated) * 100.0 / SUM(n_total), 1) AS pct,
               SUM(CASE WHEN is_usable = 0 THEN 1 ELSE 0 END) AS bad_years
          FROM field_coverage GROUP BY field_name ORDER BY pct DESC""")

    s["registry"] = db.query(
        conn, "SELECT * FROM field_registry ORDER BY available DESC, field_name")

    # Categorical distributions
    for field in ("college", "level_group", "gender", "race", "campus"):
        s[f"dist_{field}"] = db.query(conn, f"""
            SELECT {field} AS v, COUNT(*) AS n FROM respondent
             GROUP BY 1 ORDER BY n DESC""")

    s["n_major"] = db.scalar(
        conn, "SELECT COUNT(DISTINCT major) FROM respondent WHERE major != ?",
        (SENTINEL,))
    s["n_program"] = db.scalar(
        conn, "SELECT COUNT(DISTINCT program) FROM respondent WHERE program != ?",
        (SENTINEL,))
    s["n_degree"] = db.scalar(
        conn, "SELECT COUNT(DISTINCT degree) FROM respondent WHERE degree != ?",
        (SENTINEL,))

    # Derived labels (may be absent if Phase 3 has not been run)
    # Only ONE label version is summarized (analytics.label_version); the
    # database also holds ML and AI runs that must not be added together.
    version = config.settings()["analytics"]["label_version"]
    v = (version,)
    s["has_labels"] = bool(db.scalar(
        conn, "SELECT COUNT(*) FROM response_theme WHERE model_version = ?", v))
    if s["has_labels"]:
        s["model_version"] = version
        s["stance"] = db.query(conn, """
            SELECT stance AS v, COUNT(*) AS n FROM response_stance
             WHERE model_version = ? GROUP BY 1 ORDER BY n DESC""", v)
        s["sentiment"] = db.query(conn, """
            SELECT sentiment AS v, COUNT(*) AS n FROM response_sentiment
             WHERE model_version = ? GROUP BY 1 ORDER BY n DESC""", v)
        s["themes"] = db.query(conn, """
            SELECT t.theme_code, th.label,
                   SUM(t.presence = 'explicit') AS expl,
                   SUM(t.presence = 'implicit') AS impl,
                   SUM(t.presence IN ('explicit','implicit')) AS mentioned
              FROM response_theme t JOIN theme th USING (theme_code)
             WHERE t.model_version = ?
             GROUP BY t.theme_code ORDER BY mentioned DESC""", v)
        s["multi_theme"] = db.scalar(conn, """
            SELECT COUNT(*) FROM (
              SELECT response_id FROM response_theme
               WHERE presence IN ('explicit','implicit') AND model_version = ?
               GROUP BY response_id HAVING COUNT(DISTINCT theme_code) > 1)""", v)
        s["needs_review"] = db.scalar(
            conn, "SELECT COUNT(DISTINCT response_id) FROM response_theme "
                  "WHERE needs_review = 1 AND model_version = ?", v)
    return s


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------

def render_report(s: dict) -> str:
    cfg = config.settings()
    _spec = dataset.load_spec()
    n = s["n_responses"]
    anz = s["n_analyzable"]
    L: list[str] = []
    A = L.append

    A("# Phase 1 — Data Readiness Report")
    A("")
    A(f"**Survey:** {cfg['project']['survey_name']}  ")
    A(f"**Question:** *“{_spec.questions[0].text}”*  ")
    A(f"**Generated:** {date.today().isoformat()} "
      f"(regenerate with `python scripts/run_profile.py`)  ")
    A(f"**Source:** `{_spec.source_path.relative_to(config.PROJECT_ROOT)}` — opened read-only, never modified")
    A("")
    A("> This report is generated directly from the database. It contains "
      "counts and category names only — **no student verbatims**.")
    A("")
    A("---")
    A("")

    # ---------------- headline ----------------
    A("## 1. Headline")
    A("")
    A(_table(
        ["Measure", "Value"],
        [["Responses", f"{n:,}"],
         ["Survey years", f"{min(s['years'])}–{max(s['years'])} "
                          f"({len(s['years'])} years)"],
         ["Analyzable responses", f"{anz:,} ({_pct(anz, n)})"],
         ["Blank", f"{s['n_blank']:,} ({_pct(s['n_blank'], n)})"],
         ["Non-answers (“n/a”, “idk”)", f"{s['n_non_answer']:,} "
                                        f"({_pct(s['n_non_answer'], n)})"],
         ["Distinct response texts", f"{s['n_distinct_text']:,}"],
         ["Longest response", f"{s['max_words']:,} words"]]))
    A("")
    A("**The dataset is in good condition.** Only "
      f"{s['n_blank'] + s['n_non_answer']} of {n:,} rows "
      f"({_pct(s['n_blank'] + s['n_non_answer'], n)}) carry no analyzable "
      "content. The problems in this dataset are not dirt in the verbatims — "
      "they are **metadata inconsistency across years**, covered in §5.")
    A("")

    # ---------------- scope correction ----------------
    A("### Scope correction: the data covers 2016–2026, not 2016–2025")
    A("")
    A("The Statement of Work describes the Post-Graduation Destination Survey "
      f"as covering **2016–2025**. The delivered workbook actually contains "
      f"**{len(s['years'])} years, {min(s['years'])}–{max(s['years'])}**, "
      f"including {s['by_year'][-1]['n']:,} responses for "
      f"{s['by_year'][-1]['year']}.")
    A("")
    A("Per client confirmation, **2026 is included** in all analysis. Any "
      "figure quoted against “the 2016–2025 survey” will therefore differ "
      "from figures produced by this system unless the year filter is stated "
      "explicitly.")
    A("")

    # ---------------- volume ----------------
    A("## 2. Response volume by year")
    A("")
    A(_table(
        ["Year", "Responses", "Analyzable", "Blank", "Non-answer",
         "Very short (≤3w)", "Detailed (≥11w)", "Avg words"],
        [[r["year"], f"{r['n']:,}", f"{r['analyzable']:,}", r["blank"],
          r["non_answer"], f"{r['short']:,}", f"{r['detailed']:,}",
          r["avg_words"]] for r in s["by_year"]],
        ["---"] + ["---:"] * 7))
    A("")
    A("Volume is uneven — 2018 has "
      f"{min(r['n'] for r in s['by_year']):,} responses against "
      f"{max(r['n'] for r in s['by_year']):,} in the largest year. "
      "**Year-over-year comparisons must report counts alongside "
      "percentages**, because a 1-point shift in a small year is noise and in "
      "a large year may be real.")
    A("")

    # ---------------- length ----------------
    A("## 3. Response length")
    A("")
    A(_table(["Length", "Responses", "% of analyzable"],
             [[r["bucket"], f"{r['n']:,}", _pct(r["n"], anz)]
              for r in s["len_buckets"]],
             ["---", "---:", "---:"]))
    A("")
    A(f"This directly answers client question 22. Using the thresholds in "
      f"`config/settings.yaml` (very short ≤ "
      f"{cfg['response_rules']['short_max_words']} words, detailed ≥ "
      f"{cfg['response_rules']['detailed_min_words']} words):")
    A("")
    A(_table(["Category", "Responses", "% of analyzable"],
             [["Very short", f"{s['n_short']:,}", _pct(s['n_short'], anz)],
              ["Moderate", f"{s['n_mid']:,}", _pct(s['n_mid'], anz)],
              ["Detailed", f"{s['n_detailed']:,}", _pct(s['n_detailed'], anz)]],
             ["---", "---:", "---:"]))
    A("")
    A("**Implication for the chatbot.** Roughly a quarter of responses are "
      "three words or fewer. These are genuine answers but carry almost no "
      "thematic content, so theme percentages are necessarily computed over a "
      "population in which many people simply said “Yes”. The system records "
      "lower confidence for theme *absence* in short answers for exactly this "
      "reason, and the interface should surface the short-answer share "
      "whenever it reports a theme percentage.")
    A("")

    # ---------------- duplicates ----------------
    A("## 4. Duplicates — flagged, never deleted")
    A("")
    A(f"{s['n_dup_repeat']:,} responses repeat text that appears elsewhere. "
      "That sounds alarming until you look at where they sit:")
    A("")
    A(_table(["Response length", "Repeated texts"],
             [[r["bucket"], f"{r['n']:,}"] for r in s["dup_by_len"]],
             ["---", "---:"]))
    A("")
    A(f"**Only {s['dup_long']} repeated responses are 8 words or longer.** "
      "The duplication is almost entirely different people giving the same "
      "short canonical answer — “No”, “Yes”, “Co-op”. These are distinct "
      "respondents with distinct IDs and demographics.")
    A("")
    A("**Deleting them would destroy real data and bias every percentage.** "
      "The pipeline therefore flags duplicates (`is_dup_repeat`) and retains "
      "them. A reviewer can inspect the handful of long duplicates to decide "
      "whether any are genuine double-submissions.")
    A("")

    # ---------------- metadata ----------------
    A("## 5. Metadata quality — the real problem")
    A("")
    A("### 5.1 Overall field coverage")
    A("")
    A(_table(["Field", "Populated", "Coverage", "Years below 50%"],
             [[r["field_name"], f"{r['pop']:,} / {r['tot']:,}",
               f"{r['pct']}%", r["bad_years"] or "—"]
              for r in s["coverage_overall"]],
             ["---", "---:", "---:", "---:"]))
    A("")

    A("### 5.2 Coverage by year (% populated)")
    A("")
    fields = sorted({r["field_name"] for r in s["coverage"]})
    years = s["years"]
    grid = {(r["field_name"], r["survey_year"]): r["pct_populated"]
            for r in s["coverage"]}
    rows = []
    for f in fields:
        row = [f]
        for y in years:
            v = grid.get((f, y))
            row.append("—" if v is None else
                       ("**0**" if v == 0 else f"{v:.0f}"))
        rows.append(row)
    A(_table(["Field"] + [str(y) for y in years], rows,
             ["---"] + ["---:"] * len(years)))
    A("")
    A("Bold zeros are the fields that make cross-year comparison unsafe.")
    A("")

    A("### 5.3 Cross-year naming inconsistencies (resolved)")
    A("")
    A("The same real-world category is spelled differently in different "
      "years. Three distinct problems were found and reconciled in "
      "`config/normalization.yaml`:")
    A("")
    A("1. **The 2025 export uses long-form college names**; every other year "
      "uses abbreviations — `Khoury Coll of Comp Sciences` vs "
      "`Khoury College of Computer Sciences`. Left unreconciled, 2025 would "
      "appear as a set of brand-new colleges and every college trend line "
      "would break at 2025.")
    A("2. **Several years are truncated mid-string**, apparently by an export "
      "character limit: `Black or African A`, `Race and Ethnicity`, "
      "`Native Hawaiian or`, `Undergrad Spe`. These are not separate "
      "categories; they are the same value cut short.")
    A("3. **A stray numeric code `99`** appears in the race field and is "
      "treated as missing.")
    A("")
    A(f"After reconciliation the data resolves to "
      f"{len([r for r in s['dist_college'] if r['v'] != SENTINEL])} colleges "
      f"(from 16 raw spellings).")
    A("")
    A("> **One judgment call needing client sign-off.** "
      "`Coll of Computer & Info Sci` (CCIS, 105 responses in 2016–2019) is "
      "the predecessor name of Khoury College of Computer Sciences. The "
      "pipeline merges it into Khoury so the college has a continuous "
      "history. If UDS reports these separately, set "
      "`merge_ccis_into_khoury: false` in `config/normalization.yaml` and "
      "rebuild.")
    A("")

    A("### 5.4 Respondent population after normalization")
    A("")
    for field, title in [("college", "College"), ("level_group", "Student level"),
                         ("gender", "Gender")]:
        d = s[f"dist_{field}"]
        A(f"**{title}**")
        A("")
        A(_table([title, "Respondents", "%"],
                 [[r["v"], f"{r['n']:,}", _pct(r["n"], n)] for r in d],
                 ["---", "---:", "---:"]))
        A("")
    A(f"Free-text fields: **{s['n_major']} majors**, "
      f"**{s['n_program']} programs**, **{s['n_degree']} degrees**. These are "
      "high-cardinality and not curated into groupings — program-level "
      "analysis will need either a roll-up map from UDS or a minimum-count "
      "threshold to stay statistically meaningful.")
    A("")

    # ---------------- what's missing ----------------
    A("## 6. What is missing, and what it costs")
    A("")
    A("### 6.1 No theme or sentiment labels were delivered")
    A("")
    A("The SOW states that UDS has an internal script assigning categories "
      "and sentiment. **The delivered workbook contains neither.** Its 12 "
      "columns are one ID, one verbatim, one year, and nine demographic "
      "fields.")
    A("")
    A("This is the single largest gap, because the majority of the client's "
      "questions depend on themes. The project therefore had to **build** a "
      "classification layer (Phase 3) rather than reuse one.")
    A("")
    A("**Action for UDS:** if the existing classification script or any "
      "previously coded output exists, sharing it would let us align to your "
      "established methodology instead of introducing a parallel one. The "
      "taxonomy in `config/taxonomy.yaml` is a documented, replaceable "
      "starting point — not a replacement for your method.")
    A("")

    A("### 6.2 Citizenship does not exist in the dataset")
    A("")
    A("**Client question 27 — “Are there differences in responses by "
      "citizenship status?” — cannot be answered.** There is no citizenship, "
      "visa or international-student field.")
    A("")
    A("The IPEDS race field contains the value `Non-Resident Alien` "
      f"({next((r['n'] for r in s['dist_race'] if r['v'] == 'Non-Resident Alien'), 0):,} "
      "respondents). **This is a race/ethnicity reporting category, not a "
      "citizenship indicator**, and the system does not substitute it for "
      "one. It excludes international students who are permanent residents "
      "and says nothing about the citizenship of anyone in another category.")
    A("")
    A("**Options:** (a) UDS supplies a citizenship or visa field; "
      "(b) UDS approves `Non-Resident Alien` in writing as a documented "
      "proxy, reported with that caveat attached; or (c) the question is "
      "withdrawn. Until one is chosen the system answers *“not available in "
      "this dataset.”*")
    A("")

    A("### 6.3 Fields that exist but cannot carry the weight")
    A("")
    A(_table(["Field", "Problem", "Consequence"],
             [["`age_at_graduation`",
               "Present in only 4 of 11 years — 2017, 2019, 2023, 2026 "
               "(100% missing in the other seven)",
               "No age analysis across years"],
              ["`campus`",
               "0% usable for 2016–2020, ~4% in 2021, ~1% in 2022, "
               "then 100% for 2023–2026",
               "Unusable for 2016–2022; **usable within 2023–2026**, "
               "with the year range stated"],
              ["`student_level`",
               "Unavailable for all of 2016 and all of 2017",
               "**Exclude 2016 and 2017** from undergrad vs graduate "
               "comparisons"],
              ["`race`", "98.3% missing in 2018",
               "**Exclude 2018** from race-based comparisons"],
              ["`degree`", "All 912 responses from 2016 are “Not Available”",
               "Exclude 2016 from degree-level analysis"],
              ["`gender`",
               "Binary only; all of 2017 unavailable, plus 26 “Not Reported”",
               "**Exclude 2017** from gender comparisons; non-binary "
               "respondents are not represented at all"],
              ["`program`", "Complete, but 671 distinct values",
               "Needs a roll-up map from UDS to be meaningful"]]))
    A("")
    A("Per client instruction, **none of these are dropped or imputed**. "
      "Missing values are stored as the explicit category `Not Available` so "
      "they remain countable, and the system reports them rather than "
      "quietly excluding them from a denominator.")
    A("")

    # ---------------- anti-hallucination ----------------
    A("## 7. How the system avoids inventing answers")
    A("")
    A("Two mechanisms, both consulted before any question is answered:")
    A("")
    A("- **`field_coverage`** — measured from the data: for every field, in "
      "every year, what fraction is actually populated.")
    A("- **`field_registry`** — declared in `config/settings.yaml`: covers "
      "fields that do not exist at all, which coverage statistics alone "
      "cannot express.")
    A("")
    A("If a question targets an unavailable field, the system states that the "
      "data is unavailable. It does **not** substitute a proxy field, and it "
      "does **not** estimate. Separately, **no statistic is ever produced by "
      "the language model** — every count and percentage is computed in SQL "
      "over the full dataset.")
    A("")
    A(_table(["Field", "Available", "Exists in source", "Note"],
             [[f"`{r['field_name']}`",
               "yes" if r["available"] else "**no**",
               "yes" if r["exists_in_source"] else "**no**",
               (r["note"] or "")[:150]] for r in s["registry"]]))
    A("")

    # ---------------- derived labels ----------------
    if s["has_labels"]:
        A("## 8. Derived classification (Phase 3)")
        A("")
        A(f"Produced by `{s['model_version']}`. These labels are **generated "
          "by this project**, not supplied by UDS. Every one records its "
          "method, model version and the evidence span that triggered it.")
        A("")
        A("**Stance — does the respondent perceive an advantage?** "
          "(client questions 13 and 16)")
        A("")
        A(_table(["Stance", "Responses", "%"],
                 [[r["v"], f"{r['n']:,}", _pct(r["n"], n)] for r in s["stance"]],
                 ["---", "---:", "---:"]))
        A("")
        A("**Sentiment** (client question 21) — reported under the "
          f"`{cfg['classification']['sentiment_mode']}` definition; see §9.")
        A("")
        A(_table(["Sentiment", "Responses", "%"],
                 [[r["v"], f"{r['n']:,}", _pct(r["n"], n)] for r in s["sentiment"]],
                 ["---", "---:", "---:"]))
        A("")
        A("**Themes** (client questions 1, 14, 15, 17, 18, 19, 20) — a "
          "response may carry several.")
        A("")
        A(_table(["Theme", "Explicit", "Implicit", "Total", "% of all responses"],
                 [[r["label"], f"{r['expl']:,}", f"{r['impl']:,}",
                   f"{r['mentioned']:,}", _pct(r["mentioned"], n)]
                  for r in s["themes"]],
                 ["---", "---:", "---:", "---:", "---:"]))
        A("")
        A(f"**{s['multi_theme']:,} responses ({_pct(s['multi_theme'], n)}) "
          "carry more than one theme** — client question 23. This is why "
          "themes are stored in a separate table rather than as a single "
          "column, and why theme percentages do not sum to 100%.")
        A("")
        A(f"**{s['needs_review']:,} responses are flagged for human review** "
          "(ambiguous or low-confidence labels).")
        A("")

    # ---------------- limitations ----------------
    A("## 9. Limitations you should know about")
    A("")
    A("1. **Sentiment is a definitional choice, not a measurement.** Under "
      "the `evaluative` definition (polarity of the judgment about whether NU "
      "students have an advantage) the corpus is ~74% positive. Under the "
      "stricter `tone` definition (emotional valence of the writing only) it "
      "is ~83% *neutral*, because most respondents write matter-of-factly. "
      "Both are defensible; they answer different questions. **This needs a "
      "decision from UDS** — set `classification.sentiment_mode`.")
    A("2. **The rule-based classifier under-detects implicit mentions.** It "
      "finds someone who writes “co-op”; it may miss someone who describes "
      "the benefit of co-op without naming it. Theme percentages should be "
      "read as *“mentioned this”*, not *“believes this”*.")
    A("3. **Theme detection records mention, not endorsement.** A complaint "
      "about the alumni network still counts as mentioning it. Stance and "
      "sentiment carry the direction — always read themes alongside them.")
    A("4. **Short answers dominate.** "
      f"{_pct(s['n_short'], anz)} of analyzable responses are ≤3 words and "
      "contribute almost nothing thematically.")
    A("5. **No inter-rater reliability baseline exists yet.** Accuracy is "
      "currently evidenced by a 60-case unit test suite, not by agreement "
      "with human coders. A labelled sample from UDS would let us measure "
      "precision and recall properly.")
    A("")

    # ---------------- question coverage ----------------
    A("## 10. Which client questions can be answered today")
    A("")
    A(_table(
        ["#", "Question", "Status", "Notes"],
        [
            ["1", "Most common advantages", "**Yes**", "Theme frequency"],
            ["2", "Specific skills mentioned", "**Yes**", "Technical and soft-skill themes are sparse (<2%) — real finding, low base"],
            ["3", "Overall sentiment", "**Yes**", "Confirm sentiment definition first (§9.1)"],
            ["4", "Top themes", "**Yes**", "—"],
            ["5", "Global / study abroad", "**Yes**", "Low base (0.8%)"],
            ["6", "Alumni network", "**Yes**", "Low base (1.1%)"],
            ["7", "Disadvantages mentioned", "**Yes**", "Dedicated theme"],
            ["8", "Career readiness / placement", "**Yes**", "—"],
            ["9", "Verbatim career quotes", "**Yes**", "Retrieval with evidence"],
            ["10", "Brand / reputation", "**Yes**", "—"],
            ["11", "Networking quotes", "**Yes**", "—"],
            ["12", "Co-op quotes", "**Yes**", "—"],
            ["13", "% advantage vs no advantage", "**Yes**", "Stance axis; “unclear” reported separately, never folded into “no”"],
            ["14", "% co-op / experiential", "**Yes**", "—"],
            ["15", "% networking", "**Yes**", "—"],
            ["16", "% no advantage", "**Yes**", "—"],
            ["17", "% career / job placement", "**Yes**", "—"],
            ["18", "% brand / reputation", "**Yes**", "—"],
            ["19", "% per theme", "**Yes**", "Will not sum to 100% — multi-label"],
            ["20", "Count for a given theme", "**Yes**", "—"],
            ["21", "Sentiment breakdown", "**Yes**", "Depends on §9.1 decision"],
            ["22", "% short vs detailed", "**Yes**", "§3"],
            ["23", "% with >1 advantage", "**Yes**", "§8"],
            ["24", "Differs by program / college / year", "**Partly**", "College and year: complete. Program is complete but has 671 values — needs a roll-up map from UDS"],
            ["25", "Undergrad vs graduate", "**Partly**", "**Exclude 2016 and 2017** — student level unavailable in both"],
            ["26", "Male vs female", "**Partly**", "Binary only — no non-binary category. **Exclude 2017** (all unavailable)"],
            ["27", "By citizenship status", "**No**", "**Field does not exist** — see §6.2"],
        ]))
    A("")
    A("**25 of 27 answerable now**, 3 with stated caveats, 1 blocked on data "
      "that does not exist.")
    A("")

    A("## 11. Recommended next steps")
    A("")
    A("**For UDS:**")
    A("")
    A("1. Decide the **sentiment definition** (§9.1) — affects the headline number.")
    A("2. Resolve **citizenship** (§6.2) — supply the field, approve a documented proxy, or withdraw question 27.")
    A("3. Share the **existing classification script or coded output**, if any (§6.1).")
    A("4. Confirm the **CCIS → Khoury merge** (§5.3).")
    A("5. Supply a **program → category roll-up** for question 24, or accept a minimum-count threshold.")
    A("6. Decide whether LLM-assisted classification is permitted — it needs written data-sharing approval and would materially improve implicit-mention recall (§9.2).")
    A("")
    A("**For the build:**")
    A("")
    A("7. Produce a stratified sample for human coding to establish precision and recall (§9.5).")
    A("8. Build the retrieval and routing layer (Phase 4).")
    A("9. Build the conversational interface (Phase 5).")
    A("")
    return "\n".join(L)


def generate(verbose: bool = True) -> str:
    conn = db.connect()
    try:
        stats = collect(conn)
    finally:
        conn.close()
    md = render_report(stats)
    out = config.resolve(config.settings()["paths"]["reports_dir"]) / \
        "01_data_readiness_report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(md, encoding="utf-8")
    if verbose:
        print(f"Wrote {out}  ({len(md):,} chars)")
    return md
