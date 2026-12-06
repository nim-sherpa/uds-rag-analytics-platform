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


# ---------------------------------------------------------------------------
# Free-standing names (named-entity model, runs on this machine)
# ---------------------------------------------------------------------------
# The patterns above only find a name when a cue is present ("Professor Lee").
# redact_names() uses spaCy's small English model to find people's names with
# no cue ("I worked with Sarah"). It runs locally: nothing is sent anywhere.
#
# Only PERSON entities are replaced. Organisations and places are kept on
# purpose: "Northeastern", "Khoury" or an employer name is often exactly what
# the response is about (the Brand / Reputation category), and removing them
# would make the labels worse without protecting a person.
#
# Limitations: a statistical model, so it can miss a name or, rarely, mistake
# a word for one. Use the dry run (scripts/run_llm_label.py --dry-run) to see
# exactly what would be sent.

class NameModelMissing(RuntimeError):
    """The local name-detection model is not installed."""


_NLP = None


def _name_model(model: str):
    global _NLP
    if _NLP is None:
        try:
            import spacy
            _NLP = spacy.load(model, disable=["parser", "lemmatizer", "textcat"])
        except (ImportError, OSError) as exc:
            raise NameModelMissing(
                f"Name detection needs spaCy and its {model!r} model, which are not "
                "installed. Install them with:\n"
                "  pip install spacy\n"
                f"  pip install {model}@https://github.com/explosion/spacy-models/releases/"
                f"download/{model}-3.8.0/{model}-3.8.0-py3-none-any.whl\n"
                "or turn off classification.llm.guardrails.redact_names (not recommended)."
            ) from exc
    return _NLP


def redact_names(texts: list[str], model: str = "en_core_web_sm",
                 keep: tuple[str, ...] = ()) -> tuple[list[str], int]:
    """
    Copies of `texts` with people's names replaced by [NAME], plus how many
    names were replaced in total. Words in `keep` (case-insensitive) are never
    replaced, e.g. "Northeastern" if the model ever mistakes it for a person.
    """
    nlp = _name_model(model)
    keep_low = {k.lower() for k in keep}
    out, n = [], 0
    for doc, text in zip(nlp.pipe(texts, batch_size=64), texts):
        new = text
        # Replace from the end so earlier character offsets stay valid.
        for ent in reversed(doc.ents):
            if ent.label_ != "PERSON":
                continue
            # Keep only the proper-noun words of the entity. The model sometimes
            # sweeps in an ordinary word ("Email Sarah" -> "Email" as a name);
            # a real name is tagged as a proper noun, a common word is not.
            names = [t for t in ent if t.pos_ == "PROPN" and t.text[:1].isupper()
                     and "[" not in t.text and "@" not in t.text]
            if not names:
                continue
            start, end = names[0].idx, names[-1].idx + len(names[-1].text)
            if new[start:end].lower() in keep_low:
                continue
            new = new[:start] + PLACEHOLDERS["person_name"] + new[end:]
            n += 1
        out.append(new)
    return out, n


def scrub_for_cloud(texts: list[str], names: bool = True, model: str = "en_core_web_sm",
                    keep: tuple[str, ...] = ()) -> tuple[list[str], dict[str, int]]:
    """
    Everything we remove before text may leave this machine: the patterns
    above first (so an email is replaced whole), then free-standing names.
    Returns the copies and counts by kind (no text).
    """
    counts: dict[str, int] = {"patterns": 0, "names": 0}
    first = []
    for t in texts:
        counts["patterns"] += sum(scan(t).values())
        first.append(scrub(t))
    if names:
        first, counts["names"] = redact_names(first, model, keep)
    return first, counts
