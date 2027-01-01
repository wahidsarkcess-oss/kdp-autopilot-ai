"""Coloring books in the KDP Listing Builder and Publishing Manager (temporary SQLite database, synthetic data).

Nothing here contacts Amazon or KDP: the services only record what the owner says happened there.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
import sqlalchemy.exc
from sqlalchemy import select, text

from kdp_autopilot.db.models import ColoringApproval, ColoringBook, ColoringListing, ColoringPublication
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus, PaperType
from kdp_autopilot.domain.enums import PublicationStatus as S
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import research
from kdp_autopilot.research.schemas import CompetitorInput
from tests import coloring_flow as cf
from tests import kdp_flow as kf
from tests.page_flow import look_through

ASIN = "B0COLOR001"


@pytest.fixture
def root(tmp_path):
    return tmp_path / "files"


@pytest.fixture
def book(session_factory, root):
    return cf.ready_book(session_factory, root)


@pytest.fixture
def token(session_factory):
    return kf.owner_token(session_factory)


def approve(factory, root, book_id, token):
    look_through(factory, root, book_id, token)
    kf.fresh(factory, token)
    with session_scope(factory) as s:
        return cp.approve(s, book_id, token, root, note="Looks right.").id


@pytest.fixture
def approved(session_factory, root, book, token):
    book["approval"] = approve(session_factory, root, book["book"], token)
    return book


def act(factory, root, book_id, action, token, note=None):
    with session_scope(factory) as s:
        return cp.transition(s, book_id, action, token, root, note=note)


def status(factory, book_id):
    with session_scope(factory) as s:
        return cp.status_of(s, book_id)


def tick_all(factory, book_id, token):
    with session_scope(factory) as s:
        cp.save_checklist(s, book_id, {k: True for k, _ in cp.checklist_items()}, token)


def checks(factory, root, book_id, **changes):
    data = cf.good_listing(factory, root, book_id, **changes)
    with session_scope(factory) as s:
        row = cp.save_listing(s, root, book_id, data)
        return {c.key: c for c in cp.listing_checks(row)}


# --- the draft and the checks ------------------------------------------------------------------

def test_draft_suits_a_coloring_book(session_factory, root):
    book_id = cf.built_book(session_factory, root, designs=6)
    with session_scope(session_factory) as s:
        result = cp.draft_for(s, book_id, root)
        book = s.get(ColoringBook, book_id)
        minimum = lst.load_rules(s)
        facts = cp.facts_for(s, book, root)
    data = result.listing
    assert data.title == "Calm Patterns" and data.author == "Ama Mensah"
    assert data.sell_paperback and not data.sell_kindle and data.kindle_price is None
    assert "6 designs" in data.description and "blank back" in data.description and "8.5 x 11" in data.description
    assert "mandala coloring book" in data.keywords and len(data.keywords) <= minimum.keyword_slots
    assert all("Coloring Books" in c for c in data.categories)
    from kdp_autopilot.listing.rules import minimum_paperback_price
    assert data.paperback_price >= minimum_paperback_price(minimum, facts.paper, facts.page_count)
    assert any("low-content" in n for n in result.notes)
    assert facts.built and facts.files_ok and facts.page_count >= 24


def test_draft_listing_passes_every_check_except_one_look(session_factory, root):
    book_id = cf.built_book(session_factory, root)
    found = checks(session_factory, root, book_id)
    assert {c.status for c in found.values()} <= {CheckStatus.PASS, CheckStatus.WARNING}
    assert not any(c.blocks_approval for c in found.values())
    names = " ".join(c.name.lower() for c in found.values())
    assert "originality" not in names and "manuscript" not in names  # text checks do not apply


@pytest.mark.parametrize("changes, check_id, words", [
    (dict(sell_kindle=True, kindle_price=2.99), "formats", "paperback"),
    (dict(description="<p>50 designs to color.</p>"), "description_accuracy", "50 designs"),
    (dict(description="<p>A Kindle coloring book.</p>"), "description_accuracy", "Kindle"),
    (dict(keywords=["disney coloring book"]), "keywords", "disney"),
    (dict(rights_checklist={}), "rights_checklist", "rights"),
    (dict(ai_checklist={}), "ai_checklist", "left"),
    (dict(description_confirmed=False), "description_accuracy", "Confirm"),
    (dict(paperback_price=0.99), "prices", "minimum"),
])
def test_listing_problems_are_caught(session_factory, root, changes, check_id, words):
    book_id = cf.built_book(session_factory, root)
    found = checks(session_factory, root, book_id, **changes)
    check = next(c for c in found.values() if c.key.endswith(check_id))
    assert check.blocks_approval
    assert words.lower() in (check.detail + " ".join(check.evidence)).lower()


def test_listing_needs_made_files(session_factory, root):
    with session_scope(session_factory) as s:
        book = cs.create_book(s, title="Unmade", author="Ama Mensah", styles=["mandala"], designs=2)
        book_id = book.id
    data = cp.ColoringListingData(title="Unmade", author="Ama Mensah", description="<p>2 designs.</p>")
    with session_scope(session_factory) as s, pytest.raises(cp.ColoringKdpError, match="Make the book files"):
        cp.save_listing(s, root, book_id, data)


def test_listing_files_are_written_and_kept(session_factory, root, book):
    with session_scope(session_factory) as s:
        row = cp.latest_listing(s, book["book"])
        assert not cp.listing_file_problems(root, row)
        meta = json.loads(cp.read_listing_file(root, row, "metadata"))
        assert meta["book_kind"] == "coloring_book" and meta["snapshot"]["paperback"]["bleed"] is False
        assert "low-content" in meta["kdp_notes"]["low_content"]
        assert cp.read_listing_file(root, row, "description").decode().startswith("<p>")
    with pytest.raises(sqlalchemy.exc.DatabaseError):
        with session_scope(session_factory) as s:
            s.execute(text("UPDATE coloring_listings SET data_json = '{}'"))


def test_title_always_comes_from_the_book(session_factory, root):
    book_id = cf.built_book(session_factory, root)
    data = cf.good_listing(session_factory, root, book_id, title="Something Else")
    with session_scope(session_factory) as s:
        assert cp.listing_data(cp.save_listing(s, root, book_id, data)).title == "Calm Patterns"


def test_listing_goes_stale_when_the_book_changes(session_factory, root, book):
    with session_scope(session_factory) as s:
        b = s.get(ColoringBook, book["book"])
        assert not cp.stale_reasons(s, cp.latest_listing(s, b.id), root)
        cs.redraw_page(s, b, 0)
        assert cp.stale_reasons(s, cp.latest_listing(s, b.id), root)
    assert status(session_factory, book["book"]) == S.READY_FOR_APPROVAL  # status catches up on the next look
    with session_scope(session_factory) as s:
        assert cp.refresh_status(s, book["book"], root) == S.DRAFT


def test_tampered_listing_file_is_detected(session_factory, root, book):
    with session_scope(session_factory) as s:
        row = cp.latest_listing(s, book["book"])
        (Path(root) / row.description_rel_path).write_text("changed")
        assert any("changed on disk" in p for p in cp.listing_file_problems(root, row))
        with pytest.raises(cp.ColoringKdpError, match="changed on disk"):
            cp.read_listing_file(root, row, "description")


# --- approval --------------------------------------------------------------------------------

def test_good_book_is_ready_for_approval(session_factory, root, book):
    assert status(session_factory, book["book"]) == S.READY_FOR_APPROVAL
    with session_scope(session_factory) as s:
        assert cp.available_actions(s, book["book"])[0] == "approve"


def test_approval_needs_the_owner_and_a_fresh_password(session_factory, root, book, token):
    with session_scope(session_factory) as s, pytest.raises(Exception, match="password"):
        cp.approve(s, book["book"], token, root)
    with session_scope(session_factory) as s, pytest.raises(Exception):
        cp.approve(s, book["book"], None, root)
    approval_id = approve(session_factory, root, book["book"], token)
    assert status(session_factory, book["book"]) == S.OWNER_APPROVED
    with session_scope(session_factory) as s:
        approval = s.get(ColoringApproval, approval_id)
        assert approval.approved_by == "owner" and len(approval.fingerprint) == 64
        assert cp.current_approval(s, book["book"]).id == approval_id
        items = cp.approved_items(approval)
        assert set(items) == {"book", "listing"} and set(items["book"]["files"]) == set(cs.FILE_KINDS)
    with session_scope(session_factory) as s, pytest.raises(Exception, match="password"):
        cp.approve(s, book["book"], token, root)  # one confirmation, one approval


def test_book_that_is_not_ready_cannot_be_approved(session_factory, root, token):
    book_id = cf.built_book(session_factory, root)
    cf.save_listing(session_factory, root, book_id, cf.good_listing(session_factory, root, book_id, rights_checklist={}))
    assert status(session_factory, book_id) == S.DRAFT
    kf.fresh(session_factory, token)
    with session_scope(session_factory) as s, pytest.raises(cp.ColoringKdpError, match="not ready"):
        cp.approve(s, book_id, token, root)


def test_second_approval_is_refused(session_factory, root, approved, token):
    kf.fresh(session_factory, token)
    with session_scope(session_factory) as s, pytest.raises(cp.ColoringKdpError):
        cp.approve(s, approved["book"], token, root)


def test_approval_records_cannot_be_changed_or_deleted(session_factory, approved):
    for sql in ("UPDATE coloring_approvals SET listing_id = 999", "UPDATE coloring_approvals SET fingerprint = 'x'",
                "DELETE FROM coloring_approvals", "DELETE FROM coloring_events",
                "UPDATE coloring_events SET note = 'x'"):
        with pytest.raises(sqlalchemy.exc.DatabaseError):
            with session_scope(session_factory) as s:
                s.execute(text(sql))


def _redraw(factory, root, book_id):
    with session_scope(factory) as s:
        cs.redraw_page(s, s.get(ColoringBook, book_id), 1)


def _remake_after_redraw(factory, root, book_id):
    with session_scope(factory) as s:
        book = s.get(ColoringBook, book_id)
        cs.redraw_page(s, book, 1)
        cs.build_files(s, book, root)


def _new_details(factory, root, book_id):
    with session_scope(factory) as s:
        book = s.get(ColoringBook, book_id)
        cs.update_details(s, book, title=book.title, author=book.author, subtitle=book.subtitle, level=book.level,
                          trim_key=book.trim_key, paper=PaperType.BW_CREAM)


def _new_cover(factory, root, book_id):
    with session_scope(factory) as s:
        cs.set_cover(s, s.get(ColoringBook, book_id), new_design=True)


def _tamper_interior(factory, root, book_id):
    with session_scope(factory) as s:
        rel = cs.last_build(s.get(ColoringBook, book_id))["files"]["interior"]["rel_path"]
    with open(Path(root) / rel, "ab") as fh:
        fh.write(b"%extra")


def _new_listing(factory, root, book_id):
    cf.save_listing(factory, root, book_id, cf.good_listing(factory, root, book_id, keywords=["mandala coloring"]))


def _tamper_listing_file(factory, root, book_id):
    with session_scope(factory) as s:
        rel = cp.latest_listing(s, book_id).metadata_rel_path
    (Path(root) / rel).write_text("{}")


@pytest.mark.parametrize("change", [_redraw, _remake_after_redraw, _new_details, _new_cover, _tamper_interior,
                                    _new_listing, _tamper_listing_file])
def test_any_change_invalidates_the_approval(session_factory, root, approved, change):
    change(session_factory, root, approved["book"])
    with session_scope(session_factory) as s:
        result = cp.sync(s, approved["book"], root)
        assert result.approval is None and result.invalidated_now
    with session_scope(session_factory) as s:
        approval = s.get(ColoringApproval, approved["approval"])
        assert approval.invalidated_at is not None and approval.invalidation_reason
        assert cp.status_of(s, approved["book"]) in (S.DRAFT, S.READY_FOR_APPROVAL)
        assert cp.history(s, approved["book"])[0].actor == "system"


def test_unchanged_book_keeps_its_approval(session_factory, root, approved):
    with session_scope(session_factory) as s:
        result = cp.sync(s, approved["book"], root)
        assert result.approval is not None and not result.invalidated_now


def test_changes_after_submission_only_warn(session_factory, root, approved, token):
    book_id = approved["book"]
    act(session_factory, root, book_id, "start_submission", token)
    tick_all(session_factory, book_id, token)
    act(session_factory, root, book_id, "mark_submitted", token)
    _redraw(session_factory, root, book_id)
    with session_scope(session_factory) as s:
        result = cp.sync(s, book_id, root)
        assert result.invalidated_now and "not affected" in result.warning
    assert status(session_factory, book_id) == S.SUBMITTED


# --- publishing ------------------------------------------------------------------------------

def test_full_path_to_published(session_factory, root, approved, token):
    book_id = approved["book"]
    with session_scope(session_factory) as s:
        assert cp.available_actions(s, book_id) == ["withdraw", "start_submission", "hold"]
    assert act(session_factory, root, book_id, "start_submission", token) == S.SUBMISSION_IN_PROGRESS
    with pytest.raises(cp.ColoringKdpError, match="checklist"):
        act(session_factory, root, book_id, "mark_submitted", token)
    tick_all(session_factory, book_id, token)
    assert act(session_factory, root, book_id, "mark_submitted", token) == S.SUBMITTED
    with pytest.raises(cp.ColoringKdpError, match="ASIN"):
        act(session_factory, root, book_id, "mark_published", token)
    with session_scope(session_factory) as s:
        cp.record_asin(s, book_id, ASIN.lower(), token)
    assert act(session_factory, root, book_id, "mark_published", token) == S.PUBLISHED
    with session_scope(session_factory) as s:
        row = s.get(ColoringPublication, book_id)
        assert row.asin == ASIN and row.submitted_on is not None
        steps = [(e.from_status, e.to_status) for e in reversed(cp.history(s, book_id))]
        assert steps == [(S.READY_FOR_APPROVAL, S.OWNER_APPROVED), (S.OWNER_APPROVED, S.SUBMISSION_IN_PROGRESS),
                         (S.SUBMISSION_IN_PROGRESS, S.SUBMITTED), (S.SUBMITTED, S.PUBLISHED)]


def test_withdraw_reject_and_reopen(session_factory, root, approved, token):
    book_id = approved["book"]
    assert act(session_factory, root, book_id, "withdraw", token) == S.READY_FOR_APPROVAL
    with session_scope(session_factory) as s:
        assert cp.current_approval(s, book_id) is None
    approve(session_factory, root, book_id, token)
    act(session_factory, root, book_id, "start_submission", token)
    tick_all(session_factory, book_id, token)
    act(session_factory, root, book_id, "mark_submitted", token)
    with pytest.raises(cp.ColoringKdpError, match="note"):
        act(session_factory, root, book_id, "mark_rejected", token)
    assert act(session_factory, root, book_id, "mark_rejected", token, note="KDP asked for a new cover.") == S.REJECTED
    assert act(session_factory, root, book_id, "reopen", token) == S.READY_FOR_APPROVAL


def test_hold_and_resume(session_factory, root, approved, token):
    book_id = approved["book"]
    with pytest.raises(cp.ColoringKdpError, match="note"):
        act(session_factory, root, book_id, "hold", token)
    assert act(session_factory, root, book_id, "hold", token, note="Waiting for a proof.") == S.ON_HOLD
    assert act(session_factory, root, book_id, "resume", token) == S.OWNER_APPROVED


def test_status_changes_need_the_owner(session_factory, root, approved):
    with pytest.raises(Exception):
        act(session_factory, root, approved["book"], "start_submission", None)
    with pytest.raises(cp.ColoringKdpError, match="password"):
        act(session_factory, root, approved["book"], "approve", "x")


def test_checklist_belongs_to_one_approval(session_factory, root, approved, token):
    book_id = approved["book"]
    tick_all(session_factory, book_id, token)
    with session_scope(session_factory) as s:
        assert all(cp.load_checklist(s, book_id).values())
    act(session_factory, root, book_id, "withdraw", token)
    approve(session_factory, root, book_id, token)
    with session_scope(session_factory) as s:
        assert cp.load_checklist(s, book_id) == {}


def test_steps_are_for_a_paperback_only():
    steps = " ".join(cp.guided_steps(None, {"paperback": {"trim": "8.5x11", "paper": "BW_WHITE", "pages": 64}}))
    assert "Paperback" in steps and "No bleed" in steps and "8.5 x 11" in steps and "64 pages" in steps
    assert "low-content" in steps and "AI content" in steps and "never" in steps
    assert "epub" not in steps.lower()
    assert any(k == "low_content" for k, _ in cp.checklist_items())


def test_asin_rules(session_factory, root, approved, token):
    book_id = approved["book"]
    with session_scope(session_factory) as s, pytest.raises(cp.ColoringKdpError, match="submitted"):
        cp.record_asin(s, book_id, ASIN, token)
    act(session_factory, root, book_id, "start_submission", token)
    tick_all(session_factory, book_id, token)
    act(session_factory, root, book_id, "mark_submitted", token)
    with session_scope(session_factory) as s, pytest.raises(cp.ColoringKdpError):
        cp.record_asin(s, book_id, "not-an-asin", token)
    with session_scope(session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic patterns", "Pattern coloring books").id
        research.save_competitor(s, niche_id, CompetitorInput(title="Someone else's book", asin="B0COMPET01"))
    with session_scope(session_factory) as s, pytest.raises(cp.ColoringKdpError, match="competitor"):
        cp.record_asin(s, book_id, "B0COMPET01", token)
    with session_scope(session_factory) as s:
        cp.record_asin(s, book_id, ASIN, token)
        assert cp.asin_in_use(s, ASIN, book_id=book_id) is None
        assert "another coloring book" in cp.asin_in_use(s, ASIN, book_id="other")


def test_export_package_holds_exactly_what_was_approved(session_factory, root, approved):
    with session_scope(session_factory) as s:
        name, data = cp.export_package(s, approved["book"], root)
    assert name.endswith(f"-approved-package-{approved['approval']}.zip")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        assert names == {"files/paperback-interior.pdf", "files/paperback-cover.pdf", "files/front-cover.png",
                         "listing/description.txt", "listing/listing-metadata.json", "KDP-STEPS.md",
                         "manifest.json"}
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["book_kind"] == "coloring_book" and manifest["approval"]["id"] == approved["approval"]
        for path, info in manifest["files"].items():
            import hashlib
            assert hashlib.sha256(zf.read(path)).hexdigest() == info["sha256"]
        assert "No bleed" in zf.read("KDP-STEPS.md").decode()


def test_export_refused_without_an_approval(session_factory, root, book):
    with session_scope(session_factory) as s, pytest.raises(cp.ColoringKdpError, match="Approve"):
        cp.export_package(s, book["book"], root)


def test_export_refused_once_files_change(session_factory, root, approved):
    _tamper_interior(session_factory, root, approved["book"])
    with session_scope(session_factory) as s, pytest.raises(cp.ColoringKdpError, match="Approve"):
        cp.export_package(s, approved["book"], root)


# --- deleting ------------------------------------------------------------------------------------

def test_unapproved_book_is_deleted_with_its_listings(session_factory, root, book):
    with session_scope(session_factory) as s:
        rel = cp.latest_listing(s, book["book"]).description_rel_path
        cs.delete_book(s, s.get(ColoringBook, book["book"]), root)
    assert not (Path(root) / rel).exists()
    with session_scope(session_factory) as s:
        assert s.scalar(select(ColoringListing)) is None and s.scalar(select(ColoringPublication)) is None


def test_approved_book_is_kept(session_factory, root, approved):
    with session_scope(session_factory) as s, pytest.raises(cs.ColoringError, match="kept"):
        cs.delete_book(s, s.get(ColoringBook, approved["book"]), root)


def test_deleting_an_approved_book_hides_it_and_keeps_its_history(session_factory, root, approved):
    """v0.18.1: the owner can delete an approved book. Its approval history can't be removed, so it is hidden from
    every list with its files kept, and can be restored."""
    from kdp_autopilot.db.models import AuditLog
    from kdp_autopilot.services import home
    from kdp_autopilot.services import library as lib

    book_id = approved["book"]
    with session_scope(session_factory) as s:
        files = sorted(p for p in Path(root).rglob("*") if p.is_file() and book_id in str(p))
        message = lib.delete(s, root, "coloring", book_id, confirmed=True)
        assert "approved for KDP" in message and "restore it" in message
        assert book_id not in {b.id for b in cs.list_books(s)} and cp.books(s) == []
        assert book_id in {b.id for b in cs.list_books(s, include_hidden=True)}
        assert book_id not in {c.book_id for c in home.overview(s, root).books}
        assert [b.id for b, _ in cs.list_hidden(s)] == [book_id]
        assert s.get(ColoringApproval, approved["approval"]) is not None  # the approval history is kept
        assert s.query(AuditLog).filter(AuditLog.action.like("%book_deleted_kept")).count() == 1
        with pytest.raises(cs.ColoringError, match="already deleted"):
            cs.hide_book(s, s.get(ColoringBook, book_id))
    assert files and all(p.exists() for p in files)  # the files are kept
    with session_scope(session_factory) as s:
        cs.restore_book(s, book_id)
        assert book_id in {b.id for b in cs.list_books(s)} and cs.list_hidden(s) == []
        with pytest.raises(cs.ColoringError, match="not in the deleted books"):
            cs.restore_book(s, book_id)


# --- upgrading ------------------------------------------------------------------------------------

def test_upgrade_from_v8_keeps_coloring_books_and_adds_the_kdp_tables(tmp_path):
    import sqlite3

    from sqlalchemy import inspect

    from kdp_autopilot.db.migrations import LATEST_VERSION, current_version, upgrade_database
    from kdp_autopilot.db.session import create_db_engine, make_session_factory
    from tests.phase_db import V9_TABLES, make_like_v8

    db = tmp_path / "v8.db"
    engine = create_db_engine(db)
    upgrade_database(engine, db, tmp_path / "b0")
    with session_scope(make_session_factory(engine)) as s:
        cs.create_book(s, title="Kept Book", author="Ama Mensah", styles=["mandala"], designs=2)
    engine.dispose()
    con = sqlite3.connect(db)
    make_like_v8(con)
    con.close()
    engine = create_db_engine(db)
    assert current_version(engine) == 8 and not set(V9_TABLES) & set(inspect(engine).get_table_names())
    result = upgrade_database(engine, db, tmp_path / "backups")
    assert LATEST_VERSION == 20 and result.from_version == 8 and result.applied == (9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20)
    assert result.backup_path is not None
    assert set(V9_TABLES) <= set(inspect(engine).get_table_names())
    with session_scope(make_session_factory(engine)) as s:
        assert [b.title for b in cs.list_books(s)] == ["Kept Book"]
        triggers = {r[0] for r in s.execute(text("SELECT tbl_name FROM sqlite_master WHERE type = 'trigger'"))}
        assert {"coloring_listings", "coloring_approvals", "coloring_events"} <= triggers
    engine.dispose()
