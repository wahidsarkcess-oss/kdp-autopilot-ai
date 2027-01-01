"""Schema v16: claim verdicts are append-only in the database itself (triggers refuse UPDATE and DELETE)."""

from __future__ import annotations

import shutil
import sqlite3

import pytest
import sqlalchemy.exc
from sqlalchemy import func, select, text

from kdp_autopilot.db.migrations import LATEST_VERSION, MIGRATIONS, MigrationError, current_version, upgrade_database
from kdp_autopilot.db.models import IMMUTABILITY_TRIGGERS, ClaimReview
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.services import claims as svc
from tests.phase_db import make_like_v15
from tests.test_claims import MEDICAL, STAT, _version_with, verify

LOCKS = {"trg_claim_reviews_no_update", "trg_claim_reviews_no_delete"}
V15 = tuple(m for m in MIGRATIONS if m.version <= 15)  # what v0.15.0 shipped


def triggers(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}


def kept_and_reopened(con: sqlite3.Connection, before: list[tuple]) -> bool:
    """Every earlier verdict is kept as it was; the only new rows are the v18 upgrade's REOPENED verdicts for
    must-verify claims verified with a typed source (here the medical claim; the statistic stays dismissed)."""
    now = rows(con)
    extra = now[len(before):]
    return (now[:len(before)] == before and len(extra) == 1 and extra[0][6] == "REOPENED"
            and extra[0][10] == "system (v0.16 upgrade)" and extra[0][4] == MEDICAL)


def rows(con: sqlite3.Connection) -> list[tuple]:
    # The v15 columns (v17 adds a nullable evidence column, which is NULL for every earlier verdict).
    return con.execute("SELECT id, project_id, claim_key, chapter_title, claim_text, kinds, verdict, source, note, "
                       "reviewed_at, reviewed_by FROM claim_reviews ORDER BY id").fetchall()


def record_two(factory) -> int:
    """A book with a verified medical claim and a statistic marked as not a claim (two verdict rows)."""
    pid, vid = _version_with(factory, MEDICAL, STAT)
    with session_scope(factory) as s:
        verify(s, vid, qc.claim_key(MEDICAL))
        svc.record_verdict(s, vid, qc.claim_key(STAT), svc.NOT_A_CLAIM, note="Illustrative, marked as an example")
    return vid


def assert_locked(factory) -> None:
    """Changing or deleting a verdict is refused, by the ORM and by plain SQL alike."""
    with pytest.raises(sqlalchemy.exc.DatabaseError, match="append-only"), session_scope(factory) as s:
        s.scalars(select(ClaimReview)).first().source = "changed later"
    with pytest.raises(sqlalchemy.exc.DatabaseError, match="cannot be deleted"), session_scope(factory) as s:
        s.delete(s.scalars(select(ClaimReview)).first())
    with pytest.raises(sqlalchemy.exc.DatabaseError, match="append-only"), session_scope(factory) as s:
        s.execute(text("UPDATE claim_reviews SET verdict = 'VERIFIED'"))
    with pytest.raises(sqlalchemy.exc.DatabaseError, match="cannot be deleted"), session_scope(factory) as s:
        s.execute(text("DELETE FROM claim_reviews"))


def test_new_database_refuses_changing_or_deleting_a_verdict(session_factory):
    vid = record_two(session_factory)
    assert_locked(session_factory)
    with session_scope(session_factory) as s:  # the app's own inserts still work, reopening included
        svc.record_verdict(s, vid, qc.claim_key(MEDICAL), svc.REOPENED)
        verify(s, vid, qc.claim_key(MEDICAL), title="Current handbook, second check", section="p. 40")
    with session_scope(session_factory) as s:
        assert s.scalar(select(func.count()).select_from(ClaimReview)) == 4
        assert {r.verdict for r in s.scalars(select(ClaimReview))} == {"VERIFIED", "NOT_A_CLAIM", "REOPENED"}


def test_every_earlier_protection_is_still_in_place(engine, settings):
    con = sqlite3.connect(settings.resolved_db_path)
    try:
        names = triggers(con)
    finally:
        con.close()
    for table, statements in IMMUTABILITY_TRIGGERS.items():
        for sql in statements:
            name = sql.replace("IF NOT EXISTS ", "").split()[2]  # CREATE TRIGGER <name> ...
            assert name in names, (table, name)
    assert LOCKS <= names and len(names) == sum(len(v) for v in IMMUTABILITY_TRIGGERS.values())


def test_v15_database_with_verdicts_upgrades_keeping_every_row(session_factory, engine, settings, tmp_path):
    record_two(session_factory)
    engine.dispose()
    db = settings.resolved_db_path
    con = sqlite3.connect(db)
    make_like_v15(con)  # as v0.15.0 left it: the table and its rows, no locks
    before = rows(con)
    assert len(before) == 2 and not (LOCKS & triggers(con))
    con.close()

    backups = tmp_path / "backups"
    eng = create_db_engine(db)
    result = upgrade_database(eng, db, backups)
    assert result.from_version == 15 and result.applied == (16, 17, 18, 19, 20) and result.to_version == LATEST_VERSION == 20
    assert result.backup_path is not None and "pre-v16" in result.backup_path.name
    con = sqlite3.connect(db)
    assert kept_and_reopened(con, before) and LOCKS <= triggers(con)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    con.close()
    # The backup is the v15 database exactly: same rows, no locks, schema v15.
    bk = sqlite3.connect(result.backup_path)
    assert rows(bk) == before and not (LOCKS & triggers(bk))
    assert bk.execute("SELECT max(version) FROM schema_version").fetchone()[0] == 15
    bk.close()
    factory = make_session_factory(eng)
    assert_locked(factory)

    # Starting again changes nothing and makes no second backup.
    again = upgrade_database(eng, db, backups)
    assert again.applied == () and again.backup_path is None and again.to_version == 20
    assert len(list(backups.iterdir())) == 1
    eng.dispose()


def test_rollback_to_v15_uses_the_pre_v16_backup(session_factory, engine, settings, tmp_path):
    record_two(session_factory)
    engine.dispose()
    db = settings.resolved_db_path
    con = sqlite3.connect(db)
    make_like_v15(con)
    before = rows(con)
    con.close()
    eng = create_db_engine(db)
    result = upgrade_database(eng, db, tmp_path / "backups")
    eng.dispose()

    # v0.15.0 refuses the upgraded database and leaves it untouched...
    upgraded = db.read_bytes()
    eng = create_db_engine(db)
    with pytest.raises(MigrationError, match="newer than this app"):
        upgrade_database(eng, db, tmp_path / "b2", V15)
    eng.dispose()
    assert db.read_bytes() == upgraded
    # ...and opens the pre-v16 backup as a current v15 database, with every verdict.
    restored = tmp_path / "restored.db"
    shutil.copy(result.backup_path, restored)
    eng = create_db_engine(restored)
    back = upgrade_database(eng, restored, tmp_path / "b3", V15)
    assert back.applied == () and current_version(eng) == 15
    eng.dispose()
    con = sqlite3.connect(restored)
    assert rows(con) == before
    con.close()
    # Updating again from that backup brings the locks back.
    eng = create_db_engine(restored)
    assert upgrade_database(eng, restored, tmp_path / "b4").applied == (16, 17, 18, 19, 20)
    eng.dispose()
    con = sqlite3.connect(restored)
    assert LOCKS <= triggers(con) and kept_and_reopened(con, before)
    con.close()


def test_v14_database_gets_the_table_and_the_locks_in_one_start(tmp_path):
    from tests.phase_db import make_like_v14
    db = tmp_path / "v14.db"
    eng = create_db_engine(db)
    upgrade_database(eng, db, tmp_path / "b0")
    eng.dispose()
    con = sqlite3.connect(db)
    make_like_v14(con)
    assert "claim_reviews" not in {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    con.close()
    eng = create_db_engine(db)
    assert upgrade_database(eng, db, tmp_path / "b1").applied == (15, 16, 17, 18, 19, 20)  # no clash with v15
    eng.dispose()
    con = sqlite3.connect(db)
    assert LOCKS <= triggers(con)
    con.close()
