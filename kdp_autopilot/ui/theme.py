"""The app's premium look: brand assets, restrained CSS and small display helpers.

Colors, fonts and corner radius come from ``.streamlit/config.toml``. This
module only adds what the theme cannot: page spacing, a few card styles, the
sign-in card and the home page's hero and book cards. Everything is offline
(no web fonts, no CDN) and every rule targets Streamlit's stable ``data-testid``
attributes or the ``st-key-<key>`` classes of containers given a key, so a
Streamlit update at worst falls back to the plain theme.
"""

from __future__ import annotations

import base64
import html
import re
from pathlib import Path

import streamlit as st

ASSETS = Path(__file__).resolve().parent / "assets"
LOGO = ASSETS / "logo.svg"
ICON = ASSETS / "icon.svg"

CSS = """
<style>
/* Design tokens: one place for the premium look's colors, shadows and motion. */
:root {
  --kdp-ink: #11152B; --kdp-muted: #5B6178; --kdp-line: #E4E7F2; --kdp-card: #FFFFFF;
  --kdp-brand: #4F46E5; --kdp-brand-2: #7C3AED; --kdp-gold: #F59E0B;
  --kdp-shadow-sm: 0 1px 2px rgba(17, 21, 43, 0.04), 0 1px 3px rgba(17, 21, 43, 0.04);
  --kdp-shadow-md: 0 1px 2px rgba(17, 21, 43, 0.04), 0 6px 18px -6px rgba(17, 21, 43, 0.10);
  --kdp-shadow-lg: 0 2px 4px rgba(17, 21, 43, 0.04), 0 18px 40px -12px rgba(49, 46, 129, 0.22);
  --kdp-ease: cubic-bezier(0.2, 0.7, 0.2, 1);
}

/* ---- page frame ---------------------------------------------------------------------- */
[data-testid="stApp"] {
  background:
    radial-gradient(1100px 420px at 85% -120px, rgba(99, 102, 241, 0.10), transparent 70%),
    radial-gradient(900px 380px at -10% -160px, rgba(245, 158, 11, 0.07), transparent 70%),
    #F7F8FC;
}
[data-testid="stMainBlockContainer"] { padding-top: 2.4rem; padding-bottom: 5rem; max-width: 1180px; }
[data-testid="stHeader"] { background: transparent; }
[data-testid="stMainBlockContainer"] h1 {
  font-weight: 800; letter-spacing: -0.03em; padding-bottom: 0.2rem; color: var(--kdp-ink);
}
[data-testid="stMainBlockContainer"] h2 { letter-spacing: -0.02em; }
[data-testid="stMainBlockContainer"] h3, [data-testid="stMainBlockContainer"] h4 { letter-spacing: -0.01em; }
[data-testid="stCaptionContainer"] { line-height: 1.55; }
hr { border-color: var(--kdp-line) !important; }

/* ---- sidebar ------------------------------------------------------------------------- */
[data-testid="stSidebar"] > div:first-child {
  background: radial-gradient(420px 260px at 0% 0%, rgba(99, 102, 241, 0.22), transparent 70%),
              linear-gradient(180deg, #121838 0%, #0C1029 100%);
}
[data-testid="stSidebarHeader"] { padding-bottom: 0.4rem; }
[data-testid="stNavSectionHeader"] {
  text-transform: uppercase; letter-spacing: 0.1em; font-size: 0.68rem; font-weight: 700; opacity: 0.55;
  margin-top: 0.8rem;
}
[data-testid="stSidebarNavLink"] {
  border-radius: 0.6rem; margin: 1px 0; position: relative; transition: background 0.18s var(--kdp-ease);
}
[data-testid="stSidebarNavLink"][aria-current="page"] {
  background: linear-gradient(90deg, rgba(129, 140, 248, 0.26), rgba(129, 140, 248, 0.08));
  box-shadow: inset 0 0 0 1px rgba(165, 180, 252, 0.18);
}
[data-testid="stSidebarNavLink"][aria-current="page"]::before {
  content: ""; position: absolute; left: -0.55rem; top: 22%; bottom: 22%; width: 3px; border-radius: 3px;
  background: linear-gradient(180deg, #FCD34D, #F59E0B);
}
[data-testid="stSidebarNavSeparator"] { display: none; }
[data-testid="stSidebar"] [data-testid="stBaseButton-secondary"] {
  background: rgba(255, 255, 255, 0.04); border-color: rgba(165, 180, 252, 0.22);
}

/* ---- surfaces: metrics, cards, forms, expanders -------------------------------------- */
[data-testid="stMetric"] {
  background: var(--kdp-card); border: 1px solid var(--kdp-line); border-radius: 0.9rem;
  padding: 0.9rem 1.05rem 0.85rem; box-shadow: var(--kdp-shadow-sm); position: relative; overflow: hidden;
}
[data-testid="stMetric"]::before {
  content: ""; position: absolute; inset: 0 0 auto 0; height: 3px;
  background: linear-gradient(90deg, var(--kdp-brand), var(--kdp-brand-2));
  opacity: 0.85;
}
[data-testid="stMetricLabel"] { opacity: 0.72; font-weight: 600; }
[data-testid="stMetricValue"] { letter-spacing: -0.02em; }

[class*="st-key-card"] {
  background: var(--kdp-card); border-radius: 1rem; box-shadow: var(--kdp-shadow-md);
  border-color: var(--kdp-line) !important;
  transition: transform 0.22s var(--kdp-ease), box-shadow 0.22s var(--kdp-ease);
}
@media (hover: hover) {
  [class*="st-key-card"]:hover { transform: translateY(-2px); box-shadow: var(--kdp-shadow-lg); }
}
[data-testid="stForm"] {
  background: var(--kdp-card); border-radius: 1rem; box-shadow: var(--kdp-shadow-sm);
  border-color: var(--kdp-line) !important;
}
[data-testid="stExpander"] details {
  border-radius: 0.85rem; background: var(--kdp-card); border-color: var(--kdp-line);
  box-shadow: var(--kdp-shadow-sm); transition: box-shadow 0.2s var(--kdp-ease);
}
[data-testid="stExpander"] details[open] { box-shadow: var(--kdp-shadow-md); }
[data-testid="stExpander"] summary { font-weight: 600; border-radius: 0.85rem; }
[data-testid="stExpander"] summary:hover { background: #F7F7FD; }
[data-testid="stAlertContainer"] { border-radius: 0.8rem; }

/* ---- buttons and inputs -------------------------------------------------------------- */
button[data-testid^="stBaseButton"] { transition: all 0.18s var(--kdp-ease); }
[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"] {
  background: linear-gradient(135deg, #6366F1 0%, #4F46E5 50%, #4338CA 100%); border: none; font-weight: 600;
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.18) inset, 0 4px 12px -2px rgba(79, 70, 229, 0.40);
}
[data-testid="stBaseButton-primary"]:hover, [data-testid="stBaseButton-primaryFormSubmit"]:hover {
  filter: brightness(1.06); transform: translateY(-1px);
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.18) inset, 0 8px 20px -4px rgba(79, 70, 229, 0.48);
}
[data-testid="stBaseButton-secondary"]:hover, [data-testid="stBaseButton-secondaryFormSubmit"]:hover {
  border-color: #A5B4FC; color: #3730A3; background: #F5F6FF;
}
[data-testid="stMain"] [data-baseweb="input"]:focus-within,
[data-testid="stMain"] [data-baseweb="select"] > div:focus-within,
[data-testid="stMain"] [data-baseweb="textarea"]:focus-within {
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.16);
}
[data-testid="stProgress"] [role="progressbar"] > div > div > div {
  background: linear-gradient(90deg, #6366F1, #8B5CF6) !important;
}

/* ---- tabs as soft pills -------------------------------------------------------------- */
[data-testid="stTabs"] [data-baseweb="tab-list"] { gap: 0.3rem; }
[data-testid="stTabs"] [data-testid="stTab"] { font-weight: 600; border-radius: 0.6rem 0.6rem 0 0; }

/* ---- copy boxes (Enter on KDP) ------------------------------------------------------- */
[data-testid="stMain"] [data-testid="stCode"] pre {
  border: 1px solid var(--kdp-line); background: #FBFBFE; border-radius: 0.7rem;
}

/* ---- page previews look like paper ------------------------------------------------- */
[class*="st-key-kdp_grid_"] [data-testid="stImage"] img, [data-testid="stFullScreenFrame"] [data-testid="stImage"] img {
  background: #FFFFFF; border-radius: 0.35rem; border: 1px solid #ECEEF5;
  box-shadow: 0 1px 2px rgba(17, 21, 43, 0.05), 0 10px 22px -12px rgba(17, 21, 43, 0.28);
  transition: transform 0.25s var(--kdp-ease), box-shadow 0.25s var(--kdp-ease);
}
@media (hover: hover) {
  [class*="st-key-kdp_grid_"] [data-testid="stImage"] img:hover {
    transform: translateY(-3px) rotate(-0.4deg);
    box-shadow: 0 2px 4px rgba(17, 21, 43, 0.06), 0 18px 32px -14px rgba(17, 21, 43, 0.35);
  }
}

/* ---- home hero ----------------------------------------------------------------------- */
.kdp-hero {
  position: relative; overflow: hidden; color: #FFFFFF; border-radius: 1.25rem; padding: 1.8rem 2rem;
  margin-bottom: 0.4rem;
  background:
    radial-gradient(520px 240px at 100% 0%, rgba(245, 158, 11, 0.28), transparent 65%),
    radial-gradient(600px 300px at 0% 100%, rgba(124, 58, 237, 0.45), transparent 70%),
    linear-gradient(135deg, #17133F 0%, #2E2A8A 55%, #4F46E5 100%);
  box-shadow: 0 24px 48px -18px rgba(49, 46, 129, 0.55), inset 0 1px 0 rgba(255, 255, 255, 0.12);
}
.kdp-hero::after {
  content: ""; position: absolute; right: -60px; top: -60px; width: 260px; height: 260px; border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, 0.10); box-shadow: 0 0 0 40px rgba(255, 255, 255, 0.03),
  0 0 0 80px rgba(255, 255, 255, 0.02);
}
.kdp-hero .kdp-eyebrow {
  display: inline-block; color: #FDE68A; font-size: 0.72rem; font-weight: 700; letter-spacing: 0.14em;
  text-transform: uppercase; padding: 0.22rem 0.65rem; border-radius: 999px;
  background: rgba(253, 230, 138, 0.10); border: 1px solid rgba(253, 230, 138, 0.22);
}
.kdp-hero h2 {
  color: #FFFFFF; margin: 0.7rem 0 0.4rem; padding: 0; font-size: 2rem; font-weight: 800; letter-spacing: -0.025em;
}
.kdp-hero p { color: #E0E7FF; margin: 0; font-size: 1.02rem; max-width: 46rem; position: relative; z-index: 1; }

/* ---- start cards: a colored tile behind each icon ------------------------------------ */
[class*="st-key-card_start_"] h4 span[role="img"] {
  display: inline-flex !important; align-items: center; justify-content: center; width: 2.1rem; height: 2.1rem;
  border-radius: 0.65rem; margin-right: 0.35rem; font-size: 1.25rem; vertical-align: middle !important;
  color: #FFFFFF; background: linear-gradient(135deg, #818CF8, #4F46E5);
  box-shadow: 0 6px 14px -6px rgba(79, 70, 229, 0.6);
}
.st-key-card_start_coloring h4 span[role="img"] {
  background: linear-gradient(135deg, #F9A8D4, #DB2777); box-shadow: 0 6px 14px -6px rgba(219, 39, 119, 0.55);
}
.st-key-card_start_puzzle h4 span[role="img"] {
  background: linear-gradient(135deg, #6EE7B7, #059669); box-shadow: 0 6px 14px -6px rgba(5, 150, 105, 0.55);
}
.st-key-card_start_journal h4 span[role="img"] {
  background: linear-gradient(135deg, #FCD34D, #D97706); box-shadow: 0 6px 14px -6px rgba(217, 119, 6, 0.55);
}

/* ---- small pills (book stage, status) ------------------------------------------------ */
.kdp-pill {
  display: inline-block; padding: 0.14rem 0.62rem; border-radius: 999px; font-size: 0.76rem; font-weight: 650;
  background: #EEF2FF; color: #3730A3; border: 1px solid #E0E7FF; white-space: nowrap; letter-spacing: 0.01em;
}
.kdp-pill.done { background: #ECFDF5; color: #047857; border-color: #D1FAE5; }
.kdp-pill.wait { background: #FFF7ED; color: #B45309; border-color: #FFEDD5; }
.kdp-pill.color { background: #FDF2F8; color: #BE185D; border-color: #FCE7F3; }
.kdp-book-title { font-weight: 700; font-size: 1.08rem; line-height: 1.3; letter-spacing: -0.01em; }
.kdp-muted { color: var(--kdp-muted); font-size: 0.9rem; }

/* ---- step-by-step bar (Create a book) ---------------------------------------------- */
.kdp-steps { display: flex; flex-wrap: wrap; gap: 0.4rem 0.5rem; margin: 0.2rem 0 0.1rem; }
.kdp-step {
  display: inline-flex; align-items: center; gap: 0.45rem; padding: 0.3rem 0.8rem 0.3rem 0.35rem;
  border-radius: 999px; background: #FFFFFF; border: 1px solid var(--kdp-line); color: #8A90A6; font-size: 0.86rem;
  box-shadow: var(--kdp-shadow-sm);
}
.kdp-step .n {
  display: inline-flex; width: 1.45rem; height: 1.45rem; border-radius: 999px; align-items: center;
  justify-content: center; font-weight: 700; font-size: 0.78rem; background: #EEF0F8; color: #8A90A6;
}
.kdp-step.done { color: #047857; border-color: #D1FAE5; background: #F0FDF8; }
.kdp-step.done .n { background: linear-gradient(135deg, #34D399, #059669); color: #FFFFFF; }
.kdp-step.now { color: #1E1B4B; border-color: #C7D2FE; background: #EEF2FF; font-weight: 700;
  box-shadow: 0 4px 14px -4px rgba(79, 70, 229, 0.35); }
.kdp-step.now .n { background: linear-gradient(135deg, #818CF8, #4338CA); color: #FFFFFF; }

/* ---- book page: header card and numbered sections ---------------------------------- */
[class*="st-key-kdp_head_"] {
  background: linear-gradient(180deg, #FFFFFF 0%, #FBFBFF 100%); border-radius: 1.1rem;
  border-color: var(--kdp-line) !important; box-shadow: var(--kdp-shadow-md); padding: 0.4rem 0.3rem;
}
[class*="st-key-kdp_head_"] [data-testid="stImage"] img {
  border-radius: 0.35rem; box-shadow: 0 2px 4px rgba(17, 21, 43, 0.08), 0 14px 28px -14px rgba(17, 21, 43, 0.45);
}
.kdp-head-title {
  font-weight: 800; font-size: 1.5rem; line-height: 1.2; letter-spacing: -0.02em; color: var(--kdp-ink);
}
.kdp-section { display: flex; align-items: center; gap: 0.7rem; margin: 1.6rem 0 0.2rem; }
.kdp-section .n {
  display: inline-flex; align-items: center; justify-content: center; flex: 0 0 auto; width: 2rem; height: 2rem;
  border-radius: 999px; font-weight: 800; font-size: 0.95rem; color: #FFFFFF;
  background: linear-gradient(135deg, #818CF8, #4338CA); box-shadow: 0 6px 14px -6px rgba(79, 70, 229, 0.6);
}
.kdp-section .t { font-weight: 700; font-size: 1.45rem; letter-spacing: -0.02em; color: var(--kdp-ink); }

/* ---- footer line ----------------------------------------------------------------------- */
.kdp-footer {
  margin-top: 1.6rem; padding-top: 1rem; border-top: 1px solid var(--kdp-line); color: #8A90A6;
  font-size: 0.8rem; display: flex; flex-wrap: wrap; gap: 0.3rem 1rem; justify-content: space-between;
}

/* ---- sign-in card -------------------------------------------------------------------- */
.st-key-gate_card {
  background: rgba(255, 255, 255, 0.92); border-radius: 1.4rem; padding: 0.8rem 0.8rem 0.3rem;
  border-color: rgba(225, 228, 239, 0.9) !important; backdrop-filter: blur(8px);
  box-shadow: 0 2px 6px rgba(17, 21, 43, 0.04), 0 30px 60px -24px rgba(49, 46, 129, 0.35);
}
.st-key-gate_card [data-testid="stForm"] { border: none; padding: 0; background: transparent; box-shadow: none; }
.kdp-gate-brand { text-align: center; margin: 0.6rem 0 0.1rem; }
.kdp-gate-brand img { width: 3.6rem; height: 3.6rem; filter: drop-shadow(0 10px 18px rgba(79, 70, 229, 0.40)); }
.st-key-gate_card h1 { text-align: center; font-size: 1.65rem; font-weight: 800; letter-spacing: -0.02em; }
.st-key-gate_card [data-testid="stCaptionContainer"] { text-align: center; }
.st-key-gate_card h3 { font-size: 1.12rem; margin-top: 0.6rem; }

/* ---- motion: a gentle fade-in, off for people who ask for less motion ----------------- */
@keyframes kdp-rise { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
.kdp-hero, .st-key-gate_card { animation: kdp-rise 0.45s var(--kdp-ease) both; }
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation: none !important; transition: none !important; }
}

/* ---- phones -------------------------------------------------------------------------- */
@media (max-width: 640px) {
  [data-testid="stMainBlockContainer"] { padding-top: 1.2rem; padding-left: 0.9rem; padding-right: 0.9rem; }
  .kdp-hero { padding: 1.3rem 1.2rem; border-radius: 1rem; }
  .kdp-hero h2 { font-size: 1.45rem; }
  .kdp-head-title { font-size: 1.25rem; }
  .kdp-section .t { font-size: 1.25rem; }
  /* Book header: the cover stays beside the title instead of on its own row. */
  [class*="st-key-kdp_head_"] > [data-testid="stHorizontalBlock"],
  [class*="st-key-kdp_head_"] > div > [data-testid="stHorizontalBlock"] { flex-wrap: nowrap; gap: 0.8rem; }
  [class*="st-key-kdp_head_"] [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:first-child {
    flex: 0 0 88px !important; width: 88px !important; min-width: 88px !important;
  }
  [class*="st-key-kdp_head_"] [data-testid="stHorizontalBlock"] > [data-testid="stColumn"]:last-child {
    flex: 1 1 auto !important; width: auto !important; min-width: 0 !important;
  }
  [class*="st-key-kdp_head_"] [data-testid="stColumn"]:first-child [data-testid="stImage"] img { width: 88px; }
  [data-testid="stMetric"] { padding: 0.7rem 0.85rem; }
  /* Page previews (coloring designs, puzzles, journal pages): two per row instead of one long column. */
  [class*="st-key-kdp_grid_"] [data-testid="stHorizontalBlock"] { flex-wrap: wrap; gap: 0.6rem; }
  [class*="st-key-kdp_grid_"] [data-testid="stColumn"] {
    flex: 0 0 calc(50% - 0.3rem) !important; width: calc(50% - 0.3rem) !important;
    min-width: calc(50% - 0.3rem) !important;
  }
  [class*="st-key-kdp_grid_"] [data-testid="stColumn"]:empty { display: none; }
}
</style>
"""


def apply() -> None:
    """Add the app's styling to this page (once per script run; it adds no visible element)."""
    st.html(CSS)


def brand() -> None:
    """The logo at the top of the sidebar; the small mark shows when the sidebar is closed (phones)."""
    st.logo(str(LOGO), size="large", icon_image=str(ICON))


def brand_mark() -> str:
    """The app icon as a picture for the sign-in card. Streamlit removes inline SVG, so it goes in as a data URI."""
    data = base64.b64encode(ICON.read_bytes()).decode("ascii")
    return f'<img src="data:image/svg+xml;base64,{data}" alt="" width="58" height="58">'


def section(number: int, title: str) -> None:
    """A numbered section heading on a book's page: a round badge and the title (escaped)."""
    st.html(f'<div class="kdp-section"><span class="n">{int(number)}</span><span class="t">{esc(title)}</span></div>')


def footer(*parts: str) -> None:
    """A quiet line at the bottom of a page (escaped)."""
    st.html('<div class="kdp-footer">' + "".join(f"<span>{esc(p)}</span>" for p in parts) + "</div>")


def esc(text: object) -> str:
    return html.escape(str(text), quote=True)


# Characters with a meaning in Streamlit Markdown: CommonMark, plus ":" (emoji, icons and colors such as
# :red[...]), "$" (LaTeX) and "~" (strike-through).
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()<>#+\-.!|:$~])")


def md(text: object) -> str:
    """Plain text made safe to put inside st.markdown, st.caption or an alert: shown exactly as typed.

    Use it for anything the owner pasted, imported or got from Claude (titles, chapter names, notes): without
    it, ``![x](http://...)`` in a pasted title would make the browser load a picture from the internet, and
    ``*`` or ``#`` would change the formatting.
    """
    return _MD_SPECIAL.sub(r"\\\1", " ".join(str(text).splitlines()))


def no_images(text: object) -> str:
    """Markdown kept as Markdown (bold, lists, links), but with pictures turned off.

    For whole documents (chapters, reports) and the app's own messages that quote pasted text. A picture in
    Markdown is the only thing that would make the browser fetch something by itself (raw HTML is never
    rendered); ``![alt](url)`` becomes the literal text ``![alt](url)``.
    """
    return str(text).replace("![", "!\\[")


def hero(eyebrow: str, title: str, text: str) -> None:
    """The home page banner. All three strings are escaped, so a book title can't inject markup."""
    st.html(f'<div class="kdp-hero"><div class="kdp-eyebrow">{esc(eyebrow)}</div>'
            f'<h2>{esc(title)}</h2><p>{esc(text)}</p></div>')


def stepper(names: tuple[str, ...] | list[str], current: int, done: set[int] | None = None) -> None:
    """A row of numbered steps: done ones ticked in green, the current one highlighted. Wraps on phones.

    Without ``done`` every step before the current one counts as done.
    """
    parts = []
    for i, name in enumerate(names):
        finished = (i < current) if done is None else (i in done and i != current)
        state = "now" if i == current else "done" if finished else ""
        mark = "&#10003;" if finished else str(i + 1)
        parts.append(f'<span class="kdp-step {state}"><span class="n">{mark}</span>{esc(name)}</span>')
    st.html('<div class="kdp-steps">' + "".join(parts) + "</div>")


def link(page_key: str, label: str, icon: str = ":material/arrow_forward:") -> None:
    """A link to another page of the menu, shown under a "nothing here yet" message (skipped outside the app)."""
    pages = st.session_state.get("_nav_pages") or {}
    if page_key in pages:
        st.page_link(pages[page_key], label=label, icon=icon)


def pill(text: str, kind: str = "") -> str:
    """HTML for a small rounded label; ``kind`` is '', 'done', 'wait' or 'color'."""
    cls = f"kdp-pill {kind}".strip()
    return f'<span class="{esc(cls)}">{esc(text)}</span>'
