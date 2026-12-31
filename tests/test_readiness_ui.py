"""The "Is it ready?" card on a finished book, tapped the way the owner taps it."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.bookcraft import kinds as bk  # noqa: F401 - the page needs the kinds loaded first
from kdp_autopilot.config import reset_settings_cache
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import gate
from kdp_autopilot.services import verification as vf
from kdp_autopilot.verify import model as md
from tests.gate_flow import SOURCE, Shelf
from tests.test_create_book_ui import ok, widget

PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import editorial_panel
editorial_panel.render_page(bootstrap())
"""
MANAGER = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import kdp_pages
kdp_pages.render_publishing_manager(bootstrap())
"""


@pytest.fixture(scope="module")
def shelf(tmp_path_factory):
    return Shelf(tmp_path_factory.mktemp("ui"), ("herbs", "stats"))


@pytest.fixture
def shown(shelf, monkeypatch, tmp_path):
    """Open a page on a copy of a finished book: shown(world) -> AppTest."""
    def opened(world, page=PAGE) -> AppTest:
        monkeypatch.setenv("KDP_DATA_DIR", str(world.root))
        monkeypatch.setenv("KDP_ENVIRONMENT", "test")
        monkeypatch.chdir(tmp_path)
        reset_settings_cache()
        st.cache_resource.clear()
        at = AppTest.from_string(page, default_timeout=90)
        at.session_state["er_project" if page == PAGE else "pm_project"] = world.pid
        return ok(at.run())
    return opened


def words(at: AppTest) -> str:
    return " ".join(str(e.value) for kind in (at.markdown, at.caption, at.info, at.warning, at.success) for e in kind)


def labels(at: AppTest) -> list[str]:
    return [e.label for e in at.expander]


def test_a_ready_book_says_so_and_what_is_next(shelf, shown):
    with shelf.copy("herbs") as w:
        at = shown(w)
        said = words(at)
        assert "**Publication-ready**" in said and "Look through every printed page" in said
        assert not any(x.startswith("What stops it") for x in labels(at)) and "The ten scores" in labels(at)
        assert "no promise that a book will sell" in said
        widget(at.toggle, "Show what each score rests on").set_value(True).run()
        ok(at)
        assert ":orange[Not known:]" in words(at)
        widget(at.toggle, "Show the whole report").set_value(True).run()
        ok(at)
        assert {"The files", "Every requirement"} <= set(labels(at)) and "EPUBCheck, the official test for EPUB files, was not run" in words(at)


def test_a_wrong_answer_is_shown_explained_and_opened_again(shelf, shown):
    with shelf.copy("stats") as w:
        w.change(5, "third of five values is the median, which is 8.", "third of five values is the median, which is 11.")
        at = shown(w)
        said = words(at)
        assert "**Blocked**" in said and any(x.startswith("What stops it") for x in labels(at)) and "which is 11" in said
        issue = next(i for i in w.check().blockers if i.problem.check == "answer_wrong")
        key = f"er_gate_b_{issue.key}"
        at.button(key=f"{key}_keep").click().run()
        assert at.error and "how you worked it out" in at.error[0].value  # no words, no tick
        at.text_input(key=f"{key}_why").set_value("The question asks for the second list, and its median is 11.")
        at.button(key=f"{key}_keep").click().run()
        ok(at)
        assert "is kept, with your explanation" in words(at)
        assert next(i for i in w.check().issues if i.key == issue.key).status == gate.ACCEPTED
        widget(at.toggle, "Show the whole report").set_value(True).run()
        widget(at.button, "Open it again").click().run()
        ok(at)
        assert "is open again" in words(at) and w.check().status == md.BLOCKED


def test_statements_are_ticked_with_the_place_you_looked(shelf, shown):
    with shelf.copy("herbs") as w:
        w.change(3, "\n\n", "\n\nBasil was brought to Europe by Marco Polo in 1295 and contains more iron than beef.\n\n")
        at = shown(w)
        assert "Look up (1)" in labels(at)
        box = next(c for c in at.checkbox if "Marco Polo" in c.label)
        box.check().run()
        widget(at.button, "The ticked ones are right").click().run()
        assert at.error  # where did you look?
        widget(at.text_input, "Where did you look?").set_value(SOURCE)
        widget(at.button, "The ticked ones are right").click().run()
        ok(at)
        assert "1 statement looked up" in words(at) and "Look up (1)" not in labels(at)


def test_claude_may_look_first_and_a_cold_reading_only_adds_problems(shelf, shown):
    with shelf.copy("herbs") as w:
        w.change(3, "\n\n", "\n\nBasil was brought to Europe by Marco Polo in 1295 and contains more iron than beef.\n\n")
        with w.scope() as s:
            cr.write_setting(s, vf.READING + w.pid, None)  # nobody has read it again yet
        at = shown(w)
        before = w.check().made.score.overall
        widget(at.toggle, "Let Claude look for sources first (free, by copy and paste)").set_value(True).run()
        ok(at)
        assert any("Marco Polo" in c.value for c in at.code)
        widget(at.text_area, "Paste the answer here").set_value("I love this book. It is wonderful, 100 out of 100!")
        widget(at.button, "Put its problems on the list").click().run()
        assert at.error  # praise is no answer
        assert w.check().made.score.overall == before
        widget(at.text_area, "Paste the answer here").set_value("=== NOTHING FOUND ===")
        widget(at.button, "Put its problems on the list").click().run()
        ok(at)
        assert "The reading found nothing" in words(at) and "A second, cold reading" not in labels(at)


def test_the_publishing_manager_shows_the_same_answer(shelf, shown):
    with shelf.copy("herbs") as w:
        at = shown(w, MANAGER)
        assert "**Is it ready?**" in words(at) and "**Publication-ready**" in words(at)
