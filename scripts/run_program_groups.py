#!/usr/bin/env python3
"""
Build the program roll-up REVIEW SHEET for UDS.

    python scripts/run_program_groups.py

Applies the draft rules in config/program_groups.yaml to every program in
the database and writes data/processed/reports/program_grouping_review.xlsx:

  Summary        - each field group: programs, responses, by credential
  Group x year   - responses per group per survey year; cells under the
                   minimum size are flagged (too small to report)
  Programs       - all 671 programs: responses, main college, group,
                   credential, combined major, and HOW it was placed.
                   "Check" marks judgment calls UDS should look at first.
  How it works   - the rules in plain English

Contains program names and counts only, no response text. It stays local
(data/ is git-ignored); share it with UDS through the approved channel.
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db, programs  # noqa: E402

RULE_LABELS = {
    "override": "Named exception (judgment call)",
    "credential": "Degree abbreviation names the field",
    "keyword": "Keyword in the program name",
    "college": "No keyword matched; used the college",
    "none": "Not placed",
}


def main() -> int:
    conn = db.connect()
    rows = pd.read_sql_query(
        "SELECT program, college, survey_year FROM respondent", conn)

    main_college = (rows.groupby(["program", "college"]).size().reset_index(name="n")
                        .sort_values("n", ascending=False).drop_duplicates("program")
                        .set_index("program")["college"])
    per_program = rows.groupby("program").size().rename("responses")

    placed = []
    for prog, n in per_program.items():
        g = programs.classify(prog, main_college.get(prog, ""))
        placed.append({
            "Program": prog,
            "Responses": int(n),
            "Main college": main_college.get(prog, ""),
            "Field group": programs.group_label(g.field_group),
            "Credential": programs.credential_label(g.credential),
            "Combined major": "Yes" if g.combined else "",
            "Placed by": RULE_LABELS[g.rule],
            "Check": "Yes" if g.rule in ("override", "college", "none") else "",
            "_code": g.field_group,
            "_cred": g.credential,
        })
    prog_df = pd.DataFrame(placed).sort_values(["Field group", "Responses"],
                                               ascending=[True, False])

    # Summary by field group, with a credential breakdown.
    summary = prog_df.pivot_table(index="Field group", columns="Credential",
                                  values="Responses", aggfunc="sum", fill_value=0)
    summary.insert(0, "Programs", prog_df.groupby("Field group").size())
    summary.insert(1, "Responses", prog_df.groupby("Field group")["Responses"].sum())
    summary = summary.sort_values("Responses", ascending=False).reset_index()

    # Group x year, flagging cells too small to report.
    spec = programs.spec()
    min_n = int(spec.get("min_cell_size", 30))
    code_of = dict(zip(prog_df["Program"], prog_df["Field group"]))
    rows["Field group"] = rows["program"].map(code_of)
    by_year = rows.pivot_table(index="Field group", columns="survey_year",
                               values="program", aggfunc="count", fill_value=0)
    small = int((by_year < min_n).sum().sum())

    how = pd.DataFrame({"Step": [
        f"Status: {spec['status'].upper()} (version {spec['version']}). Not used in reports until UDS approves.",
        "Each program gets a FIELD GROUP (subject area) and a CREDENTIAL (degree level).",
        "1. Named exceptions first: judgment calls listed by exact program name.",
        "2. Degree abbreviations that name the field (BSME, MSCS, JD, PHARMD...).",
        "3. Keywords in the program name, checking the FIRST named subject before the rest.",
        "4. If nothing matches, the respondent's college.",
        "Combined majors (e.g. 'Comp Sci/Business Admin') go to their first named subject.",
        f"Groups or group-by-year cells with fewer than {min_n} responses are not reported "
        f"(too unreliable, and small groups can identify people). {small} group-by-year cells are under {min_n}.",
        "To change a placement: tell us the program and the group it belongs in.",
    ]})

    out_dir = config.resolve(config.settings()["paths"]["local_reports_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "program_grouping_review.xlsx"
    with pd.ExcelWriter(out) as xw:
        how.to_excel(xw, sheet_name="How it works", index=False)
        summary.to_excel(xw, sheet_name="Summary", index=False)
        by_year.reset_index().to_excel(xw, sheet_name="Group x year", index=False)
        prog_df.drop(columns=["_code", "_cred"]).to_excel(xw, sheet_name="Programs", index=False)
        for ws in xw.book.worksheets:
            for col in ws.columns:
                width = max(len(str(c.value or "")) for c in col)
                ws.column_dimensions[col[0].column_letter].width = min(max(10, width + 2), 110)
            ws.freeze_panes = "A2"

    print(f"{len(prog_df)} programs -> {prog_df['_code'].nunique()} field groups")
    print(summary[["Field group", "Programs", "Responses"]].to_string(index=False))
    print(f"\nTo check first (judgment calls / college fallback): {(prog_df['Check'] == 'Yes').sum()}")
    print(f"Group-by-year cells under {min_n}: {small}")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
