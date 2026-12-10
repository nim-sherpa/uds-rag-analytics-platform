"""
Phase 6 assistant: router, facts, validator, AI insight with fallback, and
whole answers (statuses, charts, data note, quotes).

Offline: a small synthetic database, a fake embedding model and a fake AI
provider whose replies the tests choose. Nothing is sent anywhere.
"""

import copy
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from uds import config, db  # noqa: E402
from uds.analytics import frame as fr  # noqa: E402
from uds.assistant import accuracy as ACC  # noqa: E402
from uds.assistant import answer as A  # noqa: E402
from uds.assistant import router as RT  # noqa: E402
from uds.assistant import validate as VAL  # noqa: E402
from uds.assistant.facts import Facts  # noqa: E402
from uds.classify import llm_labeler  # noqa: E402
from uds.llm import providers  # noqa: E402
from uds.semantic import embed  # noqa: E402

V = "test-v1"
YEARS = [2016, 2017, 2018]
DIM = 512


class FakeModel:
    def encode(self, texts, **_):
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in re.findall(r"[a-z0-9-]+", t.lower()):
                out[i, int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1
        out /= np.linalg.norm(out, axis=1, keepdims=True) + 1e-9
        return out


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    patched = copy.deepcopy(config.settings())
    patched["analytics"]["label_version"] = V
    patched["analytics"]["min_cell_size"] = 5
    patched["rag"].update({"min_similarity": 0.3, "keyword_min_similarity": 0.1,
                           "keyword_min_weight": 0.3, "quote_min_words": 3})
    monkeypatch.setattr(config, "settings", lambda: patched)
    monkeypatch.setenv("UDS_VECTORS_DIR", str(tmp_path / "vectors"))
    monkeypatch.setenv("UDS_LLM_CACHE_PATH", str(tmp_path / "cache" / "llm.db"))
    monkeypatch.setattr(embed, "load_model", lambda name=None: FakeModel())

    c = db.reset_database(tmp_path / "t.db")
    c.execute("INSERT INTO survey VALUES ('S','test',2016,2018)")
    c.execute("INSERT INTO question VALUES ('Q','S','Advantage?','open_ended')")
    for t in config.taxonomy()["themes"]:
        c.execute("INSERT INTO theme (theme_code, label) VALUES (?,?)", (t["code"], t["label"]))
    c.executemany("INSERT INTO field_registry VALUES (?,?,?,?,?)", [
        ("gender", 1, 1, 0, ""), ("student_level", 1, 1, 0, ""), ("campus", 0, 1, 0, ""),
        ("college", 1, 1, 0, ""), ("program", 1, 1, 0, ""),
        ("citizenship", 0, 0, 0, "No such field.")])
    cov = []
    for y in YEARS:
        cov += [("gender", y, int(y != 2017)), ("level_group", y, int(y != 2016)),
                ("campus", y, int(y == 2018)), ("college", y, 1), ("program", y, 1)]
    c.executemany("INSERT INTO field_coverage VALUES (?,?,10,10,100,?)", cov)

    rid = 0
    for y in YEARS:
        n_coop = {2016: 8, 2017: 12, 2018: 16}[y]       # co-op rises over the years
        for i in range(20):
            rid += 1
            coop = i < n_coop
            text = (f"co-op gave me real job experience and contacts {rid}" if coop else
                    f"tuition is too expensive and there is no advantage {rid}")
            c.execute("INSERT INTO respondent (respondent_id, survey_year, college, program, "
                      "gender, level_group, campus) VALUES (?,?,?,?,?,?,?)",
                      (f"R{rid}", y, "College of Engineering" if i % 2 else "College of Science",
                       "BSME Mechanical Engineering", "Male" if coop else "Female",
                       "Not Available" if y == 2016 else ("Undergraduate" if coop else "Graduate"),
                       "Boston" if y == 2018 else "Not Available"))
            c.execute("INSERT INTO response (response_id, respondent_id, survey_id, question_id, "
                      "survey_year, raw_text, clean_text, word_count, is_analyzable, is_short, "
                      "is_detailed, text_hash) VALUES (?,?,'S','Q',?,?,?,?,1,0,0,?)",
                      (rid, f"R{rid}", y, text, text, len(text.split()),
                       hashlib.sha1(text.encode()).hexdigest()))
            c.execute("INSERT INTO response_stance (response_id, stance, method, model_version) "
                      "VALUES (?,?,?,?)", (rid, "yes" if coop else "no", "t", V))
            c.execute("INSERT INTO response_sentiment (response_id, sentiment, method, model_version) "
                      "VALUES (?,?,?,?)", (rid, "positive" if coop else "negative", "t", V))
            code = "co_op_experiential" if coop else "disadvantage_mentioned"
            c.execute("INSERT INTO response_theme (response_id, theme_code, presence, confidence, "
                      "evidence, method, model_version) VALUES (?,?,?,?,?,?,?)",
                      (rid, code, "explicit", 0.9, "co-op" if coop else "too expensive", "t", V))
    c.commit()
    fr.theme_labels.cache_clear()
    # Evaluation results for the active labels: the accuracy line reads these.
    rv = tmp_path / "review.db"
    monkeypatch.setenv("UDS_REVIEW_DB_PATH", str(rv))
    with sqlite3.connect(rv) as r:
        r.execute("CREATE TABLE eval_run (eval_id INTEGER PRIMARY KEY, created_at TEXT, "
                  "set_name TEXT, model_version TEXT, method TEXT, n_gold INTEGER, scores TEXT)")
        r.execute("INSERT INTO eval_run VALUES (1,'x','test',?, 'llm', 200, ?)", (V, json.dumps(
            {"stance": {"accuracy": 0.84}, "sentiment": {"accuracy": 0.83},
             "themes": {"weighted": {"f1": 0.66}}})))
    ACC.scores.cache_clear()
    return c


ALL = [2016, 2017, 2018]


def route(q, previous=None):
    return RT.route(q, all_years=ALL, previous=previous)


# --- router -------------------------------------------------------------------------

class TestRouter:
    @pytest.mark.parametrize("q,intent", [
        ("What are the most common advantages graduates mention?", RT.RANKING),
        ("What percentage of responses fall into each category?", RT.RANKING),
        ("What % of responses mention co-op?", RT.THEME),
        ("Has criticism increased over time?", RT.TREND),
        ("What share say there is an advantage?", RT.STANCE),
        ("What is the sentiment breakdown?", RT.SENTIMENT),
        ("What share of answers are very short vs detailed?", RT.LENGTH),
        ("How positive are comments about academics?", RT.CATEGORY_SENTIMENT),
        ("Show me quotes about NUworks", RT.QUOTES),
        ("Do responses differ?", RT.CLARIFY),
        ("How do responses differ by college?", RT.STANCE),
    ])
    def test_intent(self, q, intent):
        assert route(q).intent == intent

    @pytest.mark.parametrize("q,kind", [
        ("Are there differences by citizenship status?", "missing_field"),
        ("What's the average starting salary?", "out_of_scope"),
        ("What did student 12345 say?", "privacy"),
        ("Which student wrote about their manager?", "privacy"),
    ])
    def test_refusals(self, q, kind):
        p = route(q)
        assert p.intent == RT.CANNOT and p.cannot_kind == kind

    @pytest.mark.parametrize("q,topic", [
        ("How do students feel about the weather?", "weather"),
        ("What share of graduates are positive about parking?", "parking"),
        ("How do graduates feel about the dining halls?", "dining"),
        ("How satisfied are students with housing?", "housing"),
        ("What do graduates think of the sports teams?", "athletics"),
    ])
    def test_campus_life_is_out_of_scope(self, q, topic):
        p = route(q)
        assert p.intent == RT.CANNOT and p.cannot_kind == "out_of_scope" and p.topic == topic

    @pytest.mark.parametrize("q,subject", [
        ("How do students feel about campus security?", "campus security"),
        ("How positive are graduates about the Boston nightlife?", "the Boston nightlife"),
        ("Has the tone of comments about the library changed over time?", "the library"),
        ("What do graduates think of the library?", None),        # a quote search: own floor
    ])
    def test_opinion_about_something_unmeasured_names_the_subject(self, q, subject):
        assert route(q).subject == subject

    @pytest.mark.parametrize("q", [
        "How do students feel about Northeastern?",
        "How do students feel overall?",
        "How do students feel about their time here?",
        "How do students feel about their education since 2017?",
        "How do graduate students feel about Northeastern?",
        "How do students in Khoury feel about the university?",
        "How positive are graduates' answers overall?",
        "How has sentiment changed over time?",
        "What is the sentiment breakdown by college?",
        "How do students feel about co-op?",
    ])
    def test_general_opinion_questions_have_no_subject(self, q):
        p = route(q)
        assert p.intent != RT.CANNOT and p.subject is None

    def test_longest_phrase_wins(self):
        assert route("What do graduates say about the alumni network?").themes == ["alumni_network"]

    def test_two_values_become_a_comparison(self):
        p = route("Do women mention networking more than men?")
        assert p.by == "gender" and not p.filters

    def test_one_value_is_a_filter(self):
        p = route("What do graduate students say about co-op?")
        assert p.filters == {"level_group": "Graduate"} and p.themes == ["co_op_experiential"]

    def test_a_place_after_about_is_a_topic_not_a_filter(self):
        p = route("What did people say about the Toronto campus?")
        assert not p.filters and p.topic

    @pytest.mark.parametrize("q,years", [
        ("co-op since 2017", [2017, 2018]),
        ("co-op 2016-2017", [2016, 2017]),
        ("co-op before 2018", [2016, 2017]),
        ("co-op last year", [2018]),
        ("Compare 2016 and 2018 on co-op", [2016, 2018]),
    ])
    def test_years(self, q, years):
        assert route(q).years == years

    def test_two_years_compared_is_a_trend(self):
        p = route("Compare 2016 and 2018 on co-op")
        assert p.intent == RT.TREND and p.by == "survey_year"

    def test_causal_wording_is_flagged(self):
        assert route("Does co-op make students more employable?").causal

    def test_follow_up_keeps_previous_filters(self):
        first = route("What do graduate students say about co-op since 2017?")
        nxt = route("What share mention networking?", previous=first)
        assert nxt.filters == {"level_group": "Graduate"} and nxt.years == [2017, 2018]
        assert "filters" in nxt.inherited


# --- validator ------------------------------------------------------------------------

def facts(**kw):
    f = Facts(numbers={47.5, 11020.0, 23207.0, 56.8, 37.3, 19.5}, years={2016, 2026},
              order={"undergraduates": 56.8, "graduate students": 37.3},
              must_mention=["co-op"])
    for k, v in kw.items():
        setattr(f, k, v)
    return f


class TestValidator:
    def test_exact_and_rounded_numbers_pass(self):
        assert VAL.check_insight("47.5% of answers mention co-op (11,020 of 23,207)."
                                 .replace("(", "").replace(")", ""), facts(allow_compare=True)) == []
        assert VAL.check_insight("About 48% of answers mention co-op.", facts()) == []

    def test_invented_number_fails(self):
        assert any("51.2" in i for i in VAL.check_insight("51.2% mention co-op.", facts()))

    def test_number_words_and_multipliers_fail(self):
        issues = VAL.check_insight("Nearly half mention co-op, twice as often.", facts())
        assert any("half" in i for i in issues) and any("twice" in i for i in issues)

    def test_change_words_need_a_significant_change(self):
        t = "Mentions of co-op rose to 47.5%."
        assert any("increase" in i for i in VAL.check_insight(t, facts()))
        assert VAL.check_insight(t, facts(allow_up=True)) == []
        assert any("decrease" in i for i in VAL.check_insight("Co-op mentions fell to 47.5%.",
                                                              facts(allow_up=True)))

    def test_comparison_needs_support_and_the_right_direction(self):
        t = "Undergraduates mention co-op more than graduate students, 56.8% vs 37.3%."
        assert any("comparison" in i for i in VAL.check_insight(t, facts()))
        assert VAL.check_insight(t, facts(allow_compare=True)) == []
        wrong = "Graduate students mention co-op more than undergraduates, 37.3% vs 56.8%."
        assert any("higher than" in i for i in VAL.check_insight(wrong, facts(allow_compare=True)))

    def test_significance_claim_needs_a_test(self):
        t = "The co-op gap of 19.5 points is significant."
        assert VAL.check_insight(t, facts(allow_compare=True))
        assert VAL.check_insight(t, facts(allow_compare=True, allow_significant=True)) == []

    def test_cause_quotes_caps_links_and_misreadings_fail(self):
        for bad in ["Co-op leads to jobs for 47.5%.", 'Graduates say "co-op" at 47.5%.',
                    "47.5% MENTION co-op.", "See www.example.com: 47.5% mention co-op.",
                    "Co-op participation is 47.5%."]:
            assert VAL.check_insight(bad, facts()), bad

    def test_the_measure_must_be_named(self):
        assert "doesn't say what was measured" in VAL.check_insight("It is 47.5%.", facts())

    def test_length_limits(self):
        assert VAL.check_insight("Co-op is 47.5%. Yes. Really.", facts())

    def test_follow_up_rules(self):
        assert VAL.check_follow_up("How has co-op changed since 2016?", {2016}) == []
        assert VAL.check_follow_up("Why is it 51%?", {2016})
        assert VAL.check_follow_up("How do colleges compare on co-op", {2016})


# --- answers (template insights, no AI) ---------------------------------------------------

@pytest.fixture()
def bot(conn):
    return A.Assistant(conn, use_ai=False)


class TestAnswers:
    def test_citizenship_is_refused_with_answerable_alternatives(self, bot):
        a = bot.ask("Are there differences by citizenship status?")
        assert a.status == A.CANNOT and "citizenship" in a.insight and a.why
        assert a.instead and all(bot.can_answer(q) for q in a.instead)
        assert not a.charts and a.quotes.empty

    def test_field_missing_in_the_requested_years(self, bot):
        a = bot.ask("How does co-op differ by campus in 2016?")
        assert a.status == A.CANNOT and "2018" in a.why

    def test_years_outside_the_survey(self, bot):
        assert bot.ask("What did graduates say in 2012?").status == A.CANNOT

    def test_partial_coverage_is_answered_for_valid_years_only(self, bot):
        a = bot.ask("How do undergrads and grad students compare on co-op?")
        assert a.status == A.PARTIAL and "2016" in a.why
        # Data note names the years left out and why, in one short line (no "see Why").
        assert "Years left out: 2016 (no undergraduate vs graduate data for that year)." in a.note_lines and "2017-2018" in a.data_note
        assert a.charts[0]["type"] == "bar_grouped"
        assert set(a.tables[0]["years"]) == {2017, 2018}

    def test_ranking(self, bot):
        a = bot.ask("What are the most common advantages graduates mention?")
        assert a.status == A.ANSWERED and a.charts[0]["type"] == "bar_ranked"
        assert "Co-op" in a.insight and a.insight_source == "template"

    def test_single_category_has_a_stat_tile_and_quotes_from_it(self, bot):
        a = bot.ask("What % of responses mention co-op?")
        assert a.charts[0]["type"] == "stat_tile" and a.charts[0]["value"] == 60.0
        assert not a.quotes.empty and a.quotes["text"].str.contains("co-op").all()

    def test_significant_trend_uses_change_words(self, bot):
        a = bot.ask("How has co-op changed over time?")
        assert a.charts[0]["type"] == "line_ci" and "rose" in a.insight

    def test_two_years_is_a_dumbbell(self, bot):
        a = bot.ask("Compare 2016 and 2018 on co-op")
        assert a.charts[0]["type"] == "dumbbell"

    def test_causal_question_is_partial_with_a_caveat(self, bot):
        a = bot.ask("Does co-op make students more employable?")
        assert a.status == A.PARTIAL and "cause" in a.why

    def test_vague_question_asks_for_clarification(self, bot):
        a = bot.ask("Do responses differ?")
        assert a.status == A.CLARIFY and len(a.options) >= 3

    def test_data_note_says_what_was_counted_and_only_what_matters(self, bot):
        a = bot.ask("What share say there is an advantage?")
        assert a.data_note.startswith("Based on 60 answers")
        assert "84%" in a.data_note                      # reliability of THIS measure only
        for noise in ("Gemini", "F1", "83%", "Groups with fewer", "graduating class"):
            assert noise not in a.data_note

    def test_data_note_extras_appear_only_when_they_apply(self, bot):
        trend = bot.ask("How has co-op changed over time?").data_note
        assert "graduating class" in trend and "gaps of a few points" in trend
        single = bot.ask("What % of responses mention co-op?").data_note
        assert "gaps of a few points" not in single and "examples, not counts" in single
        quotes = bot.ask("Show me quotes about tuition").data_note
        assert quotes.startswith("Quotes from") and "AI" not in quotes

    def test_refusals_and_clarifications_have_no_data_note(self, bot):
        for q in ("Are there differences by citizenship status?", "Do responses differ?"):
            assert bot.ask(q).data_note == ""

    def test_flagged_answers_are_never_quoted(self, bot, conn):
        conn.execute("INSERT INTO pii_flag SELECT response_id, 'email', 1 FROM response "
                     "WHERE raw_text LIKE 'co-op%'")
        a = bot.ask("What do graduates say about co-op?")
        assert a.quotes.empty or not a.quotes["pii_flag"].any()

    def test_no_quotes_from_a_group_under_the_minimum(self, bot, conn, monkeypatch):
        patched = copy.deepcopy(config.settings())
        patched["analytics"]["min_cell_size"] = 500
        monkeypatch.setattr(config, "settings", lambda: patched)
        b = A.Assistant(conn, use_ai=False)
        a = b.ask("What do graduates say about co-op?")
        assert a.quotes.empty and "fewer than 500" in a.data_note

    def test_suggestions_come_after_the_complete_answer(self, bot):
        md = bot.ask("Has criticism increased over time?").to_markdown(show_quotes=False)
        assert md.index("Data note:") < md.index("\n---\n") < md.index("You could also ask")
        md = bot.ask("Are there differences by citizenship status?").to_markdown()
        assert md.index("The survey I work with") < md.index("\n---\n") < md.index("what I can show you instead")
        assert "**Why:**" not in md and "**What the data has:**" not in md

    def test_follow_ups_are_answerable_and_not_the_same_question(self, bot):
        a = bot.ask("Has criticism increased over time?")
        assert a.follow_ups and all(bot.can_answer(q) for q in a.follow_ups)
        assert not any("changed over time" in q for q in a.follow_ups)


# --- AI insight with the fake provider ---------------------------------------------------

def responder(replies, seen):
    it = iter(replies)

    def call(system, user, schema):
        seen.append(user)
        return json.dumps(next(it))
    return call


class TestInsight:
    def ask(self, conn, monkeypatch, replies, q="How has co-op changed over time?"):
        seen = []
        monkeypatch.setattr(providers, "FAKE_RESPONDER", responder(replies, seen))
        a = A.Assistant(conn, use_ai=True, provider="fake").ask(q)
        return a, seen

    def test_valid_ai_insight_is_used(self, conn, monkeypatch):
        good = {"insight": "The share of answers mentioning co-op rose from 40.0% in 2016 to "
                           "80.0% in 2018, a statistically significant upward trend.",
                "follow_ups": ["How do colleges compare on co-op?"]}
        a, seen = self.ask(conn, monkeypatch, [good])
        assert a.insight_source == "ai" and a.insight == good["insight"]
        assert a.follow_ups[0] == "How do colleges compare on co-op?" and len(seen) == 1

    def test_invalid_insight_is_retried_then_replaced_by_the_template(self, conn, monkeypatch):
        bad = {"insight": "Co-op mentions doubled to 85%.", "follow_ups": []}
        a, seen = self.ask(conn, monkeypatch, [bad, bad])
        assert a.insight_source == "template" and "rose from" in a.insight
        assert len(seen) == 2 and "rejected" in seen[1]
        assert any("85" in i for i in a.insight_issues)

    def test_retry_can_succeed(self, conn, monkeypatch):
        bad = {"insight": "Co-op mentions doubled.", "follow_ups": []}
        good = {"insight": "The share of answers mentioning co-op rose from 40.0% to 80.0%.",
                "follow_ups": []}
        a, _ = self.ask(conn, monkeypatch, [bad, good])
        assert a.insight_source == "ai"

    def test_unanswerable_follow_ups_are_dropped(self, conn, monkeypatch):
        r = {"insight": "The share of answers mentioning co-op rose from 40.0% to 80.0%.",
             "follow_ups": ["How does co-op differ by citizenship?", "What is the salary?",
                            "How do colleges compare on co-op?"]}
        a, _ = self.ask(conn, monkeypatch, [r])
        assert "How do colleges compare on co-op?" in a.follow_ups
        assert not any("citizenship" in q or "salary" in q for q in a.follow_ups)

    def test_what_is_sent_is_facts_and_scrubbed_quotes_only(self, conn, monkeypatch):
        r = {"insight": "47.5% bad", "follow_ups": []}
        _, seen = self.ask(conn, monkeypatch, [r, r], q="What % of responses mention co-op?")
        body = seen[0]
        assert "60.0%" in body and "R1" not in body and "College of" not in body
        log = llm_labeler.send_log()
        assert log and log[0]["question_id"] == "assistant"
        assert "co-op" not in json.dumps(log)            # IDs and counts only

    def test_cloud_provider_without_approval_never_sends(self, conn, monkeypatch):
        monkeypatch.setattr(providers, "FAKE_LOCATION", "cloud")
        patched = copy.deepcopy(config.settings())
        patched["classification"]["llm"]["approval_on_file"] = False
        monkeypatch.setattr(config, "settings", lambda: patched)
        a, seen = self.ask(conn, monkeypatch, [])
        assert a.insight_source == "template" and not seen
        assert any("AI not used" in i for i in a.insight_issues)

    def test_provider_failure_falls_back(self, conn, monkeypatch):
        def boom(*_):
            raise providers.ProviderError("503 unavailable")
        monkeypatch.setattr(providers, "FAKE_RESPONDER", boom)
        monkeypatch.setattr(providers.Provider, "generate_json",
                            lambda self, s, u, sc, retries=0: boom())
        a = A.Assistant(conn, use_ai=True, provider="fake").ask("How has co-op changed over time?")
        assert a.insight_source == "template"


class TestResponseView:
    def test_view_one_row_per_response(self, conn):
        conn.execute("INSERT INTO response_stance (response_id, stance, method, model_version) "
                     "SELECT response_id, 'no', 'x', 'other' FROM response")
        db.sync_active_label(conn)
        n, ids = conn.execute("SELECT COUNT(*), COUNT(DISTINCT response_id) FROM v_response_full").fetchone()
        assert n == ids == 60
