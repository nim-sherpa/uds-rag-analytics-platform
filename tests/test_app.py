"""
Phase 7 Ask Husky: the answer structure, chart rules, At a glance panel,
limitation answers, follow-up filters, exports, and the screens (Streamlit
AppTest). Runs on the synthetic database from test_assistant.py, with no
AI calls; nothing is sent anywhere.
"""

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from test_assistant import conn  # noqa: E402,F401  (fixture)

from uds import config  # noqa: E402
from uds.analytics import queries as Q  # noqa: E402
from uds.assistant import answer as A  # noqa: E402
from uds.assistant import chart_theme as CT  # noqa: E402
from uds.assistant import charts as CH  # noqa: E402
from uds.assistant import export as EX  # noqa: E402
from uds.assistant import facts as FX  # noqa: E402
from uds.assistant import figures as FG  # noqa: E402
from uds.assistant import glance as GL  # noqa: E402
from uds.assistant import router as RT  # noqa: E402
from uds.assistant import validate as VAL  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "src" / "uds" / "app" / "main.py"


@pytest.fixture()
def bot(conn):  # noqa: F811
    return A.Assistant(conn, use_ai=False)


NUMERIC = ["What are the most common advantages graduates mention?",
           "What % of responses mention co-op?",
           "How has co-op changed over time?",
           "How do colleges compare on co-op?",
           "What share say there is an advantage?",
           "Compare 2016 and 2018 on co-op"]


# --- answer structure -------------------------------------------------------------

class TestAnswerParts:
    @pytest.mark.parametrize("q", NUMERIC)
    def test_every_part_is_present_in_order(self, bot, q):
        a = bot.ask(q)
        assert a.status in (A.ANSWERED, A.PARTIAL)
        assert a.insight                                   # 1 key insight
        assert 1 <= len(a.charts) <= 3                     # 2 evidence (numbers)
        assert a.note_lines and a.note_lines[0].startswith("Based on")   # 3 data note
        assert any(l.startswith("Label version:") for l in a.note_lines)
        assert a.explore and a.explore["view"] in ("trend", "groups", "quotes")  # 4 actions
        assert 2 <= len(a.follow_ups) <= 3                 # 5 follow-ups
        md = a.to_markdown()                               # follow-ups come after the note
        assert md.index("Data note") < md.index("You could also ask")

    def test_quotes_have_year_group_and_id(self, bot):
        a = bot.ask("What % of responses mention co-op?")
        assert 2 <= len(a.quotes) <= 4
        md = a.to_markdown()
        row = a.quotes.iloc[0]
        assert f"R{int(row['response_id'])}" in md and str(int(row["survey_year"])) in md

    def test_accuracy_line_comes_from_the_evaluation_results(self, bot):
        a = bot.ask("What share say there is an advantage?")
        assert any("84%" in l and "200 answers checked" in l for l in a.note_lines)

    def test_accuracy_line_says_not_available_without_an_evaluation(self, bot, monkeypatch, tmp_path):
        from uds.assistant import accuracy as ACC
        monkeypatch.setenv("UDS_REVIEW_DB_PATH", str(tmp_path / "none.db"))
        ACC.scores.cache_clear()
        a = bot.ask("What share say there is an advantage?")
        assert any("isn't available" in l for l in a.note_lines)
        assert not any("%" in l for l in a.note_lines[1:-1] if "AI" in l)

    def test_never_more_than_three_charts(self, bot):
        for q in NUMERIC:
            assert len(bot.ask(q).charts) <= 3


# --- chart rules ------------------------------------------------------------------

class TestCharts:
    @pytest.mark.parametrize("q,kind", [
        ("What are the most common advantages graduates mention?", "bar_ranked"),
        ("How has co-op changed over time?", "line_ci"),
        ("How do colleges compare on co-op?", "bar_grouped"),
        ("What is the sentiment breakdown?", "stacked_100"),
        ("Compare 2016 and 2018 on co-op", "dumbbell"),
        ("What % of responses mention co-op?", "stat_tile"),
    ])
    def test_chart_type_matches_the_result_shape(self, bot, q, kind):
        spec = bot.ask(q).charts[0]
        assert spec["type"] == kind
        assert spec["title"] and spec["n"] > 0 and spec["unit"] == "% of answers"
        fig = FG.figure(spec)
        if kind == "stat_tile":
            assert fig is None
        else:
            assert fig.layout.title.text and "n = " in fig.layout.title.text
            assert all(t.type in ("bar", "scatter") for t in fig.data)        # no pies, no 3D
            assert "yaxis2" not in fig.to_plotly_json()["layout"]             # no dual axes

    def test_trend_is_never_joined_across_an_excluded_year(self):
        spec = {"type": "line_ci", "title": "t", "n": 10, "gaps": [2017],
                "data": [{"survey_year": 2016, "pct": 10, "ci_low": 8, "ci_high": 12},
                         {"survey_year": 2018, "pct": 20, "ci_low": 18, "ci_high": 22}]}
        line = [t for t in FG.figure(spec).data if t.mode and "lines" in t.mode][0]
        assert list(line.x) == [2016, None, 2018] and line.connectgaps is False

    def test_suppressed_groups_are_labelled_too_few(self, bot, monkeypatch):
        s = config.settings()
        s["analytics"]["min_cell_size"] = 25        # Graduate (12) hidden, Undergraduate (28) kept
        a = bot.ask("How do undergrads and grad students compare on co-op?")
        spec = a.charts[0]
        assert spec["suppressed"] == ["Graduate"]
        assert any("fewer than" in l and "Graduate" in l for l in a.note_lines)
        bar = FG.figure(spec).data[0]
        assert FG.TOO_FEW in list(bar.text)

    def test_suppression_threshold_is_30(self):
        raw = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text())
        assert raw["analytics"]["min_cell_size"] == 30

    def test_one_highlight_marks_the_finding_and_values_are_written_on_marks(self, bot):
        fig = FG.figure(bot.ask("What are the most common advantages graduates mention?").charts[0])
        bar = fig.data[0]
        assert list(bar.marker.color).count(CT.HIGHLIGHT) == 1
        assert all(str(t).endswith("%") for t in bar.text)

    def test_charts_do_not_use_the_interface_red(self, bot):
        for q in NUMERIC + ["What is the sentiment breakdown?"]:
            for spec in bot.ask(q).charts:
                fig = FG.figure(spec) or FG.stat_figure(spec)
                assert "#C8102E" not in fig.to_json().upper()

    def test_palette_follows_meaning(self, bot):
        sent = FG.figure(bot.ask("What is the sentiment breakdown?").charts[0])
        colours = {tr.name.lower(): tr.marker.color for tr in sent.data}
        assert colours["positive"] == CT.SENTIMENT["positive"]
        assert colours["negative"] == CT.SENTIMENT["negative"]
        stance = FG.figure(bot.ask("What share say there is an advantage?").charts[0])
        assert {tr.name.lower(): tr.marker.color for tr in stance.data}["yes"] == CT.STANCE["yes"]

    def test_a_group_keeps_its_colour_across_charts(self):
        a = CT.group_colour("college", "College of Science")
        CT.group_colour("college", "College of Engineering")
        assert CT.group_colour("college", "College of Science") == a
        assert CT.group_colour("level_group", "Graduate") == CT.CATEGORICAL[1]

    def test_concerns_ranking_uses_the_concern_highlight(self):
        spec = {"type": "bar_ranked", "title": "t", "n": 10, "y": "theme", "meaning": "concern",
                "data": [{"theme": "A", "pct": 5.0}, {"theme": "B", "pct": 2.0}]}
        assert CT.CONCERN in list(FG.figure(spec).data[0].marker.color)


# --- significance wording ------------------------------------------------------------

class TestSignificance:
    def test_no_change_wording_without_significance(self, bot):
        a = bot.ask("Compare 2017 and 2018 on co-op")        # 60% vs 80% of 20: not significant
        assert "about the same" in a.insight
        for w in ("rose", "fell", "higher", "lower", "grew", "differs"):
            assert w not in a.insight.lower()

    def test_validator_rejects_change_words_when_not_significant(self):
        f = FX.Facts(numbers={60.0, 80.0}, years={2017, 2018}, allow_stable=True)
        f.must_mention = ["co-op"]
        assert VAL.check_insight("The share mentioning co-op rose from 60% to 80%.", f, 60)
        assert not VAL.check_insight("The share mentioning co-op was about the same in 2017 "
                                     "and 2018.", f, 60)

    def test_flat_trend_range_is_labelled_as_yearly_values(self, bot):
        a = bot.ask("Has criticism increased over time?")
        if "about the same" in a.insight or "varied" in a.insight:
            assert "yearly values between" in a.insight      # not read as start -> end

    def test_groups_not_significant_say_about_the_same(self, bot):
        a = bot.ask("How do colleges compare on co-op?")    # 50/50 split by design
        assert "about the same" in a.insight


# --- limitation answers ------------------------------------------------------------------

class TestLimits:
    def test_citizenship_is_refused_with_reason_data_and_alternatives(self, bot):
        a = bot.ask("Are there differences in responses by citizenship status?")
        assert a.status == A.CANNOT
        assert a.why and a.data_has and a.instead and a.who_to_ask
        assert not hasattr(a, "asked")                       # the question isn't repeated
        assert "Provost" in a.who_to_ask
        assert all(bot.can_answer(q) for q in a.instead)
        assert not a.charts and not a.note_lines

    def test_partial_answer_states_what_was_left_out(self, bot):
        a = bot.ask("How do undergrads and grad students compare on co-op?")
        assert a.status == A.PARTIAL and "2016" in a.why
        assert "Years left out: 2016 (no undergraduate vs graduate data for that year)." in a.note_lines

    def test_data_note_is_one_line_with_bullets(self):
        from uds.assistant import export as EX
        assert EX.note_text(["Based on 10 answers.", "Label version: x."]) == \
            "Based on 10 answers.  •  Label version: x."

    def test_insight_figures_are_bold_but_unchanged(self):
        from uds.app import chat
        out = chat.insight_html("Co-op is 37.4% vs 26.2% in 2026 <b>")
        assert "<strong>37.4%</strong>" in out and "<strong>26.2%</strong>" in out
        assert "2026" in out and "<strong>2026" not in out and "&lt;b&gt;" in out

    def _years_cfg(self, monkeypatch, ratio):
        cfg = dict(A.app_settings())
        cfg.update(partial_years=[2018], few_responses_ratio=ratio)
        monkeypatch.setattr(A, "app_settings", lambda: cfg)

    def test_low_count_year_gets_a_caution_only_when_counts_support_it(self, bot, monkeypatch):
        self._years_cfg(monkeypatch, 1.5)            # 20 answers < 1.5 x median(20, 20)
        a = bot.ask("What share mention co-op?")
        msg = ("2018 has fewer recorded responses than previous years, so comparisons with "
               "earlier years should be interpreted with caution.")
        assert msg in a.note_lines and not a.notice
        asked = bot.ask("What share mention co-op in 2018?")
        assert asked.notice == msg and msg not in asked.note_lines     # said once, at the top
        self._years_cfg(monkeypatch, 0.6)            # 20 is not below 0.6 x 20: no caution
        a = bot.ask("What share mention co-op?")
        assert not any("fewer recorded responses" in l for l in a.note_lines)
        assert not any("still being collected" in l for l in a.note_lines)
        assert "response rate" not in a.data_note


# --- follow-ups keep filters ---------------------------------------------------------------

class TestFollowUps:
    def test_follow_ups_carry_filters_and_the_note_says_so(self, bot):
        first = bot.ask("What % of graduate students mention co-op?")
        assert first.plan.filters == {"level_group": "Graduate"}
        nxt = bot.ask("What share say there is an advantage?", previous=first.plan)
        assert nxt.plan.filters == {"level_group": "Graduate"}
        assert "Filters kept from your last question." in nxt.note_lines

    def test_clearing_filters_means_no_previous_plan(self, bot):
        a = bot.ask("What share say there is an advantage?", previous=None)
        assert not a.plan.filters and "Filters kept" not in a.data_note

    def test_comparing_a_filtered_field_drops_that_filter(self):
        prev = RT.route("What % of graduate students mention co-op?", all_years=[2016, 2017, 2018])
        p = RT.route("How do undergrads and grad students compare on co-op?",
                     all_years=[2016, 2017, 2018], previous=prev)
        assert p.by == "level_group" and "level_group" not in p.filters


# --- top concerns (glance.py is the calculation; the panel itself was removed) -------------

class TestGlance:
    def test_no_significant_change(self, conn):  # noqa: F811
        g = GL.compute(conn)
        assert g.year == 2018 and g.previous == 2017
        assert g.change is None and g.no_change_text == "No significant changes since 2017."
        assert g.base_n == 60

    def test_partial_year_is_not_the_latest_complete_year(self, conn, monkeypatch):  # noqa: F811
        monkeypatch.setattr(A, "partial_years", lambda: [2018])
        g = GL.compute(conn)
        assert g.year == 2017 and g.previous == 2016 and g.partial == [2018]

    def test_significant_change_is_found(self, conn, monkeypatch):  # noqa: F811
        monkeypatch.setattr(A, "partial_years", lambda: [2017])
        g = GL.compute(conn)                             # 2016 (40%) vs 2018 (80%) co-op
        assert g.change and g.change["code"] == "co_op_experiential" and g.change["diff"] == 40.0


# --- top concerns as a chat answer -----------------------------------------------------

class TestConcerns:
    def _aspects(self, conn):  # every critical answer also criticises academics
        conn.execute("INSERT INTO response_aspect_sentiment (response_id, theme_code, sentiment, "
                     "method, model_version) SELECT response_id, 'academics_curriculum', "
                     "'negative', 't', 'test-v1' FROM response_theme "
                     "WHERE theme_code = 'disadvantage_mentioned'")
        conn.commit()

    @pytest.mark.parametrize("q", ["What are graduates' top three concerns?",
                                   "Which areas need the most improvement?"])
    def test_routes_to_concerns(self, q):
        assert RT.route(q, all_years=[2016, 2017, 2018]).intent == RT.CONCERNS

    def test_criticism_trend_still_routes_to_trend(self):
        assert RT.route("Has criticism increased over time?",
                        all_years=[2016, 2017, 2018]).intent == RT.TREND

    def test_concerns_answer_uses_latest_complete_year_and_negative_mentions(self, bot, conn):  # noqa: F811
        self._aspects(conn)
        config.settings()["analytics"]["min_cell_size"] = 3     # 2018 has 4 criticisms
        a = bot.ask("What are graduates' top three concerns?")
        assert a.status == A.ANSWERED and a.charts[0]["type"] == "bar_ranked"
        assert a.charts[0]["meaning"] == "concern"
        t = a.tables[0]
        assert t["years"] == [2018]                         # latest complete year
        assert t["table"][0]["theme_code"] == "academics_curriculum"
        assert t["table"][0]["n"] == 4 and t["table"][0]["base"] == 20
        assert all(r["theme_code"] != "disadvantage_mentioned" for r in t["table"])
        assert a.explore["view"] == "quotes" and a.explore["sentiment"] == "negative"

    def test_too_few_criticisms_is_limited_not_a_ranking(self, bot, conn):  # noqa: F811
        self._aspects(conn)                                 # 4 < min_cell_size 5
        assert bot.ask("What are graduates' top three concerns?").status == A.LIMITED

    def test_concerns_unavailable_without_per_category_sentiment(self, bot):
        a = bot.ask("What are graduates' top three concerns?")
        assert a.status == A.CANNOT


# --- exports -------------------------------------------------------------------------------

class TestExports:
    def test_pdf_and_pptx_are_built(self, bot):
        a = bot.ask("How has co-op changed over time?")
        assert EX.pdf(a)[:5] == b"%PDF-"
        assert EX.pptx(a)[:2] == b"PK"

    LONG = ("A made-up quote long enough to wrap over several lines in a card: co-op gave "
            "me two years of work experience, references and a portfolio, and employers in "
            "my field noticed it straight away when I started interviewing for jobs.")

    def stuffed(self, bot, q, n=4):
        import pandas as pd
        a = bot.ask(q)
        quotes = pd.concat([a.quotes] * n).head(n).copy()
        quotes["response_id"] = range(9001, 9001 + n)
        quotes["text"] = self.LONG
        a.quotes = quotes
        return a

    @staticmethod
    def pdf_pages(pdf: bytes) -> int:
        import re
        return len(re.findall(rb"/Type /Page[^s]", pdf))

    @pytest.mark.parametrize("q", ["How has co-op changed over time?",
                                   "Show me quotes about co-op"])
    def test_answer_fits_on_one_slide_and_one_pdf_page(self, bot, q):
        import io
        from pptx import Presentation
        a = self.stuffed(bot, q)
        deck = Presentation(io.BytesIO(EX.pptx(a)))
        assert len(deck.slides) == 1
        assert self.pdf_pages(EX.pdf(a)) == 1
        w, h = deck.slide_width, deck.slide_height
        for sh in deck.slides[0].shapes:                 # nothing runs off the slide
            assert sh.left >= 0 and sh.top >= 0
            assert sh.left + sh.width <= w + 1 and sh.top + sh.height <= h + 1

    def test_quotes_end_above_the_data_note(self, bot):
        import io
        from pptx import Presentation
        a = self.stuffed(bot, "How has co-op changed over time?")
        s = Presentation(io.BytesIO(EX.pptx(a))).slides[0]
        note = [sh for sh in s.shapes if sh.has_text_frame
                and sh.text_frame.text.startswith("Data note")][0]
        cards = [sh for sh in s.shapes if sh.has_text_frame
                 and sh.text_frame.text.startswith("“")]
        assert len(cards) == 4
        assert max(c.top + c.height for c in cards) <= note.top

    def test_quotes_too_long_for_one_slide_move_together(self, bot):
        """Never a lone quote on a slide: the chart keeps slide 1, all quotes go to slide 2."""
        import io
        from pptx import Presentation
        a = self.stuffed(bot, "How has co-op changed over time?", n=5)
        a.quotes["text"] = self.LONG * 2
        deck = Presentation(io.BytesIO(EX.pptx(a)))

        def cards(slide):
            return [sh for sh in slide.shapes if sh.has_text_frame
                    and sh.text_frame.text.startswith("“")]
        assert len(deck.slides) == 2
        assert not cards(deck.slides[0]) and len(cards(deck.slides[1])) == 5
        assert self.pdf_pages(EX.pdf(a)) == 1             # the PDF still fits one page


# --- the screens (Streamlit AppTest) -------------------------------------------------------

@pytest.fixture()
def app(conn, monkeypatch, tmp_path):  # noqa: F811
    from streamlit.testing.v1 import AppTest
    import streamlit as st
    monkeypatch.setenv("UDS_DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("UDS_ASK_HUSKY_AI", "0")
    st.cache_resource.clear()
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.run()
    assert not at.exception
    yield at
    st.cache_resource.clear()


class TestScreens:
    def test_chat_opens_with_welcome_and_compact_suggestions(self, app):
        starters = [b for b in app.button if b.key and b.key.startswith("st_")]
        assert 1 <= len(starters) <= 4
        assert starters[0].label == "What are graduates' top three concerns?"
        assert any("Hi, I'm Husky!" in m.value and "insights with me"
                   in m.value for m in app.markdown)
        assert not any("At a glance" in m.value for m in app.markdown)
        assert not app.toggle                                 # no admin mode

    def test_suggestions_disappear_after_the_first_question(self, app):
        [b for b in app.button if b.key == "st_1"][0].click().run()
        assert not app.exception
        assert not [b for b in app.button if b.key and b.key.startswith("st_")]
        assert len(app.session_state["messages"]) == 2

    def test_dashboard_opens_with_the_answers_filters_and_back_keeps_the_chat(self, app):
        app.chat_input[0].set_value("What % of graduate students mention co-op?").run()
        assert not app.exception and len(app.session_state["messages"]) == 2
        [b for b in app.button if b.key and b.key.startswith("ex_")][0].click().run()
        assert app.session_state["page"] == "dashboard" and not app.exception
        assert app.multiselect(key="dash_f_level_group").value == ["Graduate"]
        app.button(key="back_to_chat").click().run()
        assert app.session_state["page"] == "chat"
        assert len(app.session_state["messages"]) == 2

    def test_follow_up_button_keeps_filters(self, app):
        app.chat_input[0].set_value("What % of graduate students mention co-op?").run()
        [b for b in app.button if b.key and b.key.startswith("fu_")][0].click().run()
        last = app.session_state["messages"][-1]["answer"]
        assert last.plan.filters == {"level_group": "Graduate"} and not app.exception

    def test_clear_filters(self, app):
        app.chat_input[0].set_value("What % of graduate students mention co-op?").run()
        app.button(key="clear_filters").click().run()
        assert app.session_state["prev_plan"] is None

    def test_no_data_link(self, app):
        assert not [b for b in app.button if b.key == "nav_data"]

    def test_citizenship_answer_renders(self, app):
        app.chat_input[0].set_value("Are there differences by citizenship status?").run()
        assert not app.exception
        assert app.session_state["messages"][-1]["answer"].status == A.CANNOT
        text = " ".join(m.value for m in app.markdown)
        for label in ("You asked", "Why not", "Who to ask", "What the data has"):
            assert label not in text                         # one natural message, no labels
        assert "Provost" in text                             # who could help is still there
        md = "\n".join(m.value for m in app.markdown)
        assert (md.index("The survey I work with") < md.index("UDS survey team")
                < md.index("Closest question"))              # data -> who to ask -> questions
        assert 'class="ah-who"' in md and "Can't answer" in md      # badge beside "Husky"

    def test_new_answer_scrolls_to_its_question(self, app):
        app.chat_input[0].set_value("What share of graduates say there is an advantage?").run()
        assert not app.exception
        assert any('id="ah-q0"' in m.value for m in app.markdown)   # the scroll target
