"""Program roll-up rules (config/program_groups.yaml)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import programs  # noqa: E402


@pytest.mark.parametrize("program, group, credential", [
    ("MSCS Computer Science", "computing_data", "master"),
    ("BSME Mechanical Engineering", "engineering", "bachelor"),
    ("BSBA Finance Conc", "business", "bachelor"),
    ("JD Law", "law", "professional_doctorate"),
    ("PHARMD Pharmacy Graduate", "pharmacy", "professional_doctorate"),
    ("BSN Nursing - 2nd Degree", "nursing", "bachelor"),
    ("PhD Physics", "physical_math_env", "research_doctorate"),
    ("BS/MS Comp Science/Mathematics", "computing_data", "accelerated"),
    ("BS Behavioral Neuroscience", "life_sciences", "bachelor"),      # override
    ("MS Business Analytics", "business", "master"),                   # override
    ("MPS Applied Machine lntel(CPS)", "computing_data", "master"),    # typo in source
    ("BA Political Sci/Intl Affairs", "social_sciences", "bachelor"),
    ("BA Communication Studies", "humanities_comm", "bachelor"),
    ("BFA Design", "arts_media_design", "bachelor"),
    ("EdD Education (CPS)", "education", "professional_doctorate"),
])
def test_known_programs(program, group, credential):
    g = programs.classify(program)
    assert (g.field_group, g.credential) == (group, credential)


def test_combined_major_goes_to_first_subject():
    g = programs.classify("BS Comp Sci/Business Admin")
    assert g.field_group == "computing_data" and g.combined
    g = programs.classify("BS Economics/Business Admin")
    assert g.field_group == "social_sciences" and g.combined


def test_unknown_program_falls_back_to_college():
    g = programs.classify("MS Something Brand New", "College of Engineering")
    assert (g.field_group, g.rule) == ("engineering", "college")


def test_missing_program():
    assert programs.classify("Not Available").field_group == "not_available"
    assert programs.classify("").field_group == "not_available"


def test_every_group_code_has_a_label():
    spec = programs.spec()
    used = {r["group"] for r in spec["rules"]} | set(spec["overrides"].values()) \
        | set(spec["college_fallback"].values()) | set(spec["credential_groups"])
    assert used <= set(spec["groups"])


def test_grouping_is_still_a_draft():
    # Reports must not present the roll-up as approved until UDS signs off.
    assert programs.spec()["status"] == "draft"
