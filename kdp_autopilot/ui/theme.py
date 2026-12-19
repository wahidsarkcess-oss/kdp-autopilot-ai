"""The app's premium look: brand assets, restrained CSS and small display helpers.

Colors, fonts and corner radius come from ``.streamlit/config.toml``. This
module only adds what the theme cannot: page spacing, a few card styles, the
sign-in card and the home page's hero and book cards. Everything is offline
(no web fonts, no CDN) and every rule targets Streamlit's stable ``data-testid``
attributes or the ``st-key-<key>`` classes of containers given a key, so a
Streamlit update at worst falls back to the plain theme.
"""

from __future__ import annotations

import html
import re
from pathlib import Path

import streamlit as st

ASSETS = Path(__file__).resolve().parent / "assets"
LOGO = ASSETS / "logo.svg"
ICON = ASSETS / "icon.svg"

CSS = """
<style>
/* ---- page frame ---------------------------------------------------------------------- */
[data-testid="stMainBlockContainer"] { padding-top: 2.4rem; padding-bottom: 5rem; max-width: 1180px; }
[data-testid="stHeader"] { background: transparent; }
h1 { letter-spacing: -0.02em; }
[data-testid="stMainBlockContainer"] h1 { padding-bottom: 0.15rem; }
[data-testid="stCaptionContainer"] { line-height: 1.55; }

/* ---- sidebar ------------------------------------------------------------------------- */
[data-testid="stSidebarHeader"] { padding-bottom: 0.4rem; }
[data-testid="stNavSectionHeader"] {
  text-transform: uppercase; letter-spacing: 0.09em; font-size: 0.7rem; font-weight: 700; opacity: 0.6;
  margin-top: 0.7rem;
}
[data-testid="stSidebarNavLink"] { border-radius: 0.55rem; margin: 1px 0; }
[data-testid="stSidebarNavSeparator"] { display: none; }

/* ---- metrics as soft cards ----------------------------------------------------------- */
[data-testid="stMetric"] {
  background: #FFFFFF; border: 1px solid #E1E4EF; border-radius: 0.8rem;
  padding: 0.85rem 1rem 0.8rem; box-shadow: 0 1px 2px rgba(23, 27, 46, 0.04);
}
[data-testid="stMetricLabel"] { opacity: 0.75; }

/* ---- buttons ------------------------------------------------------------------------- */
[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"] {
  box-shadow: 0 2px 6px rgba(79, 70, 229, 0.25); font-weight: 600;
}
[data-testid="stBaseButton-primary"]:hover, [data-testid="stBaseButton-primaryFormSubmit"]:hover {
  box-shadow: 0 4px 12px rgba(79, 70, 229, 0.32);
}

/* ---- alerts, expanders, tabs, forms -------------------------------------------------- */
[data-testid="stAlertContainer"] { border-radius: 0.7rem; }
[data-testid="stExpander"] details { border-radius: 0.7rem; background: #FFFFFF; }
[data-testid="stForm"] { background: #FFFFFF; border-radius: 0.9rem; }
[data-testid="stTabs"] [data-testid="stTab"] { font-weight: 600; }

/* ---- cards: containers given a key that starts with "card" --------------------------- */
[class*="st-key-card"] {
  background: #FFFFFF; border-radius: 0.9rem; box-shadow: 0 1px 3px rgba(23, 27, 46, 0.05);
}

/* ---- home hero ----------------------------------------------------------------------- */
.kdp-hero {
  background: linear-gradient(135deg, #1E1B4B 0%, #3730A3 55%, #4F46E5 100%);
  color: #FFFFFF; border-radius: 1.1rem; padding: 1.6rem 1.8rem; margin-bottom: 0.4rem;
  box-shadow: 0 10px 30px rgba(49, 46, 129, 0.25);
}
.kdp-hero .kdp-eyebrow {
  color: #FCD34D; font-size: 0.75rem; font-weight: 700; letter-spacing: 0.12em; text-transform: uppercase;
}
.kdp-hero h2 { color: #FFFFFF; margin: 0.3rem 0 0.35rem; padding: 0; font-size: 1.75rem; letter-spacing: -0.01em; }
.kdp-hero p { color: #E0E7FF; margin: 0; font-size: 1rem; max-width: 46rem; }

/* ---- small pills (book stage, status) ------------------------------------------------ */
.kdp-pill {
  display: inline-block; padding: 0.12rem 0.6rem; border-radius: 999px; font-size: 0.78rem; font-weight: 600;
  background: #EEF2FF; color: #3730A3; border: 1px solid #E0E7FF; white-space: nowrap;
}
.kdp-pill.done { background: #ECFDF5; color: #047857; border-color: #D1FAE5; }
.kdp-pill.wait { background: #FFF7ED; color: #B45309; border-color: #FFEDD5; }
.kdp-pill.color { background: #FDF2F8; color: #BE185D; border-color: #FCE7F3; }
.kdp-book-title { font-weight: 700; font-size: 1.05rem; line-height: 1.3; }
.kdp-muted { color: #5B6178; font-size: 0.9rem; }

/* ---- step-by-step bar (Create a book) ---------------------------------------------- */
.kdp-steps { display: flex; flex-wrap: wrap; gap: 0.4rem 0.5rem; margin: 0.2rem 0 0.1rem; }
.kdp-step {
  display: inline-flex; align-items: center; gap: 0.45rem; padding: 0.3rem 0.75rem 0.3rem 0.35rem;
  border-radius: 999px; background: #FFFFFF; border: 1px solid #E1E4EF; color: #8A90A6; font-size: 0.86rem;
}
.kdp-step .n {
  display: inline-flex; width: 1.45rem; height: 1.45rem; border-radius: 999px; align-items: center;
  justify-content: center; font-weight: 700; font-size: 0.78rem; background: #EEF0F8; color: #8A90A6;
}
.kdp-step.done { color: #047857; border-color: #D1FAE5; background: #F0FDF8; }
.kdp-step.done .n { background: #10B981; color: #FFFFFF; }
.kdp-step.now { color: #1E1B4B; border-color: #C7D2FE; background: #EEF2FF; font-weight: 700;
  box-shadow: 0 2px 8px rgba(79, 70, 229, 0.15); }
.kdp-step.now .n { background: #4F46E5; color: #FFFFFF; }

/* ---- sign-in card -------------------------------------------------------------------- */
.st-key-gate_card {
  background: #FFFFFF; border-radius: 1.1rem; box-shadow: 0 12px 36px rgba(23, 27, 46, 0.10);
  padding: 0.6rem 0.6rem 0.2rem;
}
.st-key-gate_card [data-testid="stForm"] { border: none; padding: 0; background: transparent; }
.kdp-gate-brand { text-align: center; margin: 0.4rem 0 0.2rem; }
.st-key-gate_card h1 { text-align: center; font-size: 1.7rem; letter-spacing: 0.02em; }
.st-key-gate_card [data-testid="stCaptionContainer"] { text-align: center; }
.st-key-gate_card h3 { font-size: 1.15rem; margin-top: 0.6rem; }
.kdp-gate-brand .mark {
  display: inline-flex; width: 3.2rem; height: 3.2rem; border-radius: 0.9rem; align-items: center;
  justify-content: center; background: linear-gradient(135deg, #818CF8, #4F46E5); color: #FFFFFF;
  font-size: 1.6rem; box-shadow: 0 6px 16px rgba(79, 70, 229, 0.35);
}

/* ---- phones -------------------------------------------------------------------------- */
@media (max-width: 640px) {
  [data-testid="stMainBlockContainer"] { padding-top: 1.2rem; padding-left: 0.9rem; padding-right: 0.9rem; }
  .kdp-hero { padding: 1.2rem 1.15rem; border-radius: 0.9rem; }
  .kdp-hero h2 { font-size: 1.35rem; }
  [data-testid="stMetric"] { padding: 0.65rem 0.8rem; }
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
