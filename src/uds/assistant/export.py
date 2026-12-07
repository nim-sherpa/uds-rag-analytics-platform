"""
Export an answer (from the chat or the dashboard) as a PDF report or a
PowerPoint deck. Built on this computer from the Answer object; nothing is
uploaded, and nothing is recomputed or reworded: the insight, figures,
charts (figures.py, the same as the app), quotes and data note are used
exactly as the app shows them.

Layout (both formats): white page, Northeastern red only for the small
"Ask Husky" label, section headings and the quote accent line; charcoal
text; each quote in its own light-grey card with "year · group · ID"
underneath.

  PDF   ONE page: insight -> charts -> quote cards -> data note, with a
        footer. To fit, quote text steps down from 10.5 to 8 pt and charts
        get shorter; anything still too tall is scaled down as a whole.
  PPT   ONE slide for the answer: insight as the title, chart on the left,
        every quote card on the right (or two columns with no chart), data
        note at the bottom. To fit, quote text steps down from 12 to 8 pt and
        the chart gets narrower. Only if they still don't fit is the answer
        split: the chart alone on slide 1 and ALL the quotes together on
        slide 2 (without a chart: half and half), so a slide never carries a
        lone quote. Extra charts get a slide each.
"""

from __future__ import annotations

import io
import math
from datetime import date

from . import figures as FG
from .answer import Answer, group_of

RED = "#C8102E"
INK = "#1F2328"
INK_2 = "#5B6470"
CARD = "#F3F4F6"
LINE = "#E3E6EA"
ORG = "Northeastern University · Office of the Provost · UDS graduate survey"


# --- shared content ------------------------------------------------------------------

def quote_items(a: Answer) -> list[tuple[str, str]]:
    """(quote text, 'year · group · R-id') for each quote, unchanged."""
    out = []
    if a.quotes is None or a.quotes.empty:
        return out
    for _, q in a.quotes.iterrows():
        bits = [str(int(q["survey_year"]))]
        who = group_of(q)
        if who:
            bits.append(who)
        bits.append(f"R{int(q['response_id'])}")
        if int(q.get("n_same_text", 1) or 1) > 1:
            bits.append(f"same words in {int(q['n_same_text'])} answers")
        out.append((str(q["text"]), " · ".join(bits)))
    return out


def chart_images(a: Answer) -> list[tuple[bytes, float]]:
    """(PNG bytes, height / width) for each chart, as drawn in the app."""
    from PIL import Image
    out = []
    for c in a.charts[:3]:
        try:
            img = FG.png(c, width=1000, scale=2)
        except Exception:          # chart renderer unavailable: export without the chart
            continue
        w, h = Image.open(io.BytesIO(img)).size
        out.append((img, h / w))
    return out


# --- PDF ------------------------------------------------------------------------------

def pdf(a: Answer) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import (HRFlowable, Image, KeepInFrame, Paragraph,
                                    SimpleDocTemplate, Spacer, Table, TableStyle)

    c = colors.HexColor
    buf = io.BytesIO()
    margin = 0.85 * inch
    doc = SimpleDocTemplate(buf, pagesize=letter, leftMargin=margin, rightMargin=margin,
                            topMargin=0.75 * inch, bottomMargin=0.8 * inch,
                            title="Ask Husky answer", author="Ask Husky")
    width = letter[0] - 2 * margin

    def style(name, **kw):
        base = dict(fontName="Helvetica", fontSize=10.5, leading=15, textColor=c(INK),
                    alignment=TA_LEFT)
        return ParagraphStyle(name, **(base | kw))

    label = style("label", fontName="Helvetica-Bold", fontSize=8.5, leading=11,
                  textColor=c(RED))
    question = style("q", fontSize=10, leading=14, textColor=c(INK_2))
    insight = style("ins", fontName="Helvetica-Bold", fontSize=13.5, leading=18.5)
    body = style("body")
    head = style("head", fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=c(RED),
                 spaceBefore=4)
    note = style("note", fontSize=8.5, leading=12.5, textColor=c(INK_2))
    note_h = style("noteh", fontName="Helvetica-Bold", fontSize=8.5, leading=12, textColor=c(INK))

    def esc(s):
        return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    imgs = chart_images(a)
    quotes = quote_items(a)
    frame_w, frame_h = doc.width - 12, doc.height - 12        # the frame's 6 pt padding

    def build(qpt: float, chart_max: float) -> list:
        qtext = style("qt", fontSize=qpt, leading=qpt * 1.4)
        qmeta = style("qm", fontSize=max(7, qpt - 2), leading=max(7, qpt - 2) * 1.3,
                      textColor=c(INK_2))
        pad = 9 if qpt >= 10 else 6
        story = [Paragraph("ASK HUSKY", label), Spacer(1, 4),
                 Paragraph(f"Question: {esc(a.question)}", question), Spacer(1, 8),
                 Paragraph(esc(a.insight), insight), Spacer(1, 6)]
        if a.notice:
            story += [Paragraph(esc(a.notice), note), Spacer(1, 4)]
        if a.why:
            story += [Paragraph(f"<b>Why only part:</b> {esc(a.why)}", body), Spacer(1, 4)]
        story.append(HRFlowable(width="100%", thickness=0.6, color=c(LINE), spaceBefore=6,
                                spaceAfter=10))
        for img, ratio in imgs:
            w = frame_w
            h = w * ratio
            if h > chart_max:
                h = chart_max
                w = h / ratio
            story += [Image(io.BytesIO(img), width=w, height=h), Spacer(1, 10)]
        if quotes:
            story += [Paragraph("WHAT GRADUATES SAID", head), Spacer(1, 6)]
            for text, meta in quotes:
                bar = 2.5
                card = Table([["", Paragraph(f"“{esc(text)}”", qtext)],
                              ["", Paragraph(esc(meta), qmeta)]],
                             colWidths=[bar, frame_w - bar])
                card.setStyle(TableStyle([
                    ("BACKGROUND", (0, 0), (0, -1), c(RED)),    # accent bar, inside the card
                    ("BACKGROUND", (1, 0), (1, -1), c(CARD)),
                    ("LEFTPADDING", (0, 0), (0, -1), 0), ("RIGHTPADDING", (0, 0), (0, -1), 0),
                    ("LEFTPADDING", (1, 0), (1, -1), 12), ("RIGHTPADDING", (1, 0), (1, -1), 12),
                    ("TOPPADDING", (0, 0), (-1, 0), pad), ("BOTTOMPADDING", (0, 0), (-1, 0), 2),
                    ("TOPPADDING", (0, 1), (-1, 1), 2), ("BOTTOMPADDING", (0, 1), (-1, 1), pad)]))
                story += [card, Spacer(1, 6 if qpt < 10 else 8)]
        if a.note_lines:
            story += [HRFlowable(width="100%", thickness=0.6, color=c(LINE), spaceBefore=8,
                                 spaceAfter=6), Paragraph("Data note", note_h),
                      Paragraph(esc(note_text(a.note_lines)), note)]
        return story

    def height(story: list) -> float:
        return sum(f.wrap(frame_w, frame_h)[1] + f.getSpaceBefore() + f.getSpaceAfter()
                   for f in story)

    sizes = [(q, h * inch) for h in (4.6, 3.8, 3.2, 2.6, 2.1)
             for q in (10.5, 10, 9.5, 9, 8.5, 8)]
    story = next((st for st in (build(q, h) for q, h in sizes) if height(st) <= frame_h),
                 None) or build(*sizes[-1])
    # Whatever is left over is scaled down as a whole: the answer is always one page.
    story = [KeepInFrame(frame_w, frame_h, story, mode="shrink")]

    today = f"{date.today():%B %d, %Y}".replace(" 0", " ")

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setStrokeColor(c(LINE))
        canvas.setLineWidth(0.6)
        canvas.line(margin, 0.6 * inch, letter[0] - margin, 0.6 * inch)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(c(INK_2))
        canvas.drawString(margin, 0.42 * inch, f"Ask Husky · {ORG} · {today}")
        canvas.drawRightString(letter[0] - margin, 0.42 * inch, f"Page {doc_.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()


# --- PowerPoint -------------------------------------------------------------------------

SLIDE_W, SLIDE_H = 13.333, 7.5


SEP = "  •  "


def note_text(lines: list[str]) -> str:
    """The data note as one flowing line, items separated by bullets."""
    return SEP.join(x.strip() for x in lines if x and x.strip())


def _lines(text: str, width_in: float, pt: float) -> int:
    """Rough wrapped line count for Helvetica-like text at `pt` in a box `width_in` wide."""
    chars = max(10, int(width_in * 72 / (pt * 0.52)))     # a little cautious: never overflow
    return sum(max(1, math.ceil(len(p) / chars)) for p in text.split("\n"))


QUOTE_PT = (12, 11, 10.5, 10, 9.5, 9, 8.5, 8)     # quote text sizes tried, largest first
GAP = 0.14                                         # between quote cards, inches


def _meta_pt(pt: float) -> float:
    return max(7.5, pt - 2.5)


def _card_height(text: str, width_in: float, pt: float = 12) -> float:
    lead = pt * 1.25 / 72
    meta = _meta_pt(pt) * 1.3 / 72 + 4 / 72                      # meta line + space before it
    return 0.24 + _lines(text, width_in - 0.4, pt) * lead + meta   # padding top and bottom


def _column_height(items, width_in: float, pt: float) -> float:
    if not items:
        return 0.0
    return sum(_card_height(q[0], width_in, pt) for q in items) + GAP * (len(items) - 1)


def _grid_height(items, pt: float, col_w: float = 5.9) -> float:
    rows = [items[i:i + 2] for i in range(0, len(items), 2)]
    if not rows:
        return 0.0
    return sum(max(_card_height(q[0], col_w, pt) for q in r) for r in rows) + GAP * (len(rows) - 1)


def pptx(a: Answer) -> bytes:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
    from pptx.util import Inches, Pt

    def rgb(h):
        return RGBColor.from_string(h.lstrip("#"))

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(SLIDE_W), Inches(SLIDE_H)
    blank = prs.slide_layouts[6]
    today = f"{date.today():%B %d, %Y}".replace(" 0", " ")
    pages = []

    def text_box(slide, x, y, w, h, runs, *, anchor=MSO_ANCHOR.TOP, space_after=0, shrink=False):
        """runs: list of paragraphs, each (text, size, bold, colour)."""
        tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        tf.margin_left = tf.margin_right = Inches(0)
        tf.margin_top = tf.margin_bottom = Inches(0)
        if shrink:                        # safety net: PowerPoint shrinks text that overflows
            tf.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        for i, (t, size, bold, colour) in enumerate(runs):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            r = p.add_run()
            r.text = t
            r.font.size, r.font.bold, r.font.name = Pt(size), bold, "Helvetica"
            r.font.color.rgb = rgb(colour)
            p.space_after = Pt(space_after)
        return tb

    def chrome(slide, heading: str, sub: str | None = None):
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, Inches(0.09))
        bar.fill.solid()
        bar.fill.fore_color.rgb = rgb(RED)
        bar.line.fill.background()
        text_box(slide, 0.6, 0.32, 8, 0.25, [("ASK HUSKY", 10, True, RED)])
        y = 0.62
        if sub:
            text_box(slide, 0.6, 0.6, 12.1, 0.3, [(sub, 11, False, INK_2)])
            y = 0.95
        size = 22 if len(heading) <= 110 else 19 if len(heading) <= 190 else 16
        h = _lines(heading, 12.1, size * 1.05) * size * 1.2 / 72
        text_box(slide, 0.6, y, 12.1, h, [(heading, size, True, INK)])
        line = slide.shapes.add_connector(1, Inches(0.6), Inches(7.0), Inches(12.73), Inches(7.0))
        line.line.color.rgb = rgb(LINE)
        line.line.width = Pt(0.75)
        text_box(slide, 0.6, 7.08, 10, 0.25, [(f"{ORG} · {today}", 9, False, INK_2)])
        pages.append(slide)
        return y + h

    def card(slide, x, y, w, text, meta, pt=12):
        h = _card_height(text, w, pt)
        box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y),
                                     Inches(w), Inches(h))
        box.adjustments[0] = 0.06
        box.fill.solid()
        box.fill.fore_color.rgb = rgb(CARD)
        box.line.fill.background()
        box.shadow.inherit = False
        accent = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y + 0.08),
                                        Inches(0.05), Inches(h - 0.16))
        accent.fill.solid()
        accent.fill.fore_color.rgb = rgb(RED)
        accent.line.fill.background()
        text_box(slide, x + 0.22, y + 0.12, w - 0.4, h - 0.2,
                 [(f"“{text}”", pt, False, INK), (meta, _meta_pt(pt), False, INK_2)],
                 space_after=4, shrink=True)
        return h

    def place(slide, items, x, y, w, bottom, pt=12):
        """Stack cards from y down to `bottom`; return the ones that didn't fit."""
        left = list(items)
        while left:
            h = _card_height(left[0][0], w, pt)
            if y + h > bottom:
                break
            card(slide, x, y, w, *left[0], pt=pt)
            y += h + GAP
            left.pop(0)
        return left

    def grid(slide, items, y, bottom, pt=12):
        """Two balanced columns, filled row by row; return the quotes that didn't fit."""
        left = list(items)
        while left:
            row = left[:2]
            h = max(_card_height(q[0], 5.9, pt) for q in row)
            if y + h > bottom:
                break
            for i, q in enumerate(row):
                card(slide, 0.6 + i * 6.25, y, 5.9, *q, pt=pt)
            left, y = left[len(row):], y + h + GAP
        return left

    quotes = quote_items(a)
    imgs = chart_images(a)
    note = note_text(a.note_lines or [])
    note_h = (_lines(note, 12.1, 9) * 9 * 1.3 / 72 + 0.27) if note else 0
    note_top = 6.88 - note_h

    # Slide 1: the answer
    s = prs.slides.add_slide(blank)
    sub = None if a.question.strip() == a.insight.strip() else f"Question: {a.question}"
    top = chrome(s, a.insight, sub) + 0.25
    if a.notice or a.why:
        msg = a.notice or f"Why only part: {a.why}"
        mh = _lines(msg, 12.1, 11) * 11 * 1.25 / 72
        text_box(s, 0.6, top - 0.08, 12.1, mh, [(msg, 11, False, INK_2)])
        top += mh + 0.12
    content_bottom = note_top - 0.12
    qy = top + 0.35
    if imgs:
        img, ratio = imgs[0]
        best = None
        if quotes:
            # Widest chart and largest quote text that still fit every quote beside it.
            for cw_max in (7.3, 6.6, 5.9, 5.2, 4.6):
                cw = min(cw_max, (content_bottom - top) / ratio)
                qx = 0.6 + cw + 0.35
                qw = 12.73 - qx
                pt = next((p for p in QUOTE_PT
                           if qy + _column_height(quotes, qw, p) <= content_bottom), None)
                if pt is not None:
                    best = (cw, qx, qw, pt)
                    break
        if best:
            cw, qx, qw, pt = best
        else:
            # No quotes, or they can't fit beside the chart even at the smallest size: the
            # chart takes the whole slide and ALL the quotes go together on the next one.
            cw = min(12.1, (content_bottom - top) / ratio)
        s.shapes.add_picture(io.BytesIO(img), Inches(0.6 if best else (SLIDE_W - cw) / 2),
                             Inches(top), width=Inches(cw), height=Inches(cw * ratio))
        if best:
            text_box(s, qx, top, qw, 0.3, [("WHAT GRADUATES SAID", 10, True, RED)])
            quotes = place(s, quotes, qx, qy, qw, content_bottom, pt)
    elif quotes:
        pt = next((p for p in QUOTE_PT if qy + _grid_height(quotes, p) <= content_bottom),
                  None)
        if pt is None:
            # Too long for one slide even at the smallest size: half here, half on the next,
            # so neither slide carries a lone quote.
            pt, keep = QUOTE_PT[-1], math.ceil(len(quotes) / 2)
            rest, quotes = quotes[keep:], quotes[:keep]
        else:
            rest = []
        text_box(s, 0.6, top, 6, 0.3, [("WHAT GRADUATES SAID", 10, True, RED)])
        quotes = grid(s, quotes, qy, content_bottom, pt) + rest
    if note:
        text_box(s, 0.6, note_top, 12.1, note_h,
                 [("Data note", 9.5, True, INK), (note, 9, False, INK_2)], space_after=2)

    # Continuation slides: only for quotes that couldn't fit even at the smallest size
    while quotes:
        s = prs.slides.add_slide(blank)
        y0 = chrome(s, "What graduates said" if len(pages) == 1 and imgs
                    else "What graduates said (continued)") + 0.3
        before = len(quotes)
        pt = next((p for p in QUOTE_PT if y0 + _grid_height(quotes, p) <= 6.8), QUOTE_PT[-1])
        quotes = grid(s, quotes, y0, 6.8, pt)
        if len(quotes) == before:          # a single very long quote: give it the full width
            card(s, 0.6, y0, 12.1, *quotes.pop(0), pt=pt)

    # Extra charts, one slide each
    for img, ratio in imgs[1:]:
        s = prs.slides.add_slide(blank)
        y0 = chrome(s, "Supporting chart") + 0.3
        ch = min(12.1 * ratio, 6.8 - y0)
        cw = ch / ratio
        s.shapes.add_picture(io.BytesIO(img), Inches((SLIDE_W - cw) / 2), Inches(y0),
                             width=Inches(cw), height=Inches(ch))

    for i, sl in enumerate(pages, 1):
        text_box(sl, 11.7, 7.08, 1.03, 0.25, [(f"{i} / {len(pages)}", 9, False, INK_2)])
        sl.shapes[-1].text_frame.paragraphs[0].alignment = PP_ALIGN.RIGHT
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def markdown(a: Answer) -> str:
    """Plain text for Copy."""
    return a.to_markdown()
