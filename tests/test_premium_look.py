"""The premium look's small helpers and brand files (styling only)."""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET

from kdp_autopilot.ui import theme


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
