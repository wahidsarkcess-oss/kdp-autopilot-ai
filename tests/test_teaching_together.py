"""v0.17.2: case studies and exercises recorded as teaching material in one step. The app lists open claims under
a case-study, exercise or answers heading (ticked) or naming a patient (not ticked); the owner confirms the list and
writes the note. Each one goes through the single-verdict rules. Synthetic sentences only."""

from __future__ import annotations

import pytest

from kdp_autopilot.db.models import AuditLog, ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.quality import writing_check as wc
from kdp_autopilot.services import claims as svc
from tests.test_claims import _version_with
from tests.test_qc_workspace import page_ctx  # noqa: F401  (fixture)

FACT = "A normal adult resting heart rate is 60 to 100 beats per minute."
CASE = "Mr Silva's respiratory rate is 25 and his saturations are 94% on air."
LEAD_CASE = "Case study: Mrs Okafor, 81, has a heart rate of 118 beats per minute."
LEAD_REST = "Her saturations are 91% on air and her heart rate is 120."
ANSWER = "Her saturations of 91% score 3 points on the chart."
MARKED_CASE = "His oxygen target is 88 to 92 percent [SOURCE NEEDED]."
LOOSE = "Mrs Patel's blood glucose is 3.2 mmol/L before breakfast."
NOTE = "Case-study patients and answers, not taught as fact"
BLOCKS = [FACT, "**Case Study 1: Mr Silva**", CASE, MARKED_CASE, "**Key points**",
          "Report a respiratory rate above 24 at once to the nurse in charge.", f"{LEAD_CASE}\n{LEAD_REST}",
          "## Answers", f"1. {ANSWER}", "## Next steps", LOOSE]


def test_teaching_labels_in_the_text():
    text = "\n\n".join(["# Vitals", *BLOCKS])
    places = wc.teaching_places(text)
    assert places[qc.claim_key(CASE)] == "Case Study 1: Mr Silva"
    assert places[qc.claim_key(LEAD_CASE)] == "Case study" and places[qc.claim_key(LEAD_REST)] == "Case study" and places[qc.claim_key(ANSWER)] == "Answers"
    for outside in (FACT, LOOSE, "Report a respiratory rate above 24 at once to the nurse in charge."):
        assert qc.claim_key(outside) not in places
    # "In practice:" inside a sentence and a long bold sentence are not labels
    assert wc.teaching_places("# A\n\nIn practice: a heart rate of 130 is an emergency.\n") == {}
    long_bold = "**In this case study we look closely at how the nurse responds when a patient gets worse**"
    assert not any(s.teaching for s in wc.sections(f"# A\n\n{long_bold}\n\nText here now.\n"))


def test_candidates_and_recording_them_together(session_factory):
    pid, vid = _version_with(session_factory, *BLOCKS)
    with session_scope(session_factory) as s:
        svc.set_clinical(s, pid, True)
        version = s.get(ManuscriptVersion, vid)
        found = {c.status.claim.text: c for c in svc.teaching_candidates(s, version)}
        assert found[CASE].under_heading and found[LEAD_CASE].under_heading and found[LEAD_REST].under_heading and found[ANSWER].under_heading
        assert not found[LOOSE].under_heading and found[LOOSE].place == ""
        assert FACT not in found and MARKED_CASE not in found  # taught fact, and a SOURCE NEEDED sentence
        with pytest.raises(svc.ClaimError, match="short note"):
            svc.record_teaching_many(s, vid, [qc.claim_key(CASE)], "case")
        with pytest.raises(svc.ClaimError, match="Tick at least one"):
            svc.record_teaching_many(s, vid, [], NOTE)
        keys = [qc.claim_key(t) for t in (CASE, ANSWER, FACT)]
        done, refused = svc.record_teaching_many(s, vid, keys, NOTE)
        assert done == 2 and len(refused) == 1 and refused[0][0] == qc.claim_key(FACT)
        statuses = {c.claim.text: c for c in svc.claims_for_version(s, version)}
        assert statuses[CASE].verdict == svc.TEACHING and statuses[CASE].note == f"{NOTE} (under 'Case Study 1: Mr Silva')"
        assert statuses[FACT].verdict is None
        assert s.query(AuditLog).filter_by(action="claims_teaching_recorded_together").count() == 1
        assert s.query(AuditLog).filter_by(action="claim_verdict_recorded").count() == 2
        assert CASE not in {c.status.claim.text for c in svc.teaching_candidates(s, version)}  # settled now


def test_page_records_the_ticked_list(page_ctx):  # noqa: F811
    from tests.test_qc_workspace import _page
    pid, vid = _version_with(page_ctx.session_factory, *BLOCKS)
    with session_scope(page_ctx.session_factory) as s:
        svc.set_clinical(s, pid, True)
    at = _page()
    assert not at.exception, at.exception
    boxes = {b.key: b for b in at.checkbox if b.key.startswith(f"claims_tb_{vid}_")}
    assert boxes[f"claims_tb_{vid}_{qc.claim_key(CASE)}"].value is True
    assert boxes[f"claims_tb_{vid}_{qc.claim_key(LOOSE)}"].value is False
    boxes[f"claims_tb_{vid}_{qc.claim_key(ANSWER)}"].uncheck()
    next(b for b in at.button if b.label.startswith("Record the ticked sentences")).click().run()
    assert not at.exception, at.exception
    assert any("recorded as teaching material" in m.value for m in at.success)
    with session_scope(page_ctx.session_factory) as s:
        verdicts = svc.verdict_map(s, pid)
        assert verdicts[qc.claim_key(CASE)] == svc.TEACHING and qc.claim_key(ANSWER) not in verdicts
        assert qc.claim_key(LOOSE) not in verdicts
