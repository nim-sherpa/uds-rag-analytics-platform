#!/usr/bin/env python3
"""
Build a fully SYNTHETIC demo environment for trying the apps safely.

    python scripts/make_demo_data.py /path/to/demo_dir

Writes made-up survey responses (generated from templates; no real data),
builds a demo database, classifies it and draws a reference sample, all
inside demo_dir. Then run any app against it with:

    UDS_DB_PATH=demo_dir/uds.db UDS_REVIEW_DB_PATH=demo_dir/review.db \
        streamlit run app/labeling.py

or try Ask Husky on it (no AI, demo labels):

    python scripts/run_app.py --demo demo_dir

Used for demos, screenshots and UI testing, so real student responses are
never shown outside an authorized session.
"""

import os
import random
import sys
from pathlib import Path

import pandas as pd
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

OPENERS = ["Yes", "Yes,", "Absolutely.", "Definitely", "No", "No,", "Not really.",
           "I think so.", "Not sure", "Maybe", "Yes but", ""]
BODIES = [
    "the co-op program gave me real work experience",
    "employers recognized the Northeastern name",
    "I graduated with two years of industry experience",
    "the alumni network helped me find my job",
    "I studied abroad and gained a global perspective",
    "communication and teamwork skills from co-op",
    "strong technical skills in programming and data analysis",
    "the connections I made during co-op were invaluable",
    "it took five years and the tuition was too expensive",
    "every school has internships now",
    "I felt more mature and confident than my peers",
    "the faculty and curriculum were rigorous",
    "landing a job after graduating felt easier for me",
    "depends on the person",
    "",
]
COLLEGES = ["College of Engineering", "College of Science", "D'Amore-McKim School of Business",
            "Khoury College of Computer Sciences", "School of Law", "College of Professional Studies"]
LEVELS = ["Undergraduate", "Graduate", "Law"]


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "demo").resolve()
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    rows = []
    for i in range(1200):
        opener, body = rng.choice(OPENERS), rng.choice(BODIES)
        if rng.random() < 0.3:
            body = f"{body} and {rng.choice(BODIES)}".strip(" and")
        text = " ".join(x for x in (opener, body) if x) or rng.choice(["None", "idk", ""])
        rows.append({"ID": f"D{i:05d}", "Year": str(rng.randint(2016, 2026)),
                     "Any advantages? Please explain.": text,
                     "College": rng.choice(COLLEGES), "Level": rng.choice(LEVELS)})
    src = out / "demo_survey.csv"
    pd.DataFrame(rows).to_csv(src, index=False)
    cfg = {
        "dataset_id": "demo_synthetic",
        "synthetic": True,      # made-up data: cloud AI providers may see it
        "survey": {"survey_id": "DEMO", "survey_name": "Synthetic demo survey"},
        "source": {"path": str(src), "format": "csv"},
        "columns": {"response_id": {"column": "ID"}, "survey_year": {"column": "Year"}},
        "questions": [{"question_id": "Q_ADVANTAGE", "column_prefix": "Any advantages",
                       "text": "Any advantages? Please explain. (synthetic demo)"}],
        "metadata": {"college": {"column": "College", "normalize": "mapped"},
                     "student_level": {"column": "Level", "normalize": "mapped"}},
    }
    cfg_path = out / "demo_dataset.yaml"
    cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False))

    os.environ["UDS_DB_PATH"] = str(out / "uds.db")
    os.environ["UDS_REVIEW_DB_PATH"] = str(out / "review.db")
    os.environ["UDS_REPORTS_DIR"] = str(out / "reports")
    if (out / "review.db").exists():
        (out / "review.db").unlink()
    from uds import db, ingest
    from uds.classify.runner import classify_all
    from uds.review import sampling, store
    ingest.build(cfg_path, verbose=False)
    classify_all(verbose=False)
    r = sampling.draw(db.connect(), store.connect())
    print(f"Demo ready in {out}: {len(rows)} synthetic responses, {r['items']} sample items.")
    print(f"  UDS_DB_PATH={out / 'uds.db'} UDS_REVIEW_DB_PATH={out / 'review.db'}")
    print(f"  Ask Husky on it: python scripts/run_app.py --demo {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
