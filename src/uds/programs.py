"""
Program roll-up: map each of the 671 program names to a field group and a
credential level, so program-level questions can be answered on groups big
enough to give reliable (and non-identifying) percentages.

The rules live in config/program_groups.yaml and are a DRAFT until UDS
approves them. This module only reads program names and colleges (no
response text).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from . import config

NOT_AVAILABLE = "Not Available"


@dataclass(frozen=True)
class ProgramGroup:
    program: str
    field_group: str        # group code, e.g. "computing_data"
    credential: str         # bachelor | master | accelerated | research_doctorate | ...
    combined: bool          # combined major ("Comp Sci/Business Admin")
    rule: str               # how it was placed: override | credential | keyword | college | none


@lru_cache(maxsize=1)
def spec() -> dict:
    return config._load_yaml(config.resolve("config/program_groups.yaml"))


def group_label(code: str) -> str:
    return spec()["groups"][code]


def credential_label(code: str) -> str:
    return spec()["labels"][code]


def _split(program: str) -> tuple[str, str]:
    """('BS/MS', 'Comp Science/Mathematics') from 'BS/MS Comp Science/Mathematics'."""
    token, _, rest = program.strip().partition(" ")
    return token, rest.strip()


def _credential(token: str) -> str:
    creds = spec()["credentials"]
    lookup = {abbr.upper(): level for level, abbrs in creds.items() for abbr in abbrs}
    parts = [p.upper() for p in token.split("/") if p]
    levels = [lookup.get(p) for p in parts]
    if len(parts) > 1 and "bachelor" in levels and "master" in levels:
        return "accelerated"
    return next((lv for lv in levels if lv), "unknown")


def _clean(subject: str) -> str:
    """Drop delivery/format suffixes that say nothing about the field."""
    s = re.sub(r"\((CPS|DE)\)", " ", subject, flags=re.I)
    s = re.sub(r"\b(- ?align|online|adv(anced)? entr\w*|-?\s*AL)\s*$", " ", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip(" -")


@lru_cache(maxsize=1)
def _compiled_rules() -> list[tuple[str, list[re.Pattern]]]:
    return [(r["group"], [re.compile(p, re.I) for p in r["patterns"]]) for r in spec()["rules"]]


def _match(text: str) -> str | None:
    for group, patterns in _compiled_rules():
        if any(p.search(text) for p in patterns):
            return group
    return None


def classify(program: str, college: str = "") -> ProgramGroup:
    program = (program or "").strip()
    if not program or program == NOT_AVAILABLE:
        return ProgramGroup(program or NOT_AVAILABLE, "not_available", "unknown", False, "none")

    sp = spec()
    token, subject = _split(program)
    credential = _credential(token)
    subject = _clean(subject)
    first = subject.split("/")[0].strip()
    combined = "/" in subject

    if program in sp.get("overrides", {}):
        return ProgramGroup(program, sp["overrides"][program], credential, combined, "override")

    for group, abbrs in sp.get("credential_groups", {}).items():
        if any(token.upper().split("/")[0] == a.upper() for a in abbrs):
            return ProgramGroup(program, group, credential, combined, "credential")

    for text in (first, subject):
        group = _match(text)
        if group:
            return ProgramGroup(program, group, credential, combined, "keyword")

    fallback = sp.get("college_fallback", {}).get(college.split(",")[0].strip())
    if fallback:
        return ProgramGroup(program, fallback, credential, combined, "college")
    return ProgramGroup(program, "interdisciplinary", credential, combined, "none")
