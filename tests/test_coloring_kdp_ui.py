"""Headless UI tests: coloring books in the KDP Listing Builder and Publishing Manager (synthetic data, no network)."""

from __future__ import annotations

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PublicationStatus as S
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import owner_auth as auth
from tests.page_flow import look_on_screen
from tests import coloring_flow as cf
from tests import kdp_flow as kf
from tests.test_kdp_ui import LISTING, MANAGER, env, press, run, submit, texts  # noqa: F401  (env is a fixture)
from tests.test_quality_ui import widget


def status(env, book_id):
    with session_scope(env.session_factory) as s:
        return cp.status_of(s, book_id)


def test_no_choice_without_coloring_books(env):
    at = run(LISTING)
    assert not [r for r in at.radio if r.label == "Which book?"]


def test_listing_builder_asks_to_make_the_files_first(env):
    import random

    from kdp_autopilot.services import coloring as cs
    with session_scope(env.session_factory) as s:
        cs.create_book(s, title="Unmade", author="Ama Mensah", styles=["mandala"], designs=2, rng=random.Random(2))
    at = run(LISTING)
    assert widget(at.radio, "Which book?").value == "coloring"  # no written book yet, so coloring is chosen
    assert "Make the book files first" in texts(at)


def test_listing_builder_drafts_and_saves_a_coloring_listing(env):
    root = env.settings.resolved_data_dir
    book_id = cf.built_book(env.session_factory, root)
    at = run(LISTING)
    assert "paperback only" in texts(at)
    assert widget(at.text_input, "Title (from the book)").value == "Calm Patterns"
    assert "designs to color" in widget(at.text_area, "Book description").value
    for box in at.checkbox:
        if box.key and (box.key.startswith("lbc_r_") or box.key.startswith("lbc_ai_")):
            box.check()
    widget(at.checkbox, "I read the description and it describes this book accurately, with no claims the book "
                        "cannot back up.").check()
    submit(at, "Check and save listing")
    assert "Listing 1 is saved" in texts(at)
    assert "Checks for listing 1" in [h.value for h in at.subheader]
    assert {d.label for d in at.get("download_button")} >= {"Download description TXT",
                                                             "Download listing metadata JSON"}
    assert "Publishing Manager" in texts(at)
    assert status(env, book_id) == S.READY_FOR_APPROVAL


def test_publishing_manager_approves_and_tracks_a_coloring_book(env):
    root = env.settings.resolved_data_dir
    book = cf.ready_book(env.session_factory, root)
    with session_scope(env.session_factory) as s:
        auth.set_password_locally(s, kf.PASSWORD)
    at = run(MANAGER)
    assert widget(at.radio, "Which book?").value == "coloring"
    assert "Look at the printed pages, then approve." in texts(at)
    widget(at.text_input, "Owner password").set_value(kf.PASSWORD)
    submit(at, "Sign in")
    look_on_screen(at)
    widget(at.text_input, "Re-enter your owner password to approve").set_value("wrong password here")
    submit(at, "Approve for publication")
    assert any("Wrong password" in e.value for e in at.error)
    widget(at.text_input, "Re-enter your owner password to approve").set_value(kf.PASSWORD)
    submit(at, "Approve for publication")
    assert "Approved (approval" in texts(at)
    assert status(env, book["book"]) == S.OWNER_APPROVED
    assert "kdp.amazon.com" in texts(at)
    press(at, "Prepare the approved package (zip)")
    assert any(d.label == "Download the approved package" for d in at.get("download_button"))
    submit(at, "I submitted it on KDP")
    assert any("checklist" in e.value for e in at.error)  # nothing is ticked yet
    boxes = [box for box in at.checkbox if box.key and box.key.startswith("pmc_ck_")]
    boxes[0].check()
    submit(at, "Save my ticks for later")
    assert "Your ticks are saved." in texts(at)
    for box in at.checkbox:
        if box.key and box.key.startswith("pmc_ck_"):
            box.check()
    submit(at, "I submitted it on KDP")
    assert status(env, book["book"]) == S.SUBMITTED
    widget(at.text_input, "ASIN (10 letters or digits, from KDP's bookshelf)").set_value("B0COLOR001")
    submit(at, "Save ASIN")
    press(at, "KDP published it")
    assert status(env, book["book"]) == S.PUBLISHED
    assert {"On KDP", "Status history"} <= {h.value for h in at.subheader}


def test_publishing_manager_shows_why_a_coloring_book_is_not_ready(env):
    root = env.settings.resolved_data_dir
    cf.built_book(env.session_factory, root)
    at = run(MANAGER)
    assert "Save the book's listing" in texts(at)
    assert "Ready for your approval" not in texts(at)
