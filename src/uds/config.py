"""
Configuration loading.

Everything that could reasonably change - file paths, thresholds, the theme
taxonomy, the normalization maps - lives in config/*.yaml rather than in the
code. That is what makes this a reusable pipeline instead of a script bonded
to one spreadsheet.
"""

from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

# Resolve the project root from this file's location: src/uds/config.py -> ../..
PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Missing config file: {path}")
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


@lru_cache(maxsize=None)
def settings() -> dict[str, Any]:
    """
    settings.yaml. UDS_LABEL_VERSION overrides analytics.label_version, so a
    synthetic demo (rule-based labels only) can be explored without editing
    the config the real database uses.
    """
    s = _load_yaml(CONFIG_DIR / "settings.yaml")
    if os.environ.get("UDS_LABEL_VERSION"):
        s.setdefault("analytics", {})["label_version"] = os.environ["UDS_LABEL_VERSION"]
    return s


@lru_cache(maxsize=None)
def normalization() -> dict[str, Any]:
    return _load_yaml(CONFIG_DIR / "normalization.yaml")


@lru_cache(maxsize=None)
def taxonomy() -> dict[str, Any]:
    return _load_yaml(CONFIG_DIR / "taxonomy.yaml")


def resolve(relative: str) -> Path:
    """Turn a config-relative path into an absolute one."""
    return (PROJECT_ROOT / relative).resolve()


def db_path() -> Path:
    """
    The analytical database. UDS_DB_PATH overrides it, so demos and tests
    can run against synthetic data without touching the real database.
    """
    p = Path(os.environ["UDS_DB_PATH"]) if os.environ.get("UDS_DB_PATH") \
        else resolve(settings()["paths"]["database"])
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def review_db_path() -> Path:
    """
    Human labels live in their OWN database, separate from uds.db, because
    uds.db is rebuilt from scratch and human labels can't be regenerated.
    UDS_REVIEW_DB_PATH overrides it (demos/tests).
    """
    p = Path(os.environ["UDS_REVIEW_DB_PATH"]) if os.environ.get("UDS_REVIEW_DB_PATH") \
        else resolve(settings()["review"]["database"])
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def active_dataset_path() -> Path:
    """The dataset config the build uses (settings.yaml -> active_dataset)."""
    return resolve(settings()["active_dataset"])


@lru_cache(maxsize=None)
def dataset_config(path: str | None = None) -> dict[str, Any]:
    """Raw YAML of a dataset config; defaults to the active one."""
    return _load_yaml(Path(path) if path else active_dataset_path())


def raw_workbook_path() -> Path:
    """Source file of the active dataset (kept for existing callers)."""
    return resolve(dataset_config()["source"]["path"])


def config_hash() -> str:
    """
    Fingerprint of the config files, including the active dataset config.

    Stored with every pipeline run so you can always tell whether two sets of
    labels were produced under the same rules.
    """
    h = hashlib.sha256()
    for name in sorted(["settings.yaml", "normalization.yaml", "taxonomy.yaml"]):
        path = CONFIG_DIR / name
        if path.exists():
            h.update(path.read_bytes())
    ds = active_dataset_path()
    if ds.exists():
        h.update(ds.read_bytes())
    return h.hexdigest()[:16]


SENTINEL = "Not Available"
