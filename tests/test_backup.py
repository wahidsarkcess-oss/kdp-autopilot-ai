"""Phase 8: full backups, verification and restore (temporary folders and synthetic data only)."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import func, select

from kdp_autopilot import backup, backup_cli
from kdp_autopilot.config import Settings
from kdp_autopilot.db.migrations import LATEST_VERSION
from kdp_autopilot.db.models import AuditLog, Niche
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.services.bootstrap import bootstrap


@pytest.fixture
def app(tmp_path):
    settings = Settings(environment="test", data_dir=tmp_path / "data", auto_backup=False)
    ctx = bootstrap(settings)
    root = settings.resolved_data_dir
    (root / "production").mkdir()
    (root / "production" / "interior.pdf").write_bytes(b"%PDF-1.7 synthetic interior")
    (root / "listing" / "p1").mkdir(parents=True)
    (root / "listing" / "p1" / "description.txt").write_text("A synthetic description.", encoding="utf-8")
    with session_scope(ctx.session_factory) as s:
        s.add(Niche(name="Backyard ponds"))
    yield ctx
    ctx.engine.dispose()


def niche_names(settings: Settings) -> list[str]:
    engine = create_db_engine(settings.resolved_db_path)
    try:
        with session_scope(make_session_factory(engine)) as s:
            return sorted(s.scalars(select(Niche.name)))
    finally:
        engine.dispose()


def stale_heartbeat(settings: Settings) -> None:
    path = settings.resolved_data_dir / backup.HEARTBEAT_FILE
    if path.exists():
        old = time.time() - 600
        os.utime(path, (old, old))


def rewrite_zip(src: Path, dst: Path, change) -> Path:
    """Copy a backup zip, letting ``change(name, data)`` return new bytes (or None to drop the entry)."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            data = change(info.filename, zin.read(info))
            if data is not None:
                zout.writestr(info.filename, data)
    return dst


def test_backup_holds_database_files_and_manifest(app):
    path = backup.create_backup(app.settings, "manual")
    assert path.parent == app.settings.full_backup_dir and path.name.endswith("-manual.zip")
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        manifest = json.loads(z.read("manifest.json"))
    assert "database/kdp_autopilot.db" in names
    assert "files/production/interior.pdf" in names and "files/listing/p1/description.txt" in names
    assert not any(n.startswith(("files/backups", "files/logs")) for n in names)  # no logs, no backups of backups
    assert not any(n.endswith(backup.HEARTBEAT_FILE) for n in names)
    assert manifest["schema_version"] == LATEST_VERSION and manifest["format"] == backup.FORMAT
    assert {f["path"] for f in manifest["files"]} == names - {"manifest.json", "database/kdp_autopilot.db"}
    result = backup.verify_backup(path)
    assert result.ok, result.problems
    if os.name == "posix":
        assert oct(path.stat().st_mode & 0o777) == "0o600"


def test_backup_without_a_database_is_refused(tmp_path):
    with pytest.raises(backup.BackupError, match="no database"):
        backup.create_backup(Settings(data_dir=tmp_path / "empty"))


def test_restore_brings_back_data_and_keeps_current_data_aside(app):
    settings = app.settings
    path = backup.create_backup(settings, "manual")
    # Change things after the backup.
    with session_scope(app.session_factory) as s:
        s.add(Niche(name="Added later"))
    (settings.resolved_data_dir / "production" / "interior.pdf").write_bytes(b"changed")
    (settings.resolved_data_dir / "production" / "new.pdf").write_bytes(b"new file")
    app.engine.dispose()
    stale_heartbeat(settings)

    result = backup.restore_backup(path, settings)
    assert niche_names(settings) == ["Backyard ponds"]
    root = settings.resolved_data_dir
    assert (root / "production" / "interior.pdf").read_bytes() == b"%PDF-1.7 synthetic interior"
    assert not (root / "production" / "new.pdf").exists()
    # Nothing was deleted: the replaced data is kept aside and in a safety backup.
    assert (result.previous_dir / "production" / "new.pdf").read_bytes() == b"new file"
    assert (result.previous_dir / "kdp_autopilot.db").is_file()
    assert result.safety_backup.name.endswith("-pre-restore.zip") and backup.verify_backup(result.safety_backup).ok
    assert path.exists()  # the backup itself is untouched


def test_restore_refuses_while_the_app_is_in_use(app):
    path = backup.create_backup(app.settings)
    backup.heartbeat(app.settings)
    with pytest.raises(backup.BackupError, match="running"):
        backup.restore_backup(path, app.settings)
    assert backup.app_seems_running(app.settings)
    assert not backup.app_seems_running(app.settings, now=time.time() + 600)


def test_damaged_backup_is_refused_and_nothing_changes(app, tmp_path):
    settings = app.settings
    path = backup.create_backup(settings)
    bad = rewrite_zip(path, tmp_path / "bad.zip",
                      lambda n, d: b"tampered" if n == "files/production/interior.pdf" else d)
    result = backup.verify_backup(bad)
    assert not result.ok and "does not match its recorded hash" in " ".join(result.problems)
    with session_scope(app.session_factory) as s:
        s.add(Niche(name="Current"))
    app.engine.dispose()
    stale_heartbeat(settings)
    with pytest.raises(backup.BackupError, match="failed its checks"):
        backup.restore_backup(bad, settings)
    assert niche_names(settings) == ["Backyard ponds", "Current"]
    assert not list(settings.resolved_data_dir.glob("restore-previous-*"))


@pytest.mark.parametrize("name", ["../evil.txt", "/etc/evil", "files/../../evil", "C:/evil.txt", "files\\evil",
                                  "files/backups/x.zip", "files/logs/app.log", "other/thing.txt"])
def test_unsafe_entry_names_are_refused(app, tmp_path, name):
    path = backup.create_backup(app.settings)
    bad = tmp_path / "evil.zip"
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(bad, "w") as zout:
        for info in zin.infolist():
            zout.writestr(info.filename, zin.read(info))
        zout.writestr(name, b"x")
    result = backup.verify_backup(bad)
    assert not result.ok


def test_links_and_zip_bombs_are_refused(app, tmp_path):
    path = backup.create_backup(app.settings)
    link = tmp_path / "link.zip"
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(link, "w") as zout:
        for info in zin.infolist():
            zout.writestr(info.filename, zin.read(info))
        info = zipfile.ZipInfo("files/link")
        info.external_attr = (0o120777 << 16)
        zout.writestr(info, "/etc/passwd")
    assert "is a link" in " ".join(backup.verify_backup(link).problems)

    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            zout.writestr(info.filename, zin.read(info))
        zout.writestr("files/zeros.bin", b"\0" * (50 * 1024 * 1024))
    assert "zip bomb" in " ".join(backup.verify_backup(bomb).problems)
    assert "larger than the allowed size" in " ".join(backup.verify_backup(path, max_total_bytes=10).problems)


def test_manifest_problems_are_refused(app, tmp_path):
    path = backup.create_backup(app.settings)
    no_manifest = rewrite_zip(path, tmp_path / "a.zip", lambda n, d: None if n == "manifest.json" else d)
    assert "no manifest" in " ".join(backup.verify_backup(no_manifest).problems)
    missing = rewrite_zip(path, tmp_path / "b.zip",
                          lambda n, d: None if n == "files/listing/p1/description.txt" else d)
    assert "missing from the zip" in " ".join(backup.verify_backup(missing).problems)
    foreign = rewrite_zip(path, tmp_path / "c.zip",
                          lambda n, d: b'{"format": "something-else"}' if n == "manifest.json" else d)
    assert "not a KDP Autopilot AI backup" in " ".join(backup.verify_backup(foreign).problems)
    (tmp_path / "junk.zip").write_bytes(b"not a zip")
    assert "not a readable zip" in " ".join(backup.verify_backup(tmp_path / "junk.zip").problems)


def _with_database(path: Path, tmp_path: Path, mutate) -> Path:
    """A backup whose database has been changed by ``mutate(connection)``, with a matching (re-signed) manifest."""
    import hashlib

    work = tmp_path / "db-work.db"
    with zipfile.ZipFile(path) as z:
        work.write_bytes(z.read("database/kdp_autopilot.db"))
        manifest = json.loads(z.read("manifest.json"))
        others = {n: z.read(n) for n in z.namelist() if n not in ("manifest.json", "database/kdp_autopilot.db")}
    con = sqlite3.connect(work)
    mutate(con)
    con.commit()
    con.close()
    data = work.read_bytes()
    manifest["database"].update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    out = tmp_path / "db-changed.zip"
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("manifest.json", json.dumps(manifest))
        z.writestr("database/kdp_autopilot.db", data)
        for name, blob in others.items():
            z.writestr(name, blob)
    return out


def test_newer_or_foreign_databases_are_refused(app, tmp_path):
    path = backup.create_backup(app.settings)
    newer = _with_database(path, tmp_path, lambda c: c.execute(
        "INSERT INTO schema_version VALUES (999, 'future', '2030-01-01')"))
    assert "newer than this app" in " ".join(backup.verify_backup(newer).problems)
    foreign = _with_database(path, tmp_path, lambda c: c.execute("DROP TABLE schema_version"))
    assert "not made by this app" in " ".join(backup.verify_backup(foreign).problems)


def test_list_prune_and_daily_automatic_backup(app):
    settings = app.settings.model_copy(update={"auto_backup": True, "backup_keep": 2})
    first = backup.auto_backup_if_due(settings)
    assert first is not None and first.name.endswith("-auto.zip")
    assert backup.auto_backup_if_due(settings) is None  # not due again the same day
    later = datetime.now(timezone.utc) + timedelta(days=1, minutes=1)
    for _ in range(3):
        backup.create_backup(settings, "manual")
    safety = backup.create_backup(settings, "pre-restore")
    removed = backup.prune_backups(settings)
    left = backup.list_backups(settings)
    assert len([b for b in left if b.label != "pre-restore"]) == 2 and len(removed) == 2
    assert safety in [b.path for b in left]  # safety backups are never pruned
    assert left == sorted(left, key=lambda b: b.created_at, reverse=True)
    assert backup.auto_backup_if_due(settings, now=later) is not None
    off = settings.model_copy(update={"auto_backup": False})
    assert backup.auto_backup_if_due(off, now=later + timedelta(days=2)) is None


def test_bootstrap_makes_the_daily_backup_and_audits_it(tmp_path):
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    ctx = bootstrap(settings)  # fresh database: nothing worth backing up yet
    ctx.engine.dispose()
    assert backup.list_backups(settings) == []
    ctx = bootstrap(settings)
    try:
        assert [b.label for b in backup.list_backups(settings)] == ["auto"]
        with session_scope(ctx.session_factory) as s:
            assert s.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "backup_created")) == 1
    finally:
        ctx.engine.dispose()


def test_cli_create_list_verify_and_restore(app, capsys):
    settings = app.settings
    assert backup_cli.main(["create"], settings=settings) == 0
    made = backup.list_backups(settings)[0].path
    assert backup_cli.main(["list"], settings=settings) == 0
    assert made.name in capsys.readouterr().out
    assert backup_cli.main(["verify", str(made)], settings=settings) == 0
    assert "passed every check" in capsys.readouterr().out

    with session_scope(app.session_factory) as s:
        s.add(Niche(name="After the backup"))
    app.engine.dispose()
    stale_heartbeat(settings)
    # Not typing RESTORE changes nothing.
    assert backup_cli.main(["restore", str(made)], settings=settings, stdin=io.StringIO("no\n")) == 1
    assert "After the backup" in niche_names(settings)
    assert backup_cli.main(["restore", str(made)], settings=settings, stdin=io.StringIO("RESTORE\n")) == 0
    assert niche_names(settings) == ["Backyard ponds"]
    engine = create_db_engine(settings.resolved_db_path)
    with session_scope(make_session_factory(engine)) as s:
        assert s.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "backup_restored")) == 1
    engine.dispose()
    bad = settings.resolved_data_dir / "junk.zip"
    bad.write_bytes(b"junk")
    assert backup_cli.main(["verify", str(bad)], settings=settings) == 1


def test_cli_restore_refuses_while_running_unless_forced(app):
    made = backup.create_backup(app.settings)
    app.engine.dispose()
    backup.heartbeat(app.settings)
    assert backup_cli.main(["restore", str(made), "--yes"], settings=app.settings) == 1
    assert backup_cli.main(["restore", str(made), "--yes", "--force"], settings=app.settings) == 0


def test_restore_of_an_older_schema_is_upgraded_on_restore(app, tmp_path):
    """A backup from an older app version (schema v6 here) restores, and the database is then upgraded."""
    path = backup.create_backup(app.settings)

    def downgrade(con):
        for table in ("sales_records", "sales_imports", "sales_identifiers", "kenp_rates", "royalty_payments",
                      "expenses"):
            con.execute(f"DROP TABLE IF EXISTS {table}")
        con.execute("DELETE FROM schema_version WHERE version = 7")

    old = _with_database(path, tmp_path, downgrade)
    assert backup.verify_backup(old).ok
    app.engine.dispose()
    stale_heartbeat(app.settings)
    assert backup_cli.main(["restore", str(old), "--yes"], settings=app.settings) == 0
    engine = create_db_engine(app.settings.resolved_db_path)
    try:
        from kdp_autopilot.db.migrations import current_version
        assert current_version(engine) == LATEST_VERSION
    finally:
        engine.dispose()


SETTINGS_PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import pages
pages.render_settings(bootstrap())
"""


def test_settings_page_makes_checks_and_offers_backups(tmp_path, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from kdp_autopilot.config import reset_settings_cache

    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    at = AppTest.from_string(SETTINGS_PAGE, default_timeout=60).run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs] == ["Configuration", "AI models", "Backups", "Security"]
    assert any("No full backups yet" in i.value for i in at.info)
    markdown = " ".join(m.value for m in at.markdown)
    assert "Owner password" in markdown and "Web server settings" in markdown
    next(b for b in at.button if b.label == "Create a full backup now").click().run()
    assert not at.exception, at.exception
    assert any("Backup saved" in s.value for s in at.success)
    next(b for b in at.button if b.label == "Check this backup").click().run()
    assert any("passed every check" in s.value for s in at.success)
    next(b for b in at.button if b.label == "Prepare download").click().run()
    downloads = at.get("download_button")
    assert len(downloads) == 1
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    engine = create_db_engine(settings.resolved_db_path)
    with session_scope(make_session_factory(engine)) as s:
        actions = set(s.scalars(select(AuditLog.action)))
    engine.dispose()
    assert {"backup_created", "backup_downloaded"} <= actions


def test_a_restore_that_fails_while_placing_files_puts_current_data_back(app, monkeypatch):
    settings = app.settings
    path = backup.create_backup(settings, "manual")
    with session_scope(app.session_factory) as s:
        s.add(Niche(name="Current"))
    (settings.resolved_data_dir / "production" / "new.pdf").write_bytes(b"new file")
    app.engine.dispose()
    stale_heartbeat(settings)

    real_move = backup.shutil.move

    def failing_move(src, dst, *args, **kwargs):
        if "__database__" in str(src):
            raise OSError("disk full (simulated)")
        return real_move(src, dst, *args, **kwargs)

    monkeypatch.setattr(backup.shutil, "move", failing_move)
    with pytest.raises(backup.BackupError, match="put back"):
        backup.restore_backup(path, settings)
    monkeypatch.undo()
    assert niche_names(settings) == ["Backyard ponds", "Current"]
    assert (settings.resolved_data_dir / "production" / "new.pdf").read_bytes() == b"new file"
    assert not list(settings.resolved_data_dir.glob(".restore-staging-*"))
