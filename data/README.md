# data/ — not tracked in Git

This directory is **intentionally empty in version control**. Everything in it
is excluded by `.gitignore`.

The Post-Graduation Destination Survey verbatims are confidential student data
covered by a signed NDA and the NU Student Confidentiality Agreement. They must
not be committed, pushed, or shared through GitHub — public *or* private.

## Expected layout

```
data/
  raw/        UDS_Project_Clean.xlsx   <- place the source workbook here
  interim/    scratch outputs from the pipeline
  processed/  uds.db                   <- generated, never committed
```

## Setting up on a new machine

1. Obtain `UDS_Project_Clean.xlsx` from UDS through an approved channel
   (not email, not GitHub).
2. Copy it to `data/raw/UDS_Project_Clean.xlsx`.
3. Make it read-only so the pipeline cannot alter the source of record:
   ```bash
   chmod 444 data/raw/UDS_Project_Clean.xlsx
   ```
4. Build the analytical database:
   ```bash
   python scripts/run_build.py
   ```

`data/processed/uds.db` is a derived artifact. It is fully reproducible from
`data/raw/` plus `config/`, so it never needs to be shared or backed up
separately — and because it contains the verbatims, it never should be.
