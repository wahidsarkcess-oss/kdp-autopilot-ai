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


# --- Phase 2: upgrade from schema v1 -------------------------------------------------

from kdp_autopilot.db.migrations import SCHEMA_TABLE  # noqa: E402
from kdp_autopilot.db.schema_v1 import V1_STATEMENTS  # noqa: E402


def _make_v1_database(path):
    """A database exactly as Phase 1 left it, with some research data in it."""
    with sqlite3.connect(path) as conn:
        for statement in V1_STATEMENTS:
            conn.execute(statement)
        conn.execute(f"CREATE TABLE {SCHEMA_TABLE} (version INTEGER PRIMARY KEY, description TEXT NOT NULL, "
                     "applied_at TEXT NOT NULL)")
        conn.execute(f"INSERT INTO {SCHEMA_TABLE} VALUES (1, 'Phase 1 baseline', '2026-12-14T00:00:00')")
        conn.execute("INSERT INTO niches (id, name, marketplace, created_at, updated_at) "
                     "VALUES (1, 'Phase 1 niche', 'amazon.com', '2026-12-01', '2026-12-01')")
        conn.execute("INSERT INTO competitors (niche_id, title, currency, captured_at, created_at, updated_at, rating) "
                     "VALUES (1, 'Phase 1 book', 'USD', '2026-12-01', '2026-12-01', '2026-12-01', 4.5)")


def _describe(engine):
    insp = inspect(engine)
    result = {}
    for table in insp.get_table_names():
        result[table] = (
            sorted((c["name"], str(c["type"]), c["nullable"]) for c in insp.get_columns(table)),
            sorted((i["name"], tuple(i["column_names"]), bool(i["unique"])) for i in insp.get_indexes(table)),
            sorted(c["name"] for c in insp.get_check_constraints(table)),
            sorted((f["referred_table"], tuple(f["constrained_columns"]), f["options"].get("ondelete"))
                   for f in insp.get_foreign_keys(table)),
            insp.get_pk_constraint(table)["constrained_columns"],
        )
    return result


def test_upgrade_v1_to_v2_keeps_data_and_backs_up(tmp_path):
    db = tmp_path / "v1.db"
    _make_v1_database(db)
    engine = create_db_engine(db)
    result = upgrade_database(engine, db, tmp_path / "backups")
    # Phases 3 to 7 added v3 to v7, so a v1 database now gets every upgrade after one backup.
    assert result.from_version == 1 and result.applied == (2, 3, 4, 5, 6, 7, 8, 9, 10) and result.to_version == LATEST_VERSION == 10
    assert result.backup_path is not None and "pre-v2" in result.backup_path.name
    with engine.connect() as conn:
        row = conn.execute(text("SELECT title, rating, asin, best_sellers_rank FROM competitors")).one()
    assert tuple(row) == ("Phase 1 book", 4.5, None, None)  # new columns start unknown
    for table in ("competitor_snapshots", "niche_evidence", "opportunity_scores"):
        assert inspect(engine).has_table(table)
    with sqlite3.connect(result.backup_path) as backup:  # backup is the untouched v1 file
        columns = [r[1] for r in backup.execute("PRAGMA table_info(competitors)")]
        assert "asin" not in columns
    engine.dispose()


def test_upgraded_schema_matches_a_fresh_database(tmp_path, settings):
    db = tmp_path / "v1.db"
    _make_v1_database(db)
    upgraded = create_db_engine(db)
    upgrade_database(upgraded, db, tmp_path / "backups")
    fresh = create_db_engine(settings.resolved_db_path)
    upgrade_database(fresh, settings.resolved_db_path, settings.backup_dir)
    assert _describe(upgraded) == _describe(fresh)
    upgraded.dispose(); fresh.dispose()


def test_upgraded_database_enforces_new_constraints(tmp_path):
    db = tmp_path / "v1.db"
    _make_v1_database(db)
    engine = create_db_engine(db)
    upgrade_database(engine, db, tmp_path / "backups")
    bad = [
        "UPDATE competitors SET best_sellers_rank = 0",
        "UPDATE competitors SET page_count = -1",
        "INSERT INTO competitors (niche_id, title, currency, captured_at, created_at, updated_at, asin) "
        "VALUES (1, 'x', 'USD', '2026-12-01', '2026-12-01', '2026-12-01', 'B0TEST9999'), "
        "(1, 'y', 'USD', '2026-12-01', '2026-12-01', '2026-12-01', 'B0TEST9999')",
        "INSERT INTO niche_evidence (niche_id, factor, rating, note, observed_at, created_at, updated_at) "
        "VALUES (99, 'PRICING', 3, 'n', '2026-12-01', '2026-12-01', '2026-12-01')",
    ]
    import sqlalchemy.exc
    for statement in bad:
        with pytest.raises(sqlalchemy.exc.IntegrityError):
            with engine.begin() as conn:
                conn.execute(text(statement))
    engine.dispose()


def test_v1_baseline_replays_frozen_ddl_not_current_models(tmp_path):
    db = tmp_path / "baseline.db"
    engine = create_db_engine(db)
    with engine.begin() as conn:
        MIGRATIONS[0].apply(conn)
    columns = {c["name"] for c in inspect(engine).get_columns("competitors")}
    assert "asin" not in columns and not inspect(engine).has_table("opportunity_scores")
    engine.dispose()


# --- Phase 3: upgrade from schema v2 -------------------------------------------------

def _make_v2_database(path, tmp_path):
    """Upgrade a v1 file to v2 only, then add a Phase 2 project row."""
    _make_v1_database(path)
    engine = create_db_engine(path)
    upgrade_database(engine, path, tmp_path / "b0", migrations=MIGRATIONS[:2])
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO projects (id, working_title, status, niche_id, created_at, updated_at) "
                          "VALUES ('11111111-1111-1111-1111-111111111111', 'Phase 2 project', 'DRAFT', 1, "
                          "'2026-12-10', '2026-12-10')"))
    engine.dispose()


def test_upgrade_v2_to_v3_keeps_projects_and_adds_book_factory(tmp_path):
    db = tmp_path / "v2.db"
    _make_v2_database(db, tmp_path)
    engine = create_db_engine(db)
    result = upgrade_database(engine, db, tmp_path / "backups")
    assert result.from_version == 2 and result.applied == (3, 4, 5, 6, 7, 8, 9, 10)
    assert result.backup_path is not None and "pre-v3" in result.backup_path.name
    with engine.connect() as conn:
        row = conn.execute(text("SELECT working_title, status, niche_id, opportunity_score_id FROM projects")).one()
        triggers = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'"))}
    assert tuple(row) == ("Phase 2 project", "DRAFT", 1, None)
    for table in ("generation_requests", "book_ideas", "manuscripts", "chapters", "chapter_revisions",
                  "manuscript_versions"):
        assert inspect(engine).has_table(table)
    assert {"trg_chapter_revisions_no_update", "trg_manuscript_versions_locked"} <= triggers
    import sqlalchemy.exc
    with pytest.raises(sqlalchemy.exc.IntegrityError):  # the new foreign key is enforced
        with engine.begin() as conn:
            conn.execute(text("UPDATE projects SET opportunity_score_id = 999"))
    engine.dispose()


# --- Phase 4: upgrade from schema v3 -------------------------------------------------

def test_upgrade_v3_to_v4_adds_quality_tables_and_keeps_data(tmp_path):
    db = tmp_path / "v3.db"
    _make_v2_database(db, tmp_path)
    engine = create_db_engine(db)
    upgrade_database(engine, db, tmp_path / "b1", migrations=MIGRATIONS[:3])
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO manuscripts (project_id, title, created_at, updated_at) VALUES "
                          "('11111111-1111-1111-1111-111111111111', 'Kept title', '2026-12-14', '2026-12-14')"))
    assert current_version(engine) == 3
    result = upgrade_database(engine, db, tmp_path / "backups", migrations=MIGRATIONS[:4])
    assert result.from_version == 3 and result.applied == (4,)
    assert result.backup_path is not None and "pre-v4" in result.backup_path.name
    for table in ("comparison_documents", "originality_reports", "originality_findings", "compliance_declarations",
                  "quality_reports"):
        assert inspect(engine).has_table(table)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT title FROM manuscripts")).scalar() == "Kept title"
        triggers = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'trigger'"))}
    assert {"trg_compliance_declarations_no_update", "trg_compliance_declarations_no_delete"} <= triggers
    import sqlalchemy.exc
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO compliance_declarations (project_id, rights_basis, ai_text, ai_images, "
                          "ai_translation, declared_at, declared_by) VALUES "
                          "('11111111-1111-1111-1111-111111111111', 'OWN_ORIGINAL', 'NONE', 'NONE', 'NONE', "
                          "'2026-12-15', 'owner')"))
    with pytest.raises(sqlalchemy.exc.DatabaseError, match="append-only"):
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM compliance_declarations"))
    engine.dispose()
