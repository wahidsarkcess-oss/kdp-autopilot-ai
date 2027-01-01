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
from kdp_autopilot.ui import facts_panel
from kdp_autopilot.verify import model as md
from tests.gate_flow import Shelf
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


def line_of(at: AppTest, start: str) -> str:
    """The line that the prompt on the page asks Claude to start its answer with (which chapters or statements it holds)."""
    return next(x for c in at.code for x in str(c.value).splitlines() if x.startswith(start))


def test_a_ready_book_says_so_and_what_is_next(shelf, shown):
    with shelf.copy("herbs") as w:
        at = shown(w)
        said = words(at)
        assert "**Technically ready**" in said and "Look through every printed page" in said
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
        assert "Tick the box to confirm" in at.error[0].value
        at.checkbox(key=f"{key}_sure").check()
        at.button(key=f"{key}_keep").click().run()
        assert "what proves it" in at.error[0].value  # a sum needs more than a reason
        at.text_input(key=f"{key}_proof").set_value("The second list: 9, 10, 11, 12, 13, whose middle value is 11.")
        at.button(key=f"{key}_keep").click().run()
        ok(at)
        assert "is an accepted exception" in words(at)
        assert next(i for i in w.check().issues if i.key == issue.key).status == gate.ACCEPTED
        widget(at.toggle, "Show the whole report").set_value(True).run()
        widget(at.button, "Open it again").click().run()
        ok(at)
        assert "is open again" in words(at) and w.check().status == md.BLOCKED


CLAIM = "Basil was brought to Europe by Marco Polo in 1295 and contains more iron than beef."


def panel(w) -> str:
    """The start of the keys of the one open statement's panel."""
    r = w.check()
    return "er_gate_fx_f" + r.made.evidence.waiting[0].key[:14]


def test_each_statement_has_its_own_panel_and_its_own_source(shelf, shown):
    with shelf.copy("herbs") as w:
        w.change(3, "\n\n", f"\n\n{CLAIM}\n\n")
        at = shown(w)
        assert "#### Facts and their sources (1 to do)" in words(at) and any("Not checked" in x and "Marco Polo" in x for x in labels(at))
        key = panel(w)
        at.selectbox(key=f"{key}_do").set_value(facts_panel.READ).run()
        assert at.button(key=f"{key}_read_go").disabled
        at.text_input(key=f"{key}_r_org_new").set_value("Test data: Royal Horticultural Society")
        at.text_input(key=f"{key}_r_title_new").set_value("Basil")
        at.text_input(key=f"{key}_r_url_new").set_value("https://www.rhs.org.uk/basil")
        at.radio(key=f"{key}_verdict").set_value("It says something else").run()
        at.checkbox(key=f"{key}_sure").check().run()
        at.button(key=f"{key}_read_go").click().run()
        ok(at)
        r = w.check()
        assert r.status == md.BLOCKED and any("Contradicted by source" in x for x in labels(at))
        # correct it where it stands
        at.selectbox(key=f"{key}_do").set_value(facts_panel.CORRECT).run()
        at.text_area(key=f"{key}_new_0").set_value("Basil came to Europe from Asia, long before the Middle Ages.")
        at.checkbox(key=f"{key}_unlock").check()
        at.checkbox(key=f"{key}_put").check().run()
        at.button(key=f"{key}_fix_go").click().run()
        ok(at)
        assert "the old words are gone" in words(at) and CLAIM not in w.text(3) and "long before the Middle Ages" in w.text(3)
        assert not any(i.problem.check == "fact_wrong" for i in w.check().blockers)


def test_all_statements_go_through_three_steps_by_copy_and_paste(shelf, shown):
    with shelf.copy("herbs") as w:
        w.change(3, "\n\n", f"\n\n{CLAIM}\n\n")
        at = shown(w)
        step = at.segmented_control if hasattr(at, "segmented_control") else at.button_group
        step(key="er_gate_fx_step").set_value("1").run()
        ok(at)
        assert any("Marco Polo" in c.value and "Search the web" in c.value for c in at.code)
        answer = "1 | wrong | Test Herb Society | Basil | https://example.org/basil | 2020 | Basil came much earlier. | Basil came to Europe in ancient times."
        at.text_area(key="er_gate_fx_all_look_answer").set_value(answer)
        at.button(key="er_gate_fx_all_look_read").click().run()
        assert any("LIST line" in e.value for e in at.error)  # without it, nobody knows which statement "1" was when the prompt was copied
        at.text_area(key="er_gate_fx_all_look_answer").set_value(f"{line_of(at, '=== LIST')}\n{answer}")
        at.button(key="er_gate_fx_all_look_read").click().run()
        ok(at)
        said = words(at)
        assert "Nobody has opened these sources yet" in said and any("Source suggested" in x for x in labels(at))
        assert w.check().made.evidence.tally.human >= 10 and w.check().status == md.BLOCKED


def test_a_cold_reading_only_adds_problems(shelf, shown):
    with shelf.copy("herbs") as w:
        w.change(3, "\n\n", "\n\nBasil was brought to Europe by Marco Polo in 1295 and contains more iron than beef.\n\n")
        with w.scope() as s:
            cr.write_setting(s, vf.READING + w.pid, None)  # nobody has read it again yet
        at = shown(w)
        before = w.check().made.score.overall
        code = line_of(at, "=== READING")
        widget(at.text_area, "Paste the answer here").set_value(f"{code}\nI love this book. It is wonderful, 100 out of 100!")
        widget(at.button, "Put its problems on the list").click().run()
        assert at.error  # praise is no answer
        assert w.check().made.score.overall == before
        widget(at.text_area, "Paste the answer here").set_value("=== NOTHING FOUND ===")
        widget(at.button, "Put its problems on the list").click().run()
        assert any("READING line" in e.value for e in at.error)  # without it, nobody knows which chapters were read
        widget(at.text_area, "Paste the answer here").set_value(f"{code}\n=== NOTHING FOUND ===")
        widget(at.button, "Put its problems on the list").click().run()
        ok(at)
        assert "The reading found nothing" in words(at) and "A second, cold reading" not in labels(at)


def test_the_publishing_manager_shows_the_same_answer(shelf, shown):
    with shelf.copy("herbs") as w:
        at = shown(w, MANAGER)
        assert "**Is it ready?**" in words(at) and "**Technically ready**" in words(at)
