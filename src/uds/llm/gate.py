"""
Data-protection gate for AI providers.

The single rule this module enforces in code, not just in policy:

    Real, NDA-covered survey responses may go to a CLOUD AI provider only if
    UDS's written approval is on file AND that provider is on the approved
    list (config/settings.yaml -> classification.llm).

Local providers (Ollama on this machine) are always allowed: nothing leaves
the computer. Synthetic datasets (marked `synthetic: true` in their dataset
config) are always allowed: they contain no real responses.

Every call site asks `check()` first. A refusal raises DataProtectionError
with a plain-English reason, so a mistake fails loudly instead of quietly
sending data out.
"""

from __future__ import annotations

import sqlite3

from .. import config


class DataProtectionError(PermissionError):
    """Sending this data to this provider is not allowed."""


def llm_settings() -> dict:
    return config.settings()["classification"]["llm"]


def provider_location(provider: str) -> str:
    if provider == "fake":
        from .providers import FAKE_LOCATION
        return FAKE_LOCATION
    try:
        return llm_settings()["providers"][provider]["location"]
    except KeyError:
        raise ValueError(f"Unknown AI provider {provider!r}. Configure it under "
                         "classification.llm.providers in config/settings.yaml") from None


def data_is_synthetic(conn: sqlite3.Connection) -> bool:
    """True only if EVERY dataset in this database is marked synthetic."""
    rows = conn.execute("SELECT is_synthetic FROM dataset").fetchall()
    return bool(rows) and all(r[0] == 1 for r in rows)


def check(provider: str, conn: sqlite3.Connection) -> str:
    """
    Raise DataProtectionError unless `provider` may see this database's
    response text. Returns a short reason when allowed (for the run log).
    """
    where = provider_location(provider)
    if where == "local":
        return "local provider: responses stay on this machine"
    if data_is_synthetic(conn):
        return "synthetic data: no real responses involved"
    cfg = llm_settings()
    if cfg.get("approval_on_file") and provider in (cfg.get("approved_cloud_providers") or []):
        return "written UDS approval on file for this provider"
    raise DataProtectionError(
        f"Refusing to send REAL survey responses to the cloud provider {provider!r}. "
        "This needs written UDS approval (classification.llm.approval_on_file: true) "
        f"and {provider!r} listed in approved_cloud_providers, on a billing-enabled "
        "(paid) tier that does not use prompts for training. Until then, run it "
        "on a synthetic dataset (python scripts/make_demo_data.py).")
