"""
Tests for the normalization and classification rules.

These are the behaviours the analytics layer depends on being true. Each test
documents a decision that was made deliberately, so if someone changes a
regex in config/taxonomy.yaml and a test fails, the failure says which
promise was broken.

Run with:  python -m pytest tests/ -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import normalize  # noqa: E402
from uds.classify.rules import RuleClassifier  # noqa: E402

SENTINEL = "Not Available"


@pytest.fixture(scope="module")
def clf():
    return RuleClassifier()


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------

class TestMissingHandling:
    """Missing data must become a countable category, never vanish."""

    @pytest.mark.parametrize("value", [None, "", "   ", float("nan"), "Not Available", "99"])
    def test_missing_values_become_sentinel(self, value):
        got, _ = normalize.map_field(value, "college")
        assert got == SENTINEL

    def test_nan_is_not_the_string_nan(self):
        # Regression: pandas renders a missing cell as float NaN even under
        # dtype=str. An earlier version stringified it to "nan", which turned
        # 45 blank responses into 3-character answers.
        assert normalize.clean_text(float("nan")) == ""
        assert normalize.word_count(float("nan")) == 0

    def test_unrecognized_value_does_not_pass_through(self):
        # An unmapped value must surface as missing rather than inventing a
        # new category, so typos and new truncations are visible.
        got, raw = normalize.map_field("College of Wizardry", "college")
        assert got == SENTINEL
        assert raw == "College of Wizardry"


class TestCrossYearReconciliation:
    """The same real-world category spelled differently across years."""

    @pytest.mark.parametrize("variant", [
        "Bouve College of Hlth Sciences",      # abbreviated (most years)
        "Bouve College of Health Sciences",    # long form (2025 export)
    ])
    def test_college_variants_unify(self, variant):
        got, _ = normalize.map_field(variant, "college")
        assert got == "Bouvé College of Health Sciences"

    @pytest.mark.parametrize("truncated,expected", [
        ("Black or African A", "Black or African American"),
        ("Race and Ethnicity", "Race and Ethnicity Unknown"),
        ("Native Hawaiian or", "Native Hawaiian or Pacific Islander"),
    ])
    def test_truncated_race_values_repaired(self, truncated, expected):
        got, _ = normalize.map_field(truncated, "race")
        assert got == expected

    @pytest.mark.parametrize("variant", [
        "Undergrad Specialty Semester", "Undergrad Special", "Undergrad Spe",
    ])
    def test_truncated_student_level_unifies(self, variant):
        got, _ = normalize.map_field(variant, "student_level")
        assert got == "Undergraduate (Specialty)"
        assert normalize.level_group(got) == "Undergraduate"

    def test_cps_rolls_up_to_the_right_group(self):
        assert normalize.level_group("Graduate (CPS)") == "Graduate"
        assert normalize.level_group("Undergraduate (CPS)") == "Undergraduate"

    def test_law_is_its_own_group_not_graduate(self):
        # Law is reported separately by UDS; folding it into Graduate would
        # silently change every undergrad-vs-grad comparison.
        assert normalize.level_group("Law") == "Law"


class TestResponseFlags:
    def test_blank_is_not_a_non_answer(self):
        # Blank (never typed) and non-answer ("n/a") are different states and
        # are counted separately.
        assert normalize.is_non_answer("") is False
        assert normalize.is_non_answer("n/a") is True
        assert normalize.is_non_answer("...") is True

    def test_real_answer_is_not_flagged(self):
        assert normalize.is_non_answer("Co-op") is False

    def test_duplicate_hash_ignores_case_and_punctuation(self):
        # "No", "no" and "No." are the same answer for duplicate REPORTING.
        assert normalize.text_hash("No") == normalize.text_hash("no.")
        assert normalize.text_hash("Co-op!") == normalize.text_hash("co-op")

    def test_unicode_punctuation_folded(self):
        # Curly apostrophes and non-breaking hyphens must not defeat matching.
        assert normalize.clean_text("co‑op") == "co-op"
        assert normalize.clean_text("don’t") == "don't"


# ---------------------------------------------------------------------------
# Stance
# ---------------------------------------------------------------------------

class TestStance:
    @pytest.mark.parametrize("text", [
        "Yes", "yes, co-op", "Absolutely", "Definitely, the co-op program",
    ])
    def test_leading_affirmation(self, clf, text):
        assert clf.stance_for(text).value == "yes"

    @pytest.mark.parametrize("text", [
        "No", "nope", "Not really", "I don't think so", "Not at all",
    ])
    def test_leading_negation(self, clf, text):
        assert clf.stance_for(text).value == "no"

    @pytest.mark.parametrize("text", ["Not sure", "Maybe", "idk", "No idea"])
    def test_uncertainty_is_not_counted_as_no(self, clf, text):
        # Critical: folding "not sure" into "no" would inflate the
        # no-advantage percentage the client reports.
        assert clf.stance_for(text).value == "unclear"

    def test_qualified_yes_becomes_mixed(self, clf):
        v = clf.stance_for("Yes, due to the co-op program, but the tuition is not worth it")
        assert v.value == "mixed"

    def test_bare_yes_is_not_mixed(self, clf):
        assert clf.stance_for("Yes, co-op helps a lot").value == "yes"

    def test_stance_inferred_without_a_leading_marker(self, clf):
        # No "yes" at the start, but a concrete advantage is named.
        v = clf.stance_for("Co-op gives us two years of industry experience")
        assert v.value == "yes"
        assert v.confidence < 0.95  # inferred, so less certain than a lead

    def test_blank_is_no_response_not_no(self, clf):
        assert clf.stance_for("", is_analyzable=False).value == "no_response"

    def test_evidence_is_recorded(self, clf):
        assert clf.stance_for("No, I don't see any advantage").evidence


# ---------------------------------------------------------------------------
# Themes
# ---------------------------------------------------------------------------

class TestThemes:
    @staticmethod
    def _presence(labels, code):
        return next(l.presence for l in labels if l.code == code)

    def test_every_theme_receives_a_judgment(self, clf):
        # The SOW requires that absence is recorded, not merely implied by a
        # missing row - so a label exists for every theme in the taxonomy.
        labels = clf.themes_for("Co-op", 1)
        codes = {l.code for l in labels}
        assert "global_international" in codes
        assert self._presence(labels, "global_international") == "not_mentioned"

    def test_multiple_themes_on_one_response(self, clf):
        text = ("The co-op program gave me real work experience and the "
                "alumni network helped me find a job")
        labels = clf.themes_for(text, len(text.split()))
        for code in ("co_op_experiential", "work_experience",
                     "alumni_network", "career_job_placement"):
            assert self._presence(labels, code) in ("explicit", "implicit"), code

    @pytest.mark.parametrize("spelling", ["co-op", "coop", "co op", "Co-Op", "co-ops"])
    def test_coop_spelling_variants(self, clf, spelling):
        labels = clf.themes_for(f"Yes, {spelling} helped", 4)
        assert self._presence(labels, "co_op_experiential") == "explicit"

    def test_cooperative_is_not_a_coop_mention(self, clf):
        # Exclusion rule: "cooperative" / "cooperation" must not match co-op.
        labels = clf.themes_for("Students are cooperative and friendly", 5)
        assert self._presence(labels, "co_op_experiential") == "not_mentioned"

    def test_computer_networking_is_not_professional_networking(self, clf):
        labels = clf.themes_for("I learned network security and protocols", 6)
        assert self._presence(labels, "networking_connections") != "explicit"

    def test_coop_experience_does_not_double_count_work_experience(self, clf):
        # Regression: a bare \bexperience\b pattern matched inside "co-op
        # experience" and inflated work_experience by ~4.4k responses.
        labels = clf.themes_for("Yes because of my co-op experience", 6)
        assert self._presence(labels, "co_op_experiential") == "explicit"
        assert self._presence(labels, "work_experience") == "not_mentioned"

    def test_genuine_work_experience_still_detected(self, clf):
        labels = clf.themes_for("We graduate with far more work experience", 7)
        assert self._presence(labels, "work_experience") == "explicit"

    def test_short_answers_get_lower_absence_confidence(self, clf):
        # "Yes" does not tell us the respondent thinks co-op is irrelevant -
        # only that they did not elaborate. Absence confidence reflects that.
        brief = clf.themes_for("Yes", 1)
        detailed = clf.themes_for(
            "Northeastern offers a strong curriculum taught by engaged "
            "faculty across many departments and disciplines", 14)
        b = next(l for l in brief if l.code == "global_international")
        d = next(l for l in detailed if l.code == "global_international")
        assert b.presence == d.presence == "not_mentioned"
        assert b.confidence < d.confidence

    def test_theme_fires_on_mention_not_endorsement(self, clf):
        # A complaint about networking is still a mention of networking;
        # stance carries the negativity, not the theme.
        labels = clf.themes_for("No, the alumni network was useless to me", 8)
        assert self._presence(labels, "alumni_network") == "explicit"
        assert clf.stance_for("No, the alumni network was useless to me").value == "no"

    def test_disadvantage_detected_alongside_advantage(self, clf):
        text = "Yes the co-op is great but the tuition cost is a real downside"
        labels = clf.themes_for(text, len(text.split()))
        assert self._presence(labels, "co_op_experiential") == "explicit"
        assert self._presence(labels, "disadvantage_mentioned") == "explicit"


# ---------------------------------------------------------------------------
# Sentiment
# ---------------------------------------------------------------------------

class TestSentiment:
    def test_explicit_positive_vocabulary(self, clf):
        assert clf.sentiment_for("Co-op is an invaluable advantage",
                                 stance="yes").value == "positive"

    def test_explicit_negative_vocabulary(self, clf):
        assert clf.sentiment_for("The program was a complete waste of money",
                                 stance="no").value == "negative"

    def test_both_valences_give_mixed(self, clf):
        assert clf.sentiment_for("Great co-op but terrible advising",
                                 stance="mixed").value == "mixed"

    def test_evaluative_mode_falls_back_to_stance(self, clf):
        # No valence vocabulary at all - polarity comes from the judgment.
        if clf.sentiment_mode != "evaluative":
            pytest.skip("sentiment_mode is not 'evaluative'")
        flat_yes = clf.sentiment_for("Co-op gave me two years in industry",
                                     stance="yes")
        assert flat_yes.value == "positive"
        assert flat_yes.confidence < 0.70  # inferred, not observed

    def test_sentiment_is_independent_of_stance(self, clf):
        # Same stance, different sentiment - the axes must not collapse.
        a = clf.sentiment_for("No", stance="no")
        b = clf.sentiment_for("No, and I resent paying for it", stance="no")
        assert b.value == "negative"
        assert b.confidence > a.confidence


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------

def test_model_version_encodes_sentiment_mode(clf):
    # Labels produced under different sentiment definitions must never be
    # pooled, so the definition is part of the version identity.
    assert clf.sentiment_mode in clf.version
