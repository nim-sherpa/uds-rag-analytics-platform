"""
Screen 1: the chat, laid out like a messaging app.

  welcome message (Husky)
  conversation: your questions on the right (red), Husky's answers on the
  left (light grey, round Husky avatar)
  suggested questions (small pills, before the first question) and the
  question box, pinned to the bottom

Every answer keeps the agreed order:
  1. key insight   2. evidence (1-3 charts when there are figures, 2-4 quotes
  with year, group and ID)   3. data note   4. actions (Explore, PDF, Slides,
  Copy)   5. suggested follow-ups
Unanswerable questions get one natural message: the reason, what the data
has, who could help, then the closest answerable questions (buttons).
"""

from __future__ import annotations

import html
import re

import streamlit as st

from ..analytics import guard
from ..assistant import export as EX
from ..assistant import facts as FX
from ..assistant import figures as FG
from ..assistant.answer import CANNOT, CLARIFY, LIMITED, PARTIAL, Answer, group_of
from . import state, theme

STATUS_TEXT = {PARTIAL: "Partly answered", LIMITED: "Limited evidence", CANNOT: "Can't answer",
               CLARIFY: "Needs a detail"}


def esc(s) -> str:
    return html.escape(str(s))


_PCT = re.compile(r"\d+(?:\.\d+)?%")


def insight_html(text: str) -> str:
    """The key insight, with its percentages picked out so the finding reads at a glance
    (styling only: the numbers are the ones code computed)."""
    return _PCT.sub(lambda m: f"<strong>{m.group(0)}</strong>", esc(text))


def husky():
    """A Husky message container (left, grey, round avatar)."""
    return st.chat_message("assistant", avatar=theme.mascot())


def user_bubble(text: str, anchor: str = "") -> None:
    aid = f' id="{anchor}"' if anchor else ""
    st.markdown(f'<div class="ah-user"{aid}><div>{esc(text)}</div></div>', unsafe_allow_html=True)


# Scrolling, the way ChatGPT and Claude behave:
#  - Streamlit normally pins the chat to the bottom and slides down whenever the page
#    grows, and the question box scrolls the page down when it gets focus). _NO_PIN_JS
#    turns both off for this app; the user's wheel, trackpad and scrollbar work as normal.
#  - Every question + answer sits in its own container with a FIXED key (turn_<i>), the
#    same while Husky is thinking and once the answer is in, so Streamlit never rebuilds
#    the page under the reader (a rebuild briefly shortens the page and the browser
#    resets the scroll position).
#  - When a question is sent, _TO_QUESTION_JS gives that newest turn at least a screen's
#    height and moves the question to the top once. The answer fills in below it without
#    anything moving; the user scrolls on from there.
_NO_PIN_JS = """
<script>
const doc = window.parent.document, win = window.parent;
if (!win.__ahNoScrollIntoView) {
  win.__ahNoScrollIntoView = true;
  const siv = win.Element.prototype.scrollIntoView;
  win.Element.prototype.scrollIntoView = function (...a) {
    if (this.dataset && this.dataset.testid === "stChatInputTextArea") return;
    return siv.apply(this, a);
  };
  // Streamlit puts the cursor back in the question box after each answer; focusing it
  // would scroll the page to the bottom. Focus it without scrolling.
  const foc = win.HTMLElement.prototype.focus;
  win.HTMLElement.prototype.focus = function (opts) {
    if (this.dataset && this.dataset.testid === "stChatInputTextArea")
      return foc.call(this, Object.assign({}, opts, {preventScroll: true}));
    return foc.call(this, opts);
  };
}
const pin = () => {
  const box = doc.querySelector('[data-testid="stAppScrollToBottomContainer"]');
  if (!box) return setTimeout(pin, 100);
  if (box.__ahNoPin) return;
  box.__ahNoPin = true;
  const native = Object.getOwnPropertyDescriptor(win.Element.prototype, "scrollTop");
  Object.defineProperty(box, "scrollTop", {
    configurable: true,
    get() { return native.get.call(this); },
    set(v) { /* ignore Streamlit's auto-scroll; scrollTo() and the user still work */ }
  });
};
pin();
</script>
"""

_TO_QUESTION_JS = """
<script>
const doc = window.parent.document, win = window.parent;
const t0 = Date.now();
const go = () => {
  if (win.__ahScrolledTo === "%s") return;            // each question: once only
  const el = doc.getElementById("%s");
  const box = doc.querySelector('[data-testid="stAppScrollToBottomContainer"]');
  const turn = el && el.closest('[class*="st-key-turn_"]');
  if (!el || !box || !turn) { if (Date.now() - t0 < 3000) setTimeout(go, 30); return; }
  // Only the newest turn keeps the extra height, so earlier answers stay compact.
  doc.querySelectorAll('[class*="st-key-turn_"]').forEach(t => { if (t !== turn) t.style.minHeight = ""; });
  const bottom = doc.querySelector('[data-testid="stBottom"]');
  turn.style.minHeight = (box.clientHeight - (bottom ? bottom.offsetHeight : 120) - 8) + "px";
  const off = el.getBoundingClientRect().top - box.getBoundingClientRect().top - 12;
  win.__ahScrolledTo = "%s";
  box.scrollTo({top: box.scrollTop + off, behavior: "smooth"});
};
go();
</script>
"""


def _js(code: str, key: str) -> None:
    """Run a small script in the page (an invisible, zero-height frame)."""
    import streamlit.components.v1 as components
    with st.container(key=f"ahjs_{key}"):
        components.html(code, height=0)


def scroll_to(anchor: str) -> None:
    _js(_TO_QUESTION_JS.replace("%s", anchor), "scroll")


# --- pieces of an answer ---------------------------------------------------------

def stat_tile(spec: dict) -> None:
    st.markdown(
        f'<div class="ah-tile"><div class="t">{esc(spec["title"])}</div>'
        f'<div class="v">{spec["value"]:.1f}%</div>'
        f'<div class="d">{esc(spec.get("detail", ""))} · n = {spec["n"]:,}</div></div>',
        unsafe_allow_html=True)


def chart(spec: dict, key: str) -> None:
    if spec["type"] == "stat_tile":
        stat_tile(spec)
        return
    fig = FG.figure(spec)
    if fig is not None:
        # The title and n go above the chart as page text, so they wrap to any screen
        # width (Plotly can't wrap a title). Exports keep the title inside the image.
        top = 44 if spec["type"] in ("line_ci", "dumbbell") else 16    # room for the note
        fig.update_layout(title=None, margin={"t": top},
                          height=max(160, int(fig.layout.height or 360) - 84 + top))
        with st.container(key=f"chartbox_{key}"):
            st.markdown(f'<div class="ah-chart-title">{esc(spec["title"])}'
                        f'<span>n = {spec["n"]:,} answers</span></div>', unsafe_allow_html=True)
            # theme=None: draw exactly the shared chart theme (Streamlit's own chart theme
            # would override margins and fonts)
            st.plotly_chart(fig, use_container_width=True, key=key, theme=None,
                            config={"displayModeBar": False, "responsive": True})


def quotes(a: Answer) -> None:
    if a.quotes is None or a.quotes.empty:
        return
    st.markdown('<div class="ah-label">What graduates said</div>', unsafe_allow_html=True)
    for _, q in a.quotes.iterrows():
        who = group_of(q)
        same = (f" · same words in {int(q['n_same_text'])} answers"
                if int(q.get("n_same_text", 1) or 1) > 1 else "")
        st.markdown(
            f'<div class="ah-quote">{esc(q["text"])}<small>{int(q["survey_year"])}'
            f'{" · " + esc(who) if who else ""} · R{int(q["response_id"])}{same}</small></div>',
            unsafe_allow_html=True)


def data_note(lines: list[str]) -> None:
    if not lines:
        return
    # One flowing line (wraps only when it must), items separated by bullets.
    body = '<span class="sep">•</span>'.join(esc(x) for x in lines)
    st.markdown(f'<div class="ah-note"><b>Data note:</b> {body}</div>',
                unsafe_allow_html=True)


def actions(a: Answer, key: str) -> None:
    """Small, even buttons: Explore, PDF, Slides, Copy (+ Save once a file is made)."""
    exports = st.session_state.setdefault("exports", {})
    with st.container(key=f"act_{key}"):
        if a.explore and st.button("Explore", key=f"ex_{key}", type="primary",
                                   icon=":material/insights:",
                                   help="Open the dashboard with this answer's filters"):
            state.open_dashboard(a.explore)
            st.rerun()
        if f"pdf_{key}" in exports:
            st.download_button("Save PDF", exports[f"pdf_{key}"], file_name="ask-husky-answer.pdf",
                               mime="application/pdf", key=f"dpdf_{key}",
                               icon=":material/download:")
        elif st.button("PDF", key=f"pdf_{key}", icon=":material/picture_as_pdf:",
                       help="Make a PDF of this answer"):
            with st.spinner("Making the PDF…"):
                exports[f"pdf_{key}"] = EX.pdf(a)
            st.rerun()
        if f"ppt_{key}" in exports:
            st.download_button("Save slides", exports[f"ppt_{key}"],
                               file_name="ask-husky-answer.pptx", key=f"dppt_{key}",
                               icon=":material/download:",
                               mime="application/vnd.openxmlformats-officedocument."
                                    "presentationml.presentation")
        elif st.button("Slides", key=f"ppt_{key}", icon=":material/slideshow:",
                       help="Make a PowerPoint slide of this answer"):
            with st.spinner("Making the slides…"):
                exports[f"ppt_{key}"] = EX.pptx(a)
            st.rerun()
        with st.popover("Copy", icon=":material/content_copy:"):
            st.caption("Use the copy icon at the top right of the box.")
            st.code(EX.markdown(a), language="markdown", wrap_lines=True)


def pills(label: str, questions: list[str], key: str, previous) -> None:
    if not questions:
        return
    st.markdown(f'<div class="ah-label">{esc(label)}</div>', unsafe_allow_html=True)
    with st.container(key=f"pills_{key}"):
        for i, q in enumerate(questions):
            if st.button(q, key=f"{key}_{i}"):
                state.queue(q, previous=previous)
                st.rerun()


def render_answer(a: Answer, key: str) -> None:
    # Top row: "Husky" and the status badge, beside the avatar (see .ah-who in theme.py).
    badge = STATUS_TEXT.get(a.status)
    head = ('<div class="ah-who"><b>Husky</b>'
            + (f'<span class="ah-status">{a.badge} {badge}</span>' if badge else "") + "</div>")
    # 1. key insight
    tight = " tight" if a.status in (CANNOT, LIMITED, CLARIFY) else ""     # text follows, not a chart
    block = head + f'<div class="ah-insight{tight}">{insight_html(a.insight)}</div>'
    if a.status in (CANNOT, LIMITED):
        # One message, no labels: reason, what the data has, who could help (then the
        # questions). One block, so the spacing is even.
        has_quotes = a.quotes is not None and not a.quotes.empty
        parts = [a.why, a.data_has] + ([] if has_quotes else [a.who_to_ask])
        block += '<div class="ah-part">' + "".join(f"<p>{esc(v)}</p>" for v in parts if v) + "</div>"
        if a.who_to_ask and not has_quotes:
            block = block.replace(f"<p>{esc(a.who_to_ask)}</p>",
                                  f'<p class="ah-help">{esc(a.who_to_ask)}</p>')
        st.markdown(block, unsafe_allow_html=True)
        if a.notice:
            st.caption(f"🕒 {a.notice}")
        if has_quotes:
            quotes(a)
            if a.who_to_ask:
                st.markdown(f'<div class="ah-part"><p class="ah-help">{esc(a.who_to_ask)}</p></div>',
                            unsafe_allow_html=True)
        pills("Closest question I can answer", a.instead, f"in_{key}", None)
        return
    st.markdown(block, unsafe_allow_html=True)
    if a.notice:
        st.caption(f"🕒 {a.notice}")
    if a.status == CLARIFY:
        pills("Choose one", a.options, f"op_{key}", a.plan)
        return
    if a.why:
        st.markdown(f'<div class="ah-part"><p><b>Why only part:</b> {esc(a.why)}</p></div>',
                    unsafe_allow_html=True)
    # 2. evidence
    for i, c in enumerate(a.charts[:3]):
        chart(c, key=f"ch_{key}_{i}")
    quotes(a)
    # 3. data note
    data_note(a.note_lines)
    # 4. actions
    actions(a, key)
    # 5. follow-ups, below the complete answer
    pills("You could also ask", a.follow_ups, f"fu_{key}", a.plan)


# --- the screen --------------------------------------------------------------------

def welcome() -> None:
    with husky():
        st.markdown(
            '<div class="ah-welcome"><p><b>Hi, I\'m Husky!</b></p><p class="ah-sub">Explore students\' '
            "perspectives and discover insights with me.</p></div>",
            unsafe_allow_html=True)


def filters_line() -> None:
    p = st.session_state.prev_plan
    if not p or not (p.filters or p.years):
        return
    bits = [", ".join(map(FX._group_label, v)) if isinstance(v, list) else FX._group_label(v)
            for v in p.filters.values()]
    if p.years:
        bits.append(guard._years_text(p.years))
    with st.container(key="act_filterbar"):
        st.markdown(f'<span class="ah-filters">Follow-ups keep: <b>{esc(" · ".join(bits))}</b>'
                    "</span>", unsafe_allow_html=True)
        if st.button("Clear filters", key="clear_filters", icon=":material/close:"):
            state.clear_filters()
            st.rerun()


def _ask(question: str, previous) -> None:
    """Show the question and a thinking indicator, answer it, then redraw."""
    s = st.session_state
    prev = s.prev_plan if previous == "keep" else previous
    i = len(s.messages)
    anchor = f"ah-q{i}"
    with st.container(key=f"turn_{i}"):                # same key once the answer is in
        user_bubble(question, anchor=anchor)
        with husky():
            with st.spinner("Husky is thinking…"):
                scroll_to(anchor)                       # once, as the question appears
                a = state.bot().ask(question, previous=prev)
    s.messages += [{"role": "user", "text": question}, {"role": "assistant", "answer": a}]
    s.scroll_to = anchor          # again after the redraw, for answers quicker than the script
    if a.status not in (CANNOT, CLARIFY, LIMITED):
        s.prev_plan = a.plan


def screen() -> None:
    s = st.session_state
    _js(_NO_PIN_JS, "nopin")
    welcome()
    msgs = s.messages
    for i in range(0, len(msgs), 2):
        with st.container(key=f"turn_{i}"):            # fixed key: never rebuilt
            user_bubble(msgs[i]["text"], anchor=f"ah-q{i}")
            if i + 1 < len(msgs):
                with husky():
                    render_answer(msgs[i + 1]["answer"], key=str(i + 1))

    # Pinned to the bottom: suggestions (before the first question), filters, composer.
    with st._bottom:
        if not s.messages and not s.pending:
            with st.container(key="pills_start"):
                for i, q in enumerate(s.starters):
                    if st.button(q, key=f"st_{i}"):
                        state.queue(q, previous=None)
                        st.rerun()
        filters_line()
    if s.get("scroll_to"):         # no-op if it already ran while Husky was thinking
        scroll_to(s.pop("scroll_to"))
    typed = st.chat_input("Ask Husky a question about the survey…", key="composer")
    if typed:
        s.pending = {"q": typed, "previous": "keep"}
    if s.pending:
        p, s.pending = s.pending, None
        _ask(p["q"], p["previous"])
        st.rerun()
