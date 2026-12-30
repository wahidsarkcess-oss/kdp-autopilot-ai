"""v0.34: back cover text, a book's details and the owner's own journal questions survive a sign-out, a reload and
another page before they are saved, and never change the book by themselves. Synthetic data, no network."""

from __future__ import annotations

import json
import random
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from kdp_autopilot.db.models import CoverDesign as CoverDesignRow
from kdp_autopilot.db.models import UserSetting
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.domain.enums import PublicationStatus as S
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import designed_journals as dj
from kdp_autopilot.services import drafts
from kdp_autopilot.services import kept_forms as kf
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import quick_book as qb
from kdp_autopilot.services import tracing_books as trb
from kdp_autopilot.services import why_books as wbs
from tests import coloring_flow as cf
from tests import test_page_books as tp
from tests.page_flow import look_on_screen
from tests.test_listing_drafts import box, idle, sign_in
from tests.test_quality_ui import saved_version
from tests.test_whole_app import PASSWORD, Owner, owner, signed_in  # noqa: F401

BACK = "Back cover text"
TYPED = "Forty quiet pages for the end of a long shift, typed on the bus."
QUESTIONS, ASKED = "Your questions, one on each line", "What made you proud?\nWho helped you?"
WORDS = "stethoscope, bandage, thermometer, syringe, monitor, pillow"
IS_BACK = "Not saved yet: the text you typed is back"


# --- the service ------------------------------------------------------------------------------------------------

SAVED = {"title": "Calm", "back": "", "styles": ["a", "b"], "count": 40, "paper": PaperType.BW_WHITE, "picture": None}
CHOICES = {"styles": ["a", "b", "c"], "paper": list(PaperType), "picture": [None, 7]}


def back(text: str, saved=SAVED, **kw):
    return kf.decode(text, saved, choices=CHOICES, limits={"count": (24, 100)}, **kw)


def test_only_the_changed_boxes_are_kept_and_come_back():
    now = {**SAVED, "back": TYPED, "styles": ["c", "a"], "paper": PaperType.BW_CREAM, "picture": 7}
    changed = kf.changes(now, SAVED)
    assert sorted(changed) == ["back", "paper", "picture", "styles"]
    kept = back(kf.encode(changed, SAVED))
    assert kept.changed == changed and isinstance(kept.changed["paper"], PaperType) and not kept.stale(SAVED)


def test_a_box_that_was_not_touched_shows_what_is_saved_now():
    kept = back(kf.encode({"back": TYPED}, SAVED), {**SAVED, "title": "New title"})
    assert kept.changed == {"back": TYPED} and not kept.stale({**SAVED, "title": "New title"})
    assert kept.stale({**SAVED, "back": "Saved on another phone"})


def test_unusable_or_outdated_boxes_fall_back_one_by_one():
    odd = {"title": 5, "styles": ["c", "gone"], "count": 500, "paper": "PAPYRUS", "picture": True, "unknown": 1,
           "back": TYPED}
    kept = back(json.dumps({"now": odd, "was": {}}))
    assert kept.changed == {"styles": ["c"], "count": 100, "back": TYPED}
    for text in ("{half", "[1]", '{"now": 3, "was": {}}', '{"now": {}, "was": {}}', '{"now": {"styles": 4}, "was": {}}'):
        assert back(text) is None
    assert back(kf.encode({"title": "Calm"}, {**SAVED, "title": "Old"})) is None  # saved since, word for word


# --- helpers ----------------------------------------------------------------------------------------------------

def coloring(o, title="Calm Patterns"):
    return cf.built_book(o.factory, o.data, title=title)


def made(kind, **extra):
    def make(o):
        with session_scope(o.factory) as s:
            return cs.create_book(s, kind=kind, title="Evening Pages", author="Ama Mensah", rng=random.Random(1),
                                  trim_key="8.5x11", **extra).id
    return make


def designed(o):
    with session_scope(o.factory) as s:
        return dj.create(s, preset="new_nurse", title="Shift by Shift", author="Ama Mensah",
                         plan={"months": 1, "weeks": 5, "days": 6, "daily": "daily_page"}).id


def tracing(o):
    with session_scope(o.factory) as s:
        return trb.create(s, preset=next(iter(trb.plans.PRESETS)), author="Ama Mensah").id


def page_book(o):
    with session_scope(o.factory) as s:
        return wbs.create_from_plan(s, json.dumps(tp.plan("wyr", 26, title="A Quiet Evening Book")),
                                    author="Ama Mensah", subject="animals",
                                    paper=PaperType.PREMIUM_COLOR_WHITE, fmt="wyr").id


MADE = {"coloring": ("coloring-book", coloring),
        "puzzle": ("puzzle-book", made("puzzle", styles=["sudoku", "word_search"], level="easy", designs=6)),
        "journal": ("journal-maker", made("journal", styles=["lined"], level="college", designs=30)),
        "designed": ("journal-maker", designed), "tracing": ("tracing-book", tracing), "page_book": ("why-book", page_book)}


def leave(o, label=BACK, text=TYPED, kind="text_area"):
    """Type in one box and tap outside it."""
    box(o, kind, label).input(text)
    o.at.run()
    return o.ok()


def new_tab(o, page) -> Owner:
    """The phone dropped the page: a new browser session, not signed in."""
    other = Owner(o.data)
    other.engine = None
    sign_in(other)
    return other.go(page)


def kept(o, scope):
    with session_scope(o.factory) as s:
        draft = drafts.load_draft(s, scope)
        return None if draft is None else json.loads(draft.text)["now"]


def book(o, book_id) -> dict:
    with session_scope(o.factory) as s:
        b = s.get(cs.ColoringBook, book_id)
        return {c.key: getattr(b, c.key) for c in b.__table__.columns}


# --- made books: the back cover text and every other box of Book details ----------------------------------------

@pytest.mark.parametrize("kind", MADE)
def test_details_typed_and_not_saved_come_back_and_change_nothing(signed_in, kind):
    page, make = MADE[kind]
    o = signed_in
    book_id = make(o)
    o.go(page)
    before = book(o, book_id)
    assert not box(o, "text_area", BACK).form_id  # a Streamlit form sends nothing before its button is pressed
    leave(o)
    leave(o, "Author name", "A. Mensah", "text_input")
    assert "**Not saved yet.** What you typed is kept" in o.text() and IS_BACK not in o.text()

    o = new_tab(o, page)
    assert box(o, "text_area", BACK).value == TYPED and box(o, "text_input", "Author name").value == "A. Mensah"
    assert IS_BACK in o.text() and "Your book is as you left it until you press *Save changes*" in o.text()
    assert next(e for e in o.at.expander if e.label.startswith("Change the title")).proto.expanded
    assert book(o, book_id) == before
    o.go("dashboard").go(page)
    assert box(o, "text_area", BACK).value == TYPED

    o.press("Save changes")
    now = book(o, book_id)
    assert (now["back_text"], now["author"], now["title"]) == (TYPED, "A. Mensah", before["title"])
    assert kept(o, kf.DETAILS + book_id) is None and "Not saved yet" not in o.text()
    o = new_tab(o, page)
    assert box(o, "text_area", BACK).value == TYPED and IS_BACK not in o.text()


def test_every_choice_of_a_puzzle_book_comes_back(signed_in):
    o = signed_in
    book_id = MADE["puzzle"][1](o)
    o.go("puzzle-book")
    leave(o, "Your own words", WORDS)
    for kind, label, value in (("multiselect", "Puzzle types", ["maze", "sudoku"]), ("number_input", "Number of", 9),
                               ("radio", "Print size", "large"), ("selectbox", "Paper", PaperType.BW_CREAM),
                               ("multiselect", "Word lists", ["ocean"])):
        box(o, kind, label).set_value(value)
        o.at.run()
        o.ok()
    o = new_tab(o, "puzzle-book")
    assert box(o, "text_area", "Your own words").value == WORDS
    assert box(o, "multiselect", "Puzzle types").value == ["maze", "sudoku"]
    assert box(o, "number_input", "Number of").value == 9 and box(o, "radio", "Print size").value == "large"
    assert box(o, "selectbox", "Paper").value == PaperType.BW_CREAM
    assert box(o, "multiselect", "Word lists").value == ["ocean"]
    o.press("Save changes")
    assert not o.at.error, o.at.error[0].value
    with session_scope(o.factory) as s:
        b = cs.get_book(s, book_id)
        assert cs.is_large_print(b) and len(cs.pages_of(b)) == 9 and cs.styles_of(b) == ("maze", "sudoku")
        assert cs.options_of(b)["custom_words"] == WORDS.upper().split(", ")


def test_large_print_with_a_size_it_does_not_have_still_shows_a_size_that_fits(signed_in):
    o = signed_in
    with session_scope(o.factory) as s:
        cs.create_book(s, kind="puzzle", title="Small Book", author="Ama Mensah", styles=["sudoku"], level="easy",
                       designs=6, trim_key="6x9", paper=PaperType.BW_WHITE)
    o.go("puzzle-book")
    box(o, "radio", "Print size").set_value("large")
    o.at.run()
    for _ in range(2):
        o.ok()
        size = box(o, "selectbox", "Book size")
        assert len(size.options) == 2 and size.value != "6x9"
        o = new_tab(o, "puzzle-book")


# --- the owner's own questions ----------------------------------------------------------------------------------

def test_questions_typed_and_not_saved_come_back(signed_in):
    o = signed_in
    book_id = designed(o)
    o.go("journal-maker")
    leave(o, QUESTIONS, ASKED)
    o = new_tab(o, "journal-maker")
    assert box(o, "text_area", QUESTIONS).value == ASKED and IS_BACK in o.text()
    assert "The weekly questions you typed and didn't save are back" in o.text()
    assert "until you press *Save my questions*" in o.text()
    assert next(e for e in o.at.expander if "weekly questions" in e.label).proto.expanded
    assert not next(e for e in o.at.expander if e.label.startswith("Change the title")).proto.expanded
    with session_scope(o.factory) as s:
        assert dj.design_of(cs.get_book(s, book_id)).questions == ()
    o.press("Save my questions")
    with session_scope(o.factory) as s:
        assert dj.design_of(cs.get_book(s, book_id)).questions == tuple(ASKED.split("\n"))
    assert kept(o, kf.QUESTIONS + book_id) is None and "Not saved yet" not in o.text()


def test_saving_one_form_leaves_the_other_ones_text_alone(signed_in):
    o = signed_in
    book_id = designed(o)
    o.go("journal-maker")
    leave(o, QUESTIONS, ASKED)
    leave(o).press("Save changes")
    assert book(o, book_id)["back_text"] == TYPED
    assert box(o, "text_area", QUESTIONS).value == ASKED and kept(o, kf.QUESTIONS + book_id) == {"own": ASKED}


# --- signed out, refused, thrown away ---------------------------------------------------------------------------

def test_text_typed_after_the_sign_in_ended_waits_in_the_tab(signed_in):
    o = signed_in
    book_id = coloring(o)
    o.go("coloring-book")
    leave(o, "Author name", "A. Mensah", "text_input")
    idle(o)
    leave(o)  # the first the app hears of it, and nobody is signed in
    assert o.title() == "KDP AUTOPILOT AI" and TYPED not in o.text()
    assert "The text you typed is still here" in o.text() and "listing" not in o.text()
    assert kept(o, kf.DETAILS + book_id) == {"author": "A. Mensah"}  # nothing was written
    sign_in(o)
    o.go("coloring-book")
    assert box(o, "text_area", BACK).value == TYPED and box(o, "text_input", "Author name").value == "A. Mensah"


def test_pressing_save_when_the_sign_in_ended_saves_nothing_and_loses_nothing(signed_in):
    o = signed_in
    book_id = coloring(o)
    o.go("coloring-book")
    idle(o)
    box(o, "text_area", BACK).input(TYPED)
    o.press("Save changes")
    assert o.title() == "KDP AUTOPILOT AI" and not book(o, book_id)["back_text"]
    sign_in(o)
    o.go("coloring-book")
    assert box(o, "text_area", BACK).value == TYPED and not book(o, book_id)["back_text"]


def test_a_refused_save_keeps_the_text(signed_in):
    o = signed_in
    book_id = coloring(o)
    o.go("coloring-book")
    leave(o)
    box(o, "text_input", "Title").input("")
    o.press("Save changes")
    assert "title" in " ".join(e.value for e in o.at.error)
    assert box(o, "text_area", BACK).value == TYPED and kept(o, kf.DETAILS + book_id)["back"] == TYPED
    assert not book(o, book_id)["back_text"]


@pytest.mark.parametrize("again", [False, True])
def test_the_unsaved_text_can_be_thrown_away(signed_in, again):
    o = signed_in
    book_id = coloring(o)
    o.go("coloring-book")
    leave(o)
    if again:
        o = new_tab(o, "coloring-book")
    o.press("Throw away the unsaved text")
    assert box(o, "text_area", BACK).value == "" and kept(o, kf.DETAILS + book_id) is None
    assert "Not saved yet" not in o.text()


def test_typing_the_old_text_again_leaves_nothing_unsaved(signed_in):
    o = signed_in
    book_id = coloring(o)
    o.go("coloring-book")
    leave(o)
    leave(o, text="")
    assert kept(o, kf.DETAILS + book_id) is None and "Not saved yet" not in o.text()


def test_text_older_than_what_was_saved_since_says_so_until_it_is_saved(signed_in):
    o = signed_in
    book_id = coloring(o)
    o.go("coloring-book")
    leave(o)
    with session_scope(o.factory) as s:  # saved meanwhile on another device
        b = cs.get_book(s, book_id)
        b.back_text, b.title = "Saved on the other phone.", "Calmer Patterns"
    for _ in range(2):
        o = new_tab(o, "coloring-book")
        assert box(o, "text_area", BACK).value == TYPED and "was changed after you typed this text" in o.text()
        assert box(o, "text_input", "Title").value == "Calmer Patterns"  # not touched here, so the saved one shows
        leave(o, "Subtitle (optional)", "For quiet evenings", "text_input")


def test_unsaved_text_leaves_the_files_and_the_approval_alone(signed_in):
    o = signed_in
    ready = cf.ready_book(o.factory, o.data)
    o.go("publishing-manager")
    look_on_screen(o.at)
    o.fill("text_input", "Re-enter your owner password", PASSWORD).press("Approve for publication")
    before = book(o, ready["book"])
    leave(o.go("coloring-book"))
    o = new_tab(o, "coloring-book")
    assert "The files are" not in o.text() and book(o, ready["book"]) == before and before["built_at"]
    with session_scope(o.factory) as s:
        cp.sync(s, ready["book"], o.data)
        assert cp.status_of(s, ready["book"]) == S.OWNER_APPROVED


# --- finding it again -------------------------------------------------------------------------------------------

def test_the_page_says_which_other_book_has_unsaved_text_and_opens_it(signed_in):
    o = signed_in
    coloring(o, "First *Book*")
    leave(o.go("coloring-book"))
    coloring(o, "Second Book")
    o = new_tab(o, "coloring-book")  # opens on the newest book
    assert box(o, "text_input", "Title").value == "Second Book"
    assert "Text you typed and didn't save is waiting for **First" in o.text()
    o.press("Open that book")
    assert box(o, "text_input", "Title").value == "First *Book*"
    assert box(o, "text_area", BACK).value == TYPED and "is waiting for" not in o.text()


def test_deleting_a_book_for_good_removes_its_unsaved_text(signed_in):
    o = signed_in
    book_id = designed(o)
    o.go("journal-maker")
    leave(o)
    leave(o, QUESTIONS, ASKED)
    with session_scope(o.factory) as s:
        assert kf.waiting(s, *kf.MADE_BOOK) == {book_id}
        cs.delete_book(s, cs.get_book(s, book_id), o.data)
        assert not s.scalars(select(UserSetting).where(UserSetting.key.like(f"{drafts.PREFIX}%{book_id}"))).all()


# --- written books ----------------------------------------------------------------------------------------------

def written(o) -> str:
    return saved_version(SimpleNamespace(session_factory=o.factory))[0]


def designs(o) -> int:
    with session_scope(o.factory) as s:
        return s.query(CoverDesignRow).count()


def test_step_five_of_create_a_book_comes_back_and_remembers_what_was_made(signed_in):
    o = signed_in
    pid = written(o)
    o.go("create-book")
    assert box(o, "text_area", BACK).value == "" or TYPED not in box(o, "text_area", BACK).value
    leave(o)
    leave(o, "Author name on the cover", "Ama Mensah", "text_input")
    box(o, "selectbox", "Paperback size").set_value("8.5x11")
    o.at.run()
    o = new_tab(o, "create-book")
    assert box(o, "text_area", BACK).value == TYPED and box(o, "selectbox", "Paperback size").value == "8.5x11"
    assert box(o, "text_input", "Author name on the cover").value == "Ama Mensah" and IS_BACK in o.text()
    assert designs(o) == 0
    o.press("Make the book files")
    with session_scope(o.factory) as s:
        assert prod.design_model(prod.latest_cover_design(s, pid)).back_text == TYPED
        assert qb.progress(s, pid).step == qb.STEP_DONE
    assert kept(o, kf.FILES + pid) is None and "Not saved yet" not in o.text()

    o = new_tab(o, "create-book")  # "Make the files again" starts from the owner's own words, not the suggestion
    assert box(o, "text_area", BACK).value == TYPED and IS_BACK not in o.text()
    assert box(o, "text_input", "Author name on the cover").value == "Ama Mensah"
    assert box(o, "selectbox", "Paperback size").value == "8.5x11"


def test_step_five_text_is_not_called_lost_while_the_text_must_be_approved_again(signed_in):
    o = signed_in
    pid = saved_version(SimpleNamespace(session_factory=o.factory), lock=False)[0]
    with session_scope(o.factory) as s:
        assert qb.progress(s, pid).step != qb.STEP_FILES
        drafts.save_draft(s, kf.FILES + pid, kf.encode({"back": TYPED}, {"back": ""}))
    o.go("create-book")
    assert "typed and didn't save are kept. They come back in step 5." in o.text()


def test_a_size_that_is_no_longer_offered_is_not_called_unsaved_text(signed_in):
    o = signed_in
    book_id = coloring(o)
    with session_scope(o.factory) as s:
        cs.get_book(s, book_id).trim_key = "7x10"
    o.go("coloring-book")
    assert "Not saved yet" not in o.text() and kept(o, kf.DETAILS + book_id) is None


def test_a_cover_design_typed_in_cover_studio_comes_back(signed_in):
    o = signed_in
    pid = written(o)
    o.go("cover-studio")
    leave(o)
    leave(o, "Author name as it appears", "Ama Mensah", "text_input")
    box(o, "color_picker", "Background").set_value("#24452f")
    o.at.run()
    o = new_tab(o, "cover-studio")
    assert box(o, "text_area", BACK).value == TYPED and box(o, "color_picker", "Background").value == "#24452f"
    assert IS_BACK in o.text() and designs(o) == 0
    o.press("Save cover design")
    assert "Cover design 1 saved." in o.text() and designs(o) == 1 and kept(o, kf.COVER + pid) is None
    with session_scope(o.factory) as s:
        design = prod.design_model(prod.latest_cover_design(s, pid))
        assert (design.back_text, design.author, design.background_color) == (TYPED, "Ama Mensah", "#24452f")
    o = new_tab(o, "cover-studio")
    assert box(o, "text_area", BACK).value == TYPED and IS_BACK not in o.text()
