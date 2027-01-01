"""Phase 5 production services against a real temporary SQLite database and data folder (synthetic data)."""

from __future__ import annotations

import io
import json
import sqlite3

import pytest
import sqlalchemy.exc
from PIL import Image
from sqlalchemy import text

from kdp_autopilot.db.migrations import LATEST_VERSION, MIGRATIONS, upgrade_database
from kdp_autopilot.db.models import (
    Asset,
    AuditLog,
    Chapter,
    CoverDesign as CoverDesignRow,
    ProductionBuild,
    ProductionBuildAsset,
)
from kdp_autopilot.db.session import create_db_engine, session_scope
from kdp_autopilot.domain.enums import AssetKind, GenerationStage, CheckStatus, PaperType, QualityCategory
from kdp_autopilot.production.cover import CoverDesign
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import quality as qc
from tests.book_data import seed_scored_niche
from tests.phase_db import make_like_phase5
from tests.test_book_factory import build_to_briefs, chapter_ids, chapter_text, manual_step, write_all

DESIGN = CoverDesign(title="Synthetic Pond Guide", author="Ama Mensah", back_text="Synthetic back cover text.")


@pytest.fixture
def files_root(tmp_path):
    return tmp_path / "files"


@pytest.fixture
def project_id(session_factory):
    niche_id = seed_scored_niche(session_factory)
    with session_scope(session_factory) as s:
        return bf.create_project(s, niche_id).id


def locked_version(factory, pid) -> int:
    build_to_briefs(factory, pid)
    write_all(factory, pid)
    with session_scope(factory) as s:
        version = ms.create_version(s, bf.get_project(s, pid).manuscript.id)
        ms.lock_version(s, version.id)
        return version.id


def design_id(factory, pid, design=DESIGN) -> int:
    with session_scope(factory) as s:
        return prod.save_cover_design(s, pid, design).id


def build(factory, files_root, version_id, did, **options) -> int:
    with session_scope(factory) as s:
        return prod.build_production_files(s, files_root, version_id, did, prod.PrintOptions(**options)).id


def png(size=(1200, 1800), colour="#2b6f5e") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, colour).save(out, format="PNG")
    return out.getvalue()


@pytest.fixture
def built(session_factory, files_root, project_id):
    version_id = locked_version(session_factory, project_id)
    did = design_id(session_factory, project_id)
    build_id = build(session_factory, files_root, version_id, did, copyright_holder="Ama Mensah")
    return {"version": version_id, "design": did, "build": build_id}


# --- KDP spec profile -----------------------------------------------------------------------------

def test_spec_profile_save_load_reset_audited(session_factory):
    with session_scope(session_factory) as s:
        assert prod.load_spec(s) == DEFAULT_SPEC and not prod.spec_is_customised(s)
        prod.save_spec(s, DEFAULT_SPEC.model_copy(update={"min_image_dpi": 350}))
    with session_scope(session_factory) as s:
        assert prod.load_spec(s).min_image_dpi == 350 and prod.spec_is_customised(s)
        prod.reset_spec(s)
    with session_scope(session_factory) as s:
        assert prod.load_spec(s) == DEFAULT_SPEC
        actions = [a.action for a in s.query(AuditLog).all()]
        assert "kdp_spec_saved" in actions and "kdp_spec_reset" in actions


# --- uploads and cover designs --------------------------------------------------------------------

def test_cover_picture_upload_dedupes_and_needs_rights(session_factory, files_root, project_id):
    with session_scope(session_factory) as s:
        first = prod.save_background_image(s, files_root, project_id, "cover.png", png())
        again = prod.save_background_image(s, files_root, project_id, "other name.png", png())
        assert first.id == again.id
        assert prod.verify_asset(files_root, first) is None
        assert first.rel_path.startswith("production/") and first.sha256 in first.rel_path
        with pytest.raises(prod.ProductionError, match="PNG or JPEG"):
            prod.save_background_image(s, files_root, project_id, "x.png", b"GIF89a" + b"0" * 100)
        with pytest.raises(prod.ProductionError, match="rights"):
            prod.save_cover_design(s, project_id, DESIGN, background_asset_id=first.id)
        row = prod.save_cover_design(s, project_id, DESIGN, background_asset_id=first.id,
                                     image_rights_confirmed=True)
        assert row.design_no == 1 and row.image_rights_confirmed
        assert prod.design_background(s, files_root, row) == prod.read_asset(files_root, first)
        assert prod.save_cover_design(s, project_id, DESIGN).design_no == 2
        assert prod.latest_cover_design(s, project_id).design_no == 2
        with pytest.raises(prod.ProductionError, match="font"):
            prod.save_cover_design(s, project_id, DESIGN.model_copy(update={"font_key": "missing"}))


def test_cover_picture_from_another_project_is_refused(session_factory, files_root, project_id):
    niche_id = seed_scored_niche(session_factory, name="Another synthetic niche")
    with session_scope(session_factory) as s:
        other = bf.create_project(s, niche_id).id
        picture = prod.save_background_image(s, files_root, other, "cover.png", png())
        with pytest.raises(prod.ProductionError, match="does not belong"):
            prod.save_cover_design(s, project_id, DESIGN, background_asset_id=picture.id,
                                   image_rights_confirmed=True)


def test_unsafe_stored_path_is_refused(files_root):
    asset = Asset(project_id="p", kind=AssetKind.EPUB, filename="x.epub", rel_path="production/../../etc/passwd",
                  sha256="0" * 64, size_bytes=1, media_type="application/epub+zip")
    with pytest.raises(prod.ProductionError, match="unsafe"):
        prod.asset_path(files_root, asset)
    assert "unsafe" in prod.verify_asset(files_root, asset)


# --- builds ---------------------------------------------------------------------------------------

def test_build_writes_checks_and_records_every_file(session_factory, files_root, built):
    with session_scope(session_factory) as s:
        b = prod.get_build(s, built["build"])
        files = prod.build_files(b)
        assert set(files) == set(prod.BUILD_ROLES)
        assert prod.integrity_problems(files_root, b) == []
        assert b.page_count >= DEFAULT_SPEC.paper[PaperType.BW_WHITE].min_pages
        assert b.formatting_status == CheckStatus.PASS, prod.build_checks(b)
        checks = prod.build_checks(b)
        assert len(checks) == 10 and {c["status"] for c in checks} == {"PASS"}
        assert files[AssetKind.FRONT_COVER_PNG].width_px == 1800
        assert files[AssetKind.KINDLE_COVER_JPG].width_px == 1600
        assert prod.read_asset(files_root, files[AssetKind.INTERIOR_PDF]).startswith(b"%PDF")
        assert prod.read_asset(files_root, files[AssetKind.EPUB])[:2] == b"PK"
        assert prod.read_asset(files_root, files[AssetKind.MANUSCRIPT_DOCX])[:2] == b"PK"
        layout = prod.build_layout(b)
        assert layout["margins"]["inside"] >= 0.375 and layout["chapter_pages"]
        audit = s.query(AuditLog).filter_by(action="production_build_created").one()
        assert json.loads(audit.details)["files"][AssetKind.EPUB.value] == files[AssetKind.EPUB].sha256
    # temporary build folders are cleaned up
    assert not [p for p in files_root.iterdir() if p.name.startswith("build-")]


def test_build_refuses_bad_requests(session_factory, files_root, project_id):
    version_id = locked_version(session_factory, project_id)
    did = design_id(session_factory, project_id)
    with session_scope(session_factory) as s:
        with pytest.raises(prod.ProductionError, match="Trim size"):
            prod.build_production_files(s, files_root, version_id, did, prod.PrintOptions(trim_key="1x1"))
        with pytest.raises(prod.ProductionError, match="does not exist"):
            prod.build_production_files(s, files_root, 9999, did, prod.PrintOptions())
        with pytest.raises(prod.ProductionError, match="does not belong"):
            prod.build_production_files(s, files_root, version_id, 9999, prod.PrintOptions())
    with pytest.raises(ValueError):
        prod.PrintOptions(font_size=40)


def test_version_with_missing_chapter_text_is_refused(session_factory, files_root, project_id):
    build_to_briefs(session_factory, project_id)
    first = chapter_ids(session_factory, project_id)[0]
    with session_scope(session_factory) as s:
        title = s.get(Chapter, first).title
    manual_step(session_factory, project_id, GenerationStage.CHAPTER, chapter_text(title, 200, "liner"),
                chapter_id=first)  # only the first chapter has text
    with session_scope(session_factory) as s:
        version_id = ms.create_version(s, bf.get_project(s, project_id).manuscript.id).id
    did = design_id(session_factory, project_id)
    with session_scope(session_factory) as s:
        with pytest.raises(prod.ProductionError, match="no text"):
            prod.build_production_files(s, files_root, version_id, did, prod.PrintOptions())


def test_draft_version_builds_with_a_note(session_factory, files_root, project_id):
    build_to_briefs(session_factory, project_id)
    write_all(session_factory, project_id)
    with session_scope(session_factory) as s:
        version_id = ms.create_version(s, bf.get_project(s, project_id).manuscript.id).id
    bid = build(session_factory, files_root, version_id, design_id(session_factory, project_id), trim_key="5x8",
                paper=PaperType.BW_CREAM, bleed=True, inside_min=0.75, outside=0.45)
    with session_scope(session_factory) as s:
        b = prod.get_build(s, bid)
        assert any("draft" in n for n in prod.build_notes(b))
        assert b.trim_key == "5x8" and b.bleed and b.paper == PaperType.BW_CREAM
        assert b.formatting_status == CheckStatus.PASS, prod.build_checks(b)


def test_build_records_are_append_only(session_factory, built):
    with session_scope(session_factory) as s:
        with pytest.raises(sqlalchemy.exc.DatabaseError, match="append-only"):
            s.execute(text("UPDATE production_builds SET page_count = 1 WHERE id = :i"), {"i": built["build"]})
    for table in ("assets", "production_build_assets", "cover_designs", "production_builds"):
        with session_scope(session_factory) as s:
            with pytest.raises(sqlalchemy.exc.DatabaseError, match="append-only"):
                s.execute(text(f"DELETE FROM {table}"))
    with session_scope(session_factory) as s:
        assert s.query(ProductionBuild).count() == 1 and s.query(ProductionBuildAsset).count() == 7
        assert s.query(CoverDesignRow).count() == 1


# --- formatting in the quality gate ---------------------------------------------------------------

def formatting(report) -> dict[str, str]:
    return {c["key"]: c["status"] for c in qc.report_checks(report)
            if c["category"] == QualityCategory.FORMATTING.value}


def test_quality_review_uses_the_build(session_factory, files_root, built):
    with session_scope(session_factory) as s:
        report = qc.run_review(s, built["version"], files_root=files_root)
        assert report.production_build_id == built["build"]
        assert report.formatting_status == CheckStatus.PASS
        assert set(formatting(report).values()) == {"PASS"} and len(formatting(report)) == 10
        assert qc.stale_reasons(s, report) == []
        report_id = report.id
    build(session_factory, files_root, built["version"], built["design"], trim_key="5.5x8.5")
    with session_scope(session_factory) as s:
        assert "A newer production build exists." in qc.stale_reasons(s, qc.get_report(s, report_id))


def test_changed_or_missing_files_fail_the_formatting_checks(session_factory, files_root, built):
    with session_scope(session_factory) as s:
        files = prod.build_files(prod.get_build(s, built["build"]))
        epub_path = prod.asset_path(files_root, files[AssetKind.EPUB])
        cover_path = prod.asset_path(files_root, files[AssetKind.COVER_PDF])
    epub_path.write_bytes(epub_path.read_bytes() + b"tampered")
    with session_scope(session_factory) as s:
        report = qc.run_review(s, built["version"], files_root=files_root)
        assert report.formatting_status == CheckStatus.FAIL
        assert set(formatting(report).values()) == {"FAIL"}
    cover_path.unlink()
    with session_scope(session_factory) as s:
        result = prod.formatting_for_version(s, qc.og.get_version(s, built["version"]), files_root)
        assert all(c.status == CheckStatus.FAIL for c in result.checks)
        assert any("missing" in e for c in result.checks for e in c.evidence)
        # Without the data folder the files cannot be re-checked, so nothing passes.
        result = prod.formatting_for_version(s, qc.og.get_version(s, built["version"]), None)
        assert all(c.status == CheckStatus.NOT_EVALUABLE for c in result.checks)


def test_no_build_means_formatting_not_evaluable(session_factory, files_root, project_id):
    version_id = locked_version(session_factory, project_id)
    with session_scope(session_factory) as s:
        report = qc.run_review(s, version_id, files_root=files_root)
        assert report.production_build_id is None
        assert set(formatting(report).values()) == {"NOT_EVALUABLE"}


# --- migration from Phase 4 -----------------------------------------------------------------------

def _make_like_phase4(con: sqlite3.Connection) -> None:
    """A new database is built from today's models, so it already has the Phase 5 tables and column.
    Remove them to get the database the Phase 4 release made."""
    make_like_phase5(con)
    sql = con.execute("SELECT sql FROM sqlite_master WHERE name = 'quality_reports'").fetchone()[0]
    sql = sql.replace("\tproduction_build_id INTEGER, \n", "")
    sql = sql.replace(", \n\tCONSTRAINT fk_quality_reports_production_build_id_production_builds FOREIGN KEY"
                      "(production_build_id) REFERENCES production_builds (id) ON DELETE RESTRICT", "")
    assert "production_build" not in sql
    con.execute("DROP INDEX ix_quality_reports_production_build_id")
    con.execute("DROP TABLE quality_reports")
    con.execute(sql)
    con.execute("CREATE INDEX ix_quality_reports_project_id ON quality_reports (project_id)")
    phase5 = ("production_build_assets", "production_builds", "cover_designs", "assets")
    for (trigger,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name IN "
                                  "(?, ?, ?, ?)", phase5).fetchall():
        con.execute(f"DROP TRIGGER {trigger}")
    for table in phase5:
        con.execute(f"DROP TABLE {table}")
    con.commit()


def test_phase4_database_upgrades_to_v5_and_keeps_reports(tmp_path):
    db = tmp_path / "old.sqlite3"
    engine = create_db_engine(db)
    assert upgrade_database(engine, db, tmp_path / "backups", migrations=MIGRATIONS[:4]).applied == (1, 2, 3, 4)
    engine.dispose()
    con = sqlite3.connect(db)
    _make_like_phase4(con)
    con.execute("INSERT INTO user_settings (key, value, created_at, updated_at) VALUES ('kept.setting', 'kept', "
                "'2026-12-14', '2026-12-14')")
    con.commit()
    assert "production_build_id" not in [r[1] for r in con.execute("PRAGMA table_info(quality_reports)")]
    assert con.execute("SELECT name FROM sqlite_master WHERE name='production_builds'").fetchone() is None
    con.close()
    engine = create_db_engine(db)
    result = upgrade_database(engine, db, tmp_path / "backups")
    engine.dispose()
    assert LATEST_VERSION == 20 and result.from_version == 4 and result.applied == (5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20)
    assert result.backup_path is not None and "pre-v5" in result.backup_path.name
    con = sqlite3.connect(db)
    assert con.execute("SELECT value FROM user_settings WHERE key='kept.setting'").fetchone() == ("kept",)
    assert "production_build_id" in [r[1] for r in con.execute("PRAGMA table_info(quality_reports)")]
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"assets", "cover_designs", "production_builds", "production_build_assets"} <= tables
    triggers = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
    for table in ("assets", "cover_designs", "production_builds", "production_build_assets"):
        assert {f"trg_{table}_no_update", f"trg_{table}_no_delete"} <= triggers
    con.close()
