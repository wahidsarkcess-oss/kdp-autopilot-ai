"""Phase 6 KDP listing, approval and publishing services (temporary SQLite database, synthetic data only).

Nothing here contacts Amazon or KDP: the services only record what the owner says happened there.
"""

from __future__ import annotations

import io
import json
import zipfile

import pytest
import sqlalchemy.exc
from sqlalchemy import select, text

from kdp_autopilot.db.models import (
    AuditLog,
    Project,
    PublicationApproval,
)
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import RevisionSource, AIDisclosure, CheckStatus, PublicationFormat, PublicationStatus as S, RightsBasis
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import quality as qc
from tests import kdp_flow as kf
from tests.factories import fake_asin
from tests.test_book_factory import chapter_ids
from tests.test_production_services import DESIGN, design_id
from tests.page_flow import look_through

ASIN = "B0SYNTH001"


@pytest.fixture
def root(tmp_path):
    return tmp_path / "files"


@pytest.fixture
def book(session_factory, root):
    return kf.ready_book(session_factory, root)


@pytest.fixture
def token(session_factory):
    return kf.owner_token(session_factory)


def approve(factory, root, pid, token):
    look_through(factory, root, pid, token)
    kf.fresh(factory, token)
    with session_scope(factory) as s:
        return pub.approve(s, pid, token, root, note="Looks right.").id


@pytest.fixture
def approved(session_factory, root, book, token):
    book["approval"] = approve(session_factory, root, book["project"], token)
    return book


def act(factory, root, pid, action, token, note=None):
    with session_scope(factory) as s:
        return pub.transition(s, pid, action, token, root, note=note)


def sync(factory, root, pid):
    with session_scope(factory) as s:
        result = pub.sync(s, pid, root)
        return result.invalidated_now, result.warning


def tick_all(factory, pid, token):
    with session_scope(factory) as s:
        data = pub.approved_listing_data(s, pub.current_approval(s, pid))
        pub.save_checklist(s, pid, {k: True for k, _ in pub.checklist_items(data)}, token)


# --- the listing -------------------------------------------------------------------------------

def test_listing_is_saved_as_files_and_checked(session_factory, root, book):
    with session_scope(session_factory) as s:
        row = lst.get_listing(s, book["listing"])
        assert row.listing_no == 1 and row.manuscript_version_id == book["version"]
        assert row.production_build_id == book["build"] and row.declaration_id == book["declaration"]
        assert row.overall_status in (CheckStatus.PASS.value, CheckStatus.WARNING.value)
        desc = lst.read_file(root, row, "description").decode()
        meta = json.loads(lst.read_file(root, row, "metadata"))
        assert desc.strip() == lst.listing_data(row).description and meta["listing"]["title"] == lst.listing_data(row).title
        assert meta["listing"]["keywords"] and "password" not in json.dumps(meta).lower()
        assert lst.file_problems(root, row) == [] and lst.stale_reasons(s, row, root) == []
        assert row.description_rel_path.startswith("listing/") and ".." not in row.description_rel_path
        assert any(a.action == "listing_saved" for a in s.scalars(select(AuditLog)))


def test_listing_needs_an_approved_manuscript(session_factory, root):
    pid = kf.new_project(session_factory)
    with session_scope(session_factory) as s:
        with pytest.raises(lst.ListingError):
            lst.draft_for(s, pid, root)


def test_listing_versions_are_append_only(session_factory, book):
    for sql in ("UPDATE listing_versions SET data_json = '{}'", "DELETE FROM listing_versions"):
        with pytest.raises(sqlalchemy.exc.DatabaseError):
            with session_scope(session_factory) as s:
                s.execute(text(sql))


def test_listing_goes_stale_when_the_book_changes(session_factory, root, book):
    pid = book["project"]
    with session_scope(session_factory) as s:
        lst.save_rules(s, json.dumps({"keyword_slots": 6}))
        reasons = lst.stale_reasons(s, lst.get_listing(s, book["listing"]), root)
        assert any("rules" in r.lower() for r in reasons)
        lst.reset_rules(s)
    from tests.test_production_services import build
    build(session_factory, root, book["version"], book["design"], trim_key="5.5x8.5")
    with session_scope(session_factory) as s:
        assert any("build" in r.lower() for r in lst.stale_reasons(s, lst.get_listing(s, book["listing"]), root))
    kf.declare(session_factory, pid)
    with session_scope(session_factory) as s:
        assert any("declaration" in r.lower()
                   for r in lst.stale_reasons(s, lst.get_listing(s, book["listing"]), root))


def test_tampered_listing_file_is_detected(session_factory, root, book):
    with session_scope(session_factory) as s:
        row = lst.get_listing(s, book["listing"])
        lst.file_path(root, row.description_rel_path).write_text("Changed by hand.", encoding="utf-8")
        assert lst.file_problems(root, row)
        with pytest.raises(lst.ListingError):
            lst.read_file(root, row, "description")


def test_quality_check_uses_the_listing(session_factory, root):
    pid = kf.new_project(session_factory)
    from tests.test_production_services import build, locked_version
    vid = locked_version(session_factory, pid)
    build(session_factory, root, vid, design_id(session_factory, pid), copyright_holder=DESIGN.author)
    kf.declare(session_factory, pid)
    with session_scope(session_factory) as s:
        report = qc.run_review(s, vid, files_root=root)
        checks = {c["key"]: c["status"] for c in qc.report_checks(report)}
        assert checks["metadata_listing"] == "NOT_EVALUABLE" and checks["description"] == "NOT_EVALUABLE"
    bad = kf.good_listing(session_factory, root, pid, categories=[])
    kf.save_listing(session_factory, root, pid, bad)
    with session_scope(session_factory) as s:
        assert "A newer KDP listing was saved after this report." in qc.stale_reasons(s, qc.get_report(s, report.id))
        report = qc.run_review(s, vid, files_root=root)
        assert {c["key"]: c["status"] for c in qc.report_checks(report)}["metadata_listing"] == "FAIL"
        assert not qc.readiness(s, pid).ready


def test_good_book_reaches_ready_for_approval(session_factory, book):
    assert kf.status(session_factory, book["project"]) == S.READY_FOR_APPROVAL


# --- approval ----------------------------------------------------------------------------------

def test_approval_needs_the_signed_in_owner_and_a_fresh_password(session_factory, root, book, token):
    pid = book["project"]
    for bad_token in (None, "made-up"):
        with session_scope(session_factory) as s:
            with pytest.raises(auth.AuthError):
                pub.approve(s, pid, bad_token, root)
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError, match="Re-enter"):
            pub.approve(s, pid, token, root)
    assert kf.status(session_factory, pid) == S.READY_FOR_APPROVAL
    approval_id = approve(session_factory, root, pid, token)
    with session_scope(session_factory) as s:
        approval = s.get(PublicationApproval, approval_id)
        assert approval.manuscript_version_id == book["version"]
        assert approval.production_build_id == book["build"] and approval.cover_design_id == book["design"]
        assert approval.listing_version_id == book["listing"] and approval.declaration_id == book["declaration"]
        assert approval.quality_report_id and approval.originality_report_id and approval.approved_at
        assert len(approval.fingerprint) == 64
        assert s.get(Project, pid).status == S.OWNER_APPROVED
        with pytest.raises(auth.AuthError):  # one password confirmation, one approval
            auth.require_owner(s, token, fresh_password=True)
        assert any(a.action == "publication_approved" for a in s.scalars(select(AuditLog)))


def test_book_that_is_not_ready_cannot_be_approved(session_factory, root, token):
    pid = kf.new_project(session_factory)
    kf.fresh(session_factory, token)
    with session_scope(session_factory) as s:
        with pytest.raises(pub.PublishingError, match="not ready"):
            pub.approve(s, pid, token, root)


def test_second_approval_is_refused(session_factory, root, approved, token):
    kf.fresh(session_factory, token)
    with session_scope(session_factory) as s:
        with pytest.raises(pub.PublishingError):
            pub.approve(s, approved["project"], token, root)


def test_approval_records_cannot_be_changed_or_deleted(session_factory, approved):
    for sql in ("UPDATE publication_approvals SET manuscript_version_id = 999",
                "UPDATE publication_approvals SET fingerprint = 'x'",
                "DELETE FROM publication_approvals", "DELETE FROM publication_events",
                "UPDATE publication_events SET note = 'x'"):
        with pytest.raises(sqlalchemy.exc.DatabaseError):
            with session_scope(session_factory) as s:
                s.execute(text(sql))


def _new_manuscript_version(factory, pid):
    with session_scope(factory) as s:
        chapter_id = chapter_ids(factory, pid)[0]
        ms.add_revision(s, chapter_id, "A changed chapter about clean pond water. " * 40,
                        source=RevisionSource.OWNER_EDIT, acknowledge_locked=True)


def _new_cover(factory, pid):
    design_id(factory, pid)


def _new_declaration(factory, pid):
    with session_scope(factory) as s:
        qc.record_declaration(s, pid, rights_basis=RightsBasis.OWN_ORIGINAL, ai_text=AIDisclosure.AI_ASSISTED,
                              ai_images=AIDisclosure.NONE, ai_translation=AIDisclosure.NONE)


def _new_listing(factory, pid, root):
    with session_scope(factory) as s:
        data = lst.listing_data(lst.latest_listing(s, pid)).model_copy(update={"keywords": ["pond water care"]})
        lst.save_listing(s, root, pid, data)


def _tamper_build_file(factory, pid, root):
    with session_scope(factory) as s:
        build = prod.latest_build(s, lst.approved_version(s, pid).id)
        asset = next(iter(prod.build_files(build).values()))
        prod.asset_path(root, asset).write_bytes(b"tampered")


def _tamper_listing_file(factory, pid, root):
    with session_scope(factory) as s:
        row = lst.latest_listing(s, pid)
        lst.file_path(root, row.metadata_rel_path).write_text("{}", encoding="utf-8")


@pytest.mark.parametrize("change", ["manuscript", "cover", "declaration", "listing", "build_file", "listing_file"])
def test_any_change_invalidates_the_approval(session_factory, root, approved, change):
    pid = approved["project"]
    {"manuscript": lambda: _new_manuscript_version(session_factory, pid),
     "cover": lambda: _new_cover(session_factory, pid),
     "declaration": lambda: _new_declaration(session_factory, pid),
     "listing": lambda: _new_listing(session_factory, pid, root),
     "build_file": lambda: _tamper_build_file(session_factory, pid, root),
     "listing_file": lambda: _tamper_listing_file(session_factory, pid, root)}[change]()
    reasons, _ = sync(session_factory, root, pid)
    assert reasons, change
    with session_scope(session_factory) as s:
        approval = s.get(PublicationApproval, approved["approval"])
        assert approval.invalidated_at is not None and approval.invalidation_reason
        assert pub.current_approval(s, pid) is None
        assert s.get(Project, pid).status not in (S.OWNER_APPROVED, S.SUBMISSION_IN_PROGRESS)
        with pytest.raises(pub.PublishingError):
            pub.export_package(s, pid, root)
    assert sync(session_factory, root, pid) == ([], None)  # invalidated once


def test_unchanged_book_keeps_its_approval(session_factory, root, approved):
    assert sync(session_factory, root, approved["project"]) == ([], None)
    assert kf.status(session_factory, approved["project"]) == S.OWNER_APPROVED


def test_changes_after_submission_only_warn(session_factory, root, approved, token):
    pid = approved["project"]
    act(session_factory, root, pid, "start_submission", token)
    tick_all(session_factory, pid, token)
    act(session_factory, root, pid, "mark_submitted", token)
    _new_cover(session_factory, pid)
    reasons, warning = sync(session_factory, root, pid)
    assert reasons and "not affected" in warning
    assert kf.status(session_factory, pid) == S.SUBMITTED


# --- status changes --------------------------------------------------------------------------

def test_full_path_to_published(session_factory, root, approved, token):
    pid = approved["project"]
    with session_scope(session_factory) as s:
        assert pub.available_actions(s, s.get(Project, pid)) == ["withdraw", "start_submission", "hold"]
    assert act(session_factory, root, pid, "start_submission", token) == S.SUBMISSION_IN_PROGRESS
    with pytest.raises(pub.PublishingError, match="checklist"):
        act(session_factory, root, pid, "mark_submitted", token)
    with pytest.raises(pub.PublishingError, match="not possible"):
        act(session_factory, root, pid, "mark_published", token)
    tick_all(session_factory, pid, token)
    assert act(session_factory, root, pid, "mark_submitted", token) == S.SUBMITTED
    with pytest.raises(pub.PublishingError, match="ASIN"):
        act(session_factory, root, pid, "mark_published", token)
    with session_scope(session_factory) as s:
        pub.record_asin(s, pid, PublicationFormat.KINDLE, ASIN.lower(), token)
    assert act(session_factory, root, pid, "mark_published", token) == S.PUBLISHED
    with session_scope(session_factory) as s:
        rows = pub.publications(s, pid)
        assert {p.book_format for p in rows} == {PublicationFormat.KINDLE, PublicationFormat.PAPERBACK}
        kindle = next(p for p in rows if p.book_format == PublicationFormat.KINDLE)
        assert kindle.asin == ASIN and kindle.submitted_on and kindle.approval_id == approved["approval"]
        assert pub.product_url(ASIN).endswith(f"/dp/{ASIN}")
        steps = [(e.from_status, e.to_status) for e in reversed(pub.history(s, pid))]
        assert steps[-4:] == [(S.READY_FOR_APPROVAL, S.OWNER_APPROVED), (S.OWNER_APPROVED, S.SUBMISSION_IN_PROGRESS),
                              (S.SUBMISSION_IN_PROGRESS, S.SUBMITTED), (S.SUBMITTED, S.PUBLISHED)]


def test_cancel_withdraw_reject_and_reopen(session_factory, root, approved, token):
    pid = approved["project"]
    act(session_factory, root, pid, "start_submission", token)
    assert act(session_factory, root, pid, "cancel_submission", token) == S.OWNER_APPROVED
    assert act(session_factory, root, pid, "withdraw", token) == S.READY_FOR_APPROVAL
    with session_scope(session_factory) as s:
        assert pub.current_approval(s, pid) is None
        assert s.get(PublicationApproval, approved["approval"]).invalidation_reason == "Withdrawn by the owner."
    approve(session_factory, root, pid, token)
    act(session_factory, root, pid, "start_submission", token)
    tick_all(session_factory, pid, token)
    act(session_factory, root, pid, "mark_submitted", token)
    with pytest.raises(pub.PublishingError, match="note"):
        act(session_factory, root, pid, "mark_rejected", token)
    assert act(session_factory, root, pid, "mark_rejected", token, note="KDP asked for a new cover.") == S.REJECTED
    assert act(session_factory, root, pid, "reopen", token) in (S.QUALITY_REVIEW, S.READY_FOR_APPROVAL)
    with session_scope(session_factory) as s:
        assert pub.current_approval(s, pid) is None


def test_hold_and_resume(session_factory, root, approved, token):
    pid = approved["project"]
    with pytest.raises(pub.PublishingError, match="note"):
        act(session_factory, root, pid, "hold", token)
    assert act(session_factory, root, pid, "hold", token, note="Waiting for a proof copy.") == S.ON_HOLD
    with pytest.raises(pub.PublishingError):
        act(session_factory, root, pid, "hold", token, note="again")
    assert act(session_factory, root, pid, "resume", token) == S.OWNER_APPROVED
    with pytest.raises(pub.PublishingError):
        act(session_factory, root, pid, "resume", token)


def test_hold_resume_after_approval_lost_goes_back_to_review(session_factory, root, approved, token):
    pid = approved["project"]
    act(session_factory, root, pid, "hold", token, note="Pause.")
    _new_cover(session_factory, pid)
    sync(session_factory, root, pid)
    assert act(session_factory, root, pid, "resume", token) in (S.QUALITY_REVIEW, S.QUALITY_FAILED,
                                                                 S.READY_FOR_APPROVAL)
    assert kf.status(session_factory, pid) != S.OWNER_APPROVED


def test_status_changes_need_the_owner(session_factory, root, approved):
    pid = approved["project"]
    for action in ("start_submission", "withdraw", "hold"):
        with session_scope(session_factory) as s:
            with pytest.raises(auth.AuthError):
                pub.transition(s, pid, action, None, root, note="x")
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError):
            pub.save_checklist(s, pid, {}, None)
        with pytest.raises(pub.PublishingError, match="approval form"):
            pub.transition(s, pid, "approve", "anything", root)


def test_start_submission_refused_once_files_change(session_factory, root, approved, token):
    pid = approved["project"]
    _tamper_build_file(session_factory, pid, root)
    with pytest.raises(pub.PublishingError):
        act(session_factory, root, pid, "start_submission", token)


def test_checklist_belongs_to_one_approval(session_factory, root, approved, token):
    pid = approved["project"]
    tick_all(session_factory, pid, token)
    with session_scope(session_factory) as s:
        assert all(pub.load_checklist(s, pid).values())
    act(session_factory, root, pid, "withdraw", token)
    approve(session_factory, root, pid, token)
    with session_scope(session_factory) as s:
        assert pub.load_checklist(s, pid) == {}


def test_checklist_and_steps_follow_the_formats():
    from kdp_autopilot.listing.model import ListingData
    kindle_only = ListingData(sell_paperback=False)
    keys = [k for k, _ in pub.checklist_items(kindle_only)]
    assert "kindle_content" in keys and "paper_content" not in keys
    assert not any("Paperback" in step for step in pub.guided_steps(kindle_only))
    assert any(pub.KDP_URL in step for step in pub.guided_steps(None))


# --- ASINs and export -----------------------------------------------------------------------------

def test_asin_rules(session_factory, root, approved, token):
    pid = approved["project"]
    with session_scope(session_factory) as s:
        with pytest.raises(pub.PublishingError, match="after you have submitted"):
            pub.record_asin(s, pid, PublicationFormat.KINDLE, ASIN, token)
    act(session_factory, root, pid, "start_submission", token)
    tick_all(session_factory, pid, token)
    act(session_factory, root, pid, "mark_submitted", token)
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError):
            pub.record_asin(s, pid, PublicationFormat.KINDLE, ASIN, None)
        for bad in ("short", "B0TOOLONGASIN", "B0BAD!0001"):
            with pytest.raises(pub.PublishingError):
                pub.record_asin(s, pid, PublicationFormat.KINDLE, bad, token)
        with pytest.raises(pub.PublishingError, match="competitor"):
            pub.record_asin(s, pid, PublicationFormat.KINDLE, fake_asin(500), token)
        pub.record_asin(s, pid, PublicationFormat.KINDLE, ASIN, token)
        pub.record_asin(s, pid, PublicationFormat.KINDLE, ASIN, token, notes="same again is fine")
        with pytest.raises(pub.PublishingError, match="already recorded"):
            pub.record_asin(s, pid, PublicationFormat.PAPERBACK, ASIN, token)


def test_asin_is_unique_in_the_database(session_factory, approved):
    from kdp_autopilot.db.models import Publication
    with pytest.raises(sqlalchemy.exc.IntegrityError):
        with session_scope(session_factory) as s:
            s.add(Publication(project_id=approved["project"], book_format=PublicationFormat.KINDLE, asin="SHORT"))


def test_export_package_holds_exactly_what_was_approved(session_factory, root, approved):
    pid = approved["project"]
    with session_scope(session_factory) as s:
        name, data = pub.export_package(s, pid, root)
    assert name.endswith(f"-approved-package-{approved['approval']}.zip")
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
        assert {"listing/description.txt", "listing/listing-metadata.json", "KDP-STEPS.md",
                "reports/quality-and-originality.md"} <= names
        assert any(n.startswith("files/") and n.endswith(".pdf") for n in names)
        assert any(n.endswith(".epub") for n in names)
        assert manifest["approval"]["id"] == approved["approval"]
        import hashlib
        for file_name, info in manifest["files"].items():
            assert hashlib.sha256(zf.read(file_name)).hexdigest() == info["sha256"]
        blob = b"".join(zf.read(n) for n in names).lower()
        assert b"password=" not in blob


def test_export_refused_without_an_approval(session_factory, root, book):
    with session_scope(session_factory) as s:
        with pytest.raises(pub.PublishingError, match="no valid approval"):
            pub.export_package(s, book["project"], root)


# --- schema upgrade ------------------------------------------------------------------------------

def test_phase5_database_upgrades_to_v6_and_keeps_quality_reports(tmp_path):
    import sqlite3

    from kdp_autopilot.config import Settings
    from kdp_autopilot.db.migrations import LATEST_VERSION, upgrade_database
    from kdp_autopilot.db.session import create_db_engine, make_session_factory
    from tests.phase_db import make_like_phase5

    settings = Settings(environment="test", data_dir=tmp_path / "data")
    db = settings.resolved_db_path
    engine = create_db_engine(db)
    upgrade_database(engine, db, settings.backup_dir)
    factory = make_session_factory(engine)
    kf.ready_book(factory, tmp_path / "files")
    engine.dispose()
    con = sqlite3.connect(db)
    con.execute("PRAGMA foreign_keys = OFF")
    make_like_phase5(con)
    con.execute("DELETE FROM schema_version WHERE version = 6")
    con.commit()
    count = con.execute("SELECT COUNT(*) FROM quality_reports").fetchone()[0]
    assert count >= 1
    con.close()
    engine = create_db_engine(db)
    result = upgrade_database(engine, db, settings.backup_dir)
    engine.dispose()
    assert LATEST_VERSION == 20 and result.from_version == 5 and result.applied == (6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20)
    assert result.backup_path is not None and "pre-v6" in result.backup_path.name
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM quality_reports").fetchone()[0] == count
    assert "listing_version_id" in [r[1] for r in con.execute("PRAGMA table_info(quality_reports)")]
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"owner_accounts", "owner_sessions", "listing_versions", "publication_approvals", "publication_events",
            "publications"} <= tables
    triggers = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    assert {"trg_listing_versions_no_update", "trg_publication_approvals_no_delete"} <= triggers
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    con.close()
