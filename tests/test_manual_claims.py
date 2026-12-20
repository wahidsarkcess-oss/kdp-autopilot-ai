"""Manual claims (schema v18): the owner adds a claim from an exact passage the screen missed, and it follows the
same evidence and approval rules as a found claim. Synthetic data only."""

from __future__ import annotations

import pytest
import sqlalchemy.exc
from sqlalchemy import select, text

from kdp_autopilot.db.models import AuditLog, ManualClaim, ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.quality.checks import run_quality
from kdp_autopilot.services import claims as svc
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import quality as qsvc
from tests.test_claims import MEDICAL, _new_version, _version_with, by_key, chapter, verify
from tests.test_quality_checks import data

# Plainly worded clinical instructions the rule-based screen does not count.
MISSED = "Lie the person on their side so they do not choke on vomit."
MISSED_2 = "Keep the injured arm raised above the heart until help arrives."


def _chapter_title(session, vid: int) -> str:
    chapters, _, _ = og.version_texts(session, session.get(ManuscriptVersion, vid))
    return next(c.title for c in chapters if MISSED in c.content)


def _statuses(session, vid: int) -> dict[str, svc.ClaimStatus]:
    return {s.claim.text: s for s in svc.claims_for_version(session, session.get(ManuscriptVersion, vid))}


def test_the_missed_passages_are_really_missed_by_the_screen():
    assert qc.extract_claims([chapter("One", MISSED, MISSED_2)]) == []


def test_a_manual_medical_claim_must_be_verified_with_a_checked_source(session_factory, settings):
    pid, vid = _version_with(session_factory, MISSED, MISSED_2)
    with session_scope(session_factory) as s:
        title = _chapter_title(s, vid)
        svc.add_manual_claim(s, vid, title, MISSED, [qc.MEDICAL], note="First-aid instruction")
        status = _statuses(s, vid)[MISSED]
        assert status.claim.manual and status.claim.kinds == (qc.MEDICAL,) and status.verdict is None
        key = status.claim.key
        # The same rules as a found medical claim: no dismissal, no typed source.
        with pytest.raises(svc.ClaimError):
            svc.record_verdict(s, vid, key, svc.NOT_A_CLAIM, note="Just advice, not a claim")
        with pytest.raises(svc.ClaimError):
            svc.record_verdict(s, vid, key, svc.VERIFIED, source="First-aid manual, typed in")
        report = qsvc.run_review(s, vid, files_root=settings.resolved_data_dir)
        check = next(c for c in qsvc.report_checks(report) if c["key"] == "claims_verified")
        assert check["status"] == "FAIL" and check["blocks_approval"]
        assert any(MISSED[:40] in e for e in check["evidence"])
        verify(s, vid, key, title="First aid manual, 2025 edition", section="Chapter 3, recovery position")
        assert _statuses(s, vid)[MISSED].verdict == svc.VERIFIED
        assert "Claim verdicts changed after this report." in qsvc.stale_reasons(s, report)
        fresh = qsvc.run_review(s, vid, files_root=settings.resolved_data_dir)
        assert next(c for c in qsvc.report_checks(fresh) if c["key"] == "claims_verified")["status"] != "FAIL"


def test_a_manual_promise_may_use_free_text_like_a_found_one(session_factory):
    pid, vid = _version_with(session_factory, MISSED_2)
    with session_scope(session_factory) as s:
        chapters, _, _ = og.version_texts(s, s.get(ManuscriptVersion, vid))
        title = next(c.title for c in chapters if MISSED_2 in c.content)
        svc.add_manual_claim(s, vid, title, MISSED_2, [qc.ABSOLUTE])
        key = qc.claim_key(MISSED_2)
        svc.record_verdict(s, vid, key, svc.NOT_A_CLAIM, note="General advice, reworded later")
        assert _statuses(s, vid)[MISSED_2].verdict == svc.NOT_A_CLAIM


def test_manual_claims_are_validated(session_factory):
    pid, vid = _version_with(session_factory, MISSED)
    with session_scope(session_factory) as s:
        title = _chapter_title(s, vid)
        for passage, kinds, match in [
            (MISSED, [], "Choose what kind"),
            ("Lie down.", [qc.MEDICAL], "at least three words"),
            ("x " * 400, [qc.MEDICAL], "at most 600"),
            ("Give the patient two aspirin tablets now.", [qc.MEDICAL], "not in this chapter"),
        ]:
            with pytest.raises(svc.ClaimError, match=match):
                svc.add_manual_claim(s, vid, title, passage, kinds)
        with pytest.raises(svc.ClaimError, match="no text"):
            svc.add_manual_claim(s, vid, "No such chapter", MISSED, [qc.MEDICAL])
        # Spacing and line breaks in the pasted passage don't matter; the exact words do.
        svc.add_manual_claim(s, vid, title, "  Lie the person on their side\nso they do not choke on vomit. ",
                             [qc.MEDICAL])
        with pytest.raises(svc.ClaimError, match="already added"):
            svc.add_manual_claim(s, vid, title, MISSED, [qc.MEDICAL])
        assert s.scalar(select(AuditLog).where(AuditLog.action == "manual_claim_added")) is not None


def test_a_manual_kind_merges_with_a_found_claim(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL)
    with session_scope(session_factory) as s:
        chapters, _, _ = og.version_texts(s, s.get(ManuscriptVersion, vid))
        title = next(c.title for c in chapters if MEDICAL in c.content)
        svc.add_manual_claim(s, vid, title, MEDICAL, [qc.SCIENTIFIC])
        matches = [st for st in svc.claims_for_version(s, s.get(ManuscriptVersion, vid)) if st.claim.text == MEDICAL]
        assert len(matches) == 1 and {qc.MEDICAL, qc.SCIENTIFIC} <= set(matches[0].claim.kinds)


def test_withdrawing_needs_a_reason_and_keeps_the_history(session_factory, settings):
    pid, vid = _version_with(session_factory, MISSED)
    with session_scope(session_factory) as s:
        title = _chapter_title(s, vid)
        svc.add_manual_claim(s, vid, title, MISSED, [qc.MEDICAL])
        report = qsvc.run_review(s, vid, files_root=settings.resolved_data_dir)
        key = qc.claim_key(MISSED)
        with pytest.raises(svc.ClaimError, match="why"):
            svc.withdraw_manual_claim(s, vid, key, "oops")
        svc.withdraw_manual_claim(s, vid, key, "Added the wrong sentence by mistake")
        assert MISSED not in _statuses(s, vid)
        assert "Manual claims were added or withdrawn after this report." in qsvc.stale_reasons(s, report)
        assert [r.action for r in s.scalars(select(ManualClaim).order_by(ManualClaim.id))] == ["ADDED", "WITHDRAWN"]
        with pytest.raises(svc.ClaimError, match="not one of your manual claims"):
            svc.withdraw_manual_claim(s, vid, key, "Withdrawing it a second time")
        svc.add_manual_claim(s, vid, title, MISSED, [qc.MEDICAL])  # it can be added again later
        assert MISSED in _statuses(s, vid)


def test_a_manual_claim_follows_its_unchanged_passage_into_new_versions(session_factory):
    pid, vid = _version_with(session_factory, MISSED, MISSED_2)
    with session_scope(session_factory) as s:
        svc.add_manual_claim(s, vid, _chapter_title(s, vid), MISSED, [qc.MEDICAL])
    v2 = _new_version(session_factory, pid, (MISSED_2, "Keep the arm still."))
    with session_scope(session_factory) as s:
        assert _statuses(s, v2)[MISSED].claim.manual
    v3 = _new_version(session_factory, pid, (MISSED, "Lie the person on their side."))
    with session_scope(session_factory) as s:
        assert not any(st.claim.manual for st in _statuses(s, v3).values())  # reworded: no longer in the text


def test_manual_claims_in_the_quality_check():
    chapters = [chapter("One", MISSED)]
    plain = run_quality(data(chapters=chapters, toc_titles=["One"]))
    assert by_key(plain)["claims_verified"].status == CheckStatus.PASS
    manual = run_quality(data(chapters=chapters, toc_titles=["One"], manual_claims=[("One", MISSED, ["MEDICAL"])]))
    assert by_key(manual)["claims_verified"].status == CheckStatus.FAIL
    verified = run_quality(data(chapters=chapters, toc_titles=["One"], manual_claims=[("One", MISSED, ["MEDICAL"])],
                                claim_verdicts={qc.claim_key(MISSED): svc.VERIFIED}))
    assert by_key(verified)["claims_verified"].status != CheckStatus.FAIL


def test_manual_claim_rows_are_append_only(session_factory):
    pid, vid = _version_with(session_factory, MISSED)
    with session_scope(session_factory) as s:
        svc.add_manual_claim(s, vid, _chapter_title(s, vid), MISSED, [qc.MEDICAL])
    for sql in ("UPDATE manual_claims SET kinds = 'ABSOLUTE'", "DELETE FROM manual_claims"):
        with pytest.raises(sqlalchemy.exc.DatabaseError):
            with session_scope(session_factory) as s:
                s.execute(text(sql))

