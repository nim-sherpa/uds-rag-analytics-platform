-- ---------------------------------------------------------------------------
-- UDS Conversational Analytics - analytical data model
--
-- WHY SQLite
--   * One file, no server to install or administer.
--   * Real SQL, so every count and percentage the chatbot reports is COMPUTED
--     by the database, never estimated by a language model.
--   * 23k rows is trivial for it; this scales to millions before it matters.
--
-- WHY THIS SHAPE
--   The grain is deliberately NOT "one row per response". Themes are stored in
--   their own table so a single response can carry many themes - which is how
--   people actually answer ("co-op gave me experience and connections").
--   Stance, sentiment and theme are three INDEPENDENT axes.
-- ---------------------------------------------------------------------------

PRAGMA foreign_keys = ON;

-- --------------------------------------------------------------------------
-- Reference: surveys and their questions. Lets a second survey be added
-- later without touching any of the code that queries responses.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS survey (
    survey_id     TEXT PRIMARY KEY,
    survey_name   TEXT NOT NULL,
    year_min      INTEGER,
    year_max      INTEGER
);

-- One row per ingested source file: where it came from, how its columns were
-- mapped, and what validation found. Lets every response be traced back to
-- the exact file (by SHA-256) and config that produced it.
CREATE TABLE IF NOT EXISTS dataset (
    dataset_id        TEXT PRIMARY KEY,
    survey_id         TEXT NOT NULL REFERENCES survey(survey_id),
    source_file       TEXT NOT NULL,
    source_sha256     TEXT NOT NULL,
    source_format     TEXT NOT NULL,     -- xlsx | csv
    config_path       TEXT NOT NULL,
    -- 1 ONLY for made-up demo/test data. Real survey data is 0. Cloud AI
    -- providers may receive response text only from synthetic datasets
    -- unless written approval is on file (src/uds/llm/gate.py).
    is_synthetic      INTEGER NOT NULL DEFAULT 0,
    column_mapping    TEXT NOT NULL,     -- JSON: canonical field -> header
    n_rows            INTEGER NOT NULL,
    ingested_at       TEXT NOT NULL,
    validation_status TEXT NOT NULL CHECK (validation_status IN
                          ('passed','passed_with_warnings')),
    validation_report TEXT NOT NULL      -- JSON; counts and row numbers only
);

CREATE TABLE IF NOT EXISTS question (
    question_id   TEXT PRIMARY KEY,
    survey_id     TEXT NOT NULL REFERENCES survey(survey_id),
    question_text TEXT NOT NULL,
    question_type TEXT NOT NULL DEFAULT 'open_ended'
);

-- --------------------------------------------------------------------------
-- Respondent attributes. Every column stores the NORMALIZED value and keeps
-- the raw source string beside it, so nothing is lost and any normalization
-- decision can be audited or reversed.
--
-- Missing data is stored as the literal string 'Not Available' - never NULL,
-- never blank, never imputed - so that "unavailable" is a countable,
-- reportable category rather than a silent gap.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS respondent (
    respondent_id     TEXT PRIMARY KEY,   -- source ID, or generated (see below)
    survey_year       INTEGER NOT NULL,
    -- 1 when the source had no ID for this row and a stable one was
    -- generated from the row's content (prefix "G-").
    id_is_generated   INTEGER NOT NULL DEFAULT 0,

    college           TEXT NOT NULL DEFAULT 'Not Available',
    college_raw       TEXT,
    campus            TEXT NOT NULL DEFAULT 'Not Available',
    campus_raw        TEXT,
    major             TEXT NOT NULL DEFAULT 'Not Available',
    degree            TEXT NOT NULL DEFAULT 'Not Available',
    program           TEXT NOT NULL DEFAULT 'Not Available',
    gender            TEXT NOT NULL DEFAULT 'Not Available',
    race              TEXT NOT NULL DEFAULT 'Not Available',
    student_level     TEXT NOT NULL DEFAULT 'Not Available',
    student_level_raw TEXT,
    level_group       TEXT NOT NULL DEFAULT 'Not Available',  -- UG / Grad / Law
    age_at_graduation INTEGER                                  -- NULL where absent
);

CREATE INDEX IF NOT EXISTS ix_resp_year  ON respondent(survey_year);
CREATE INDEX IF NOT EXISTS ix_resp_coll  ON respondent(college);
CREATE INDEX IF NOT EXISTS ix_resp_level ON respondent(level_group);
CREATE INDEX IF NOT EXISTS ix_resp_gend  ON respondent(gender);

-- --------------------------------------------------------------------------
-- The verbatim responses.
--   raw_text   - EXACTLY as supplied. Never edited. This is the evidence of
--                record and what gets quoted back to the user.
--   clean_text - whitespace-normalized copy used for matching only.
-- Blank and non-answer rows are RETAINED and flagged, not deleted, so that
-- denominators can be stated honestly.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS response (
    response_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    respondent_id TEXT NOT NULL REFERENCES respondent(respondent_id),
    survey_id     TEXT NOT NULL REFERENCES survey(survey_id),
    question_id   TEXT NOT NULL REFERENCES question(question_id),
    survey_year   INTEGER NOT NULL,
    dataset_id    TEXT REFERENCES dataset(dataset_id),
    source_row    INTEGER,            -- row number in the source file (header = 1)

    raw_text      TEXT,
    clean_text    TEXT,

    word_count    INTEGER NOT NULL DEFAULT 0,
    char_count    INTEGER NOT NULL DEFAULT 0,

    is_blank      INTEGER NOT NULL DEFAULT 0,  -- no text at all
    is_non_answer INTEGER NOT NULL DEFAULT 0,  -- "n/a", "idk", punctuation only
    is_analyzable INTEGER NOT NULL DEFAULT 1,  -- NOT blank and NOT non-answer
    is_short      INTEGER NOT NULL DEFAULT 0,  -- <= short_max_words
    is_detailed   INTEGER NOT NULL DEFAULT 0,  -- >= detailed_min_words

    -- Duplicate bookkeeping. Duplicates are FLAGGED, NEVER DELETED: in this
    -- corpus they are overwhelmingly different people giving the same short
    -- answer ("No", "Co-op"), not repeat submissions.
    text_hash     TEXT,
    dup_group_n   INTEGER NOT NULL DEFAULT 1,
    is_dup_repeat INTEGER NOT NULL DEFAULT 0,

    UNIQUE (respondent_id, question_id)
);

CREATE INDEX IF NOT EXISTS ix_response_year ON response(survey_year);
CREATE INDEX IF NOT EXISTS ix_response_q    ON response(question_id);
CREATE INDEX IF NOT EXISTS ix_response_anz  ON response(is_analyzable);

-- --------------------------------------------------------------------------
-- Possible personal details in a response (see src/uds/pii.py).
-- Stores only the TYPE and how many matches - never the matched text.
-- The response itself is not altered; scrubbing is applied to copies.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pii_flag (
    response_id   INTEGER NOT NULL REFERENCES response(response_id) ON DELETE CASCADE,
    pii_type      TEXT    NOT NULL,   -- email | url | ssn | phone | id_number | social_handle | person_name
    n_matches     INTEGER NOT NULL,
    PRIMARY KEY (response_id, pii_type)
);

-- --------------------------------------------------------------------------
-- Theme taxonomy, loaded from config/taxonomy.yaml.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS theme (
    theme_code  TEXT PRIMARY KEY,
    label       TEXT NOT NULL,
    definition  TEXT,
    version     TEXT
);

-- The coding scheme version in force, and whether UDS approved it.
-- status is computed (src/uds/scheme.py): an approved scheme whose
-- categories were edited afterwards reports 'draft'.
CREATE TABLE IF NOT EXISTS coding_scheme (
    scheme_version TEXT PRIMARY KEY,
    status         TEXT NOT NULL CHECK (status IN ('approved','draft')),
    multi_label    INTEGER NOT NULL,
    approved_by    TEXT,
    approved_on    TEXT,
    content_hash   TEXT NOT NULL,
    status_reason  TEXT NOT NULL,
    recorded_at    TEXT NOT NULL
);

-- --------------------------------------------------------------------------
-- MANY-TO-MANY: one response -> many themes.
--
-- `presence` is the critical column. The SOW is explicit that a missing
-- label must not be read as proof the theme was absent, so presence is a
-- four-valued judgment, not a boolean:
--     explicit      - stated outright
--     implicit      - strongly implied
--     not_mentioned - checked for and genuinely absent
--     unclear       - ambiguous; needs a human
--
-- `evidence` stores the exact span that triggered the label, so every claim
-- the chatbot makes can be traced to words the respondent actually wrote.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS response_theme (
    response_id   INTEGER NOT NULL REFERENCES response(response_id) ON DELETE CASCADE,
    theme_code    TEXT    NOT NULL REFERENCES theme(theme_code),
    presence      TEXT    NOT NULL CHECK (presence IN
                      ('explicit','implicit','not_mentioned','unclear')),
    confidence    REAL,
    evidence      TEXT,
    method        TEXT    NOT NULL,   -- 'rules' | 'llm' | 'human'
    model_version TEXT    NOT NULL,
    run_id        INTEGER REFERENCES pipeline_run(run_id),
    needs_review  INTEGER NOT NULL DEFAULT 0,
    reviewed_by   TEXT,
    reviewed_at   TEXT,
    PRIMARY KEY (response_id, theme_code, model_version)
);

CREATE INDEX IF NOT EXISTS ix_rt_theme    ON response_theme(theme_code);
CREATE INDEX IF NOT EXISTS ix_rt_presence ON response_theme(presence);

-- --------------------------------------------------------------------------
-- Stance: does this person think there IS an advantage? One per response.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS response_stance (
    response_id   INTEGER NOT NULL REFERENCES response(response_id) ON DELETE CASCADE,
    stance        TEXT NOT NULL CHECK (stance IN
                      ('yes','no','mixed','unclear','no_response')),
    confidence    REAL,
    evidence      TEXT,
    method        TEXT NOT NULL,
    model_version TEXT NOT NULL,
    run_id        INTEGER REFERENCES pipeline_run(run_id),
    needs_review  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (response_id, model_version)
);

-- --------------------------------------------------------------------------
-- Sentiment: emotional valence. One per response.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS response_sentiment (
    response_id   INTEGER NOT NULL REFERENCES response(response_id) ON DELETE CASCADE,
    sentiment     TEXT NOT NULL CHECK (sentiment IN
                      ('positive','neutral','negative','mixed')),
    score         REAL,
    confidence    REAL,
    evidence      TEXT,
    method        TEXT NOT NULL,
    model_version TEXT NOT NULL,
    run_id        INTEGER REFERENCES pipeline_run(run_id),
    needs_review  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (response_id, model_version)
);

-- --------------------------------------------------------------------------
-- Aspect sentiment: how the respondent feels about EACH category they
-- mention (e.g. positive about co-op, negative about cost). Produced by
-- methods that can do it (the AI labeler); rules don't.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS response_aspect_sentiment (
    response_id   INTEGER NOT NULL REFERENCES response(response_id) ON DELETE CASCADE,
    theme_code    TEXT NOT NULL REFERENCES theme(theme_code),
    sentiment     TEXT NOT NULL CHECK (sentiment IN ('positive','neutral','negative')),
    method        TEXT NOT NULL,
    model_version TEXT NOT NULL,
    run_id        INTEGER REFERENCES pipeline_run(run_id),
    PRIMARY KEY (response_id, theme_code, model_version)
);

-- --------------------------------------------------------------------------
-- FIELD COVERAGE  <<< the anti-hallucination table >>>
--
-- Computed from the data at build time: for every field, in every year, what
-- fraction is actually populated. The analytics layer consults this BEFORE
-- answering, so the system can say "campus isn't available for 2017" from
-- measured fact instead of guessing or quietly returning a biased subset.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS field_coverage (
    field_name     TEXT    NOT NULL,
    survey_year    INTEGER NOT NULL,
    n_total        INTEGER NOT NULL,
    n_populated    INTEGER NOT NULL,
    pct_populated  REAL    NOT NULL,
    is_usable      INTEGER NOT NULL,   -- against the usability threshold
    PRIMARY KEY (field_name, survey_year)
);

-- Declared availability from config/settings.yaml: covers fields that do not
-- exist at all (e.g. citizenship), which coverage stats alone cannot express.
CREATE TABLE IF NOT EXISTS field_registry (
    field_name       TEXT PRIMARY KEY,
    available        INTEGER NOT NULL,
    exists_in_source INTEGER NOT NULL,
    is_derived       INTEGER NOT NULL DEFAULT 0,
    note             TEXT
);

-- --------------------------------------------------------------------------
-- Provenance: which script, which config, which version produced each label.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pipeline_run (
    run_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    stage         TEXT NOT NULL,       -- 'ingest' | 'classify'
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    method        TEXT,
    model_version TEXT,
    config_hash   TEXT,
    source_file   TEXT,
    n_rows_in     INTEGER,
    n_rows_out    INTEGER,
    notes         TEXT
);

-- --------------------------------------------------------------------------
-- The ONE label version analyses use (config: analytics.label_version).
-- Written by db.connect(); the view below joins only this version, so each
-- response is exactly one row even though several label versions are stored.
-- --------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS active_label (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    model_version TEXT NOT NULL
);

-- --------------------------------------------------------------------------
-- Convenience view: the analysis-ready join used by most queries.
-- One row per response; stance and sentiment from the active label version.
-- --------------------------------------------------------------------------
DROP VIEW IF EXISTS v_response_full;
CREATE VIEW v_response_full AS
SELECT
    r.response_id, r.respondent_id, r.survey_id, r.question_id,
    r.survey_year, r.raw_text, r.clean_text,
    r.word_count, r.is_blank, r.is_non_answer, r.is_analyzable,
    r.is_short, r.is_detailed, r.dup_group_n,
    p.college, p.campus, p.major, p.degree, p.program,
    p.gender, p.race, p.student_level, p.level_group, p.age_at_graduation,
    s.stance, s.confidence AS stance_confidence,
    se.sentiment, se.score AS sentiment_score
FROM response r
JOIN respondent p       ON p.respondent_id = r.respondent_id
LEFT JOIN response_stance    s  ON s.response_id  = r.response_id
                               AND s.model_version  = (SELECT model_version FROM active_label)
LEFT JOIN response_sentiment se ON se.response_id = r.response_id
                               AND se.model_version = (SELECT model_version FROM active_label);

-- ---------------------------------------------------------------------------
-- Phase 4: discovered themes (unsupervised). Kept SEPARATE from the approved
-- coding scheme: a discovered theme never changes response_theme or the
-- taxonomy. A person reviews it and, if useful, proposes it to UDS.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS discovered_theme (
    run_id        TEXT    NOT NULL,   -- e.g. bertopic-20261206-1530
    method        TEXT    NOT NULL,   -- bertopic | kmeans
    topic_id      INTEGER NOT NULL,   -- -1 = BERTopic "outliers"
    size          INTEGER NOT NULL,
    keywords      TEXT    NOT NULL,   -- JSON list, most distinctive first
    closest_theme TEXT,               -- approved category most of its responses carry
    closest_share REAL,               -- share of its responses with that category
    uncoded_share REAL,               -- share with NO approved category
    trend         TEXT,               -- up | down | flat (share by year)
    trend_p       REAL,
    review_status TEXT NOT NULL DEFAULT 'unreviewed',  -- unreviewed | keep | merge | ignore | propose
    review_note   TEXT,
    PRIMARY KEY (run_id, topic_id)
);

CREATE TABLE IF NOT EXISTS response_cluster (
    run_id        TEXT    NOT NULL,
    response_id   INTEGER NOT NULL REFERENCES response(response_id) ON DELETE CASCADE,
    topic_id      INTEGER NOT NULL,
    probability   REAL,
    PRIMARY KEY (run_id, response_id)
);

CREATE TABLE IF NOT EXISTS discovery_run (
    run_id        TEXT PRIMARY KEY,
    method        TEXT NOT NULL,
    model         TEXT NOT NULL,      -- embedding model
    label_version TEXT NOT NULL,      -- labels used for the category comparison
    params        TEXT NOT NULL,      -- JSON
    n_docs        INTEGER NOT NULL,
    metrics       TEXT,               -- JSON (silhouette, agreement with the other method)
    created_at    TEXT NOT NULL
);
