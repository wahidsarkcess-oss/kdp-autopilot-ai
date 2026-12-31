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

# Design tokens for each mode (Creator Studio, v0.18). Every colour in CSS below comes from these, so the two
# modes stay consistent; Streamlit's own controls take their colours from .streamlit/config.toml.
TOKENS = {
    "light": """
  --kdp-bg: #F4F6FC; --kdp-surface: #FFFFFF; --kdp-surface-2: #F8FAFF; --kdp-ink: #101A30; --kdp-muted: #64748B;
  --kdp-line: #E2E7F1; --kdp-line-strong: #CBD3E3; --kdp-hover: #FFF7EB;
  --kdp-accent: #F59E0B; --kdp-accent-2: #F97316; --kdp-accent-ink: #0B1325; --kdp-accent-soft: rgba(245, 158, 11, 0.12);
  --kdp-gold: #FFC247; --kdp-gold-ink: #92400E; --kdp-success: #16A765; --kdp-warning: #D97706; --kdp-error: #DC2626;
  --kdp-success-soft: rgba(22, 167, 101, 0.10); --kdp-warning-soft: rgba(217, 119, 6, 0.10);
  --kdp-error-soft: rgba(220, 38, 38, 0.08); --kdp-info-soft: rgba(59, 130, 246, 0.08);
  --kdp-shadow-sm: 0 1px 2px rgba(16, 26, 48, 0.05), 0 1px 3px rgba(16, 26, 48, 0.04);
  --kdp-shadow-md: 0 1px 2px rgba(16, 26, 48, 0.04), 0 8px 22px -8px rgba(16, 26, 48, 0.12);
  --kdp-shadow-lg: 0 2px 4px rgba(16, 26, 48, 0.05), 0 20px 40px -14px rgba(16, 26, 48, 0.22);
  --kdp-page-glow: radial-gradient(1000px 380px at 88% -140px, rgba(255, 159, 10, 0.10), transparent 70%);
""",
    "dark": """
  --kdp-bg: #080F20; --kdp-surface: #111D35; --kdp-surface-2: #182744; --kdp-ink: #F8FAFC; --kdp-muted: #AAB7CC;
  --kdp-line: #22314F; --kdp-line-strong: #2E4066; --kdp-hover: #1B2B4C;
  --kdp-accent: #FF9F0A; --kdp-accent-2: #FF7A1A; --kdp-accent-ink: #0B1325; --kdp-accent-soft: rgba(255, 159, 10, 0.14);
  --kdp-gold: #FFC247; --kdp-gold-ink: #FFC247; --kdp-success: #16C784; --kdp-warning: #F59E0B; --kdp-error: #EF4444;
  --kdp-success-soft: rgba(22, 199, 132, 0.14); --kdp-warning-soft: rgba(245, 158, 11, 0.14);
  --kdp-error-soft: rgba(239, 68, 68, 0.14); --kdp-info-soft: rgba(96, 165, 250, 0.12);
  --kdp-shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.30);
  --kdp-shadow-md: 0 1px 2px rgba(0, 0, 0, 0.30), 0 10px 26px -10px rgba(0, 0, 0, 0.55);
  --kdp-shadow-lg: 0 2px 4px rgba(0, 0, 0, 0.35), 0 22px 44px -16px rgba(0, 0, 0, 0.65);
  --kdp-page-glow: radial-gradient(1000px 380px at 88% -140px, rgba(255, 159, 10, 0.08), transparent 70%);
""",
}

CSS = """
<style>
:root { --kdp-navy: #071225; --kdp-navy-2: #111D35; --kdp-ease: cubic-bezier(0.2, 0.7, 0.2, 1); }

/* ---- page frame ---------------------------------------------------------------------- */
[data-testid="stApp"] { background: var(--kdp-page-glow), var(--kdp-bg); }
[data-testid="stMainBlockContainer"] { padding-top: 2.2rem; padding-bottom: 5rem; max-width: 1240px; }
[data-testid="stHeader"] { background: transparent; }
[data-testid="stMainBlockContainer"] h1 {
  font-weight: 800; letter-spacing: -0.03em; padding-bottom: 0.2rem; color: var(--kdp-ink);
}
[data-testid="stMainBlockContainer"] h2 { letter-spacing: -0.02em; }
[data-testid="stMainBlockContainer"] h3, [data-testid="stMainBlockContainer"] h4 { letter-spacing: -0.01em; }
[data-testid="stCaptionContainer"] { line-height: 1.55; color: var(--kdp-muted); }
hr { border-color: var(--kdp-line) !important; }

/* ---- sidebar (midnight navy in both modes) ------------------------------------------ */
[data-testid="stSidebar"] > div:first-child {
  background: radial-gradient(380px 240px at 0% 0%, rgba(255, 159, 10, 0.10), transparent 70%),
              linear-gradient(180deg, #071225 0%, #060E1E 100%);
}
[data-testid="stSidebarHeader"] { padding-bottom: 0.4rem; }
[data-testid="stNavSectionHeader"] {
  text-transform: uppercase; letter-spacing: 0.12em; font-size: 0.68rem; font-weight: 700; opacity: 0.6;
  margin-top: 0.85rem;
}
[data-testid="stSidebarNavLink"] {
  border-radius: 0.6rem; margin: 1px 0; position: relative; transition: background 0.18s var(--kdp-ease);
}
[data-testid="stSidebarNavLink"]:hover { background: rgba(255, 255, 255, 0.05); }
[data-testid="stSidebarNavLink"][aria-current="page"] {
  background: linear-gradient(90deg, rgba(255, 159, 10, 0.22), rgba(255, 159, 10, 0.05));
  box-shadow: inset 0 0 0 1px rgba(255, 194, 71, 0.20);
}
[data-testid="stSidebarNavLink"][aria-current="page"] span { color: #FFFFFF; font-weight: 650; }
[data-testid="stSidebarNavLink"][aria-current="page"]::before {
  content: ""; position: absolute; left: -0.55rem; top: 20%; bottom: 20%; width: 3px; border-radius: 3px;
  background: linear-gradient(180deg, #FFC247, #FF9F0A);
}
[data-testid="stSidebarNavSeparator"] { display: none; }
[data-testid="stSidebar"] [data-testid="stBaseButton-secondary"] {
  background: rgba(255, 255, 255, 0.04); border-color: rgba(255, 194, 71, 0.22); color: #E6ECF7;
}
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] { color: #9FB0CC; }

/* ---- the lists behind the short menu, and the way back to them ------------------------ */
[class*="st-key-hub_item_"] button { justify-content: flex-start; text-align: left; min-height: 2.9rem; }
[class*="st-key-hub_item_"] [data-testid="stCaptionContainer"] { padding-left: 0.2rem; }
.st-key-hub_back [data-testid="stPageLink-NavLink"] { width: fit-content; padding: 0.15rem 0.6rem 0.15rem 0.3rem; }

/* ---- surfaces: metrics, cards, forms, expanders -------------------------------------- */
[data-testid="stMetric"] {
  background: var(--kdp-surface); border: 1px solid var(--kdp-line); border-radius: 0.95rem;
  padding: 0.95rem 1.05rem 0.85rem; box-shadow: var(--kdp-shadow-sm); position: relative; overflow: hidden;
}
[data-testid="stMetric"]::before {
  content: ""; position: absolute; inset: 0 0 auto 0; height: 3px;
  background: linear-gradient(90deg, var(--kdp-accent), var(--kdp-gold)); opacity: 0.9;
}
[data-testid="stMetricLabel"] { color: var(--kdp-muted); font-weight: 600; }
[data-testid="stMetricValue"] { letter-spacing: -0.02em; }
/* Creator Studio KPI cards: the card is the surface, the metric inside sits flat; labels wrap, never cut */
[class*="st-key-studiocard_kpi_"] { position: relative; overflow: hidden; height: 100%; }
.st-key-kpirow_studio [data-testid="stColumn"] > [data-testid="stVerticalBlock"] { height: 100%; }
[class*="st-key-studiocard_kpi_"]::before {
  content: ""; position: absolute; inset: 0 0 auto 0; height: 3px;
  background: linear-gradient(90deg, var(--kdp-accent), var(--kdp-gold));
}
[class*="st-key-studiocard_kpi_"] [data-testid="stMetric"] {
  background: transparent; border: 0; box-shadow: none; padding: 0;
}
[class*="st-key-studiocard_kpi_"] [data-testid="stMetric"]::before { display: none; }
[class*="st-key-studiocard_kpi_"] [data-testid="stMetricLabel"] div,
[class*="st-key-studiocard_kpi_"] [data-testid="stMetricLabel"] p { white-space: normal; overflow: visible; }
[class*="st-key-kpina_"] [data-testid="stMetricValue"] div { font-size: 1.35rem; white-space: normal; line-height: 1.25; }

[class*="st-key-card"], [class*="st-key-lib_card_"], [class*="st-key-studiocard_"] {
  background: var(--kdp-surface); border-radius: 1rem; box-shadow: var(--kdp-shadow-md);
  border-color: var(--kdp-line) !important;
  transition: transform 0.22s var(--kdp-ease), box-shadow 0.22s var(--kdp-ease), border-color 0.22s var(--kdp-ease);
}
@media (hover: hover) {
  [class*="st-key-card"]:hover, [class*="st-key-lib_card_"]:hover {
    transform: translateY(-2px); box-shadow: var(--kdp-shadow-lg); border-color: var(--kdp-line-strong) !important;
  }
}
[data-testid="stForm"] {
  background: var(--kdp-surface); border-radius: 1rem; box-shadow: var(--kdp-shadow-sm);
  border-color: var(--kdp-line) !important;
}
[data-testid="stExpander"] details {
  border-radius: 0.85rem; background: var(--kdp-surface); border-color: var(--kdp-line);
  box-shadow: var(--kdp-shadow-sm); transition: box-shadow 0.2s var(--kdp-ease);
}
[data-testid="stExpander"] details[open] { box-shadow: var(--kdp-shadow-md); }
[data-testid="stExpander"] summary { font-weight: 600; border-radius: 0.85rem; }
[data-testid="stMain"] [data-testid="stExpander"] summary:hover { background: var(--kdp-hover); }
[data-testid="stAlertContainer"] { border-radius: 0.8rem; }

/* ---- buttons and inputs: vibrant orange primary actions ------------------------------ */
button[data-testid^="stBaseButton"] { transition: all 0.18s var(--kdp-ease); font-weight: 600; }
[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"] {
  background: linear-gradient(135deg, var(--kdp-gold) 0%, var(--kdp-accent) 45%, var(--kdp-accent-2) 100%);
  border: none; color: var(--kdp-accent-ink); font-weight: 700;
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.30) inset, 0 6px 16px -6px rgba(255, 140, 10, 0.55);
}
[data-testid="stBaseButton-primary"] p, [data-testid="stBaseButton-primaryFormSubmit"] p,
[data-testid="stBaseButton-primary"] span, [data-testid="stBaseButton-primaryFormSubmit"] span {
  color: var(--kdp-accent-ink);
}
[data-testid="stBaseButton-primary"]:hover, [data-testid="stBaseButton-primaryFormSubmit"]:hover {
  filter: brightness(1.05); transform: translateY(-1px); color: var(--kdp-accent-ink);
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.30) inset, 0 10px 22px -8px rgba(255, 140, 10, 0.65);
}
[data-testid="stMain"] [data-testid="stBaseButton-secondary"]:hover,
[data-testid="stMain"] [data-testid="stBaseButton-secondaryFormSubmit"]:hover {
  border-color: var(--kdp-accent); color: var(--kdp-ink); background: var(--kdp-hover);
}
[data-testid="stMain"] [data-baseweb="input"]:focus-within,
[data-testid="stMain"] [data-baseweb="select"] > div:focus-within,
[data-testid="stMain"] [data-baseweb="textarea"]:focus-within {
  box-shadow: 0 0 0 3px var(--kdp-accent-soft);
}
[data-testid="stProgress"] [role="progressbar"] > div > div > div {
  background: linear-gradient(90deg, var(--kdp-accent), var(--kdp-gold)) !important;
}
/* Touch-friendly controls on phones and tablets. */
@media (pointer: coarse) {
  button[data-testid^="stBaseButton"] { min-height: 2.75rem; }
}

/* ---- tabs as soft pills -------------------------------------------------------------- */
[data-testid="stTabs"] [data-baseweb="tab-list"] { gap: 0.3rem; flex-wrap: wrap; }
[data-testid="stTabs"] [data-testid="stTab"] { font-weight: 600; border-radius: 0.6rem 0.6rem 0 0; }

/* ---- copy boxes (Enter on KDP) ------------------------------------------------------- */
[data-testid="stMain"] [data-testid="stCode"] pre {
  border: 1px solid var(--kdp-line); background: var(--kdp-surface-2); border-radius: 0.7rem;
}

/* ---- page previews look like paper ------------------------------------------------- */
[class*="st-key-kdp_grid_"] [data-testid="stImage"] img, [data-testid="stFullScreenFrame"] [data-testid="stImage"] img {
  background: #FFFFFF; border-radius: 0.35rem; border: 1px solid var(--kdp-line);
  box-shadow: 0 1px 2px rgba(16, 26, 48, 0.05), 0 10px 22px -12px rgba(16, 26, 48, 0.28);
  transition: transform 0.25s var(--kdp-ease), box-shadow 0.25s var(--kdp-ease);
}
@media (hover: hover) {
  [class*="st-key-kdp_grid_"] [data-testid="stImage"] img:hover {
    transform: translateY(-3px) rotate(-0.4deg);
    box-shadow: 0 2px 4px rgba(16, 26, 48, 0.06), 0 18px 32px -14px rgba(16, 26, 48, 0.35);
  }
}

/* ---- hero banner (midnight navy with warm light, both modes) ------------------------- */
.kdp-hero {
  position: relative; overflow: hidden; color: #FFFFFF; border-radius: 1.3rem; padding: 2rem 2.2rem;
  margin-bottom: 0.4rem; display: flex; align-items: center; gap: 1.5rem;
  background:
    radial-gradient(560px 300px at 92% 50%, rgba(255, 159, 10, 0.34), transparent 65%),
    radial-gradient(500px 260px at 0% 110%, rgba(255, 194, 71, 0.10), transparent 70%),
    linear-gradient(135deg, #071225 0%, #0E1B38 55%, #142650 100%);
  box-shadow: 0 24px 48px -20px rgba(7, 18, 37, 0.65), inset 0 1px 0 rgba(255, 255, 255, 0.08);
  border: 1px solid rgba(255, 194, 71, 0.14);
}
.kdp-hero .kdp-hero-text { flex: 1 1 auto; min-width: 0; position: relative; z-index: 1; }
.kdp-hero .kdp-hero-art { flex: 0 0 260px; max-width: 34%; }
.kdp-hero .kdp-hero-art img { width: 100%; height: auto; display: block; }
.kdp-hero .kdp-eyebrow {
  display: inline-block; color: #FFC247; font-size: 0.72rem; font-weight: 700; letter-spacing: 0.14em;
  text-transform: uppercase; padding: 0.22rem 0.65rem; border-radius: 999px;
  background: rgba(255, 194, 71, 0.10); border: 1px solid rgba(255, 194, 71, 0.25);
}
.kdp-hero h2 {
  color: #FFFFFF; margin: 0.7rem 0 0.45rem; padding: 0; font-size: 2.05rem; font-weight: 800;
  letter-spacing: -0.025em; line-height: 1.15;
}
.kdp-hero h2 .hl { color: #FFC247; }
.kdp-hero p { color: #C9D4E8; margin: 0; font-size: 1.03rem; max-width: 40rem; }
.kdp-hero .kdp-tagline { margin-top: 0.9rem; font-size: 0.8rem; letter-spacing: 0.18em; color: #FF9F0A;
  font-weight: 700; text-transform: uppercase; }

/* ---- start cards: a coloured tile behind each icon ----------------------------------- */
[class*="st-key-card_start_"] h4 span[role="img"], [class*="st-key-studiocard_"] h4 span[role="img"] {
  display: inline-flex !important; align-items: center; justify-content: center; width: 2.1rem; height: 2.1rem;
  border-radius: 0.65rem; margin-right: 0.35rem; font-size: 1.2rem; vertical-align: middle !important;
  color: var(--kdp-accent-ink); background: linear-gradient(135deg, #FFC247, #FF9F0A);
  box-shadow: 0 6px 14px -6px rgba(255, 140, 10, 0.6);
}
.st-key-card_start_coloring h4 span[role="img"] { background: linear-gradient(135deg, #F9A8D4, #DB2777); color: #FFFFFF; }
.st-key-card_start_puzzle h4 span[role="img"] { background: linear-gradient(135deg, #6EE7B7, #16A765); color: #FFFFFF; }
.st-key-card_start_journal h4 span[role="img"] { background: linear-gradient(135deg, #93C5FD, #2563EB); color: #FFFFFF; }

/* ---- Creator Studio dashboard -------------------------------------------------------- */
.kdp-kpi { display: flex; flex-direction: column; gap: 0.15rem; }
.kdp-kpi .ic {
  display: inline-flex; align-items: center; justify-content: center; width: 2.4rem; height: 2.4rem;
  border-radius: 0.75rem; font-size: 1.2rem; margin-bottom: 0.45rem;
}
.kdp-kpi .ic.orange { background: var(--kdp-accent-soft); color: var(--kdp-accent); }
.kdp-kpi .ic.gold { background: rgba(255, 194, 71, 0.16); color: var(--kdp-gold-ink); }
.kdp-kpi .ic.green { background: var(--kdp-success-soft); color: var(--kdp-success); }
.kdp-kpi .ic.blue { background: var(--kdp-info-soft); color: #3B82F6; }
.kdp-kpi .lbl { color: var(--kdp-muted); font-size: 0.85rem; font-weight: 600; }
.kdp-kpi .val { color: var(--kdp-ink); font-size: 1.9rem; font-weight: 800; letter-spacing: -0.03em; line-height: 1.1; }
.kdp-kpi .val.na { font-size: 1.15rem; color: var(--kdp-muted); font-weight: 700; }
.kdp-kpi .sub { color: var(--kdp-muted); font-size: 0.82rem; line-height: 1.4; }
.kdp-panel-title { display: flex; align-items: center; gap: 0.5rem; font-weight: 750; font-size: 1.08rem;
  color: var(--kdp-ink); margin-bottom: 0.15rem; }
.kdp-thumb {
  width: 54px; height: 72px; border-radius: 6px; display: flex; align-items: center; justify-content: center;
  font-weight: 800; font-size: 1.1rem; color: #FFFFFF; flex: 0 0 auto; overflow: hidden;
  background: linear-gradient(150deg, #182744, #071225); border: 1px solid rgba(255, 194, 71, 0.30);
  box-shadow: 0 8px 16px -8px rgba(7, 18, 37, 0.55);
}
.kdp-thumb img { width: 100%; height: 100%; object-fit: cover; }
.kdp-row { display: flex; gap: 0.85rem; align-items: center; }
.kdp-row .grow { flex: 1 1 auto; min-width: 0; }
.kdp-check { display: flex; gap: 0.6rem; align-items: flex-start; padding: 0.45rem 0; border-bottom: 1px solid var(--kdp-line); }
.kdp-check:last-child { border-bottom: none; }
.kdp-check .dot { flex: 0 0 auto; width: 1.45rem; height: 1.45rem; border-radius: 999px; display: inline-flex;
  align-items: center; justify-content: center; font-size: 0.8rem; font-weight: 800; margin-top: 0.05rem; }
.kdp-check .dot.ok { background: var(--kdp-success-soft); color: var(--kdp-success); }
.kdp-check .dot.warn { background: var(--kdp-warning-soft); color: var(--kdp-warning); }
.kdp-check .dot.bad { background: var(--kdp-error-soft); color: var(--kdp-error); }
.kdp-check .dot.todo { background: var(--kdp-surface-2); color: var(--kdp-muted); border: 1px solid var(--kdp-line); }
.kdp-check .name { font-weight: 650; color: var(--kdp-ink); font-size: 0.93rem; }
.kdp-check .why { color: var(--kdp-muted); font-size: 0.82rem; line-height: 1.4; }
.kdp-verdict { display: flex; gap: 0.8rem; align-items: center; border-radius: 14px; padding: 0.9rem 1rem; }
.kdp-verdict .m { flex: 0 0 auto; width: 2.3rem; height: 2.3rem; border-radius: 999px; display: inline-flex;
  align-items: center; justify-content: center; font-weight: 800; font-size: 1.25rem; color: #FFFFFF; }
.kdp-verdict .h { font-weight: 800; font-size: 1.25rem; line-height: 1.25; color: var(--kdp-ink); }
.kdp-verdict .s { color: var(--kdp-ink); font-size: 0.95rem; line-height: 1.45; margin-top: 0.15rem; }
.kdp-verdict.yes { background: var(--kdp-success-soft); } .kdp-verdict.yes .m { background: var(--kdp-success); }
.kdp-verdict.maybe { background: var(--kdp-warning-soft); } .kdp-verdict.maybe .m { background: var(--kdp-warning); }
.kdp-verdict.no { background: var(--kdp-error-soft); } .kdp-verdict.no .m { background: var(--kdp-error); }
.kdp-verdict.wait { background: var(--kdp-info-soft); } .kdp-verdict.wait .m { background: #3B82F6; }
.kdp-status { display: inline-flex; align-items: center; gap: 0.4rem; font-size: 0.85rem; font-weight: 650; }
.kdp-status .led { width: 0.55rem; height: 0.55rem; border-radius: 999px; display: inline-block; }
.kdp-status .led.on { background: var(--kdp-success); box-shadow: 0 0 0 3px var(--kdp-success-soft); }
.kdp-status .led.off { background: var(--kdp-muted); }
.kdp-status .led.wait { background: var(--kdp-warning); box-shadow: 0 0 0 3px var(--kdp-warning-soft); }
.kdp-bar { height: 6px; border-radius: 999px; background: var(--kdp-surface-2); border: 1px solid var(--kdp-line);
  overflow: hidden; margin-top: 0.3rem; }
.kdp-bar > span { display: block; height: 100%; background: linear-gradient(90deg, var(--kdp-accent), var(--kdp-gold)); }
.kdp-topbar-hello { font-size: 1.55rem; font-weight: 800; letter-spacing: -0.02em; color: var(--kdp-ink); line-height: 1.2; }
.kdp-topbar-sub { color: var(--kdp-muted); font-size: 0.9rem; }

/* ---- small pills (book stage, status) ------------------------------------------------ */
.kdp-pill {
  display: inline-block; padding: 0.14rem 0.62rem; border-radius: 999px; font-size: 0.76rem; font-weight: 650;
  background: var(--kdp-accent-soft); color: var(--kdp-gold-ink); border: 1px solid var(--kdp-line);
  white-space: nowrap; letter-spacing: 0.01em;
}
.kdp-pill.done { background: var(--kdp-success-soft); color: var(--kdp-success); }
.kdp-pill.wait { background: var(--kdp-warning-soft); color: var(--kdp-warning); }
.kdp-pill.color { background: var(--kdp-info-soft); color: #3B82F6; }
.kdp-pill.bad { background: var(--kdp-error-soft); color: var(--kdp-error); }
.kdp-book-title { font-weight: 700; font-size: 1.06rem; line-height: 1.3; letter-spacing: -0.01em; color: var(--kdp-ink);
  overflow-wrap: anywhere; }
.kdp-muted { color: var(--kdp-muted); font-size: 0.9rem; }

/* ---- step-by-step bar (Create a book) ---------------------------------------------- */
.kdp-steps { display: flex; flex-wrap: wrap; gap: 0.4rem 0.5rem; margin: 0.2rem 0 0.1rem; }
.kdp-step {
  display: inline-flex; align-items: center; gap: 0.45rem; padding: 0.3rem 0.8rem 0.3rem 0.35rem;
  border-radius: 999px; background: var(--kdp-surface); border: 1px solid var(--kdp-line); color: var(--kdp-muted);
  font-size: 0.86rem; box-shadow: var(--kdp-shadow-sm);
}
.kdp-step .n {
  display: inline-flex; width: 1.45rem; height: 1.45rem; border-radius: 999px; align-items: center;
  justify-content: center; font-weight: 700; font-size: 0.78rem; background: var(--kdp-surface-2); color: var(--kdp-muted);
}
.kdp-step.done { color: var(--kdp-success); background: var(--kdp-success-soft); }
.kdp-step.done .n { background: var(--kdp-success); color: #FFFFFF; }
.kdp-step.now { color: var(--kdp-ink); border-color: var(--kdp-accent); background: var(--kdp-accent-soft); font-weight: 700;
  box-shadow: 0 4px 14px -4px rgba(255, 140, 10, 0.35); }
.kdp-step.now .n { background: linear-gradient(135deg, var(--kdp-gold), var(--kdp-accent)); color: var(--kdp-accent-ink); }

/* ---- book page: header card and numbered sections ---------------------------------- */
[class*="st-key-kdp_head_"] {
  background: var(--kdp-surface); border-radius: 1.1rem;
  border-color: var(--kdp-line) !important; box-shadow: var(--kdp-shadow-md); padding: 0.4rem 0.3rem;
}
[class*="st-key-kdp_head_"] [data-testid="stImage"] img {
  border-radius: 0.35rem; box-shadow: 0 2px 4px rgba(16, 26, 48, 0.08), 0 14px 28px -14px rgba(16, 26, 48, 0.45);
}
.kdp-head-title {
  font-weight: 800; font-size: 1.5rem; line-height: 1.2; letter-spacing: -0.02em; color: var(--kdp-ink);
}
.kdp-section { display: flex; align-items: center; gap: 0.7rem; margin: 1.6rem 0 0.2rem; }
.kdp-section .n {
  display: inline-flex; align-items: center; justify-content: center; flex: 0 0 auto; width: 2rem; height: 2rem;
  border-radius: 999px; font-weight: 800; font-size: 0.95rem; color: var(--kdp-accent-ink);
  background: linear-gradient(135deg, var(--kdp-gold), var(--kdp-accent)); box-shadow: 0 6px 14px -6px rgba(255, 140, 10, 0.6);
}
.kdp-section .t { font-weight: 700; font-size: 1.45rem; letter-spacing: -0.02em; color: var(--kdp-ink); }

/* ---- footer line ----------------------------------------------------------------------- */
.kdp-footer {
  margin-top: 1.6rem; padding-top: 1rem; border-top: 1px solid var(--kdp-line); color: var(--kdp-muted);
  font-size: 0.8rem; display: flex; flex-wrap: wrap; gap: 0.3rem 1rem; justify-content: space-between;
}

/* ---- sign-in card -------------------------------------------------------------------- */
.st-key-gate_card {
  background: var(--kdp-surface); border-radius: 1.4rem; padding: 0.8rem 0.8rem 0.3rem;
  border-color: var(--kdp-line) !important;
  box-shadow: 0 2px 6px rgba(16, 26, 48, 0.05), 0 30px 60px -24px rgba(7, 18, 37, 0.45);
}
.st-key-gate_card [data-testid="stForm"] { border: none; padding: 0; background: transparent; box-shadow: none; }
.kdp-gate-brand { text-align: center; margin: 0.6rem 0 0.1rem; }
.kdp-gate-brand img { width: 3.6rem; height: 3.6rem; filter: drop-shadow(0 10px 18px rgba(255, 140, 10, 0.40)); }
.st-key-gate_card h1 { text-align: center; font-size: 1.65rem; font-weight: 800; letter-spacing: -0.02em; }
.st-key-gate_card [data-testid="stCaptionContainer"] { text-align: center; }
.st-key-gate_card h3 { font-size: 1.12rem; margin-top: 0.6rem; }

/* ---- motion: a gentle fade-in, off for people who ask for less motion ----------------- */
@keyframes kdp-rise { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
.kdp-hero, .st-key-gate_card { animation: kdp-rise 0.45s var(--kdp-ease) both; }
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { animation: none !important; transition: none !important; }
}

/* ---- no sideways scrolling on narrow screens ------------------------------------------ */
[data-testid="stMain"] { overflow-x: hidden; }
[data-testid="stMarkdownContainer"], .kdp-muted { overflow-wrap: anywhere; }

/* ---- tablets --------------------------------------------------------------------------- */
@media (max-width: 1024px) {
  .kdp-hero .kdp-hero-art { flex-basis: 200px; }
  .kdp-hero h2 { font-size: 1.75rem; }
}

/* ---- phones -------------------------------------------------------------------------- */
@media (max-width: 640px) {
  [data-testid="stMainBlockContainer"] { padding-top: 1.2rem; padding-left: 0.9rem; padding-right: 0.9rem; }
  .kdp-hero { padding: 1.4rem 1.25rem; border-radius: 1rem; }
  .kdp-hero .kdp-hero-art { display: none; }
  .kdp-hero h2 { font-size: 1.5rem; }
  .kdp-kpi .val { font-size: 1.6rem; }
  .kdp-topbar-hello { font-size: 1.3rem; }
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
  /* Dashboard: the four performance cards two by two. */
  .st-key-kpirow_studio [data-testid="stHorizontalBlock"] { flex-wrap: wrap; gap: 0.6rem; }
  .st-key-kpirow_studio [data-testid="stColumn"] {
    flex: 0 0 calc(50% - 0.3rem) !important; width: calc(50% - 0.3rem) !important;
    min-width: calc(50% - 0.3rem) !important;
  }
  /* top bar on a phone: greeting, then search / alerts / AI on one row */
  .st-key-studiocard_topbar [data-testid="stHorizontalBlock"] { flex-wrap: wrap; gap: 0.45rem; }
  .st-key-studiocard_topbar [data-testid="stColumn"] {
    flex: 0 0 100% !important; width: 100% !important; min-width: 100% !important;
  }
  .st-key-studiocard_topbar [data-testid="stColumn"] [data-testid="stColumn"] {
    flex: 0 0 calc(33.33% - 0.3rem) !important; width: calc(33.33% - 0.3rem) !important;
    min-width: calc(33.33% - 0.3rem) !important;
  }
  .st-key-studiocard_topbar [data-testid="stPopover"] button { padding-left: 0.3rem; padding-right: 0.3rem; }
}
</style>
"""


MODES = ("light", "dark")


def current_mode(preferred: str | None = None) -> str:
    """The mode Streamlit is drawing: what the browser reports, else the owner's saved choice, else light."""
    try:
        reported = st.context.theme.type
    except Exception:  # no browser connection (some tests)
        reported = None
    if reported in MODES:
        return reported
    return preferred if preferred in MODES else "light"


def stylesheet(mode: str) -> str:
    """The CSS for one mode: its tokens, then the shared rules."""
    tokens = TOKENS[mode if mode in MODES else "light"]
    return CSS.replace("<style>", "<style>\n:root {" + tokens + "}", 1)


def apply(preferred: str | None = None) -> None:
    """Add the app's styling to this page (once per script run; it adds no visible element)."""
    st.html(stylesheet(current_mode(preferred)))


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


def told_apart(books: list[tuple[str, str]]) -> dict[str, str]:
    """Names for a list to pick from. A list goes by the words on the screen, so two books with one title get a number."""
    names: dict[str, str] = {}
    seen: dict[str, int] = {}
    for key, name in books:
        seen[name] = seen.get(name, 0) + 1
        names[key] = name if seen[name] == 1 else f"{name} ({seen[name]})"
    return names


def plural(n: int, one: str, many: str | None = None) -> str:
    """A count with the right form of the word: "1 fix", "2 fixes", "1 finding", "4 findings"."""
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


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
