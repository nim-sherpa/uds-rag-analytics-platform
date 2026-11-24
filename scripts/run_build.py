#!/usr/bin/env python3
"""
Phase 2 entry point: build the analytical database from a survey file.

    python scripts/run_build.py                       # active dataset (settings.yaml)
    python scripts/run_build.py config/datasets/x.yaml
    python scripts/run_build.py --validate-only       # check the file, write nothing

Rebuilds data/processed/uds.db from scratch every time. That is safe - the
database is a derived artifact, fully reproducible from data/raw + config/.
The source file is opened read-only and never modified.

If validation finds errors, the database is left untouched and the report
path is printed (data/processed/reports/validation_<dataset>.md).
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import ingest  # noqa: E402
from uds.dataset import DatasetConfigError  # noqa: E402
from uds.sources import SourceFileError  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dataset_config", nargs="?", default=None,
                    help="dataset YAML (default: settings.yaml -> active_dataset)")
    ap.add_argument("--validate-only", action="store_true",
                    help="validate the file and write the report; don't build")
    args = ap.parse_args()

    try:
        if args.validate_only:
            report = ingest.validate_only(args.dataset_config)
            print(report.to_markdown())
            return 0 if report.ok else 1
        ingest.build(args.dataset_config, verbose=True)
        return 0
    except ingest.IngestValidationError as exc:
        print(exc.report.to_markdown())
        print(f"\nBUILD STOPPED: {exc}", file=sys.stderr)
        return 1
    except (DatasetConfigError, SourceFileError) as exc:
        print(f"BUILD STOPPED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
