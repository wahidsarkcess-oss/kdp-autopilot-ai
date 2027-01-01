"""Schema v18: clinical and scientific claims verified the old way (a typed source, no checked library source) are
reopened. The old verdicts, their timestamps and their source text stay; the reopening is a new audited row; a
backup is taken first; and the old verdict never settles the claim again. Synthetic data only."""

from __future__ import annotations

import json
import sqlite3

import pytest
from sqlalchemy import select

from kdp_autopilot.db.migrations import LEGACY_REOPEN_ACTOR, MIGRATIONS, MigrationError, current_version, \
    upgrade_database
from kdp_autopilot.db.models import AuditLog, ClaimReview, ManuscriptVersion
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.quality.checks import run_quality
from kdp_autopilot.services import claims as svc
from kdp_autopilot.services import quality as qsvc
from tests.phase_db import make_like_v17
from tests.test_claims import ABSOLUTE, MEDICAL, SCIENCE, STAT, _version_with, by_key, verify

V17 = tuple(m for m in MIGRATIONS if m.version <= 17)  # what the first v0.16.0 commit shipped
TYPED = "Typed by hand: BNF 2024, page 12"
CLINICAL_STAT = "About 30% of falls on the ward happen at night."


def typed_verdict(session, pid: str, text: str, kinds: str, verdict: str = "VERIFIED", **extra) -> None:
    """A verdict as v0.15 recorded it: inserted directly, with a free-text source and no evidence row."""
    session.add(ClaimReview(project_id=pid, claim_key=qc.claim_key(text), chapter_title="One", claim_text=text,
                            kinds=kinds, verdict=verdict, source=extra.get("source", TYPED if verdict == "VERIFIED"
                                                                           else None),
                            note=extra.get("note"), reviewed_by="owner"))


def _second_book(factory, first_pid: str, text: str) -> tuple[str, int]:
    """Another book in the same niche (a niche name is unique), with one sentence added to its first chapter."""
    from kdp_autopilot.db.models import Chapter
    from kdp_autopilot.domain.enums import RevisionSource
    from kdp_autopilot.services import book_factory as bf
    from kdp_autopilot.services import manuscripts as ms
    from tests.test_book_factory import build_to_briefs, write_all
    with session_scope(factory) as s:
        pid = bf.create_project(s, bf.get_project(s, first_pid).niche_id).id
    build_to_briefs(factory, pid)
    write_all(factory, pid)
    with session_scope(factory) as s:
        manuscript = bf.get_project(s, pid).manuscript
        first = s.scalar(select(Chapter).where(Chapter.manuscript_id == manuscript.id).order_by(Chapter.position))
        ms.add_revision(s, first.id, ms.latest_revision(s, first.id).content + "\n\n" + text,
                        source=RevisionSource.OWNER_EDIT)
        return pid, ms.create_version(s, manuscript.id).id


@pytest.fixture
def v17_db(session_factory, engine, settings):
    clinical_pid, clinical_vid = _version_with(session_factory, MEDICAL, CLINICAL_STAT, SCIENCE, ABSOLUTE)
    plain_pid, plain_vid = _second_book(session_factory, clinical_pid, STAT)
    with session_scope(session_factory) as s:
        svc.set_clinical(s, clinical_pid, True)
        typed_verdict(s, clinical_pid, MEDICAL, "MEDICAL")
        typed_verdict(s, clinical_pid, CLINICAL_STAT, "STATISTIC")
        typed_verdict(s, plain_pid, STAT, "STATISTIC")  # not clinical: a typed source is still accepted
        typed_verdict(s, clinical_pid, ABSOLUTE, "ABSOLUTE", verdict="NOT_A_CLAIM", source=None,
                      note="Marketing wording, removed later")
        verify(s, clinical_vid, qc.claim_key(SCIENCE))  # already verified with a checked library source
    engine.dispose()
    db = settings.resolved_db_path
    con = sqlite3.connect(db)
    make_like_v17(con)
    con.close()
    return db, (clinical_pid, clinical_vid), (plain_pid, plain_vid)


def history(db) -> list[tuple]:
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT id, project_id, claim_key, verdict, source, note, reviewed_at, reviewed_by "
                           "FROM claim_reviews ORDER BY id").fetchall()
    finally:
        con.close()


def test_upgrade_reopens_only_typed_source_clinical_and_scientific_verdicts(v17_db, tmp_path):
    db, (clinical_pid, _), (plain_pid, _) = v17_db
    before = history(db)
    result = upgrade_database(create_db_engine(db), db, tmp_path / "backups")
    assert result.applied == (18, 19, 20) and result.backup_path is not None and "pre-v18" in result.backup_path.name
    after = history(db)
    assert after[:len(before)] == before  # every old verdict, timestamp and source text kept exactly
    new = after[len(before):]
    assert {(r[1], r[2]) for r in new} == {(clinical_pid, qc.claim_key(MEDICAL)),
                                           (clinical_pid, qc.claim_key(CLINICAL_STAT))}
    assert all(r[3] == "REOPENED" and r[7] == LEGACY_REOPEN_ACTOR and r[4] is None and r[5] for r in new)
    con = sqlite3.connect(db)
    audit = con.execute("SELECT actor, details FROM audit_logs WHERE action = 'legacy_claim_verdicts_reopened'"
                        ).fetchall()
    backup_rows = sqlite3.connect(result.backup_path).execute("SELECT count(*) FROM claim_reviews").fetchone()[0]
    con.close()
    assert len(audit) == 1 and audit[0][0] == LEGACY_REOPEN_ACTOR and json.loads(audit[0][1])["reopened"] == 2
    assert backup_rows == len(before)  # the backup is the database as it was before the change
    # A second start changes nothing and takes no new backup.
    again = upgrade_database(create_db_engine(db), db, tmp_path / "backups")
    assert again.applied == () and again.backup_path is None and history(db) == after


def test_reopened_claims_need_a_checked_source_and_show_the_old_one(v17_db, tmp_path):
    db, (clinical_pid, clinical_vid), (plain_pid, plain_vid) = v17_db
    upgrade_database(create_db_engine(db), db, tmp_path / "backups")
    factory = make_session_factory(create_db_engine(db))
    with session_scope(factory) as s:
        statuses = {st.claim.text: st for st in svc.claims_for_version(s, s.get(ManuscriptVersion, clinical_vid))}
        for text in (MEDICAL, CLINICAL_STAT):
            assert statuses[text].verdict is None  # open again
        assert statuses[SCIENCE].verdict == svc.VERIFIED and statuses[SCIENCE].evidence_id  # untouched
        plain = {st.claim.text: st for st in svc.claims_for_version(s, s.get(ManuscriptVersion, plain_vid))}
        assert plain[STAT].verdict == svc.VERIFIED  # a non-clinical figure may keep its typed source
        assert svc.verdict_map(s, clinical_pid).get(qc.claim_key(MEDICAL)) is None
        # Typed text is refused; a checked library source with a section and the owner's confirmation works.
        with pytest.raises(svc.ClaimError):
            svc.record_verdict(s, clinical_vid, qc.claim_key(MEDICAL), svc.VERIFIED, source=TYPED)
        verify(s, clinical_vid, qc.claim_key(MEDICAL))
        statuses = {st.claim.text: st for st in svc.claims_for_version(s, s.get(ManuscriptVersion, clinical_vid))}
        assert statuses[MEDICAL].verdict == svc.VERIFIED and statuses[MEDICAL].evidence_id
        rows = s.scalars(select(ClaimReview).where(ClaimReview.claim_key == qc.claim_key(MEDICAL))
                         .order_by(ClaimReview.id)).all()
        assert [r.verdict for r in rows] == ["VERIFIED", "REOPENED", "VERIFIED"] and rows[0].source == TYPED


def test_a_typed_source_verdict_never_settles_a_must_verify_claim_at_runtime(session_factory, settings):
    """Even a typed-source verdict that reaches a v18 database some other way (a restored copy, a hand edit) does
    not count: the claim stays open and the quality check fails."""
    pid, vid = _version_with(session_factory, MEDICAL)
    with session_scope(session_factory) as s:
        typed_verdict(s, pid, MEDICAL, "MEDICAL")
    with session_scope(session_factory) as s:
        version = s.get(ManuscriptVersion, vid)
        status = next(st for st in svc.claims_for_version(s, version) if st.claim.text == MEDICAL)
        assert status.verdict is None and status.legacy_source == TYPED
        report = qsvc.run_review(s, vid, files_root=settings.resolved_data_dir)
        check = next(c for c in qsvc.report_checks(report) if c["key"] == "claims_verified")
        assert check["status"] == "FAIL" and check["blocks_approval"]


def test_the_quality_check_counts_typed_text_only_for_claims_that_may_use_it():
    from tests.test_claims import chapter
    from tests.test_quality_checks import data
    chapters = [chapter("One", MEDICAL, STAT)]
    verdicts = {qc.claim_key(MEDICAL): svc.VERIFIED_TEXT, qc.claim_key(STAT): svc.VERIFIED_TEXT}
    result = run_quality(data(chapters=chapters, toc_titles=["One"], claim_verdicts=verdicts))
    assert by_key(result)["claims_verified"].status == CheckStatus.FAIL
    assert MEDICAL[:40] in " ".join(by_key(result)["claims_verified"].evidence)
    assert STAT[:30] not in " ".join(by_key(result)["claims_verified"].evidence)


def test_the_v17_code_refuses_the_upgraded_database_and_the_backup_opens(v17_db, tmp_path):
    db, *_ = v17_db
    result = upgrade_database(create_db_engine(db), db, tmp_path / "backups")
    with pytest.raises(MigrationError):
        upgrade_database(create_db_engine(db), db, tmp_path / "b2", migrations=V17)
    engine = create_db_engine(result.backup_path)
    assert current_version(engine) == 17
    assert upgrade_database(engine, result.backup_path, tmp_path / "b3", migrations=V17).applied == ()
    with session_scope(make_session_factory(engine)) as s:
        assert s.scalar(select(AuditLog).where(AuditLog.action == "legacy_claim_verdicts_reopened")) is None
