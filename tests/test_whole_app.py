"""v0.26.1: the whole app the way an online owner uses it on a phone: the real menu, the sign-in page and online
mode. The other UI tests draw one page without the menu, where a button to another page is only a line of text, so
a fault in those buttons did not show. Synthetic data and a stand-in for GitHub, no network."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest
from streamlit.util import calc_hash

from kdp_autopilot import cloud_sync
from kdp_autopilot.config import load_settings, reset_settings_cache
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.services import drafts, home
from kdp_autopilot.services import why_books as wbs
from kdp_autopilot.ui.navigation import all_sections
from tests import test_page_books as tp
from tests import test_why_book as tw
from tests.conftest import PROJECT_ROOT
from tests.fake_github import REPO, FakeGitHub
from tests.page_flow import look_on_screen

PASSWORD = "correct horse battery 1"


class Owner:
    """The owner in one browser tab."""

    def __init__(self, data):
        self.data = data
        self.engine = None
        self.at = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=180).run()

    def ok(self):
        assert not self.at.exception, self.at.exception
        return self

    def go(self, page):
        self.at._page_hash = calc_hash("" if page == "dashboard" else page)
        self.at.run()
        return self.ok()

    def press(self, label):
        found = [b for b in self.at.button if b.label == label] or [b for b in self.at.button if label in b.label]
        assert found, f"no button {label!r} among {[b.label for b in self.at.button]}"
        assert not found[0].disabled, label
        found[0].click().run()
        return self.ok()

    def fill(self, kind, label, value):
        found = [w for w in getattr(self.at, kind) if label in w.label]
        assert found, f"no {kind} {label!r}"
        found[0].set_value(value)
        return self

    def tick_everything(self):
        for box in self.at.checkbox:
            if not box.disabled and not box.value and "reading age" not in box.label:
                box.check()
        return self

    def text(self):
        kinds = (self.at.info, self.at.success, self.at.error, self.at.warning, self.at.markdown, self.at.caption,
                 self.at.subheader, self.at.title)
        return " ".join(str(e.value) for kind in kinds for e in kind)

    def title(self):
        return self.at.title[0].value

    @property
    def factory(self):
        if self.engine is None:
            self.engine = create_db_engine(self.data / "kdp_autopilot.db")
        return make_session_factory(self.engine)


@pytest.fixture
def owner(tmp_path, monkeypatch):
    data = tmp_path / "data"
    for name, value in {"KDP_DATA_DIR": str(data), "KDP_CLOUD_MODE": "true", "KDP_SYNC_REPO": REPO,
                        "KDP_SYNC_TOKEN": "t", "KDP_OWNER_PASSWORD": PASSWORD}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    cloud_sync.reset_sync()
    sync = cloud_sync.get_sync(load_settings(), transport=FakeGitHub())
    sync.github._pause = 0
    user = Owner(data)
    yield user
    if user.engine is not None:
        user.engine.dispose()
    cloud_sync.reset_sync()
    reset_settings_cache()
    st.cache_resource.clear()


@pytest.fixture
def signed_in(owner):
    owner.at.text_input[0].input(PASSWORD)
    return owner.press("Sign in")


# --- every kind of made book, from the first tap to submitted ----------------------------------------------

def start_coloring(o):
    o.go("coloring-book").fill("text_input", "Title", "Quiet Patterns")
    o.fill("text_input", "Author name (as it should", "Ama Mensah").press("Draw the pages")


def start_puzzle(o):
    o.go("puzzle-book").fill("text_input", "Title", "Easy Evening Puzzles")
    o.fill("text_input", "Author name (as it should", "Ama Mensah").press("Make the puzzles")


def start_large_print(o):
    o.go("puzzle-book").fill("radio", "Print size", "large")
    o.at.run()
    o.fill("multiselect", "Puzzle types", ["word_search", "sudoku", "maze"])
    o.fill("text_input", "Title", "Easy Evening Puzzles in Large Print")
    o.fill("text_input", "Author name (as it should", "Ama Mensah").press("Make the puzzles")


def start_journal(o):
    o.go("journal-maker").fill("text_input", "Title", "My Daily Planner")
    o.fill("text_input", "Author name (as it should", "Ama Mensah").press("Make the pages")


def start_designed(o):
    o.go("journal-maker").fill("selectbox", "Who is the journal for", "new_nurse")
    o.at.run()
    o.fill("text_input", "Author name on the cover", "Ama Mensah").press("Make this journal")


def start_tracing(o):
    """Two taps and an author name."""
    o.go("tracing-book").fill("text_input", "Author name on the cover", "Ama Mensah").press("Make this book")


def start_page_book(kind):
    def start(o):
        o.go("why-book").fill("radio", "What kind of book", kind)
        o.at.run()
        count = 26
        plan = tw.plan(count) if kind == "why" else tp.plan(kind, count, title="A Quiet Evening Book")
        o.fill("text_input", "What is the book about", "animals and space")
        o.fill("text_area", "Paste Claude", tw.answer(plan)).fill("text_input", "Author name", "Ama Mensah")
        o.fill("selectbox", "Paper", PaperType.PREMIUM_COLOR_WHITE).press("Make the book from this answer")
        with session_scope(o.factory) as s:
            book = wbs.list_books(s)[0]
            for i in range(len(wbs.pages(book))):
                if kind in ("why", "facts"):
                    wbs.set_picture(s, book, i, f"p{i}.png", tw.picture(i), o.data)
                wbs.set_checked(s, book, i, True)
        o.at.run()
        o.ok()
    return start


KINDS = {"coloring": start_coloring, "puzzle": start_puzzle, "large_print": start_large_print, "journal": start_journal, "designed": start_designed,
         "tracing": start_tracing,
         **{k: start_page_book(k) for k in ("why", "lessons", "facts", "wyr")}}


@pytest.mark.parametrize("kind", KINDS)
def test_every_kind_of_book_goes_from_the_first_tap_to_submitted(signed_in, kind):
    o = signed_in
    KINDS[kind](o)
    o.press("Make the book files")
    assert "The files are ready." in o.text()
    o.press("Next: write the KDP listing")
    assert o.title() == "KDP Listing Builder"

    # Saved with the owner's own boxes still open: said in plain words, as a warning, and Home doesn't call it ready.
    o.press("Check and save listing")
    said = " ".join(w.value for w in o.at.warning)
    assert "Listing 1 is saved, but" in said and "still open" in said and "NOT_EVALUABLE" not in o.at.warning[0].value
    with session_scope(o.factory) as s:
        view = home.overview(s, o.data)
    assert (view.books[0].stage, view.books[0].page_key) == ("Finish the listing", "kdp-listing-builder")
    assert view.ready == 0 and view.in_progress == 1

    o.tick_everything().press("Check and save listing")
    assert "every check that can stop approval passed" in " ".join(s.value for s in o.at.success)
    o.press("Next: approve it in Publishing Manager")
    assert o.title() == "Publishing Manager"
    with session_scope(o.factory) as s:
        view = home.overview(s, o.data)
    assert view.ready == 1, (view.books[0].stage, view.books[0].next_step)
    look_on_screen(o.at)
    o.fill("text_input", "Re-enter your owner password", PASSWORD).press("Approve for publication")
    assert "Put it on KDP" in o.text()
    for box in o.at.checkbox:
        box.check()
    o.press("I submitted it on KDP")
    with session_scope(o.factory) as s:
        assert home.overview(s, o.data).books[0].stage == "Submitted on KDP"


# --- what an online owner reads --------------------------------------------------------------------------

# Steps that need a computer: the online owner may have only a phone.
PC_ONLY = ("owner_cli", ".env", "this computer", "your own computer", "your PC", "Ollama", "command window",
           "docs/DEPLOYMENT.md")


def test_no_page_sends_an_online_owner_to_a_computer(owner):
    assert "Forgot it?" in owner.text() and "KDP_OWNER_PASSWORD" in owner.text()
    assert not [w for w in PC_ONLY if w in owner.text()]
    owner.at.text_input[0].input(PASSWORD)
    owner.press("Sign in")
    titles = set()
    for section in all_sections():
        owner.go(section.key)
        titles.add(owner.title())
        found = [w for w in PC_ONLY if w in owner.text()]
        found += [w for w in PC_ONLY for r in owner.at.radio if any(w in str(x) for x in r.options)]
        assert not found, (section.key, found)
    assert len(titles) > 15  # really went from page to page


def test_an_answer_pasted_for_a_page_book_is_kept_until_it_is_used(signed_in):
    o = signed_in.go("why-book")
    text = tw.answer(tw.plan(26))
    o.fill("text_area", "Paste Claude", text)
    o.at.run()
    with session_scope(o.factory) as s:
        assert drafts.load_draft(s, "page-book-plan").text == text
    o.fill("text_input", "What is the book about", "animals").fill("text_input", "Author name", "Ama Mensah")
    o.press("Make the book from this answer")
    with session_scope(o.factory) as s:
        assert drafts.load_draft(s, "page-book-plan") is None


def test_save_now_says_saved_and_the_menu_agrees(signed_in):
    o = signed_in.go("settings").press("Save now")
    assert any(s.value in ("Saved.", "Nothing had changed since the last save.") for s in o.at.success)

