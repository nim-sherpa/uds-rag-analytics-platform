"""
Configuration loading.

Everything that could reasonably change - file paths, thresholds, the theme
taxonomy, the normalization maps - lives in config/*.yaml rather than in the
code. That is what makes this a reusable pipeline instead of a script bonded
to one spreadsheet.
"""

from __future__ import annotations

import hashlib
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
    return _load_yaml(CONFIG_DIR / "settings.yaml")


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
    p = resolve(settings()["paths"]["database"])
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def raw_workbook_path() -> Path:
    return resolve(settings()["paths"]["raw_workbook"])


def config_hash() -> str:
    """
    Fingerprint of all three config files.

    Stored with every pipeline run so you can always tell whether two sets of
    labels were produced under the same rules.
    """
    h = hashlib.sha256()
    for name in sorted(["settings.yaml", "normalization.yaml", "taxonomy.yaml"]):
        path = CONFIG_DIR / name
        if path.exists():
            h.update(path.read_bytes())
    return h.hexdigest()[:16]


SENTINEL = "Not Available"
