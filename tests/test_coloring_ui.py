"""Headless test of the Coloring book page: from a blank form to downloadable print files."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services.bootstrap import bootstrap

SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import coloring_page
coloring_page.render_coloring_book(bootstrap())
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    yield ctx
    ctx.engine.dispose()


def widget(elements, label):
    return next(e for e in elements if e.label == label)


def ok(at: AppTest) -> AppTest:
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    return at


def _pages(ctx):
    with session_scope(ctx.session_factory) as s:
        book = cs.list_books(s)[0]
        return book.id, cs.pages_of(book), book.built_at


def test_owner_makes_a_coloring_book_from_the_page(env):
    at = AppTest.from_string(SCRIPT, default_timeout=120).run()
    ok(at)
    widget(at.button, "Draw the pages").click().run()
    assert any("title is required" in e.value for e in at.error)

    # A form sends its values together when its button is pressed.
    widget(at.text_input, "Title").input("Calm Patterns")
    widget(at.text_input, "Author name (as it should show on the cover)").input("Ama Mensah")
    widget(at.number_input, "Number of designs").set_value(4)
    widget(at.multiselect, "Pattern styles (pick one or more)").select("quilt")
    widget(at.button, "Draw the pages").click().run()
    ok(at)
    assert any("4 designs drawn" in s.value for s in at.success)
    book_id, pages, _ = _pages(env)
    assert len(pages) == 4 and {p.style for p in pages} == {"mandala", "quilt"}
    assert [n.type for n in at.main].count("image") == 9  # four designs, the cover, the cover in the header, three cover designs

    at.button(key=f"cl_new_{book_id}_1").click().run()
    ok(at)
    _, after, _ = _pages(env)
    assert after[1].seed != pages[1].seed and after[0] == pages[0]

    widget(at.button, "Make the book files").click().run()
    ok(at)
    assert any("The files are ready" in s.value for s in at.success)
    labels = [b.label for b in at.get("download_button")]
    assert labels == [f"Download {label}" for _, _, label in cs.FILE_KINDS.values()]
    assert _pages(env)[2] is not None

    at.button(key=f"cl_all_{book_id}").click().run()
    ok(at)
    assert any("Press “Make the book files” again" in w.value for w in at.warning)
