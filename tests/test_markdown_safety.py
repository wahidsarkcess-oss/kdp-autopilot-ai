"""Pasted, imported and Claude-written text is shown as text: no remote pictures, no surprise formatting."""

from __future__ import annotations

import re

from kdp_autopilot.ui import theme
from tests.conftest import PROJECT_ROOT

UI = PROJECT_ROOT / "kdp_autopilot" / "ui"


def test_md_shows_text_exactly_and_loads_nothing():
    title = "![x](http://example.invalid/t.png) *Bold* #1 :red[hi] $5 [link](http://example.invalid)"
    escaped = theme.md(title)
    assert "![" not in escaped and "](" not in escaped and ":red[" not in escaped
    # Removing the escapes gives back exactly what was typed (new lines become spaces).
    assert re.sub(r"\\(.)", r"\1", escaped) == title
    assert theme.md("line one\nline two") == "line one line two"
    assert theme.md(42) == "42"


def test_no_images_keeps_markdown_but_turns_pictures_off():
    text = "# Chapter\n\n**bold** and [a link](http://example.invalid)\n\n![pic](http://example.invalid/p.png)"
    safe = theme.no_images(text)
    assert "**bold**" in safe and "[a link](http://example.invalid)" in safe
    assert "![pic]" not in safe and "!\\[pic]" in safe
    assert theme.no_images("![a][ref]\n\n[ref]: http://example.invalid/p.png").startswith("!\\[a]")


def test_pasted_titles_are_escaped_where_they_are_shown():
    """The places that show pasted best-seller titles and Claude's plans go through theme.md."""
    dashboard = (UI / "dashboard_pages.py").read_text(encoding="utf-8")
    assert 'st.markdown(f"- {theme.md(o.title)}"' in dashboard
    factory = (UI / "factory_pages.py").read_text(encoding="utf-8")
    assert "{theme.md(ch.title)}**: {theme.md(ch.summary)}" in factory
    create = (UI / "create_book_page.py").read_text(encoding="utf-8")
    assert "st.markdown(theme.no_images(text))" in create
    for name in ("research_pages.py", "analytics_pages.py"):
        assert "st.markdown(markdown)" not in (UI / name).read_text(encoding="utf-8")
