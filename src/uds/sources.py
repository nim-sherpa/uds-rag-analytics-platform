"""
Reading survey files (Excel or CSV) without losing anything.

Every cell is read as a STRING, and pandas' automatic "missing value"
detection is switched OFF. By default pandas turns cell text like "None",
"NA", "N/A" or "null" into an empty value. In this survey that silently
erased 45 responses where the respondent literally typed "None", which were
then counted as blank. Reading with na_filter=False keeps the exact text;
deciding what counts as missing is left to normalize.py, where the rules
are explicit and tested.

Files are only ever opened for reading.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd

EXTENSIONS = {".xlsx": "xlsx", ".xlsm": "xlsx", ".csv": "csv"}


class SourceFileError(ValueError):
    """The file can't be found, opened or parsed."""


def detect_format(path: Path, fmt: str = "auto") -> str:
    if fmt != "auto":
        return fmt
    try:
        return EXTENSIONS[path.suffix.lower()]
    except KeyError:
        raise SourceFileError(
            f"Can't tell the format of {path.name!r}. Supported: "
            f"{', '.join(sorted(EXTENSIONS))}. Set source.format explicitly."
        ) from None


def file_sha256(path: Path) -> str:
    """Fingerprint of the source file, recorded so a build can be traced to it."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_table(
    path: Path,
    fmt: str = "auto",
    sheet: str | int | None = 0,
    encoding: str = "utf-8-sig",
) -> pd.DataFrame:
    """
    Read a survey file into an all-string DataFrame.

    Empty cells become "" (empty string), never NaN, and cell text is never
    reinterpreted. Header names are converted to strings but otherwise kept.
    """
    path = Path(path)
    if not path.exists():
        raise SourceFileError(
            f"Source file not found: {path}. Copy it into data/raw/ (see README)."
        )
    kind = detect_format(path, fmt)

    try:
        if kind == "xlsx":
            df = pd.read_excel(
                path, sheet_name=sheet if sheet is not None else 0,
                dtype=str, na_filter=False, keep_default_na=False,
            )
        else:
            df = pd.read_csv(
                path, dtype=str, na_filter=False, keep_default_na=False,
                encoding=encoding,
            )
    except UnicodeDecodeError as exc:
        raise SourceFileError(
            f"{path.name} isn't valid {encoding} text ({exc.reason}). "
            "If it was saved from Excel on Windows, try source.encoding: cp1252."
        ) from exc
    except ValueError as exc:  # e.g. sheet name not found
        raise SourceFileError(f"Couldn't read {path.name}: {exc}") from exc
    except Exception as exc:  # corrupt or not really that format
        raise SourceFileError(
            f"Couldn't read {path.name} as {kind}: {type(exc).__name__}: {exc}"
        ) from exc

    df.columns = [str(c) for c in df.columns]
    # Defensive: some engines still hand back None or non-strings for odd
    # cells. None must become "" (empty), NOT the text "None".
    return df.map(lambda v: "" if v is None else str(v))
