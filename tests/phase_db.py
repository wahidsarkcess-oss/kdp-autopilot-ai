"""Helpers that turn a database built from today's models into one an older release made."""

from __future__ import annotations

import sqlite3

PHASE7_TABLES = ("sales_records", "sales_imports", "sales_identifiers", "kenp_rates", "royalty_payments",
                 "expenses")
PHASE6_TABLES = ("publications", "publication_events", "publication_approvals", "listing_versions",
                 "owner_sessions", "owner_accounts")


def _drop_tables(con: sqlite3.Connection, tables: tuple[str, ...]) -> None:
    marks = ", ".join("?" for _ in tables)
    for (trigger,) in con.execute(f"SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name IN ({marks})",
                                  tables).fetchall():
        con.execute(f"DROP TRIGGER {trigger}")
    for table in tables:
        con.execute(f"DROP TABLE IF EXISTS {table}")


import re

V11_COLUMNS = {
    "competitors": ("import_note", "list_position", "list_name", "bsr_store", "bsr_observed_at"),
    "competitor_snapshots": ("bsr_store", "list_position", "list_name"),
}


def _rebuild_without(con: sqlite3.Connection, table: str, columns: tuple[str, ...]) -> None:
    """Rebuild a table without some columns and the checks that name them (SQLite cannot drop those)."""
    create = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()[0]
    indexes = [r[0] for r in con.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'index' AND tbl_name = ? AND sql IS NOT NULL", (table,))]
    head, body = create.split("(", 1)
    body = body.rsplit(")", 1)[0]
    parts = [p.strip() for p in re.split(r",\s*\n", body)]
    keep = [p for p in parts if not any(re.search(rf"\b{c}\b", p) for c in columns)]
    kept_columns = [p.split()[0] for p in keep if not p.upper().startswith("CONSTRAINT")]
    con.execute("PRAGMA foreign_keys = OFF")
    con.execute(f"CREATE TABLE _old_{table} AS SELECT * FROM {table}")
    con.execute(f"DROP TABLE {table}")
    con.execute(f"{head}(\n\t" + ", \n\t".join(keep) + "\n)")
    names = ", ".join(kept_columns)
    con.execute(f"INSERT INTO {table} ({names}) SELECT {names} FROM _old_{table}")
    con.execute(f"DROP TABLE _old_{table}")
    for statement in indexes:
        con.execute(statement)
    con.execute("PRAGMA foreign_keys = ON")


V13_COLUMNS = {
    "niches": ("product_type", "subject", "audience", "keywords"),
    "competitors": ("relevance", "relevance_source", "relevance_reason"),
}


V14_COLUMNS = ("remembered", "device", "token_set_at")


def make_like_v19(con: sqlite3.Connection) -> None:
    """Remove the v20 tables (one record for each statement, and its events)."""
    _drop_tables(con, ("claim_events", "claim_records"))
    con.execute("DELETE FROM schema_version WHERE version = 20")
    con.commit()


def make_like_v17(con: sqlite3.Connection) -> None:
    """Return a current database to the v17 schema used by historical migration fixtures."""
    make_like_v19(con)
    # v19 added the optional niche budget estimate. Remove it first so fixtures
    # made from today's schema accurately represent databases from before v18.
    niche_columns = {r[1] for r in con.execute("PRAGMA table_info(niches)")}
    if "estimated_startup_cost_cents" in niche_columns:
        _rebuild_without(con, "niches", ("estimated_startup_cost_cents",))
    con.execute("DELETE FROM schema_version WHERE version = 19")
    for table in ("source_checks", "manual_claims"):
        con.execute(f"DROP TABLE IF EXISTS {table}")
    con.execute("DROP TRIGGER IF EXISTS trg_claim_reviews_no_delete")
    con.execute("DELETE FROM claim_reviews WHERE reviewed_by = 'system (v0.16 upgrade)'")
    con.execute("CREATE TRIGGER IF NOT EXISTS trg_claim_reviews_no_delete BEFORE DELETE ON claim_reviews "
                "BEGIN SELECT RAISE(ABORT, 'claim verdicts cannot be deleted; reopen the claim instead'); END")
    con.execute("DELETE FROM schema_version WHERE version = 18")
    con.commit()


def make_like_v16(con: sqlite3.Connection) -> None:
    """Remove the v17 tables (reference library, claim evidence, quotation decisions, corrections) and the
    evidence column of claim verdicts."""
    make_like_v17(con)
    for table in ("manuscript_corrections", "quotation_reviews", "claim_evidence", "evidence_sources"):
        con.execute(f"DROP TABLE IF EXISTS {table}")
    columns = {r[1] for r in con.execute("PRAGMA table_info(claim_reviews)")}
    if "evidence_id" in columns:
        con.execute("ALTER TABLE claim_reviews DROP COLUMN evidence_id")
    con.execute("DELETE FROM schema_version WHERE version = 17")
    con.commit()


def make_like_v15(con: sqlite3.Connection) -> None:
    """Remove the v17 changes and the v16 triggers that make claim verdicts append-only (the table and its rows
    stay)."""
    make_like_v16(con)
    con.execute("DROP TRIGGER IF EXISTS trg_claim_reviews_no_update")
    con.execute("DROP TRIGGER IF EXISTS trg_claim_reviews_no_delete")
    con.execute("DELETE FROM schema_version WHERE version = 16")
    con.commit()


def make_like_v14(con: sqlite3.Connection) -> None:
    """Remove the v16 triggers and the v15 claim verification table."""
    make_like_v15(con)
    con.execute("DROP TABLE IF EXISTS claim_reviews")
    con.execute("DELETE FROM schema_version WHERE version = 15")
    con.commit()


def make_like_v13(con: sqlite3.Connection) -> None:
    """Remove the v15 claim table and the v14 "keep me signed in" columns from owner sessions."""
    make_like_v14(con)
    present = {row[1] for row in con.execute("PRAGMA table_info(owner_sessions)")}
    for column in V14_COLUMNS:
        if column in present:
            con.execute(f"ALTER TABLE owner_sessions DROP COLUMN {column}")
    con.execute("DELETE FROM schema_version WHERE version = 14")
    con.commit()


def make_like_v12(con: sqlite3.Connection) -> None:
    """Remove the v14 and v13 additions (remembered sign-ins; planned book and competitor classes)."""
    make_like_v13(con)
    for table, columns in V13_COLUMNS.items():
        present = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
        if present & set(columns):
            _rebuild_without(con, table, columns)
    con.execute("DELETE FROM schema_version WHERE version = 13")
    con.commit()


def make_like_v11(con: sqlite3.Connection) -> None:
    """Remove the v13 and v12 additions (planned book, competitor classes; niche category)."""
    make_like_v12(con)
    columns = {row[1] for row in con.execute("PRAGMA table_info(niches)")}
    if "category_name" in columns:
        con.execute("ALTER TABLE niches DROP COLUMN category_name")
    con.execute("DELETE FROM schema_version WHERE version = 12")
    con.commit()


def make_like_v10(con: sqlite3.Connection) -> None:
    """Remove the v12 and v11 additions (niche category; list position, list name, rank store, import notes)."""
    make_like_v11(con)
    for table, columns in V11_COLUMNS.items():
        present = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
        if present & set(columns):
            _rebuild_without(con, table, columns)
    con.execute("DELETE FROM schema_version WHERE version = 11")
    con.commit()


V9_TABLES = ("coloring_events", "coloring_publications", "coloring_approvals", "coloring_listings")


def make_like_v9(con: sqlite3.Connection) -> None:
    """Remove the v11 and v10 additions (research history; book kind, options, maker sales links)."""
    make_like_v10(con)
    _drop_tables(con, ("maker_identifiers",))
    columns = {row[1] for row in con.execute("PRAGMA table_info(coloring_books)")}
    for column in ("kind", "options_json"):
        if column in columns:
            con.execute(f"ALTER TABLE coloring_books DROP COLUMN {column}")
    con.execute("DELETE FROM schema_version WHERE version = 10")
    con.commit()


def make_like_v8(con: sqlite3.Connection) -> None:
    """Remove the coloring book listing, approval and publishing tables and the v9 and v10 version rows."""
    make_like_v9(con)
    _drop_tables(con, V9_TABLES)
    con.execute("DELETE FROM schema_version WHERE version = 9")
    con.commit()


def make_like_v7(con: sqlite3.Connection) -> None:
    """Remove the coloring book tables and the v8 and v9 version rows."""
    make_like_v8(con)
    _drop_tables(con, ("coloring_books",))
    con.execute("DELETE FROM schema_version WHERE version = 8")
    con.commit()


def make_like_phase6(con: sqlite3.Connection) -> None:
    """Remove the coloring books and Phase 7 tables and triggers and the v7 and v8 version rows."""
    make_like_v7(con)
    _drop_tables(con, PHASE7_TABLES)
    con.execute("DELETE FROM schema_version WHERE version = 7")
    con.commit()


def make_like_phase5(con: sqlite3.Connection) -> None:
    """Remove the Phase 6 and 7 tables, triggers and quality report column, keeping every quality report."""
    make_like_phase6(con)
    sql = con.execute("SELECT sql FROM sqlite_master WHERE name = 'quality_reports'").fetchone()[0]
    sql = sql.replace("\tlisting_version_id INTEGER, \n", "")
    sql = sql.replace(", \n\tCONSTRAINT fk_quality_reports_listing_version_id_listing_versions FOREIGN KEY"
                      "(listing_version_id) REFERENCES listing_versions (id) ON DELETE RESTRICT", "")
    assert "listing_version" not in sql
    indexes = [r[0] for r in con.execute("SELECT sql FROM sqlite_master WHERE type = 'index' AND "
                                         "tbl_name = 'quality_reports' AND sql IS NOT NULL")
               if "listing_version" not in r[0]]
    columns = [r[1] for r in con.execute("PRAGMA table_info(quality_reports)") if r[1] != "listing_version_id"]
    con.execute("ALTER TABLE quality_reports RENAME TO quality_reports_old")
    con.execute(sql)
    con.execute(f"INSERT INTO quality_reports ({', '.join(columns)}) SELECT {', '.join(columns)} "
                "FROM quality_reports_old")
    con.execute("DROP TABLE quality_reports_old")
    for index in indexes:
        con.execute(index)
    marks = ", ".join("?" for _ in PHASE6_TABLES)
    for (trigger,) in con.execute(f"SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name IN ({marks})",
                                  PHASE6_TABLES).fetchall():
        con.execute(f"DROP TRIGGER {trigger}")
    for table in PHASE6_TABLES:
        con.execute(f"DROP TABLE {table}")
    con.commit()
