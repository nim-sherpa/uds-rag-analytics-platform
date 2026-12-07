"""
Draw chart specifications (charts.py) as Plotly figures. Colours and styling
come from chart_theme.py (chosen by what the data means), so the chat, the
dashboard and the PDF / PowerPoint exports all look the same.

Every chart: the finding as title, n underneath, a % axis, values written on
the marks (readable without colour), a legend when there are 2+ series, no
3D, no dual axes, no pies.

Type comes from the spec, which code chose from the result's shape:
  bar_ranked   sorted horizontal bar (neutral bars, one highlight)
  line_ci      line with 95% band; significance said in words; excluded
               years shaded and never joined across
  bar_grouped  one bar per group; hidden groups listed as "too few responses"
  stacked_100  100% stacked bar
  dumbbell     two years, joined by a line
  stat_tile    one number with its base (drawn by the app; stat_figure for exports)
"""

from __future__ import annotations

import textwrap

import plotly.graph_objects as go

from . import chart_theme as T

TOO_FEW = "too few responses"


def _title(spec: dict) -> dict:
    t = "<br>".join(textwrap.wrap(spec["title"], 58))
    sub = f"n = {spec['n']:,} answers"
    return {"text": f"<b>{t}</b><br><span style='font-size:12px;color:{T.INK_2}'>{sub}</span>",
            # Left edge of the whole chart (not of the plot area, which starts after
            # the category labels), so the title lines up with the text above it.
            "x": 0, "xanchor": "left", "xref": "container", "y": 1, "yref": "container",
            "yanchor": "top", "pad": {"t": 12, "l": 10},
            "font": {"size": 15, "color": T.INK, "family": T.FONT}}


def _finish(fig: go.Figure, spec: dict, height: int) -> go.Figure:
    fig.update_layout(**T.layout(height), title=_title(spec))
    return fig


def _short(s, n=38) -> str:
    s = str(s)
    return s if len(s) <= n else s[: n - 1] + "…"


def _note(fig: go.Figure, text: str, strong: bool) -> None:
    """Significance in words, top right (not colour alone)."""
    fig.add_annotation(xref="paper", yref="paper", x=1, y=1.03, showarrow=False,
                       xanchor="right", yanchor="bottom", text=text,
                       font={"size": 11, "color": T.INK if strong else T.INK_2})


def bar_ranked(spec: dict) -> go.Figure:
    rows = sorted(spec["data"], key=lambda r: r["pct"])          # largest on top
    top = max(r["pct"] for r in rows)
    hl = T.highlight_for(spec.get("meaning", ""))
    colors = [hl if r["pct"] == top else T.BASE for r in rows]
    fig = go.Figure(go.Bar(
        x=[r["pct"] for r in rows], y=[_short(r[spec["y"]]) for r in rows], orientation="h",
        marker={"color": colors, "line": {"width": 0}}, width=0.62,
        text=[f"{r['pct']:.1f}%" for r in rows], textposition="outside", cliponaxis=False,
        textfont={"color": T.INK},
        customdata=[[r.get("n", 0), r.get("base", 0)] for r in rows],
        hovertemplate="%{y}: %{x:.1f}% (%{customdata[0]:,} of %{customdata[1]:,})<extra></extra>"))
    fig.update_xaxes(**T.value_axis(title="% of answers", rangemode="tozero",
                                    range=[0, top * 1.2 + 1]))
    fig.update_yaxes(**T.category_axis())
    return _finish(fig, spec, max(300, 30 * len(rows) + 120))


def line_ci(spec: dict) -> go.Figure:
    rows = sorted(spec["data"], key=lambda r: r["survey_year"])
    gaps = set(spec.get("gaps") or [])
    # Break the line wherever a year is missing, so excluded years are never joined across.
    xs, ys, lo, hi = [], [], [], []
    prev = None
    for r in rows:
        y = int(r["survey_year"])
        if prev is not None and y != prev + 1:
            xs.append(None), ys.append(None), lo.append(None), hi.append(None)
        xs.append(y), ys.append(r["pct"]), lo.append(r.get("ci_low")), hi.append(r.get("ci_high"))
        prev = y
    fig = go.Figure()
    run_x, run_lo, run_hi = [], [], []
    for x, a, b in zip(xs + [None], lo + [None], hi + [None]):
        if x is None:
            if run_x:
                fig.add_trace(go.Scatter(
                    x=run_x + run_x[::-1], y=run_hi + run_lo[::-1], fill="toself",
                    fillcolor=T.BAND, line={"width": 0}, hoverinfo="skip", name="95% range"))
            run_x, run_lo, run_hi = [], [], []
        else:
            run_x.append(x), run_lo.append(a), run_hi.append(b)
    vals = [v for v in ys if v is not None]
    # Direct labels only where they help: first, last, highest, lowest.
    keep = {vals[0], vals[-1], max(vals), min(vals)}
    fig.add_trace(go.Scatter(
        x=xs, y=ys, mode="lines+markers+text", line={"color": T.HIGHLIGHT, "width": 2.5},
        marker={"size": 8, "color": T.HIGHLIGHT, "line": {"width": 2, "color": T.SURFACE}},
        connectgaps=False,
        text=[f"{v:.1f}%" if v is not None and v in keep else "" for v in ys],
        textposition="top center", textfont={"color": T.INK, "size": 11},
        hovertemplate="%{x}: %{y:.1f}%<extra></extra>", name="share"))
    for g in sorted(gaps):
        fig.add_vrect(x0=g - 0.5, x1=g + 0.5, fillcolor=T.GRID, opacity=0.8, line_width=0,
                      annotation_text="not included", annotation_position="bottom",
                      annotation_font={"size": 10, "color": T.INK_2})
    if spec.get("significant"):
        up = spec.get("direction") == "up"
        _note(fig, ("▲ Significant upward trend" if up else "▼ Significant downward trend"), True)
    else:
        _note(fig, "No significant trend", False)
    top = max((h for h in hi if h is not None), default=max(vals))
    fig.update_yaxes(**T.value_axis(title="% of answers", rangemode="tozero",
                                    range=[0, top * 1.18 + 1]))
    fig.update_xaxes(**T.category_axis(title="Survey year", dtick=1, tickformat="d"))
    return _finish(fig, spec, 360)


def bar_grouped(spec: dict) -> go.Figure:
    by, series, hl = spec["y"], spec.get("series"), spec.get("highlight")
    rows = [r for r in spec["data"] if not series or r.get(series) == hl]
    rows = sorted(rows, key=lambda r: r["pct"])
    top = max((r["pct"] for r in rows), default=0)
    if len(rows) <= T.MAX_GROUP_COLOURS:          # few groups: each keeps its own colour
        colors = [T.group_colour(by, r[by]) for r in rows]
    else:                                         # many groups: neutral + one highlight
        colors = [T.highlight_for(spec.get("meaning", "")) if r["pct"] == top else T.BASE
                  for r in rows]
    names = [_short(r[by], 34) for r in rows]
    values = [r["pct"] for r in rows]
    text = [f"{r['pct']:.1f}%  (n={r['base']:,})" for r in rows]
    for g in spec.get("suppressed") or []:        # hidden groups stay listed, with no bar
        names.insert(0, _short(g, 34)), values.insert(0, 0), colors.insert(0, T.SURFACE)
        text.insert(0, TOO_FEW)
    fig = go.Figure(go.Bar(
        x=values, y=names, orientation="h", marker={"color": colors, "line": {"width": 0}},
        width=0.62, text=text, textposition="outside", cliponaxis=False,
        textfont={"size": 11, "color": T.INK}, hovertemplate="%{y}: %{text}<extra></extra>"))
    measure = {"yes": "saying there is an advantage", "positive": "positive"}.get(str(hl), "")
    fig.update_xaxes(**T.value_axis(title="% of answers" + (f" {measure}" if measure else ""),
                                    rangemode="tozero", range=[0, top * 1.4 + 1]))
    fig.update_yaxes(**T.category_axis())
    return _finish(fig, spec, max(300, 32 * len(names) + 120))


def stacked_100(spec: dict) -> go.Figure:
    part, bar = spec["part"], spec.get("bar")
    meaning = spec.get("meaning") or part
    rows = spec["data"]
    parts = T.part_order(meaning, list(dict.fromkeys(r[part] for r in rows)))
    colours = T.part_colours(meaning, parts)
    bars = list(dict.fromkeys(r[bar] for r in rows)) if bar else ["All answers"]
    fig = go.Figure()
    for p in parts:
        vals = []
        for b in bars:
            m = next((r for r in rows if r[part] == p and (not bar or r[bar] == b)), None)
            vals.append(m["pct"] if m else 0)
        fig.add_trace(go.Bar(
            x=vals, y=[_short(b) for b in bars], orientation="h", name=str(p).capitalize(),
            marker={"color": colours[p], "line": {"width": 2, "color": T.SURFACE}},
            text=[f"{v:.0f}%" if v >= 7 else "" for v in vals], textposition="inside",
            insidetextanchor="middle", textfont={"color": T.text_on(colours[p]), "size": 12},
            hovertemplate=f"{str(p).capitalize()}: %{{x:.1f}}%<extra></extra>"))
    fig.update_xaxes(**T.value_axis(title=None, range=[0, 100], showgrid=False))
    fig.update_yaxes(**T.category_axis())
    _finish(fig, spec, max(230, 52 * len(bars) + 150))
    fig.update_layout(barmode="stack", showlegend=True, bargap=0.35,
                      legend={"orientation": "h", "y": -0.38, "yanchor": "top", "x": 0,
                              "traceorder": "normal",
                              "font": {"color": T.INK}})
    return fig


def dumbbell(spec: dict) -> go.Figure:
    rows = sorted(spec["data"], key=lambda r: r["survey_year"])
    a, b = rows[0], rows[-1]
    sig = bool(spec.get("significant"))
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=[a["pct"], b["pct"]], y=["", ""], mode="lines", hoverinfo="skip",
                             line={"color": T.BASE, "width": 4, "dash": "solid" if sig else "dot"}))
    fig.add_trace(go.Scatter(
        x=[a["pct"], b["pct"]], y=["", ""], mode="markers+text",
        marker={"size": 16, "color": [T.EARLIER, T.HIGHLIGHT],
                "line": {"width": 2, "color": T.SURFACE}},
        text=[f"{a['survey_year']}: {a['pct']:.1f}%", f"{b['survey_year']}: {b['pct']:.1f}%"],
        textposition=["bottom center", "top center"], textfont={"color": T.INK},
        hovertemplate="%{text}<extra></extra>"))
    lo, hi = min(a["pct"], b["pct"]), max(a["pct"], b["pct"])
    fig.update_xaxes(**T.value_axis(title="% of answers", range=[max(0, lo - 10), hi + 10]))
    fig.update_yaxes(visible=False)
    _note(fig, "Significant change" if sig else "About the same (not significant)", sig)
    return _finish(fig, spec, 240)


DRAW = {"bar_ranked": bar_ranked, "line_ci": line_ci, "bar_grouped": bar_grouped,
        "stacked_100": stacked_100, "dumbbell": dumbbell}


def figure(spec: dict) -> go.Figure | None:
    """A Plotly figure for the spec, or None for a stat tile (drawn as a tile)."""
    fn = DRAW.get(spec.get("type"))
    return fn(spec) if fn else None


def stat_figure(spec: dict) -> go.Figure:
    """A stat tile as a figure (for exports)."""
    fig = go.Figure()
    fig.add_annotation(x=0.5, y=0.58, xref="paper", yref="paper", showarrow=False,
                       text=f"<b>{spec.get('value', 0):.1f}%</b>",
                       font={"size": 54, "color": T.HIGHLIGHT})
    fig.add_annotation(x=0.5, y=0.2, xref="paper", yref="paper", showarrow=False,
                       text=spec.get("detail", ""), font={"size": 14, "color": T.INK_2})
    fig.update_xaxes(visible=False), fig.update_yaxes(visible=False)
    return _finish(fig, spec, 260)


def png(spec: dict, width: int = 900, scale: float = 2.0) -> bytes:
    """The chart as PNG bytes (exports) — the same figure the app shows."""
    fig = figure(spec) or stat_figure(spec)
    return fig.to_image(format="png", width=width, height=int(fig.layout.height or 360),
                        scale=scale)
