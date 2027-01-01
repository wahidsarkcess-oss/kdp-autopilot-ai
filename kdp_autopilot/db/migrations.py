"""Documented schema-upgrade process.

How it works
------------
* A ``schema_version`` table records every applied schema version.
* A brand-new (empty) database is created from the current models and
  stamped with ``LATEST_VERSION``.
* An existing database gets only its pending migrations, applied in order,
  each in its own transaction. **Before any pending migration runs, the
  SQLite file is copied to ``<data_dir>/backups/``** using SQLite's online
  backup API.
* A database that has tables but no ``schema_version`` table is not one this
  app created; the upgrade refuses to touch it.

Adding a migration (later phases)
---------------------------------
1. Change the models.
2. Append a ``Migration(version=N, description=..., apply=fn)`` to
   ``MIGRATIONS`` where ``fn(connection)`` runs explicit DDL (for example
   ``CREATE TABLE`` for a new model via ``Model.__table__.create(conn)``, or
   ``ALTER TABLE ... ADD COLUMN``).
3. Add a test that upgrades a database from version N-1.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Connection, Engine, inspect, text

from kdp_autopilot.db.base import Base
from kdp_autopilot.db import models  # noqa: F401  (registers models on Base.metadata)
from kdp_autopilot.db.schema_v1 import V1_STATEMENTS
from kdp_autopilot.logging_setup import get_logger

log = get_logger("db.migrations")

SCHEMA_TABLE = "schema_version"


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    description: str
    apply: Callable[[Connection], None]


def _baseline(connection: Connection) -> None:
    # Replays the frozen v1 DDL, never the current models, so later model
    # changes cannot leak into the v1 step.
    for statement in V1_STATEMENTS:
        connection.exec_driver_sql(statement)


_V2_COMPETITOR_COLUMNS = (
    "ALTER TABLE competitors ADD COLUMN asin VARCHAR(10)",
    "ALTER TABLE competitors ADD COLUMN best_sellers_rank INTEGER CONSTRAINT ck_competitors_bsr_positive "
    "CHECK (best_sellers_rank IS NULL OR best_sellers_rank >= 1)",
    "ALTER TABLE competitors ADD COLUMN page_count INTEGER CONSTRAINT ck_competitors_page_count_positive "
    "CHECK (page_count IS NULL OR page_count >= 1)",
    "ALTER TABLE competitors ADD COLUMN publication_date DATE",
    "CREATE UNIQUE INDEX uq_competitors_niche_asin ON competitors (niche_id, asin)",
)


def _phase2_market_intelligence(connection: Connection) -> None:
    for statement in _V2_COMPETITOR_COLUMNS:
        connection.exec_driver_sql(statement)
    for model in (models.CompetitorSnapshot, models.NicheEvidence, models.OpportunityScore):
        model.__table__.create(connection)


def _rebuild_projects(connection: Connection) -> None:
    """Add projects.opportunity_score_id as a proper table-level foreign key.

    SQLite cannot add a table-level constraint with ALTER TABLE, so the table
    is rebuilt (the recipe from the SQLite documentation): create the new
    table from the model, copy the rows, drop the old table, rename. No other
    table references ``projects`` at schema v2, so nothing else is affected.
    """
    from sqlalchemy.schema import CreateIndex, CreateTable

    table = models.Project.__table__
    ddl = str(CreateTable(table).compile(connection)).strip()
    connection.exec_driver_sql(ddl.replace("CREATE TABLE projects ", "CREATE TABLE projects_v3 ", 1))
    columns = "id, working_title, book_type, status, niche_id, notes, created_at, updated_at"
    connection.exec_driver_sql(f"INSERT INTO projects_v3 ({columns}) SELECT {columns} FROM projects")
    connection.exec_driver_sql("DROP TABLE projects")
    connection.exec_driver_sql("ALTER TABLE projects_v3 RENAME TO projects")
    for index in table.indexes:
        connection.exec_driver_sql(str(CreateIndex(index).compile(connection)))


def _phase3_book_factory(connection: Connection) -> None:
    _rebuild_projects(connection)
    # Order matters: generation_requests references chapters, which references manuscripts.
    for model in (
        models.BookIdea,
        models.Manuscript,
        models.Chapter,
        models.GenerationRecord,
        models.ChapterRevision,
        models.ManuscriptVersion,
    ):
        model.__table__.create(connection)


def _phase4_originality_quality(connection: Connection) -> None:
    # Order matters: quality_reports references originality_reports and compliance_declarations.
    for model in (
        models.ComparisonDocument,
        models.OriginalityReport,
        models.OriginalityFinding,
        models.ComplianceDeclaration,
        models.QualityReport,
    ):
        model.__table__.create(connection)


def _phase5_production_studio(connection: Connection) -> None:
    # Order matters: builds reference cover designs, which reference assets.
    for model in (models.Asset, models.CoverDesign, models.ProductionBuild, models.ProductionBuildAsset):
        model.__table__.create(connection)
    columns = {c["name"] for c in inspect(connection).get_columns("quality_reports")}
    if "production_build_id" not in columns:  # a v4 table made by the Phase 4 code
        connection.exec_driver_sql(
            "ALTER TABLE quality_reports ADD COLUMN production_build_id INTEGER "
            "CONSTRAINT fk_quality_reports_production_build_id_production_builds "
            "REFERENCES production_builds (id) ON DELETE RESTRICT"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_quality_reports_production_build_id ON quality_reports (production_build_id)"
        )


def _phase6_kdp_management(connection: Connection) -> None:
    # Order matters: approvals reference sessions and listing versions; events and publications reference approvals.
    for model in (models.OwnerAccount, models.OwnerSession, models.ListingVersion, models.PublicationApproval,
                  models.PublicationEvent, models.Publication):
        model.__table__.create(connection)
    columns = {c["name"] for c in inspect(connection).get_columns("quality_reports")}
    if "listing_version_id" not in columns:  # a v5 table made by the Phase 5 code
        connection.exec_driver_sql(
            "ALTER TABLE quality_reports ADD COLUMN listing_version_id INTEGER "
            "CONSTRAINT fk_quality_reports_listing_version_id_listing_versions "
            "REFERENCES listing_versions (id) ON DELETE RESTRICT"
        )
        connection.exec_driver_sql(
            "CREATE INDEX ix_quality_reports_listing_version_id ON quality_reports (listing_version_id)"
        )


def _phase7_business_analytics(connection: Connection) -> None:
    # Order matters: records reference imports; identifiers and expenses reference projects.
    for model in (models.SalesImport, models.SalesRecord, models.SalesIdentifier, models.KenpRate,
                  models.RoyaltyPayment, models.Expense):
        model.__table__.create(connection)


def _v8_coloring_books(connection: Connection) -> None:
    models.ColoringBook.__table__.create(connection)


def _v9_coloring_publishing(connection: Connection) -> None:
    # Order matters: approvals reference listings; events reference approvals.
    for model in (models.ColoringListing, models.ColoringApproval, models.ColoringPublication,
                  models.ColoringEvent):
        model.__table__.create(connection)


def _v10_puzzle_and_journal_books(connection: Connection) -> None:
    columns = {c["name"] for c in inspect(connection).get_columns("coloring_books")}
    if "kind" not in columns:
        connection.execute(text("ALTER TABLE coloring_books ADD COLUMN kind VARCHAR(20) NOT NULL DEFAULT 'coloring'"))
    if "options_json" not in columns:
        connection.execute(text("ALTER TABLE coloring_books ADD COLUMN options_json TEXT"))
    models.MakerIdentifier.__table__.create(connection, checkfirst=True)


_BSR_STORE_CHECK = "CHECK (bsr_store IN ('BOOKS', 'KINDLE_STORE', 'AUDIBLE'))"
_V11_COLUMNS = (
    ("competitors", "import_note", "TEXT"),
    ("competitors", "list_position", "INTEGER CONSTRAINT ck_competitors_list_position_positive "
                                     "CHECK (list_position IS NULL OR list_position >= 1)"),
    ("competitors", "list_name", "VARCHAR(300)"),
    ("competitors", "bsr_store", f"VARCHAR(12) CONSTRAINT ck_competitors_bsr_store {_BSR_STORE_CHECK}"),
    ("competitors", "bsr_observed_at", "DATETIME"),
    ("competitor_snapshots", "bsr_store", f"VARCHAR(12) CONSTRAINT ck_competitor_snapshots_bsr_store {_BSR_STORE_CHECK}"),
    ("competitor_snapshots", "list_position", "INTEGER CONSTRAINT ck_competitor_snapshots_list_position_positive "
                                              "CHECK (list_position IS NULL OR list_position >= 1)"),
    ("competitor_snapshots", "list_name", "VARCHAR(300)"),
)
# Notes written by the best-seller list paste before v11 (see research.bestseller_paste.list_note).
_OLD_LIST_NOTE = re.compile(
    r"^(?:#(?P<rank>\d{1,4}) on (?P<name>.+?)|Position \d+ in pasted Amazon search results \(not a sales rank\)"
    r"|Row \d+ of a pasted Amazon list), captured \d{4}-\d{2}-\d{2}\.(?: Number of ratings was shown rounded "
    r"on the page\.)?$"
)


def _v11_research_history(connection: Connection) -> None:
    """Keep owner notes, list positions and the store and date of each Best Sellers Rank.

    Before v11 a pasted list wrote its own note into ``competitors.notes``. Notes that are exactly such a note
    move to ``import_note`` (and their list position is read back out of them), so ``notes`` holds only what the
    owner wrote. A note the owner wrote is never touched. Existing ranks get the date they were captured; their
    store stays unknown, because it was never recorded.
    """
    for table, column, ddl in _V11_COLUMNS:
        existing = {c["name"] for c in inspect(connection).get_columns(table)}
        if column not in existing:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
    rows = connection.execute(text(
        "SELECT id, notes, captured_at, research_source_id FROM competitors WHERE notes IS NOT NULL"
    )).all()
    for comp_id, notes, captured_at, source_id in rows:
        match = _OLD_LIST_NOTE.match(notes.strip())
        if not match:
            continue
        rank = int(match.group("rank")) if match.group("rank") else None
        name = match.group("name")
        if name == "a pasted Amazon best-seller list":
            name = None
        connection.execute(
            text("UPDATE competitors SET import_note = :note, notes = NULL, list_position = :rank, "
                 "list_name = :name WHERE id = :id"),
            {"note": notes, "rank": rank, "name": name, "id": comp_id},
        )
        if rank is not None:  # the newest observation is the one that wrote this note
            connection.execute(
                text("UPDATE competitor_snapshots SET list_position = :rank, list_name = :name "
                     "WHERE competitor_id = :id AND captured_at = :at "
                     "AND (research_source_id IS :source OR research_source_id = :source)"),
                {"rank": rank, "name": name, "id": comp_id, "at": captured_at, "source": source_id},
            )
    connection.execute(text(
        "UPDATE competitors SET bsr_observed_at = captured_at "
        "WHERE best_sellers_rank IS NOT NULL AND bsr_observed_at IS NULL"
    ))


def _v12_marketplace_and_category(connection: Connection) -> None:
    """Each niche names the Amazon store and category it is researched in. Existing niches stay on Amazon.com."""
    columns = {row[1] for row in connection.execute(text("PRAGMA table_info(niches)"))}
    if "category_name" not in columns:
        connection.execute(text("ALTER TABLE niches ADD COLUMN category_name VARCHAR(300)"))


_V13_COLUMNS = (
    ("niches", "product_type", "VARCHAR(100)"),
    ("niches", "subject", "VARCHAR(200)"),
    ("niches", "audience", "VARCHAR(100)"),
    ("niches", "keywords", "VARCHAR(500)"),
    ("competitors", "relevance", "VARCHAR(9) CONSTRAINT ck_competitors_relevance "
                                 "CHECK (relevance IN ('DIRECT', 'RELATED', 'INDIRECT', 'UNRELATED'))"),
    ("competitors", "relevance_source", "VARCHAR(5) CONSTRAINT ck_competitors_relevance_source "
                                        "CHECK (relevance_source IN ('AUTO', 'OWNER'))"),
    ("competitors", "relevance_reason", "VARCHAR(300)"),
)


def _v13_competitor_classes(connection: Connection) -> None:
    """The owner's planned book on each niche, and each competitor's class (direct, related, indirect, unrelated).

    Existing competitors stay unclassified until the owner describes the niche's book.
    """
    for table, column, ddl in _V13_COLUMNS:
        existing = {c["name"] for c in inspect(connection).get_columns(table)}
        if column not in existing:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


_V14_COLUMNS = (
    ("owner_sessions", "remembered", "BOOLEAN NOT NULL DEFAULT 0"),
    ("owner_sessions", "device", "VARCHAR(100)"),
    ("owner_sessions", "token_set_at", "DATETIME"),
)


def _v14_remembered_sign_in(connection: Connection) -> None:
    """'Keep me signed in on this device': which sign-ins are remembered, on what device, and when the token last
    changed. Existing sign-ins stay ordinary (not remembered)."""
    for table, column, ddl in _V14_COLUMNS:
        existing = {c["name"] for c in inspect(connection).get_columns(table)}
        if column not in existing:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _v15_claim_reviews(connection: Connection) -> None:
    """Claim verification: the owner's verdict and source for each factual claim found in a project's text."""
    models.ClaimReview.__table__.create(connection, checkfirst=True)


def _v16_claim_review_triggers(connection: Connection) -> None:
    """Claim verdicts become append-only in the database itself: no row can be changed or deleted."""
    for statement in models.CLAIM_REVIEW_TRIGGERS:
        connection.execute(text(statement))


V17_TABLES = ("evidence_sources", "claim_evidence", "quotation_reviews", "manuscript_corrections")


def _v17_quality_workspaces(connection: Connection) -> None:
    """Reference library, claim evidence (supplied or checked), quotation decisions and chapter corrections.
    New tables only, plus one nullable column on claim verdicts; every existing row stays as it is."""
    for name in V17_TABLES:  # creating a table also creates its triggers (after_create)
        Base.metadata.tables[name].create(connection, checkfirst=True)
    existing = {c["name"] for c in inspect(connection).get_columns("claim_reviews")}
    if "evidence_id" not in existing:
        connection.exec_driver_sql("ALTER TABLE claim_reviews ADD COLUMN evidence_id INTEGER")


V18_TABLES = ("manual_claims", "source_checks")
LEGACY_REOPEN_ACTOR = "system (v0.16 upgrade)"
LEGACY_REOPEN_NOTE = ("Reopened automatically by the v0.16 upgrade: this claim was verified with a typed source before "
                      "checked library sources existed. Verify it again with a checked library source and its page "
                      "or section. The earlier verdict and its source stay in the history.")


def legacy_verdicts_to_reopen(connection: Connection) -> list[tuple]:
    """Newest verdict per claim that is VERIFIED with a typed source (no checked evidence) on a claim that must be
    verified: health, medical, research or science, or a figure in a project marked as clinical material."""
    rows = connection.execute(text(
        "SELECT r.project_id, r.claim_key, r.chapter_title, r.claim_text, r.kinds FROM claim_reviews r "
        "JOIN (SELECT project_id, claim_key, max(id) AS id FROM claim_reviews GROUP BY project_id, claim_key) n "
        "ON n.id = r.id WHERE r.verdict = 'VERIFIED' AND r.evidence_id IS NULL")).fetchall()
    clinical = {row[0][len("project.clinical:"):] for row in connection.execute(text(
        "SELECT key FROM user_settings WHERE key LIKE 'project.clinical:%' AND value = '1'"))}
    out = []
    for project_id, key, chapter, claim_text, kinds in rows:
        kind_set = set(kinds.split(","))
        if kind_set & {"MEDICAL", "SCIENTIFIC"} or ("STATISTIC" in kind_set and project_id in clinical):
            out.append((project_id, key, chapter, claim_text, kinds))
    return out


def _v18_manual_claims_and_legacy_reopen(connection: Connection) -> None:
    """Manual claims and source checks (new tables), then a new REOPENED verdict for every must-verify claim that
    was verified with a typed source. Nothing is changed or deleted: the old verdicts, their timestamps and their
    source text stay in the append-only history, and the reopening is audited."""
    import json

    for name in V18_TABLES:
        Base.metadata.tables[name].create(connection, checkfirst=True)
    reopen = legacy_verdicts_to_reopen(connection)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
    for project_id, key, chapter, claim_text, kinds in reopen:
        connection.execute(text(
            "INSERT INTO claim_reviews (project_id, claim_key, chapter_title, claim_text, kinds, verdict, source, note, "
            "reviewed_at, reviewed_by) VALUES (:p, :k, :c, :t, :kinds, 'REOPENED', NULL, :note, :at, :by)"),
            {"p": project_id, "k": key, "c": chapter, "t": claim_text, "kinds": kinds, "note": LEGACY_REOPEN_NOTE,
             "at": now, "by": LEGACY_REOPEN_ACTOR})
    if reopen:
        connection.execute(text(
            "INSERT INTO audit_logs (occurred_at, actor, action, entity_type, entity_id, details) "
            "VALUES (:at, :by, 'legacy_claim_verdicts_reopened', 'schema', '18', :details)"),
            {"at": now, "by": LEGACY_REOPEN_ACTOR,
             "details": json.dumps({"reopened": len(reopen), "claims": [[p, k] for p, k, *_ in reopen][:500]})})


def _v19_niche_budget(connection: Connection) -> None:
    """Optional owner-entered startup cost for budget-based niche recommendations."""
    columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(niches)")}
    if "estimated_startup_cost_cents" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE niches ADD COLUMN estimated_startup_cost_cents INTEGER "
            "CONSTRAINT ck_niches_estimated_startup_cost_non_negative CHECK "
            "(estimated_startup_cost_cents IS NULL OR estimated_startup_cost_cents >= 0)"
        )


V20_TABLES = ("claim_records", "claim_events")


def _v20_claim_records(connection: Connection) -> None:
    """Two new tables and their triggers. No existing table or row is touched: verdicts and sources recorded by earlier
    versions stay where they are and are read from there."""
    for name in V20_TABLES:
        Base.metadata.tables[name].create(connection, checkfirst=True)


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "Phase 1 baseline: settings, audit, AI usage, niches, research, competitors, projects", _baseline),
    Migration(
        2,
        "Phase 2 market intelligence: competitor ASIN/rank/pages/publication date, snapshots, "
        "niche evidence, opportunity scores",
        _phase2_market_intelligence,
    ),
    Migration(
        3,
        "Phase 3 book factory: generation requests, book ideas, manuscripts, chapters, "
        "chapter revisions, manuscript versions, project opportunity score",
        _phase3_book_factory,
    ),
    Migration(
        4,
        "Phase 4 originality and quality: comparison library, originality reports and findings, "
        "compliance declarations, quality reports",
        _phase4_originality_quality,
    ),
    Migration(
        5,
        "Phase 5 production studio: stored files (assets), cover designs, production builds and their files, "
        "quality report link to the build checked",
        _phase5_production_studio,
    ),
    Migration(
        6,
        "Phase 6 KDP management: owner login and sessions, listing versions, publication approvals, "
        "publication status events, publications (ASINs), quality report link to the listing checked",
        _phase6_kdp_management,
    ),
    Migration(
        7,
        "Phase 7 business analytics: sales report imports and lines, identifier links, KENP rates, "
        "royalty payments, expenses",
        _phase7_business_analytics,
    ),
    Migration(8, "Coloring books: pattern coloring books and their last build", _v8_coloring_books),
    Migration(9, "Coloring books on KDP: listings, owner approvals, publishing status, ASINs and history",
              _v9_coloring_publishing),
    Migration(10, "Puzzle books and journals: book kind and options on coloring_books, sales links to these books",
              _v10_puzzle_and_journal_books),
    Migration(11, "Research history: owner notes kept apart from list notes, best-seller list position and "
                  "list name, Best Sellers Rank store and date", _v11_research_history),
    Migration(12, "Research by store: Amazon category name on each niche (Amazon store was already stored)",
              _v12_marketplace_and_category),
    Migration(13, "Competitor classes: the planned book on each niche and direct, related, indirect or unrelated "
                  "on each competitor (the owner's choice is never overwritten)", _v13_competitor_classes),
    Migration(14, "Keep me signed in: remembered sign-ins, their device and when their token last changed",
              _v14_remembered_sign_in),
    Migration(15, "Claim verification: the owner's verdict and source for each factual claim in a book's text",
              _v15_claim_reviews),
    Migration(16, "Claim verdicts are append-only: triggers refuse changing or deleting a recorded verdict",
              _v16_claim_review_triggers),
    Migration(17, "Quality workspaces: reference library, claim evidence, quotation decisions and corrections",
              _v17_quality_workspaces),
    Migration(18, "Manual claims and source checks; claims verified with a typed source are reopened for a checked "
                  "source", _v18_manual_claims_and_legacy_reopen),
    Migration(19, "Optional estimated niche startup costs for budget-based recommendations", _v19_niche_budget),
    Migration(20, "One record for each factual statement of a book, and an append-only history of its sources and checks",
              _v20_claim_records),
)
LATEST_VERSION = MIGRATIONS[-1].version


@dataclass(frozen=True)
class UpgradeResult:
    from_version: int
    to_version: int
    applied: tuple[int, ...]
    backup_path: Path | None
    created_fresh: bool


def _ensure_schema_table(connection: Connection) -> None:
    connection.execute(
        text(
            f"CREATE TABLE IF NOT EXISTS {SCHEMA_TABLE} ("
            "version INTEGER PRIMARY KEY, description TEXT NOT NULL, applied_at TEXT NOT NULL)"
        )
    )


def _record(connection: Connection, migration: Migration) -> None:
    connection.execute(
        text(f"INSERT INTO {SCHEMA_TABLE} (version, description, applied_at) VALUES (:v, :d, :t)"),
        {"v": migration.version, "d": migration.description, "t": datetime.now(timezone.utc).isoformat()},
    )


def current_version(engine: Engine) -> int | None:
    """Highest applied version, or None if the schema table does not exist."""
    if not inspect(engine).has_table(SCHEMA_TABLE):
        return None
    with engine.connect() as conn:
        value = conn.execute(text(f"SELECT MAX(version) FROM {SCHEMA_TABLE}")).scalar()
    return int(value) if value is not None else 0


def backup_sqlite(db_path: Path, backup_dir: Path, label: str) -> Path:
    """Copy a live SQLite database safely using the online backup API."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = backup_dir / f"{db_path.stem}-{label}-{stamp}.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    log.info("Database backed up to %s", target)
    return target


def upgrade_database(
    engine: Engine,
    db_path: Path,
    backup_dir: Path,
    migrations: Sequence[Migration] = MIGRATIONS,
) -> UpgradeResult:
    versions = [m.version for m in migrations]
    if versions != sorted(set(versions)) or not versions:
        raise MigrationError("Migrations must have unique, ascending version numbers")
    latest = versions[-1]

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    version = current_version(engine)

    if version is None and existing_tables:
        raise MigrationError(
            f"{db_path} has tables but no {SCHEMA_TABLE} table; refusing to modify an unknown database"
        )

    if version is None:
        # Fresh database: build from current models, stamp every migration as applied.
        with engine.begin() as conn:
            _ensure_schema_table(conn)
            Base.metadata.create_all(conn)
            for migration in migrations:
                _record(conn, migration)
        log.info("Created new database at %s (schema v%s)", db_path, latest)
        return UpgradeResult(0, latest, tuple(versions), None, True)

    if version > latest:
        raise MigrationError(f"Database schema v{version} is newer than this app (v{latest})")

    pending = [m for m in migrations if m.version > version]
    if not pending:
        return UpgradeResult(version, version, (), None, False)

    backup = backup_sqlite(db_path, backup_dir, f"pre-v{pending[0].version}")
    applied: list[int] = []
    for migration in pending:
        with engine.begin() as conn:
            migration.apply(conn)
            _record(conn, migration)
        applied.append(migration.version)
        log.info("Applied migration v%s: %s", migration.version, migration.description)
    return UpgradeResult(version, applied[-1], tuple(applied), backup, False)
