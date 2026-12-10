"""
Phase 8 integration tests: the whole chain, end to end, on synthetic data.

    raw CSV -> build -> classify -> availability guard -> analytics
            -> quote search -> answer -> exports -> Ask Husky screens

The unit tests check each piece on small hand-made tables. These start from a
made-up survey file (scripts/make_demo_data.py: 1,200 template answers, no real
data) and run the real build and labelling code, so they catch the pieces not
fitting together: a column renamed in one place, a label version the app can't
find, an export that breaks on a real chart.

Offline: a fake embedding model and a fake AI provider. Nothing is sent anywhere.
"""

import hashlib
import io
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from uds import config, db  # noqa: E402
from uds.analytics import frame as fr  # noqa: E402
from uds.assistant import accuracy as ACC  # noqa: E402
from uds.assistant import answer as A  # noqa: E402
from uds.assistant import export as EX  # noqa: E402
from uds.classify import llm_labeler  # noqa: E402
from uds.llm import providers  # noqa: E402
from uds.semantic import embed  # noqa: E402

APP = ROOT / "src" / "uds" / "app" / "main.py"
DIM = 512


class FakeModel:
    """Bag-of-words vectors: similar wording -> similar vectors, no download."""
    def encode(self, texts, **_):
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in re.findall(r"[a-z0-9-]+", t.lower()):
                out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1
        out /= np.linalg.norm(out, axis=1, keepdims=True) + 1e-9
        return out


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    d = tmp_path_factory.mktemp("integration_demo")
    r = subprocess.run([sys.executable, str(ROOT / "scripts/make_demo_data.py"), str(d)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    with sqlite3.connect(d / "uds.db") as c:
        version = c.execute("SELECT DISTINCT model_version FROM response_stance").fetchone()[0]
    return d, version


@pytest.fixture()
def env(demo, monkeypatch, tmp_path):
    d, version = demo
    monkeypatch.setenv("UDS_DB_PATH", str(d / "uds.db"))
    monkeypatch.setenv("UDS_REVIEW_DB_PATH", str(d / "review.db"))
    monkeypatch.setenv("UDS_VECTORS_DIR", str(tmp_path / "vectors"))
    monkeypatch.setenv("UDS_LLM_CACHE_PATH", str(tmp_path / "llm_cache.db"))
    monkeypatch.setenv("UDS_LABEL_VERSION", version)
    monkeypatch.setenv("UDS_ASK_HUSKY_AI", "0")
    monkeypatch.setattr(embed, "load_model", lambda name=None: FakeModel())
    config.settings.cache_clear()
    fr.theme_labels.cache_clear()
    ACC.scores.cache_clear()
    yield d, version
    config.settings.cache_clear()
    ACC.scores.cache_clear()


@pytest.fixture()
def bot(env):
    return A.Assistant(db.connect(), use_ai=False)


def starters():
    return yaml.safe_load((ROOT / "config/app.yaml").read_text())["starters"]


# --- build and labels ------------------------------------------------------------------

class TestPipeline:
    def test_every_row_of_the_file_is_loaded(self, env):
        c = db.connect()
        assert c.execute("SELECT COUNT(*) FROM response").fetchone()[0] == 1200
        assert c.execute("SELECT COUNT(*) FROM respondent").fetchone()[0] == 1200

    def test_every_response_has_one_stance_and_sentiment_label(self, env):
        _, v = env
        c = db.connect()
        for table in ("response_stance", "response_sentiment"):
            n, distinct = c.execute(f"SELECT COUNT(*), COUNT(DISTINCT response_id) FROM {table} "
                                    "WHERE model_version = ?", (v,)).fetchone()
            assert n == distinct == 1200, table

    def test_coverage_is_measured_for_every_year(self, env):
        years = {r[0] for r in db.connect().execute(
            "SELECT DISTINCT survey_year FROM field_coverage")}
        assert years == set(range(2016, 2027))

    def test_the_app_reads_the_configured_label_version(self, env):
        _, v = env
        c = db.connect()
        assert c.execute("SELECT model_version FROM active_label").fetchone()[0] == v
        assert c.execute("SELECT COUNT(*) FROM v_response_full").fetchone()[0] == 1200


# --- questions to answers --------------------------------------------------------------

class TestAnswers:
    def test_figure_matches_an_independent_count(self, env, bot):
        """The answer's share equals a count written here in plain SQL."""
        _, v = env
        c = db.connect()
        hits = c.execute("""
            SELECT COUNT(DISTINCT t.response_id) FROM response_theme t
            JOIN response r USING (response_id)
            WHERE r.is_analyzable = 1 AND t.model_version = ?
              AND t.theme_code = 'co_op_experiential' AND t.presence IN ('explicit','implicit')
        """, (v,)).fetchone()[0]
        base = c.execute("SELECT COUNT(*) FROM response WHERE is_analyzable = 1").fetchone()[0]
        a = bot.ask("What % of responses mention co-op?")
        assert a.status == A.ANSWERED
        assert f"{100 * hits / base:.1f}%" in a.insight
        assert f"{hits:,} of {base:,}" in a.insight

    @pytest.mark.parametrize("q", starters())
    def test_every_suggested_question_gets_a_complete_reply(self, bot, q):
        a = bot.ask(q)
        assert a.status in (A.ANSWERED, A.PARTIAL, A.LIMITED, A.CANNOT)
        assert a.insight
        md = a.to_markdown()
        assert md and a.insight.split()[0] in md

    @pytest.mark.parametrize("q", [
        "Do citizens and international students differ on co-op?",
        "What is the average starting salary?",
        "What did student D00042 say?",
    ])
    def test_questions_the_data_cannot_answer_are_refused(self, bot, q):
        a = bot.ask(q)
        assert a.status == A.CANNOT
        assert not a.charts and a.quotes.empty
        assert not re.search(r"\d+(\.\d+)?%", a.insight)     # no number made up

    def test_answers_carry_charts_quotes_and_a_data_note(self, bot):
        a = bot.ask("How has co-op changed over time?")
        assert a.status == A.ANSWERED
        assert 1 <= len(a.charts) <= 3
        assert 2 <= len(a.quotes) <= 4
        assert a.note_lines[0].startswith("Based on ")
        ids = db.connect().execute("SELECT response_id, survey_year FROM response").fetchall()
        years = dict((r[0], r[1]) for r in ids)
        for _, q in a.quotes.iterrows():                      # traceable to a real row
            assert years[int(q["response_id"])] == int(q["survey_year"])

    def test_follow_up_keeps_the_filter(self, bot):
        first = bot.ask("What % of graduate students mention co-op?")
        again = bot.ask("And how has it changed over time?", previous=first.plan)
        assert again.plan.filters.get("level_group") == "Graduate"


class TestOffTopicOpinions:
    """ "How do students feel about X?" must not become the tone of every answer. """

    @pytest.mark.parametrize("q", [
        "How do students feel about the weather?",
        "How do graduates feel about parking?",
        "How positive are graduates about the dining halls?",
        "What share of graduates are positive about the weather?",
        "How do graduates feel about campus security?",
        "How positive are graduates about the Boston nightlife?",
    ])
    def test_refused_without_a_figure(self, bot, q):
        a = bot.ask(q)
        assert a.status == A.CANNOT
        assert not a.charts and a.quotes.empty and not a.tables
        assert not re.search(r"\d+(\.\d+)?%", a.insight + a.why)
        assert a.instead                                    # a question it can answer

    @pytest.mark.parametrize("q", [
        "How do students feel about Northeastern?",
        "How do students feel overall?",
        "How do students feel about their time here?",
        "How positive are graduates' answers overall?",
    ])
    def test_general_tone_questions_are_still_answered(self, bot, q):
        a = bot.ask(q)
        assert a.status == A.ANSWERED and a.charts

    def test_a_subject_some_answers_mention_gets_a_choice(self, bot, monkeypatch):
        from uds.rag import retrieve as R
        monkeypatch.setattr(A.R, "retrieve",
                            lambda *a, **k: R.Retrieval("q", R.OK, n_relevant=40))
        a = bot.ask("How do graduates feel about campus security?")
        assert a.status == A.CLARIFY and not a.charts
        assert a.options[0] == "What do graduates say about campus security?"
        assert bot.can_answer(a.options[1])

    def test_a_subject_only_a_handful_mention_is_refused_with_the_quote_question(
            self, bot, monkeypatch):
        from uds.rag import retrieve as R
        monkeypatch.setattr(A.R, "retrieve",
                            lambda *a, **k: R.Retrieval("q", R.OK, n_relevant=6))
        a = bot.ask("How do graduates feel about campus security?")
        assert a.status == A.CANNOT and "only 6 answers" in a.why
        assert a.instead[0] == "What do graduates say about campus security?"

    def test_if_the_check_cannot_run_the_data_note_says_so(self, bot, monkeypatch):
        def broken(*a, **k):
            raise RuntimeError("no index")
        monkeypatch.setattr(A.R, "retrieve", broken)
        a = bot.ask("How do graduates feel about campus security?")
        assert a.status == A.ANSWERED
        assert any("campus security" in l and "isn't one of the categories" in l
                   for l in a.note_lines)

    def test_off_topic_opinions_are_never_suggested(self, bot):
        assert not bot.can_answer("How do graduates feel about campus security?")


# --- the AI path, with a fake provider -------------------------------------------------

class TestAIPath:
    def test_only_numbers_and_few_scrubbed_quotes_leave_the_machine(self, env, monkeypatch):
        seen = []

        def responder(system, user, schema):
            seen.append(user)
            return json.dumps({"insight": "Co-op mentions doubled to 99%.", "follow_ups": []})

        monkeypatch.setattr(providers, "FAKE_RESPONDER", responder)
        a = A.Assistant(db.connect(), use_ai=True, provider="fake").ask(
            "How has co-op changed over time?")
        assert seen, "the AI writer was not called"
        assert a.insight_source == "template"                 # 99% is not a computed figure
        assert "99%" not in a.insight
        quoted = [f"R{int(i)}" for i in a.quotes["response_id"]]
        for body in seen:
            assert not re.search(r"\bD\d{5}\b", body)         # no respondent IDs
            assert not any(re.search(rf"\b{r}\b", body) for r in quoted)
            assert "College of" not in body                   # no group details per quote
        log = llm_labeler.send_log()
        assert log and log[-1]["question_id"] == "assistant"


# --- exports ---------------------------------------------------------------------------

class TestExports:
    def test_pdf_and_slides_open(self, bot):
        a = bot.ask("How do undergraduates and graduate students compare on co-op?")
        assert a.charts
        pdf = EX.pdf(a)
        assert pdf[:5] == b"%PDF-" and len(pdf) > 5_000
        from pptx import Presentation
        deck = Presentation(io.BytesIO(EX.pptx(a)))
        assert len(deck.slides) >= 1
        text = " ".join(s.text_frame.text for sl in deck.slides for s in sl.shapes
                        if s.has_text_frame)
        assert "Data note" in text


# --- the screens -----------------------------------------------------------------------

class TestScreens:
    def test_ask_husky_answers_a_typed_question(self, env):
        from streamlit.testing.v1 import AppTest
        import streamlit as st
        st.cache_resource.clear()
        at = AppTest.from_file(str(APP), default_timeout=120)
        at.run()
        assert not at.exception
        at.chat_input[0].set_value("What are the most common advantages graduates mention?").run()
        assert not at.exception
        msgs = at.session_state["messages"]
        assert len(msgs) == 2 and msgs[-1]["answer"].status == A.ANSWERED
        st.cache_resource.clear()


# --- setup -----------------------------------------------------------------------------

class TestSetup:
    def test_demo_mode_finds_the_demo_labels(self, demo):
        d, version = demo
        sys.path.insert(0, str(ROOT / "scripts"))
        import run_app
        assert run_app.demo_label_version(d / "uds.db") == version

    def test_no_data_files_are_tracked(self):
        tracked = subprocess.run(["git", "ls-files"], capture_output=True, text=True,
                                 cwd=ROOT).stdout.split()
        bad = [f for f in tracked if f.startswith("data/") and not f.endswith(
            (".gitkeep", "README.md"))]
        bad += [f for f in tracked if f.endswith((".db", ".xlsx", ".csv", ".npy", ".parquet"))]
        assert not bad, bad

    def test_every_imported_package_is_in_requirements(self):
        req = (ROOT / "requirements.txt").read_text().lower()
        for pkg in ("pandas", "openpyxl", "pyyaml", "numpy", "streamlit", "scikit-learn",
                    "spacy", "scipy", "sentence-transformers", "plotly", "kaleido",
                    "python-pptx", "reportlab"):
            assert pkg in req, pkg
