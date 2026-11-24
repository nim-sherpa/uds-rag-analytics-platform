"""
Personal-details (PII) scan for free-text responses.

The respondent IDs in this survey are already de-identified, but people can
still type identifying details into an open-ended answer: an email address,
a phone number, a student ID, or a named professor or employer contact.

What this module does:
  scan()  - counts likely personal details by TYPE. Used at build time to
            flag responses (stored by response ID + type only; the matched
            text is never stored or printed).
  scrub() - returns a COPY of the text with those details replaced by
            placeholders like [EMAIL]. Used later, before any text could be
            sent outside this machine. The stored original is never changed.

Limitations (stated plainly so nobody over-trusts it):
  * Pattern-based. It catches structured details well (emails, phones,
    URLs, ID-like numbers) but only finds people's names when a cue is
    present ("Professor Smith", "my name is ..."). Free-standing names
    ("I worked with Sarah") need a named-entity model; that's a later step.
  * Flags are "may contain", for human review, not proof.
"""

from __future__ import annotations

import re
from collections import Counter

# Order matters: earlier patterns are replaced first in scrub(), so an email
# is not also half-matched as a social handle.
PATTERNS: dict[str, re.Pattern[str]] = {
    "email": re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"),
    "url": re.compile(r"\bhttps?://\S+|\bwww\.\S+", re.IGNORECASE),
    "ssn": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "phone": re.compile(
        r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)"
    ),
    # 9-digit numbers look like Northeastern student IDs (NUIDs).
    "id_number": re.compile(r"(?<!\d)\d{9}(?!\d)"),
    "social_handle": re.compile(r"(?<![\w@])@[A-Za-z0-9_]{3,}\b"),
    # Named people, only where a cue makes it likely. Case-sensitive on the
    # name itself so "professor of engineering" doesn't match.
    "person_name": re.compile(
        # "Professor" takes no period, so "...my professor. They were..."
        # (a sentence break) is not read as a title + name.
        r"\b(?:[Pp]rofessor|[Pp]rof\.|[Dd]r\.|Mr\.?|Mrs\.?|Ms\.?|[Dd]ean)\s+[A-Z][a-z]+"
        r"|\b[Mm]y name is\s+[A-Z][a-z]+"
    ),
}

PLACEHOLDERS = {
    "email": "[EMAIL]",
    "url": "[URL]",
    "ssn": "[ID]",
    "phone": "[PHONE]",
    "id_number": "[ID]",
    "social_handle": "[HANDLE]",
    "person_name": "[NAME]",
}


def scan(text: str | None) -> Counter[str]:
    """Count likely personal details in `text`, by type. Never returns the text."""
    found: Counter[str] = Counter()
    if not text:
        return found
    remaining = text
    for kind, pat in PATTERNS.items():
        hits = pat.findall(remaining)
        if hits:
            found[kind] += len(hits)
            # Remove what was found so later patterns don't double-count it.
            remaining = pat.sub(" ", remaining)
    return found


def scrub(text: str | None) -> str:
    """Copy of `text` with likely personal details replaced by placeholders."""
    if not text:
        return text or ""
    out = text
    for kind, pat in PATTERNS.items():
        out = pat.sub(PLACEHOLDERS[kind], out)
    return out
