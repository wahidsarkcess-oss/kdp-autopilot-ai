"""Schema v17: the quality workspaces' tables. Backup before the change, every earlier row kept, a repeat start
changes nothing, and the pre-v17 backup opens in v0.15.1 (schema v16)."""

from __future__ import annotations

import shutil
import sqlite3

import pytest
from sqlalchemy import inspect

from kdp_autopilot.db.migrations import LATEST_VERSION, MIGRATIONS, V17_TABLES, V18_TABLES, MigrationError, \
    current_version, upgrade_database
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.services import claims as svc
from tests.phase_db import make_like_v16
from tests.test_claims import MEDICAL, STAT, _version_with, verify

V16 = tuple(m for m in MIGRATIONS if m.version <= 16)  # what v0.15.1 shipped
V20_TRIGGERS = {"trg_claim_records_no_delete", "trg_claim_records_fixed", "trg_claim_events_no_update", "trg_claim_events_no_delete"}
NEW_TRIGGERS = {"trg_claim_evidence_no_update", "trg_claim_evidence_no_delete", "trg_quotation_reviews_no_update",
                "trg_quotation_reviews_no_delete", "trg_evidence_sources_no_delete", "trg_corrections_no_delete",
                "trg_corrections_fixed", "trg_corrections_decided", "trg_manual_claims_no_update",
                "trg_manual_claims_no_delete", "trg_source_checks_no_update", "trg_source_checks_no_delete"}


def tables(con) -> set[str]:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def triggers(con) -> set[str]:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}


def snapshot(con) -> dict[str, list[tuple]]:
    """Every row of every table, with the v16 columns of claim_reviews."""
    out = {}
    for name in sorted(tables(con) - set(V17_TABLES) - set(V18_TABLES) - {"sqlite_sequence"}):
        if name == "claim_reviews":
            sql = ("SELECT id, project_id, claim_key, chapter_title, claim_text, kinds, verdict, source, note, "
                   "reviewed_at, reviewed_by FROM claim_reviews ORDER BY id")
        elif name == "niches":
            sql = ("SELECT id, name, description, marketplace, category_name, product_type, subject, audience, "
                   "keywords, created_at, updated_at FROM niches ORDER BY rowid")
        else:
            sql = f"SELECT * FROM {name} ORDER BY rowid"  # noqa: S608 (table names from sqlite_master)
        out[name] = con.execute(sql).fetchall()
    return out


@pytest.fixture
def v16_db(session_factory, engine, settings):
    """A v16 database with a book, verdicts (one with a free-text source, as v0.15 recorded them) and audit rows."""
    pid, vid = _version_with(session_factory, MEDICAL, STAT, "This liner is guaranteed to last a lifetime.")
    with session_scope(session_factory) as s:
        svc.record_verdict(s, vid, qc.claim_key(STAT), svc.NOT_A_CLAIM, note="Illustrative, marked as an example")
        svc.record_verdict(s, vid, qc.claim_key("This liner is guaranteed to last a lifetime."), svc.VERIFIED,
                           source="Manufacturer warranty card, 2026")
    engine.dispose()
    db = settings.resolved_db_path
    con = sqlite3.connect(db)
    make_like_v16(con)
    assert not (set(V17_TABLES) & tables(con))
    con.close()
    return db


def test_v16_database_upgrades_with_a_backup_and_keeps_every_row(v16_db, tmp_path):
    con = sqlite3.connect(v16_db)
    before = snapshot(con)
    before_triggers = triggers(con)
    con.close()
    backups = tmp_path / "backups"
    eng = create_db_engine(v16_db)
    result = upgrade_database(eng, v16_db, backups)
    assert result.from_version == 16 and result.applied == (17, 18, 19, 20) and result.to_version == LATEST_VERSION == 20
    assert result.backup_path is not None and "pre-v17" in result.backup_path.name

    con = sqlite3.connect(v16_db)
    after = snapshot(con)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert set(V17_TABLES) <= tables(con) and NEW_TRIGGERS <= triggers(con)
    assert triggers(con) == before_triggers | NEW_TRIGGERS | V20_TRIGGERS
    for name in V17_TABLES:
        assert con.execute(f"SELECT count(*) FROM {name}").fetchone()[0] == 0  # noqa: S608
    assert con.execute("SELECT count(*) FROM claim_reviews WHERE evidence_id IS NOT NULL").fetchone()[0] == 0
    con.close()
    # Only the schema stamp is new (the app's start-up records its own audit row after this).
    added = {name: [r for r in rows if r not in before[name]] for name, rows in after.items()}
    # (No reopened verdicts here: the fixture's typed-source verdict is on an absolute promise, not a must-verify
    # claim; tests/test_legacy_reopen.py covers reopening.)
    assert {k: len(v) for k, v in added.items() if v} == {"schema_version": 4}
    assert "estimated_startup_cost_cents" in {c["name"] for c in inspect(eng).get_columns("niches")}
    assert all(after[name][:len(before[name])] == before[name] for name in before)

    bk = sqlite3.connect(result.backup_path)  # the backup is the v16 database exactly
    assert snapshot(bk) == before and bk.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 16
    bk.close()

    # Earlier verdicts still count: the free-text verdict on a non-strict claim, and the dismissed statistic.
    factory = make_session_factory(eng)
    with session_scope(factory) as s:
        from kdp_autopilot.db.models import Project
        pid = s.query(Project).one().id
        assert set(svc.verdict_map(s, pid).values()) == {svc.VERIFIED_TEXT, "NOT_A_CLAIM"}
    # A second start changes nothing and makes no second backup.
    again = upgrade_database(eng, v16_db, backups)
    assert again.applied == () and again.backup_path is None
    assert len(list(backups.iterdir())) == 1
    eng.dispose()


def test_rollback_to_v15_1_uses_the_pre_v17_backup(v16_db, tmp_path, session_factory):
    con = sqlite3.connect(v16_db)
    before = snapshot(con)
    con.close()
    eng = create_db_engine(v16_db)
    result = upgrade_database(eng, v16_db, tmp_path / "backups")
    eng.dispose()
    # New work in v17 tables...
    factory = make_session_factory(create_db_engine(v16_db))
    with session_scope(factory) as s:
        from kdp_autopilot.db.models import ManuscriptVersion
        vid = s.query(ManuscriptVersion).one().id
        verify(s, vid, qc.claim_key(MEDICAL))
    factory.kw["bind"].dispose()
    # ...then v0.15.1 refuses the v17 database and leaves it untouched,
    upgraded = v16_db.read_bytes()
    eng = create_db_engine(v16_db)
    with pytest.raises(MigrationError, match="newer than this app"):
        upgrade_database(eng, v16_db, tmp_path / "b2", V16)
    eng.dispose()
    assert v16_db.read_bytes() == upgraded
    # and opens the pre-v17 backup as a current v16 database with every row.
    restored = tmp_path / "restored.db"
    shutil.copy(result.backup_path, restored)
    eng = create_db_engine(restored)
    assert upgrade_database(eng, restored, tmp_path / "b3", V16).applied == () and current_version(eng) == 16
    eng.dispose()
    con = sqlite3.connect(restored)
    assert snapshot(con) == before
    con.close()
    # Updating again from the backup brings the v17 tables back, empty.
    eng = create_db_engine(restored)
    assert upgrade_database(eng, restored, tmp_path / "b4").applied == (17, 18, 19, 20)
    eng.dispose()
    con = sqlite3.connect(restored)
    assert NEW_TRIGGERS <= triggers(con)
    con.close()
