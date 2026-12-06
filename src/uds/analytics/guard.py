"""
Availability guard: can this field be used, and for which years?

Every analytics function asks the guard before it groups or filters by a
field. The answer comes from what the data actually holds:

  field_registry  - does the field exist at all, and its caveats
  field_coverage  - per year, is it populated well enough to use
  program_groups  - the program roll-up must be approved by UDS

Three outcomes:
  usable       - every requested year can be used
  partial      - some years must be dropped; the result says which and why
  unavailable  - the field can't answer this at all; the reason is given

The guard never substitutes another field for a missing one (e.g. the
IPEDS "Non-Resident Alien" race category is NOT citizenship).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from .. import programs

# Fields an analysis can group or filter by -> column in the analysis frame.
# Registry/coverage rows are keyed by the coverage name on the right.
FIELDS: dict[str, str] = {
    "survey_year": "survey_year",
    "college": "college",
    "major": "major",
    "program": "program",
    "program_group": "program",        # derived from program (approved roll-up)
    "credential": "program",           # derived from program
    "degree": "degree",
    "gender": "gender",
    "race": "race",
    "level_group": "level_group",
    "campus": "campus",
    "age_at_graduation": "age_at_graduation",
}

ALIASES = {
    "year": "survey_year",
    "student_level": "level_group",
    "level": "level_group",
    "ug_vs_grad": "level_group",
    "undergrad_vs_grad": "level_group",
    "age": "age_at_graduation",
    "ethnicity": "race",
    "school": "college",
    "program_area": "program_group",
    "field_of_study": "program_group",
    "degree_level": "credential",
}

# Registry names that differ from the coverage/frame name.
REGISTRY_NAME = {"level_group": "student_level"}

LABELS = {
    "survey_year": "Survey year", "college": "College", "major": "Major",
    "program": "Program", "program_group": "Program group",
    "credential": "Degree level", "degree": "Degree", "gender": "Gender",
    "race": "Race/ethnicity (IPEDS)", "level_group": "Undergraduate vs graduate",
    "campus": "Campus", "age_at_graduation": "Age at graduation",
}

USABLE, PARTIAL, UNAVAILABLE = "usable", "partial", "unavailable"


@dataclass
class Availability:
    field: str                       # canonical name (or what was asked for)
    status: str                      # usable | partial | unavailable
    years: list[int] = field(default_factory=list)          # years that can be used
    excluded_years: list[int] = field(default_factory=list)  # requested but dropped
    reason: str = ""                 # why unavailable, or why years were dropped
    note: str = ""                   # standing caveat from the field registry

    @property
    def ok(self) -> bool:
        return self.status != UNAVAILABLE

    @property
    def label(self) -> str:
        return LABELS.get(self.field, self.field)


def canonical(name: str) -> str:
    key = name.strip().lower().replace(" ", "_").replace("-", "_")
    return ALIASES.get(key, key)


def dataset_years(conn: sqlite3.Connection) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT survey_year FROM response ORDER BY 1")]


def _years_text(years: list[int]) -> str:
    """[2016, 2017, 2018, 2021] -> '2016-2018 and 2021'."""
    if not years:
        return ""
    years = sorted(years)
    runs, start, prev = [], years[0], years[0]
    for y in years[1:] + [None]:
        if y is not None and y == prev + 1:
            prev = y
            continue
        runs.append(str(start) if start == prev else f"{start}-{prev}")
        if y is not None:
            start = prev = y
    return runs[0] if len(runs) == 1 else ", ".join(runs[:-1]) + " and " + runs[-1]


def check(conn: sqlite3.Connection, name: str, years: list[int] | None = None) -> Availability:
    """Is `name` usable for `years` (default: every survey year)?"""
    fld = canonical(name)
    all_years = dataset_years(conn)
    wanted = sorted(set(years)) if years else all_years
    outside = [y for y in wanted if y not in all_years]
    if outside:
        return Availability(fld, UNAVAILABLE, reason=(
            f"The survey has no responses for {_years_text(outside)}. "
            f"It covers {_years_text(all_years)}."))

    reg_name = REGISTRY_NAME.get(fld, fld)
    reg = conn.execute(
        "SELECT available, exists_in_source, note FROM field_registry WHERE field_name = ?",
        (reg_name,)).fetchone()

    if fld not in FIELDS:
        if reg is not None and not reg["exists_in_source"]:
            return Availability(fld, UNAVAILABLE, reason=(
                f"This dataset has no {fld.replace('_', ' ')} field, so this can't be "
                "answered from the survey data. No other field is used as a stand-in."),
                note=reg["note"] or "")
        return Availability(fld, UNAVAILABLE, reason=(
            f"The survey data has no field called '{name}'. Fields that can be "
            f"used: {', '.join(LABELS[f] for f in FIELDS)}."))

    if fld == "survey_year":
        return Availability(fld, USABLE, years=wanted)

    if fld in ("program_group", "credential") and programs.spec().get("status") != "approved":
        return Availability(fld, UNAVAILABLE, reason=(
            "The program grouping hasn't been approved by UDS yet."))

    cov_name = FIELDS[fld]
    usable = {r[0] for r in conn.execute(
        "SELECT survey_year FROM field_coverage WHERE field_name = ? AND is_usable = 1",
        (cov_name,))}
    ok = [y for y in wanted if y in usable]
    dropped = [y for y in wanted if y not in usable]
    note = (reg["note"] if reg else "") or ""
    label = LABELS[fld]

    if not ok:
        return Availability(fld, UNAVAILABLE, excluded_years=dropped, note=note, reason=(
            f"{label} isn't recorded for {_years_text(dropped)}"
            + (f"; it is only usable for {_years_text(sorted(usable))}." if usable else ".")))
    if dropped:
        return Availability(fld, PARTIAL, years=ok, excluded_years=dropped, note=note,
                            reason=f"{label} isn't recorded for {_years_text(dropped)}, "
                                   "so those years are left out.")
    return Availability(fld, USABLE, years=ok, note=note)
