import sqlite3

import pytest
from sqlalchemy import inspect, text

from kdp_autopilot.db.migrations import (
    LATEST_VERSION,
    MIGRATIONS,
    Migration,
    MigrationError,
    current_version,
    upgrade_database,
)
from kdp_autopilot.db.session import create_db_engine


def test_fresh_database_is_created_and_stamped(settings):
    engine = create_db_engine(settings.resolved_db_path)
    result = upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)
    assert result.created_fresh is True
    assert result.backup_path is None  # nothing to back up
    assert current_version(engine) == LATEST_VERSION
    engine.dispose()


def test_second_run_is_a_no_op(settings):
    engine = create_db_engine(settings.resolved_db_path)
    upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)
    result = upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)
    assert result.applied == () and result.backup_path is None and not result.created_fresh
    assert not settings.backup_dir.exists() or not any(settings.backup_dir.iterdir())
    engine.dispose()


def test_pending_migration_backs_up_first(settings):
    engine = create_db_engine(settings.resolved_db_path)
    upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO niches (name, marketplace, created_at, updated_at) "
                          "VALUES ('keep me', 'amazon.com', '2026-01-01', '2026-01-01')"))

    def add_table(conn):
        conn.execute(text("CREATE TABLE example_future (id INTEGER PRIMARY KEY)"))

    future = MIGRATIONS + (Migration(LATEST_VERSION + 1, "test migration", add_table),)
    result = upgrade_database(engine, settings.resolved_db_path, settings.backup_dir, migrations=future)

    assert result.applied == (LATEST_VERSION + 1,)
    assert result.backup_path is not None and result.backup_path.exists()
    assert inspect(engine).has_table("example_future")
    # The backup is a real copy of the pre-upgrade database
    with sqlite3.connect(result.backup_path) as backup:
        assert backup.execute("SELECT name FROM niches").fetchone() == ("keep me",)
        assert backup.execute("SELECT name FROM sqlite_master WHERE name='example_future'").fetchone() is None
    engine.dispose()


def test_failed_migration_rolls_back_and_keeps_version(settings):
    engine = create_db_engine(settings.resolved_db_path)
    upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)

    def broken(conn):
        conn.execute(text("CREATE TABLE half_done (id INTEGER)"))
        raise RuntimeError("migration bug")

    future = MIGRATIONS + (Migration(LATEST_VERSION + 1, "broken", broken),)
    with pytest.raises(RuntimeError):
        upgrade_database(engine, settings.resolved_db_path, settings.backup_dir, migrations=future)
    assert current_version(engine) == LATEST_VERSION
    assert not inspect(engine).has_table("half_done")
    engine.dispose()


def test_refuses_unknown_database(tmp_path):
    db = tmp_path / "foreign.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE something_else (id INTEGER)")
    engine = create_db_engine(db)
    with pytest.raises(MigrationError, match="refusing"):
        upgrade_database(engine, db, tmp_path / "backups")
    engine.dispose()


def test_refuses_newer_schema(settings):
    engine = create_db_engine(settings.resolved_db_path)
    upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO schema_version VALUES (999, 'from the future', '2030-01-01')"))
    with pytest.raises(MigrationError, match="newer"):
        upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)
    engine.dispose()


def test_rejects_badly_ordered_migrations(settings):
    engine = create_db_engine(settings.resolved_db_path)
    bad = (Migration(2, "b", lambda c: None), Migration(1, "a", lambda c: None))
    with pytest.raises(MigrationError):
        upgrade_database(engine, settings.resolved_db_path, settings.backup_dir, migrations=bad)
    engine.dispose()
