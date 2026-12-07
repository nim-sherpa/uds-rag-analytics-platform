"""
One place for chart colours and styling, chosen by what the data MEANS.

The interface is Northeastern red and white; the charts deliberately are
not. Charts use data-visualisation palettes picked for reading (checked for
colour-vision deficiency with the dataviz palette validator, 2026-12-07):

  meaning                 palette
  ----------------------  -------------------------------------------------
  ranking (advantages)    neutral grey bars, ONE blue highlight (the top)
  ranking (concerns)      neutral grey bars, ONE amber highlight (the top)
  trend                   one deep-blue line, light-blue 95% band
  groups                  fixed categorical order per group VALUE (the same
                          college keeps its colour in every chart); more
                          than 4 groups -> neutral bars + one highlight
  sentiment               positive green, neutral grey, mixed violet,
                          negative amber (not red: red is the brand)
  stance                  yes blue, no amber, mixed violet, unclear grey
  answer length (ordinal) light -> dark blue ramp
  two years               earlier grey, later deep blue

Colour is never the only signal: values are written on the marks, legends
are always shown for 2+ series, and significance is also given in words and
line style. Used by figures.py, so chat, dashboard, PDF and PowerPoint match.
"""

from __future__ import annotations

# Text and surfaces
INK = "#1F2328"
INK_2 = "#5B6470"
GRID = "#ECEEF1"
SURFACE = "#FFFFFF"
FONT = "Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"

# Neutral base and highlights
BASE = "#C5CBD3"
HIGHLIGHT = "#1B64BE"          # deep blue: the main measure / the point being made
CONCERN = "#D9822B"            # amber: a negative-meaning highlight
EARLIER = "#9AA3AD"

# Categorical, fixed order (validated light-mode order; red is left out on purpose)
CATEGORICAL = ["#257DE0", "#F47230", "#00B894", "#F2A600", "#EE7FAC", "#008A17", "#6A4CE2"]

# Sequential blue (ordinal steps start at 250 so the lightest still shows on white)
SEQUENTIAL = ["#84B9F3", "#519CED", "#2370CD", "#1757AC", "#0E3D7E"]

SENTIMENT = {"positive": "#1F9E74", "neutral": "#A3A9B1", "mixed": "#7B6FD0",
             "negative": "#E8853A"}
STANCE = {"yes": "#257DE0", "no": "#E8853A", "mixed": "#7B6FD0", "unclear": "#A3A9B1"}
LENGTH = {"very short (3 words or fewer)": SEQUENTIAL[0], "moderate (4-10 words)": SEQUENTIAL[2],
          "detailed (11+ words)": SEQUENTIAL[4]}

BAND = "rgba(37,125,224,0.14)"
MAX_GROUP_COLOURS = 4

# A group value keeps its colour for the life of the app (all charts, exports).
_assigned: dict[tuple[str, str], str] = {}
KNOWN_ORDER = {"level_group": ["Undergraduate", "Graduate", "Law"],
               "gender": ["Female", "Male"]}


def group_colour(field: str, value) -> str:
    key = (field, str(value))
    if key not in _assigned:
        known = KNOWN_ORDER.get(field)
        if known and str(value) in known:
            _assigned[key] = CATEGORICAL[known.index(str(value)) % len(CATEGORICAL)]
        else:
            used = sum(1 for (f, _) in _assigned if f == field)
            _assigned[key] = CATEGORICAL[used % len(CATEGORICAL)]
    return _assigned[key]


def part_colours(meaning: str, parts: list[str]) -> dict[str, str]:
    """Colours for the parts of a composition (stance / sentiment / length)."""
    table = {"sentiment": SENTIMENT, "stance": STANCE, "length": LENGTH}.get(meaning)
    out = {}
    for i, p in enumerate(parts):
        out[p] = (table or {}).get(str(p), CATEGORICAL[i % len(CATEGORICAL)])
    return out


def part_order(meaning: str, parts: list[str]) -> list[str]:
    """Reading order: positive -> negative, yes -> no, short -> detailed."""
    pref = {"sentiment": ["positive", "neutral", "mixed", "negative"],
            "stance": ["yes", "mixed", "unclear", "no"],
            "length": list(LENGTH)}.get(meaning, [])
    return [p for p in pref if p in parts] + [p for p in parts if p not in pref]


def highlight_for(meaning: str) -> str:
    return CONCERN if meaning == "concern" else HIGHLIGHT


def text_on(colour: str) -> str:
    """Readable label colour on a filled mark."""
    c = colour.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#FFFFFF" if lum < 0.55 else INK


def layout(height: int) -> dict:
    """Shared Plotly layout: light, quiet axes, consistent type."""
    return {"height": height, "template": "simple_white",
            "font": {"family": FONT, "size": 12, "color": INK},
            "margin": {"l": 8, "r": 24, "t": 84, "b": 44}, "barcornerradius": 4,
            "paper_bgcolor": SURFACE, "plot_bgcolor": SURFACE, "showlegend": False,
            "hoverlabel": {"font_family": FONT, "bgcolor": SURFACE, "bordercolor": GRID}}


def value_axis(**kw) -> dict:
    return {"showgrid": True, "gridcolor": GRID, "zeroline": False, "ticksuffix": "%",
            "linecolor": GRID, "tickfont": {"color": INK_2}, "title_font": {"color": INK_2},
            **kw}


def category_axis(**kw) -> dict:
    return {"showgrid": False, "linecolor": GRID, "ticks": "", "tickfont": {"color": INK},
            **kw}
