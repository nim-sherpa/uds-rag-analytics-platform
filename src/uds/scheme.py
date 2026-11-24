"""
Coding scheme versioning and approval status.

The coding scheme is the set of categories (codes, labels, definitions) plus
the stance and sentiment value sets. UDS approves a specific VERSION of it.

The approval is recorded in config/taxonomy.yaml under `scheme:` together
with a fingerprint (`approved_content_hash`) of the approved content. If
anyone edits a category's code, label or definition afterwards, the
fingerprint no longer matches and the scheme reports itself as a DRAFT
until it is re-approved. Changing detection patterns (regexes) does NOT
change the scheme: those are how the categories are detected, not what
they mean.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from . import config


@dataclass(frozen=True)
class SchemeStatus:
    version: str
    status: str             # approved | draft
    multi_label: bool
    approved_by: str | None
    approved_on: str | None
    content_hash: str
    approved_hash: str | None
    reason: str             # plain-English explanation of the status


def content_hash(taxonomy: dict | None = None) -> str:
    """Fingerprint of what the scheme MEANS (not how it is detected)."""
    tax = taxonomy or config.taxonomy()
    content = {
        "themes": [
            {"code": t["code"], "label": t["label"],
             "definition": " ".join(str(t.get("definition", "")).split())}
            for t in tax["themes"]
        ],
        "stance": [v["code"] for v in tax["stance"]["values"]],
        "sentiment": list(tax["sentiment"]["values"]),
    }
    blob = json.dumps(content, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def status(taxonomy: dict | None = None) -> SchemeStatus:
    tax = taxonomy or config.taxonomy()
    meta = tax.get("scheme", {}) or {}
    h = content_hash(tax)
    approved_hash = meta.get("approved_content_hash")
    declared = str(meta.get("status", "draft"))
    version = str(meta.get("version", tax.get("version", "0")))

    if declared != "approved":
        st, why = "draft", "Not yet approved by UDS."
    elif approved_hash != h:
        st, why = "draft", (
            "Categories changed since UDS approved version "
            f"{version}; needs re-approval as a new version.")
    else:
        st, why = "approved", (
            f"Approved by {meta.get('approved_by', 'UDS')} on "
            f"{meta.get('approved_on', '?')}.")

    return SchemeStatus(
        version=version, status=st,
        multi_label=bool(meta.get("multi_label", False)),
        approved_by=meta.get("approved_by"), approved_on=meta.get("approved_on"),
        content_hash=h, approved_hash=approved_hash, reason=why,
    )
