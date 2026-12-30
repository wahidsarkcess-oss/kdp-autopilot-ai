"""v0.33: listing text typed and not saved survives a sign-out, a reload, another page and a restart, and is never
taken for a saved listing. Synthetic data, no network."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
import streamlit as st
from sqlalchemy import func, select, update

from kdp_autopilot import cloud_sync
from kdp_autopilot.config import load_settings, reset_settings_cache
from kdp_autopilot.db.models import ColoringListing, OwnerSession, UserSetting
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PublicationStatus as S
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import drafts
from kdp_autopilot.services import listing_drafts as ld
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.ui import listing_draft as ui
from tests import coloring_flow as cf
from tests.test_kdp_ui import env, press, run, texts  # noqa: F401  (env is a fixture)
from tests.page_flow import look_on_screen
from tests.test_kdp_ui import LISTING
from tests.test_quality_ui import saved_version, widget
from tests.test_whole_app import PASSWORD, Owner, owner, signed_in  # noqa: F401

DESC, KEYWORD, CATEGORIES = "Book description", "Keyword 1", "Categories (one per line, up to 3)"
TYPED = "Forty quiet designs, typed on a phone on the bus."
CONFIRM = "I read the description"


# --- the service ------------------------------------------------------------------------------------------------

BASE = {"author": "Ama", "keywords": ["", "", ""], "set_age": False, "age_min": 3, "price": 9.5, "plan": "70",
        "rights": {}, "ai": {}}


def test_a_kept_form_comes_back_box_by_box():
    values = {**BASE, "author": "Ama Mensah", "keywords": ["pond", "", "frog"], "price": 11.0, "rights": {"a": True}}
    assert ld.decode(ld.encode(values), BASE) == values


def test_unusable_or_outdated_boxes_fall_back_one_by_one():
    odd = {"author": 5, "keywords": ["a", "b", "c", "d"], "set_age": "yes", "age_min": 200, "price": True,
           "plan": "99", "rights": {"a": True, "b": "x"}, "unknown": "ignored"}
    out = ld.decode(json.dumps(odd), BASE, choices={"plan": ["35", "70"]}, limits={"age_min": (0, 18)})
    assert out == {**BASE, "keywords": ["a", "b", "c"], "age_min": 18, "rights": {"a": True}}
    assert ld.decode("{half", BASE) is None and ld.decode("[1]", BASE) is None


def test_base_names_the_saved_listing_and_changes_with_the_book():
    assert ld.base_listing(ld.make_base(4, ["x"])) == 4 and ld.base_listing(ld.make_base(None, ["x"])) == 0
    assert ld.make_base(4, ["x"]) != ld.make_base(4, ["y"]) and ld.base_listing("odd") is None


def test_boxes_the_page_has_not_drawn_yet_are_not_kept_as_empty(monkeypatch):
    slot = {"fill": {**BASE, "keywords": ["pond", "frog", "newt"], "rights": {"a": True, "b": True}},
            "keys": {"author": "k_author", "keywords": {"0": "k_0", "1": "k_1"}, "rights": {"a": "k_a", "b": "k_b"}}}
    monkeypatch.setattr(ui.st, "session_state", {"k_author": "Ama Mensah", "k_0": "pool", "k_a": False})
    assert ui._read(slot) == {**slot["fill"], "author": "Ama Mensah", "keywords": ["pool", "frog", "newt"],
                              "rights": {"a": False, "b": True}}


# --- helpers ----------------------------------------------------------------------------------------------------

def book(o, title="Calm Patterns") -> str:
    book_id = cf.built_book(o.factory, o.data, title=title)
    o.go("kdp-listing-builder")
    return book_id


def box(o, kind, label):
    return next(w for w in getattr(o.at, kind) if label in w.label)


def leave(o, label=DESC, text=TYPED, kind="text_area"):
    """Type in one box and tap outside it."""
    box(o, kind, label).input(text)
    o.at.run()
    return o.ok()


def kept(o, book_id):
    with session_scope(o.factory) as s:
        draft = drafts.load_draft(s, ld.scope(book_id))
        return None if draft is None else json.loads(draft.text)


def listings(o) -> int:
    with session_scope(o.factory) as s:
        return s.scalar(select(func.count()).select_from(ColoringListing))


def idle(o):
    """Thirty-one minutes without touching the app."""
    with session_scope(o.factory) as s:
        s.execute(update(OwnerSession).values(last_seen_at=auth._now() - auth.IDLE_TIMEOUT - timedelta(minutes=1)))


def sign_in(o):
    o.at.text_input[0].input(PASSWORD)
    return o.press("Sign in")


def new_tab(o) -> Owner:
    """The phone dropped the page: a new browser session, not signed in."""
    other = Owner(o.data)
    other.engine = None
    sign_in(other)
    return other.go("kdp-listing-builder")


# --- how the text used to be lost -------------------------------------------------------------------------------

def test_no_listing_box_waits_for_a_button_before_the_app_sees_it(signed_in):
    """A box inside a Streamlit form sends nothing until the form's button is pressed."""
    book(signed_in)
    boxes = [w for kind in ("text_input", "text_area", "number_input", "checkbox", "selectbox", "radio")
             for w in getattr(signed_in.at, kind)]
    assert boxes and not [w.label for w in boxes if w.form_id]


def test_text_comes_back_after_the_phone_drops_the_page(signed_in):
    o = signed_in
    book_id = book(o)
    assert "is not saved to your listing until you press the button" in o.text() and kept(o, book_id) is None
    leave(o)
    leave(o, KEYWORD, "quiet coloring", "text_input")
    assert "**Not saved yet.** What you typed is kept" in o.text()

    o = new_tab(o)
    assert box(o, "text_area", DESC).value == TYPED and box(o, "text_input", KEYWORD).value == "quiet coloring"
    assert "Not saved yet: the text you typed is back" in o.text()
    assert "It is only in this form until you press" in o.text()
    assert listings(o) == 0
    leave(o, CATEGORIES, "Crafts & Hobbies > Coloring Books")  # and typing goes on from there
    o = new_tab(o)
    assert box(o, "text_area", DESC).value == TYPED
    assert box(o, "text_area", CATEGORIES).value == "Crafts & Hobbies > Coloring Books"


def test_text_comes_back_after_visiting_another_page(signed_in):
    o = signed_in
    book(o)
    leave(o)
    o.go("dashboard").go("kdp-listing-builder")
    assert box(o, "text_area", DESC).value == TYPED and "Not saved yet: the text you typed is back" in o.text()


def test_text_typed_after_the_sign_in_ended_waits_in_the_tab(signed_in):
    o = signed_in
    book_id = book(o)
    leave(o, KEYWORD, "quiet coloring", "text_input")
    idle(o)
    leave(o)  # the first the app hears of it, and nobody is signed in
    assert o.title() == "KDP AUTOPILOT AI" and TYPED not in o.text()
    assert "The listing text you typed is still here" in o.text()
    assert "description" in kept(o, book_id) and kept(o, book_id)["description"] != TYPED  # nothing was written
    sign_in(o)
    o.go("kdp-listing-builder")
    assert kept(o, book_id)["description"] == TYPED
    assert box(o, "text_area", DESC).value == TYPED and box(o, "text_input", KEYWORD).value == "quiet coloring"


def test_pressing_save_when_the_sign_in_ended_loses_nothing(signed_in):
    o = signed_in
    book(o)
    idle(o)
    box(o, "text_area", DESC).input(TYPED)
    o.press("Check and save listing")
    assert o.title() == "KDP AUTOPILOT AI" and listings(o) == 0
    sign_in(o)
    o.go("kdp-listing-builder")
    assert box(o, "text_area", DESC).value == TYPED and listings(o) == 0


def test_typing_counts_as_using_the_app(signed_in):
    o = signed_in
    book(o)
    with session_scope(o.factory) as s:
        s.execute(update(OwnerSession).values(last_seen_at=auth._now() - timedelta(minutes=20)))
    leave(o)
    with session_scope(o.factory) as s:
        seen = s.scalar(select(OwnerSession.last_seen_at).order_by(OwnerSession.last_seen_at.desc()).limit(1))
    assert auth._now() - auth._aware(seen) < timedelta(minutes=1)


def test_text_comes_back_after_the_app_restarts_with_an_empty_disk(signed_in, tmp_path, monkeypatch):
    o = signed_in
    book_id = book(o)
    leave(o)
    fake = cloud_sync.current_sync().github._transport
    assert cloud_sync.current_sync().pending and cloud_sync.current_sync().save()
    o.engine.dispose()

    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "new-server"))
    reset_settings_cache()
    st.cache_resource.clear()
    cloud_sync.reset_sync()
    cloud_sync.get_sync(load_settings(), transport=fake).github._pause = 0
    again = Owner(tmp_path / "new-server")
    sign_in(again)
    again.go("kdp-listing-builder")
    assert box(again, "text_area", DESC).value == TYPED and kept(again, book_id)["description"] == TYPED
    again.engine.dispose()


# --- never taken for a saved listing ----------------------------------------------------------------------------

def test_unsaved_text_leaves_the_saved_listing_and_the_approval_alone(signed_in):
    o = signed_in
    ready = cf.ready_book(o.factory, o.data)
    o.go("publishing-manager")
    look_on_screen(o.at)
    o.fill("text_input", "Re-enter your owner password", PASSWORD).press("Approve for publication")
    with session_scope(o.factory) as s:
        before = s.get(ColoringListing, ready["listing"]).data_json
        assert cp.status_of(s, ready["book"]) == S.OWNER_APPROVED
        approval = cp.current_approval(s, ready["book"]).fingerprint

    o.go("kdp-listing-builder")
    leave(o)
    o = new_tab(o)
    assert "Your saved listing 1 is as you left it until you press" in o.text()
    assert box(o, "checkbox", CONFIRM).value is False  # the words may have changed, so it is asked again
    o.go("publishing-manager")
    with session_scope(o.factory) as s:
        assert s.get(ColoringListing, ready["listing"]).data_json == before
        cp.sync(s, ready["book"], o.data)
        assert cp.status_of(s, ready["book"]) == S.OWNER_APPROVED
        assert cp.current_approval(s, ready["book"]).fingerprint == approval
    assert listings(o) == 1


def test_saving_ends_the_draft(signed_in):
    o = signed_in
    book_id = book(o)
    leave(o)
    o.tick_everything().press("Check and save listing")
    assert "Listing 1 is saved" in o.text() and kept(o, book_id) is None
    assert box(o, "text_area", DESC).value == TYPED and "you typed is back" not in o.text()
    o = new_tab(o)
    assert box(o, "text_area", DESC).value == TYPED and "you typed is back" not in o.text()


def test_a_refused_save_keeps_the_text(signed_in, monkeypatch):
    o = signed_in
    book_id = book(o)

    def refuse(*_a, **_k):
        raise cp.ColoringKdpError("Refused for the test.")
    monkeypatch.setattr(cp, "save_listing", refuse)
    leave(o).press("Check and save listing")
    assert "Refused for the test." in o.text() and kept(o, book_id)["description"] == TYPED


def test_text_older_than_the_saved_listing_says_so_and_unticks_the_statements(signed_in):
    o = signed_in
    book_id = book(o)
    leave(o)
    o.tick_everything()
    o.at.run()
    cf.save_listing(o.factory, o.data, book_id)  # saved meanwhile on another device
    o = new_tab(o)
    assert box(o, "text_area", DESC).value == TYPED
    assert "You saved listing 1 after you typed this text." in o.text()
    assert not [c.label for c in o.at.checkbox if c.value and c.key and c.key.startswith(("lbc_r_", "lbc_ai_"))]
    leave(o, KEYWORD, "still older", "text_input")
    assert "You saved listing 1 after you typed this text." in new_tab(o).text()  # said until it is saved


def test_ticks_come_back_while_nothing_changed(signed_in):
    o = signed_in
    book(o)
    leave(o)
    o.tick_everything()
    o.at.run()
    o = new_tab(o)
    ticks = [c for c in o.at.checkbox if c.key and c.key.startswith(("lbc_r_", "lbc_ai_"))]
    assert ticks and all(c.value for c in ticks) and box(o, "checkbox", CONFIRM).value is False


def test_ai_ticks_are_asked_again_when_the_answers_changed_and_were_not_saved(signed_in):
    o = signed_in
    book(o)
    o.tick_everything()
    o.at.run()
    box(o, "selectbox", "Text (description").set_value("AI_GENERATED")
    o.at.run()
    o = new_tab(o)
    assert box(o, "selectbox", "Text (description").value == "AI_GENERATED"
    lines = [c for c in o.at.checkbox if c.key and c.key.startswith("lbc_ai_")]
    assert any("AI-generated" in c.label for c in lines) and not any(c.value for c in lines)


@pytest.mark.parametrize("again", [False, True])
def test_the_unsaved_text_can_be_thrown_away(signed_in, again):
    o = signed_in
    book_id = book(o)
    first = box(o, "text_area", DESC).value
    leave(o)
    if again:
        o = new_tab(o)
    o.press("Throw away the unsaved text")
    assert box(o, "text_area", DESC).value == first and kept(o, book_id) is None
    assert "Not saved yet" not in o.text()


def test_typing_the_old_text_again_leaves_nothing_unsaved(signed_in):
    o = signed_in
    book_id = book(o)
    first = box(o, "text_area", DESC).value
    leave(o)
    leave(o, text=first)
    assert kept(o, book_id) is None and "Not saved yet" not in o.text()


def test_starting_again_from_a_fresh_draft_drops_the_unsaved_text(signed_in):
    o = signed_in
    book_id = book(o)
    first = box(o, "text_area", DESC).value
    leave(o).press("Start again from a fresh draft")
    assert box(o, "text_area", DESC).value == first and kept(o, book_id) is None


# --- finding it again -------------------------------------------------------------------------------------------

def test_the_page_says_which_other_book_has_unsaved_text_and_opens_it(signed_in):
    o = signed_in
    first = book(o, "Calm Patterns")
    leave(o)
    cf.built_book(o.factory, o.data, title="Second *Book*")
    o = new_tab(o)  # opens on the newest book
    assert box(o, "text_input", "Title (from the book)").value == "Second *Book*"
    assert "Unsaved listing text is waiting for **Calm Patterns**." in o.text()
    o.press("Open that book")
    assert box(o, "text_input", "Title (from the book)").value == "Calm Patterns"
    assert box(o, "text_area", DESC).value == TYPED and "is waiting for" not in o.text()
    assert kept(o, first)["description"] == TYPED


def test_text_is_not_called_lost_while_the_book_has_no_files(signed_in):
    o = signed_in
    book_id = book(o)
    leave(o)
    with session_scope(o.factory) as s:
        cs.get_book(s, book_id).built_at = None
    o.go("kdp-listing-builder")
    assert "Make the book files first" in o.text() and "didn't save is kept" in o.text()


def test_deleting_a_book_for_good_removes_its_unsaved_text(signed_in):
    o = signed_in
    book_id = book(o)
    leave(o)
    with session_scope(o.factory) as s:
        cs.delete_book(s, cs.get_book(s, book_id), o.data)
        assert s.scalar(select(UserSetting).where(UserSetting.key == drafts.PREFIX + ld.scope(book_id))) is None


# --- written books ----------------------------------------------------------------------------------------------

ANSWER = json.dumps({"description": "A calm, practical guide drafted by Claude for the pond in your yard, with "
                                    "clear steps from the first dig to the first frog.",
                     "keywords": ["small garden pond", "wildlife pond"],
                     "categories": ["Crafts, Hobbies & Home > Gardening & Landscape Design > Ponds"]})


def test_a_written_books_listing_and_claudes_draft_survive_a_new_session(env):
    pid, _ = saved_version(env)
    at = run(LISTING)
    first = widget(at.text_area, DESC).value
    widget(at.text_input, "Author or pen name (as on the cover)").input("Ama Mensah").run()
    widget(at.text_area, "Paste Claude's answer here").input(ANSWER).run()
    press(at, "Put it in the form")
    drafted = widget(at.text_area, DESC).value
    assert drafted.startswith("A calm, practical guide") and widget(at.text_input, "Keyword 1").value
    assert widget(at.text_input, "Author or pen name (as on the cover)").value == "Ama Mensah"  # not reset by it
    widget(at.text_area, DESC).input(drafted + " Edited.").run()

    again = run(LISTING)  # a new browser session
    assert widget(again.text_area, DESC).value == drafted + " Edited."
    assert widget(again.text_input, "Keyword 1").value == "small garden pond"
    assert widget(again.text_input, "Author or pen name (as on the cover)").value == "Ama Mensah"
    assert "the text you typed is back" in texts(again)

    press(at, "Remove the draft")  # in the first tab: only the three drafted fields go back
    assert widget(at.text_area, DESC).value == first and widget(at.text_input, "Keyword 1").value != "small garden pond"
    assert widget(at.text_input, "Author or pen name (as on the cover)").value == "Ama Mensah"

    press(at, "Check and save listing")
    assert "Listing 1 is saved" in texts(at)
    with session_scope(env.session_factory) as s:
        assert ld.waiting(s) == {}
