"""The premium look's small helpers and brand files (styling only)."""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET

from kdp_autopilot.ui import theme
from tests.test_kdp_ui import env  # noqa: F401  (a fixture)


def test_the_wordmark_needs_no_font():
    """An SVG shown as a picture can't use the page's fonts: the wordmark must be outlines, not <text>."""
    root = ET.fromstring(theme.LOGO.read_text(encoding="utf-8"))
    tags = {el.tag.split("}")[-1] for el in root.iter()}
    assert "text" not in tags and "tspan" not in tags and "path" in tags


def test_brand_mark_is_a_picture_of_the_app_icon():
    mark = theme.brand_mark()
    assert mark.startswith('<img src="data:image/svg+xml;base64,') and "<svg" not in mark
    data = mark.split("base64,", 1)[1].split('"', 1)[0]
    assert base64.b64decode(data) == theme.ICON.read_bytes()


def test_footer_escapes_its_text(monkeypatch):
    shown = []
    monkeypatch.setattr(theme.st, "html", shown.append)
    theme.footer("v1", "<b>x</b> & y")
    assert shown == ['<div class="kdp-footer"><span>v1</span><span>&lt;b&gt;x&lt;/b&gt; &amp; y</span></div>']


def test_motion_respects_reduced_motion_and_nothing_is_downloaded():
    assert "prefers-reduced-motion: reduce" in theme.CSS
    assert "http://" not in theme.CSS and "https://" not in theme.CSS and "@import" not in theme.CSS


# --- book page header: the journey bar agrees with the Home card --------------------------------------------

def test_journey_follows_the_book(session_factory, settings):
    from kdp_autopilot.db.session import session_scope
    from kdp_autopilot.services import coloring as cs
    from kdp_autopilot.services import home
    from tests import coloring_flow as cf

    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = cs.create_book(s, title="Calm Patterns", author="Test Author", styles=["mandala"], designs=2)
        journey = home.made_book_journey(s, book)
        assert journey.steps[0] == "Pages" and journey.current == 1 and journey.done == {0}
        cs.build_files(s, book, root)
        assert home.made_book_journey(s, book).current == 2
        book_id = book.id
    cf.save_listing(session_factory, root, book_id)
    with session_scope(session_factory) as s:
        book = cs.get_book(s, book_id)
        assert home.made_book_journey(s, book).current == 3
        assert home.made_book_card(s, book).stage == "Listing ready"


def test_section_heading_is_escaped(monkeypatch):
    shown = []
    monkeypatch.setattr(theme.st, "html", shown.append)
    theme.section(2, "Your <designs>")
    assert shown == ['<div class="kdp-section"><span class="n">2</span><span class="t">Your &lt;designs&gt;</span>'
                     '</div>']


def test_book_page_shows_the_header_with_the_next_step(env):  # noqa: F811 (pytest fixture)
    from streamlit.testing.v1 import AppTest

    from tests import coloring_flow as cf
    from tests.test_series_and_copy import COLORING

    cf.built_book(env.session_factory, env.settings.resolved_data_dir)
    at = AppTest.from_string(COLORING, default_timeout=120).run()
    assert not at.exception, at.exception
    markdown = " ".join(m.value for m in at.markdown)
    assert "**4 designs**" in markdown and "**Next:** Write its KDP listing" in markdown
    assert any(e.label.startswith("Change the title, author") for e in at.expander)
