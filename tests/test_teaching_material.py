"""v0.16.3: the owner may record a case-study reading, practice prescription, exercise, table or answer guide as
teaching material, with a note. Stored as NOT_A_CLAIM with a fixed note prefix (no schema change). Never for a
SOURCE NEEDED statement or research wording. Synthetic sentences only."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from kdp_autopilot.db.models import AuditLog, ClaimReview, ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.quality import citations as qcit
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.services import claims as svc
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import qc_reports
from kdp_autopilot.services import quality as qsvc
from tests.test_claims import _version_with, chapter
from tests.test_qc_workspace import page_ctx  # noqa: F401  (fixture)

SCENARIO = "Mr Silva's respiratory rate is 25 and his saturations are 94% on air."
PRACTICE = "Prescribed furosemide 40 mg; tablets are 20 mg."
MARKED = "Pressure ulcers can form within hours in frail people [SOURCE NEEDED]."
RESEARCH = "Research shows that hourly rounding prevents falls in older patients."
NOTE = "Case-study observations for the practice bay, not taught as fact"


def _claim(text: str) -> qc.Claim:
    return next(c for c in qc.extract_claims([chapter("One", text)]) if c.text == text)


def _check(s, vid, settings):
    report = qsvc.run_review(s, vid, files_root=settings.resolved_data_dir)
    return next(c for c in qsvc.report_checks(report) if c["key"] == "claims_verified")


def test_which_claims_may_be_teaching_material():
    for text in (SCENARIO, PRACTICE):
        claim = _claim(text)
        assert qc.must_verify(claim, True) and not qc.may_dismiss(claim) and qc.teaching_allowed(claim)
        assert qc.settled_by(qc.TEACHING, claim, True) and not qc.settled_by("NOT_A_CLAIM", claim, True)
    for text in (MARKED, RESEARCH):
        claim = _claim(text)
        assert not qc.teaching_allowed(claim) and not qc.settled_by(qc.TEACHING, claim, True)
    tracked = qc.manual_claim("One", "Pressure ulcers can form within hours (NICE, 2014).", [qc.MARKED])
    assert not qc.teaching_allowed(tracked)


def test_recording_teaching_material(session_factory, settings):
    pid, vid = _version_with(session_factory, SCENARIO, MARKED, RESEARCH)
    key = qc.claim_key(SCENARIO)
    with session_scope(session_factory) as s:
        svc.set_clinical(s, pid, True)
        assert _check(s, vid, settings)["status"] == "FAIL"
        for note in (None, "case"):
            with pytest.raises(svc.ClaimError, match="short note"):
                svc.record_verdict(s, vid, key, svc.TEACHING, note=note)
        for text in (MARKED, RESEARCH):
            with pytest.raises(svc.ClaimError, match="presented as fact"):
                svc.record_verdict(s, vid, qc.claim_key(text), svc.TEACHING, note=NOTE)
        # a plain "not a claim" is still refused, and the prefix can't be typed to fake the verdict
        with pytest.raises(svc.ClaimError, match="can't be dismissed"):
            svc.record_verdict(s, vid, key, svc.NOT_A_CLAIM, note=NOTE)
        with pytest.raises(svc.ClaimError, match="own words"):
            svc.record_verdict(s, vid, key, svc.NOT_A_CLAIM, note=svc.TEACHING_PREFIX + NOTE)

        svc.record_verdict(s, vid, key, svc.TEACHING, note=NOTE)
        row = s.scalars(select(ClaimReview).order_by(ClaimReview.id.desc())).first()
        assert (row.verdict, row.note) == (svc.NOT_A_CLAIM, svc.TEACHING_PREFIX + NOTE)  # no schema change
        assert row.reviewed_by == svc.OWNER
        audit = s.scalars(select(AuditLog).where(AuditLog.action == "claim_verdict_recorded")
                          .order_by(AuditLog.id.desc())).first()
        assert json.loads(audit.details)["verdict"] == svc.TEACHING
        assert svc.verdict_map(s, pid)[key] == svc.TEACHING
        version = s.get(ManuscriptVersion, vid)
        status = next(c for c in svc.claims_for_version(s, version) if c.claim.key == key)
        assert status.verdict == svc.TEACHING and status.note == NOTE and status.settled

        check = _check(s, vid, settings)  # the other two still block
        assert check["status"] == "FAIL" and not any(SCENARIO[:30] in e for e in check["evidence"])
        finding = next(f for f in qc_reports.findings(s, version) if f.key == key)
        assert finding.resolved and finding.status.startswith("Teaching material") and NOTE in finding.status
        chapters, _, _ = og.version_texts(s, version)
        problems = qcit.problems(chapters, clinical=True, verdicts=svc.verdict_map(s, pid))
        assert not any(p.passage == SCENARIO for p in problems)

        svc.record_verdict(s, vid, key, svc.REOPENED)
        assert key not in svc.verdict_map(s, pid)
        assert any(SCENARIO[:30] in e for e in _check(s, vid, settings)["evidence"])


def test_check_says_how_many_rest_on_teaching_material(session_factory, settings):
    pid, vid = _version_with(session_factory, SCENARIO, PRACTICE)
    with session_scope(session_factory) as s:
        for text in (SCENARIO, PRACTICE):
            svc.record_verdict(s, vid, qc.claim_key(text), svc.TEACHING, note=NOTE)
        check = _check(s, vid, settings)
        assert check["status"] == "PASS" and "2 recorded by you as teaching material" in check["detail"]


def test_page_offers_teaching_material_only_where_allowed(page_ctx):  # noqa: F811
    from tests.test_qc_workspace import _page
    pid, vid = _version_with(page_ctx.session_factory, SCENARIO, MARKED)
    at = _page()
    assert not at.exception, at.exception
    key, marked = qc.claim_key(SCENARIO), qc.claim_key(MARKED)
    assert any(t.key == f"claim_t_n_{key}" for t in at.text_input)
    assert not any(t.key == f"claim_t_n_{marked}" for t in at.text_input)
    next(t for t in at.text_input if t.key == f"claim_t_n_{key}").set_value(NOTE)
    next(b for b in at.button if b.label == "Record as teaching material").click().run()
    assert not at.exception, at.exception
    assert any("Recorded as teaching material" in m.value for m in at.success)
    with session_scope(page_ctx.session_factory) as s:
        assert svc.verdict_map(s, pid)[key] == svc.TEACHING
    assert any("Teaching material (case study or exercise)" in h.proto.body for h in at.get("html"))


def test_a_correction_still_works_on_a_teaching_material_claim(session_factory):
    pid, vid = _version_with(session_factory, SCENARIO)
    with session_scope(session_factory) as s:
        svc.record_verdict(s, vid, qc.claim_key(SCENARIO), svc.TEACHING, note=NOTE)
        version = og.get_version(s, vid)
        chapter_id = next(e["chapter_id"] for e, rev in ms.version_chapters(s, version) if rev and SCENARIO in
                          rev.content)
        changed = "Mr Silva's respiratory rate is 26 and his saturations are 93% on air."
        corr.accept(s, corr.propose(s, vid, chapter_id, SCENARIO, changed).id)
        new = corr.apply_accepted(s, pid)
        status = next(c for c in svc.claims_for_version(s, new) if c.claim.text == changed)
        assert status.verdict is None  # a changed sentence is a new claim: the verdict does not carry over
