"""
Interface branding: Northeastern red #C8102E, white, charcoal text, light
grey for assistant messages and dividers. (Charts use their own palettes,
see assistant/chart_theme.py.)

Assets: the approved files go in assets/branding/ (paths in
config/app.yaml). Missing files get a clean placeholder:
  logo.png   Northeastern logo      -> not shown until added
  husky.png  Husky mascot (square)  -> a neutral red circle with a paw print
"""

from __future__ import annotations

import base64
import io
from functools import lru_cache
from pathlib import Path

from .. import config
from ..assistant.answer import app_settings

RED, RED_DARK, WHITE = "#C8102E", "#A50D26", "#FFFFFF"
INK, INK_2, GREY_BG, LINE = "#1F2328", "#5B6470", "#F3F4F6", "#E3E6EA"
CHAT_WIDTH, DASH_WIDTH = 860, 1120


def _asset(key: str) -> Path | None:
    rel = (app_settings().get("branding") or {}).get(key)
    if not rel:
        return None
    p = config.resolve(rel)
    return p if p.exists() else None


def missing_assets() -> list[str]:
    b = app_settings().get("branding") or {}
    return [b[k] for k in ("logo", "mascot") if b.get(k) and _asset(k) is None]


@lru_cache(maxsize=1)
def mascot():
    """The Husky avatar: the approved file, else a placeholder (PIL image)."""
    from PIL import Image, ImageDraw
    p = _asset("mascot")
    if p:
        return Image.open(p).convert("RGBA")
    s = 256
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((0, 0, s - 1, s - 1), fill=RED)
    w = (255, 255, 255, 255)
    d.ellipse((78, 118, 178, 206), fill=w)                       # pad
    for x, y in ((60, 76), (104, 52), (152, 52), (196, 76)):     # toes
        d.ellipse((x - 20, y - 22, x + 20, y + 22), fill=w)
    return im


def _b64(im) -> str:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def header_html() -> str:
    logo = _asset("logo")
    logo_img = ""
    if logo:
        mime = "image/svg+xml" if logo.suffix == ".svg" else f"image/{logo.suffix.lstrip('.')}"
        logo_img = (f'<img class="ah-logo" alt="Northeastern University" '
                    f'src="data:{mime};base64,{base64.b64encode(logo.read_bytes()).decode()}">'
                    '<span class="ah-sep"></span>')
    return (f'<div class="ah-header">{logo_img}'
            f'<img class="ah-mascot" alt="Husky" src="data:image/png;base64,{_b64(mascot())}">'
            '<div><div class="ah-name">Ask Husky</div>'
            '<div class="ah-tag">Graduate survey insights · Office of the Provost</div></div>'
            '</div>')


def demo_banner_html() -> str:
    """Shown on every screen when the database is synthetic."""
    return ('<div class="ah-demo"><b>Demo.</b> Every answer, quote and figure here is made up. '
            'These are not real survey results.</div>')


def css(page: str) -> str:
    width = DASH_WIDTH if page == "dashboard" else CHAT_WIDTH
    return f"""
<style>
  /* Streamlit's own toolbar sits fixed over the top ~60px and clipped our header:
     remove it (and its decoration bar) instead of padding around it. */
  header[data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"],
  #MainMenu, footer {{ display: none !important; }}
  [data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"] {{ display: none; }}

  html, body, [data-testid="stApp"] {{ background: {WHITE}; color: {INK}; }}
  .stMainBlockContainer, .block-container {{
      max-width: {width}px; padding-top: 1.25rem; padding-bottom: 2rem; }}
  [data-testid="stBottomBlockContainer"] {{ max-width: {width}px; padding-top: .5rem;
      padding-bottom: 1.1rem; }}
  [data-testid="stBottom"] > div {{ background: {WHITE}; }}

  /* Header */
  .ah-header {{ display:flex; align-items:center; gap:12px; padding:4px 0 14px 0;
               border-bottom:1px solid {LINE}; margin-bottom:18px; }}
  .ah-logo {{ height:34px; width:auto; }}
  .ah-sep {{ width:1px; height:30px; background:{LINE}; }}
  .ah-mascot {{ width:38px; height:38px; border-radius:50%; object-fit:cover; }}
  .ah-name {{ font-size:1.35rem; font-weight:700; letter-spacing:-.2px; color:{INK};
             line-height:1.15; }}
  .ah-name::after {{ content:""; display:inline-block; width:6px; height:6px;
                    border-radius:50%; background:{RED}; margin-left:5px;
                    vertical-align:middle; }}
  .ah-tag {{ font-size:.78rem; color:{INK_2}; }}

  .ah-demo {{ background:#FFF6E0; border:1px solid #F0D48A; border-radius:10px;
             padding:8px 14px; margin:0 0 12px 0; font-size:.85rem; color:{INK}; }}

  /* Messages: user on the right in red, Husky on the left in light grey */
  .ah-user {{ display:flex; justify-content:flex-end; margin:14px 0 6px 0; }}
  .ah-user > div {{ background:{RED}; color:{WHITE}; padding:9px 15px; max-width:75%;
                   border-radius:18px 18px 4px 18px; font-size:.95rem; line-height:1.45;
                   overflow-wrap:anywhere; }}
  [data-testid="stChatMessage"] {{ background:{GREY_BG}; border-radius:4px 18px 18px 18px;
      padding:14px 18px; margin:6px 0 4px 0; gap:12px; position:relative; }}
  [data-testid="stChatMessage"] [data-testid^="stChatMessageAvatar"],
  [data-testid="stChatMessage"] > img {{ width:32px; height:32px; border-radius:50%;
      flex:0 0 auto; }}
  [data-testid="stChatMessage"] img {{ border-radius:50%; }}
  [data-testid="stChatMessageContent"] {{ font-size:.95rem; min-width:0; width:100%;
      overflow-wrap:anywhere; }}
  /* Streamlit pulls each text block up by 16px (for its own paragraph margins); our
     blocks set their own spacing, so cancel it or the text spills onto the bubble's
     bottom edge. */
  [data-testid="stChatMessage"] [data-testid="stMarkdownContainer"]:has(> [class^="ah-"]) {{
      margin-bottom:0; }}

  /* Welcome: avatar beside the two lines, centred in the bubble */
  [data-testid="stChatMessage"]:has(.ah-welcome) {{ align-items:center; padding:14px 18px; }}

  /* Answers: avatar and name on a top row, the answer full width below it, so the
     insight and charts start at the bubble's edge instead of behind the avatar. */
  [data-testid="stChatMessage"]:not(:has(.ah-welcome)) {{ flex-direction:column; gap:10px;
      padding:14px 20px 16px 20px; }}
  [data-testid="stChatMessage"]:not(:has(.ah-welcome)) > img,
  [data-testid="stChatMessage"]:not(:has(.ah-welcome)) [data-testid^="stChatMessageAvatar"] {{
      width:28px; height:28px; }}
  /* "Husky" + status badge share the avatar's row: the first line of the answer is
     pulled up into that row (28px avatar + 10px gap), so it costs no extra height. */
  .ah-who {{ display:flex; align-items:center; gap:10px; height:28px;
      margin:-38px 0 10px 38px; font-size:.82rem; color:{INK}; }}
  .ah-who b {{ font-weight:600; }}
  .ah-who .ah-status {{ margin:0; }}
  /* While Husky is thinking there is no answer yet: show the name the same way */
  [data-testid="stChatMessage"]:not(:has(.ah-welcome)):not(:has(.ah-who))::before {{
      content:"Husky"; position:absolute; top:19px; left:58px; font-size:.82rem;
      font-weight:600; color:{INK}; }}
  /* Even, compact spacing between the parts of an answer */
  [data-testid="stChatMessageContent"] .stVerticalBlock {{ gap:.75rem; }}

  /* Chart card: white, title as wrapping text, chart below, never wider than the bubble */
  .stVerticalBlock[class*="st-key-chartbox"] {{ background:{WHITE}; border-radius:12px;
      padding:14px 12px 6px 14px; gap:2px; margin-bottom:6px; overflow:hidden; }}
  .ah-chart-title {{ font-weight:700; font-size:.95rem; line-height:1.35; color:{INK};
      font-family:Inter, -apple-system, 'Segoe UI', Helvetica, Arial, sans-serif; }}
  .ah-chart-title span {{ display:block; font-weight:400; font-size:.76rem; color:{INK_2};
      margin-top:2px; }}
  .stPlotlyChart {{ background:{WHITE}; box-sizing:border-box; width:100% !important;
      max-width:100%; overflow:hidden; }}

  /* Key insight: the first thing read. Larger, calm weight, the figures in bold,
     and clear space before the evidence. */
  .ah-insight {{ font-size:1.08rem; font-weight:500; line-height:1.55; color:{INK};
                letter-spacing:-.1px; margin:0 0 10px 0; }}
  .ah-insight.tight {{ margin-bottom:8px; }}
  .ah-insight strong {{ font-weight:700; color:{INK}; }}
  .ah-status {{ display:inline-block; font-size:.72rem; font-weight:600; color:{INK_2};
               background:{WHITE}; border:1px solid {LINE}; border-radius:999px;
               padding:1px 9px; margin-bottom:6px; line-height:1.5; }}
  .ah-label {{ font-size:.72rem; font-weight:600; letter-spacing:.5px; text-transform:uppercase;
              color:{INK_2}; margin:6px 0 -4px 0; }}
  .ah-quote {{ background:{WHITE}; border-left:3px solid {RED}; border-radius:0 8px 8px 0;
              padding:7px 12px; margin:0; font-size:.9rem; line-height:1.45; }}
  .ah-quote small {{ display:block; color:{INK_2}; font-size:.75rem; margin-top:3px; }}
  .ah-note {{ border-top:1px solid {LINE}; margin:12px 0 10px 0; padding-top:8px; font-size:.78rem;
             color:{INK_2}; line-height:1.5; }}
  .ah-note b {{ color:{INK}; font-weight:600; }}
  .ah-note .sep {{ color:#B4BAC2; margin:0 7px; }}
  .ah-tile {{ background:{WHITE}; border-radius:12px; padding:12px 16px; max-width:340px; }}
  .ah-tile .t {{ font-weight:600; font-size:.9rem; }}
  .ah-tile .v {{ font-size:2.1rem; font-weight:700; color:#1B64BE; line-height:1.2; }}
  .ah-tile .d {{ color:{INK_2}; font-size:.8rem; }}
  .ah-part p {{ margin:0 0 6px 0; font-size:.93rem; line-height:1.5; }}
  .ah-part p.ah-help, .ah-help p {{ margin:8px 0 0 0; font-size:.85rem; color:{INK_2}; }}
  .ah-filters {{ font-size:.8rem; color:{INK_2}; }}
  .ah-filters b {{ color:{INK}; }}
  .ah-welcome p {{ margin:0 0 4px 0; }}
  /* Supporting line: smaller and lighter, but still clearly readable (about 6:1
     contrast on the grey bubble). */
  .ah-welcome p.ah-sub {{ font-size:.86rem; color:{INK_2}; margin:0; }}

  /* (The newest question + answer get at least a screen's height from the page script
     in chat.py, so a new question can sit at the top while its answer appears.) */
  /* Helper scripts: invisible and take no space */
  [class*="st-key-ahjs_"] {{ position:absolute !important; width:0; height:0;
      overflow:hidden; pointer-events:none; }}

  /* Compact pill buttons: suggestions and follow-ups */
  .stVerticalBlock[class*="st-key-pills"] {{
      flex-direction:row; flex-wrap:wrap; gap:6px; }}
  [class*="st-key-pills"] [data-testid="stElementContainer"],
  [class*="st-key-pills"] .element-container {{ width:auto !important; }}
  [class*="st-key-pills"] button {{
      min-height:28px; padding:3px 12px; border-radius:999px; font-size:.8rem;
      border:1px solid {LINE}; background:{WHITE}; color:{INK}; font-weight:500;
      text-align:left; }}
  [class*="st-key-pills"] button:hover {{ border-color:{RED}; color:{RED}; }}
  [class*="st-key-pills"] button p {{ font-size:.8rem; }}

  /* Small, even action buttons */
  .stVerticalBlock[class*="st-key-act"] {{
      flex-direction:row; flex-wrap:wrap; gap:6px; align-items:center; }}
  [class*="st-key-act"] [data-testid="stElementContainer"],
  [class*="st-key-act"] .element-container {{ width:auto !important; }}
  [class*="st-key-act"] [data-testid="stPopover"] {{ width:auto !important; }}
  [class*="st-key-act"] [data-testid="stPopover"] button {{ width:auto; }}
  [class*="st-key-act"] button {{
      min-height:28px; height:28px; padding:0 10px; border-radius:8px; font-size:.78rem;
      border:1px solid {LINE}; background:{WHITE}; color:{INK}; font-weight:500; }}
  [class*="st-key-act"] button p {{ font-size:.78rem; }}
  [class*="st-key-act"] button [data-testid="stIconMaterial"] {{ font-size:16px; }}
  [class*="st-key-act"] button:hover {{ border-color:{RED}; color:{RED}; }}
  [class*="st-key-act"] button[kind="primary"] {{ background:{RED}; border-color:{RED};
      color:{WHITE}; }}
  [class*="st-key-act"] button[kind="primary"]:hover {{ background:{RED_DARK}; color:{WHITE}; }}

  /* Composer */
  [data-testid="stChatInput"] {{ border:1px solid #D5D9DE; border-radius:22px;
      background:{WHITE}; box-shadow:0 1px 3px rgba(16,24,40,.06); }}
  [data-testid="stChatInput"]:focus-within {{ border-color:{RED};
      box-shadow:0 0 0 3px rgba(200,16,46,.10); }}
  [data-testid="stChatInputSubmitButton"] {{ background:{RED} !important; color:{WHITE} !important;
      border-radius:50% !important; }}
  [data-testid="stChatInputSubmitButton"]:disabled {{ background:#E9C3CA !important; }}
  [data-testid="stChatInputSubmitButton"] svg {{ fill:{WHITE}; color:{WHITE}; }}

  /* Buttons elsewhere (dashboard) */
  div.stButton > button[kind="primary"] {{ background:{RED}; border-color:{RED}; }}
  div.stButton > button {{ border-radius:8px; }}
  [data-baseweb="tag"] {{ background:#FBE9EC !important; color:{INK} !important; }}

  /* Dashboard view switch: a segmented control look for the radio */
  .st-key-dash_view [role="radiogroup"] {{ display:inline-flex; gap:2px; background:{GREY_BG};
      padding:3px; border-radius:10px; }}
  .st-key-dash_view label {{ margin:0 !important; padding:4px 14px; border-radius:8px;
      cursor:pointer; }}
  .st-key-dash_view label > div:first-child {{ display:none; }}
  .st-key-dash_view label p {{ font-size:.85rem; color:{INK_2}; }}
  .st-key-dash_view label:has(input:checked) {{ background:{WHITE};
      box-shadow:0 1px 2px rgba(16,24,40,.08); }}
  .st-key-dash_view label:has(input:checked) p {{ color:{RED}; font-weight:600; }}
  [data-testid="stExpander"] details {{ border:1px solid {LINE}; border-radius:10px; }}
  [data-testid="stExpander"] summary p {{ font-size:.85rem; }}

  @media (max-width: 640px) {{
    .stMainBlockContainer, .block-container {{ padding-left:.8rem; padding-right:.8rem; }}
    .ah-user > div {{ max-width:88%; }}
    .ah-tag {{ display:none; }}
  }}
</style>
"""
