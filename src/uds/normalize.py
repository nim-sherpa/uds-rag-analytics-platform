"""
Field and text normalization.

Governing rule, which the whole project depends on:

    We never delete a value and we never invent one. Anything missing,
    blank, ambiguous or unrecognized becomes the explicit sentinel
    "Not Available" and travels through the pipeline as a real category
    that can be counted and reported.

That is what lets the chatbot say "gender is unavailable for 1,437
respondents" instead of silently excluding them and quoting a percentage
that is subtly wrong.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

from . import config

SENTINEL = config.SENTINEL

# Collapse any run of whitespace (including the stray double spaces in the
# source headers and newlines inside verbatims) to a single space.
_WS = re.compile(r"\s+")

# Hyphen/dash variants: figure dash, en/em dash, minus sign, non-breaking
# hyphen, hyphen bullet, horizontal bar - all folded to ASCII "-".
_DASHES = re.compile(r"[‐-―−⁃﹘﹣－]")


def clean_text(value) -> str:
    """Whitespace/unicode-normalized copy of a verbatim, used for MATCHING only.

    The original string is always preserved separately as raw_text - that is
    the evidence of record and what gets quoted back to a user.
    """
    if value is None:
        return ""
    # pandas represents a missing cell as float NaN even under dtype=str.
    # NaN is the only value that is not equal to itself, so this catches it
    # without importing pandas into this module.
    if isinstance(value, float) and value != value:
        return ""
    s = str(value)
    # NFKC folds curly quotes and full-width characters to plain ASCII forms,
    # so "co‑op" with a non-breaking hyphen matches "co-op".
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("’", "'").replace("‘", "'")
    s = s.replace("“", '"').replace("”", '"')
    # Fold EVERY dash variant to ASCII hyphen-minus. This matters: NFKC maps
    # the non-breaking hyphen U+2011 to U+2010, not to "-", so "co‑op" pasted
    # from a word processor would otherwise fail to match the co-op pattern.
    s = _DASHES.sub("-", s)
    return _WS.sub(" ", s).strip()


def is_missing(value, extra_tokens: list[str] | None = None) -> bool:
    """True when a cell means 'we do not know'."""
    if value is None:
        return True
    s = clean_text(value)
    if s == "":
        return True
    tokens = {t.strip().lower() for t in config.normalization().get("missing_tokens", [])}
    if extra_tokens:
        tokens |= {t.strip().lower() for t in extra_tokens}
    # pandas renders missing numerics as the literal string "nan"
    return s.lower() in tokens or s.lower() == "nan"


def map_field(value, field: str) -> tuple[str, str | None]:
    """
    Normalize one categorical field using config/normalization.yaml.

    Returns (normalized_value, raw_value).

    An unrecognized value does NOT silently pass through: it becomes
    "Not Available" so that typos and new truncation artifacts surface as
    missing data rather than inventing a spurious category. Unmapped values
    are reported by scripts/run_build.py so the map can be extended.
    """
    raw = None if value is None else str(value)
    spec = config.normalization()["fields"].get(field, {})
    mapping = spec.get("map", {})

    if is_missing(value):
        return SENTINEL, raw

    s = clean_text(value)

    if s in mapping:
        return mapping[s], raw

    # Case-insensitive second pass, to tolerate casing drift between years.
    lowered = {k.lower(): v for k, v in mapping.items()}
    if s.lower() in lowered:
        return lowered[s.lower()], raw

    return SENTINEL, raw


def level_group(student_level: str) -> str:
    """Roll a detailed student level up to Undergraduate / Graduate / Law."""
    gmap = config.normalization()["fields"]["student_level"].get("group_map", {})
    return gmap.get(student_level, SENTINEL)


def passthrough_field(value) -> str:
    """
    For high-cardinality free-text fields (major, degree, program) that have
    no curated map. Whitespace is normalized; missing becomes the sentinel.
    Values are otherwise left exactly as supplied.
    """
    if is_missing(value):
        return SENTINEL
    return clean_text(value)


def parse_year(value) -> int | None:
    if is_missing(value):
        return None
    m = re.search(r"(19|20)\d{2}", str(value))
    return int(m.group(0)) if m else None


def parse_age(value) -> int | None:
    """Age is genuinely absent in most years - NULL is honest here."""
    if is_missing(value):
        return None
    try:
        age = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None
    # Guard against stray codes leaking in as ages.
    return age if 15 <= age <= 100 else None


def text_hash(text: str) -> str:
    """
    Fingerprint for duplicate DETECTION (never deletion).

    Case- and punctuation-insensitive so that "No", "no" and "No." group
    together for reporting purposes.
    """
    s = clean_text(text).lower()
    s = re.sub(r"[^\w\s]", "", s)
    s = _WS.sub(" ", s).strip()
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def is_non_answer(text: str) -> bool:
    """
    Present but carries no analyzable content: "n/a", "idk", "...", "?".

    Kept separate from blank because the respondent did engage with the
    question; both are retained in the database and merely flagged.
    """
    s = clean_text(text).lower().strip()
    if s == "":
        return False  # that is blank, not a non-answer
    tokens = {t.lower() for t in config.settings()["response_rules"]["non_answer_tokens"]}
    if s.rstrip(".!?") in tokens or s in tokens:
        return True
    # Punctuation- or digits-only.
    return bool(re.fullmatch(r"[\W\d_]+", s))


def word_count(text: str) -> int:
    s = clean_text(text)
    return len(s.split()) if s else 0
