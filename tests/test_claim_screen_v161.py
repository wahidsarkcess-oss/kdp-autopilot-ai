"""The v0.16.1 claim screen, tuned on the screen's findings for a real nursing manuscript: questions and clock times
are not claims, more clinical vocabulary and hedged statements of fact are, a statement marked [SOURCE NEEDED]
always is (and stays tracked when a correction replaces the marker), and a claim picked up only by a word for a
person may be recorded as not a factual claim, with a note. Synthetic sentences only."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from kdp_autopilot.db.models import AuditLog, ManualClaim, ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.quality import citations as qcit
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.services import claims as svc
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import qc_reports
from kdp_autopilot.services import quality as qsvc
from tests.test_claims import _version_with, chapter, verify
from tests.test_qc_workspace import page_ctx  # noqa: F401  (fixture)

ROLE_ONLY = "Nurses must always introduce themselves to patients by name."
ROLE_FIGURE = "Nurses must check patients every 2 hours overnight."
CLINICAL = "Never give aspirin to children under 16 years old."
MARKED = "Pressure ulcers can form within hours in frail people [SOURCE NEEDED]."


def _claims(*paragraphs: str) -> dict[str, qc.Claim]:
    return {c.text: c for c in qc.extract_claims([chapter("One", *paragraphs)])}


# --- 1. questions and clock times --------------------------------------------------------------------------------

@pytest.mark.parametrize("question", [
    "What is a normal heart rate for an adult at rest?",
    "Why must nurses always check the patient's identity?",
    "How many hours should a patient fast before surgery?*",
])
def test_questions_are_not_claims_but_stay_visible_as_hints(question):
    assert qc._kinds(question.rstrip("*")), "the sentence would be a claim if it were a statement"
    assert qc.is_question(question)
    assert _claims(question) == {}
    hints = qc.possible_missed_claims([chapter("One", question)])
    assert [h[1] for h in hints] == [question] and hints[0][2].startswith("Question, not counted as a claim")
    # nor does the citation check ask for a citation for it
    assert not [p for p in qcit.problems([chapter("One", question)], clinical=True)
                if p.kind == qcit.CLAIM_NO_CITATION]


def test_a_statement_with_a_figure_is_still_a_claim():
    statement = "A normal adult heart rate at rest is 60 to 100 beats a minute."
    assert not qc.is_question(statement) and statement in _claims(statement)


@pytest.mark.parametrize("sentence", ["Day shifts on most wards run from 07:30 to 19:30.",
                                      "You work the day shift from 07:30 to 19:30 with a registered nurse.",
                                      "Patients on the ward have breakfast at 8:00 each day."])
def test_clock_times_are_not_figures(sentence):
    assert _claims(sentence) == {}


def test_a_clinical_figure_next_to_a_clock_time_still_counts():
    sentence = "At 08:00 give patients 500 mg of paracetamol with water."
    assert qc.MEDICAL in _claims(sentence)[sentence].kinds


# --- 2. clinical vocabulary and hedged statements of fact --------------------------------------------------------

@pytest.mark.parametrize("sentence", [
    "Report urine output below 0.5 ml/kg/hour to the nurse in charge.",
    "Normal body temperature is 36.0–37.5 °C in most adults.",
    "Capillary refill should take under 2 seconds in a healthy adult.",
    "A weight gain of 2 kg in two days in heart failure must be reported.",
    "Keep oxygen saturations between 94 and 98% for most adults.",
    "Alcohol gel must never replace soap and water for C. difficile.",
])
def test_new_clinical_vocabulary_is_caught(sentence):
    assert qc.MEDICAL in _claims(sentence)[sentence].kinds


@pytest.mark.parametrize("sentence", ["Delirium is often missed in older people after surgery.",
                                      "Hospital malnutrition is common and usually goes unnoticed.",
                                      "Constipation is typically caused by low fluid intake."])
def test_hedged_clinical_statements_of_fact_are_claims(sentence):
    claim = _claims(sentence)[sentence]
    assert qc.MEDICAL in claim.kinds and qc.must_verify(claim, False)
    assert any("statement of fact" in r for r in qc.detection_reasons(sentence))


@pytest.mark.parametrize("sentence", ["Nurses often work long shifts on busy wards.",
                                      "Patients usually prefer to be called by their first name."])
def test_hedged_wording_with_only_a_word_for_a_person_is_not_a_claim(sentence):
    assert _claims(sentence) == {}


# --- 3. SOURCE NEEDED markers ------------------------------------------------------------------------------------

def test_a_marked_statement_is_always_a_claim_that_must_be_verified():
    assert qc._kinds(MARKED) == ()  # the screen alone would not count it
    claim = _claims(MARKED)[MARKED]
    assert qc.MARKED in claim.kinds and claim.strict and qc.must_verify(claim, False)
    assert qc.severity(claim, False) == qc.BLOCKING
    assert any(r.startswith("Marked in the text") for r in qc.detection_reasons(MARKED))
    assert not qc.may_dismiss(claim)


def test_a_marker_written_after_the_full_stop_marks_the_sentence_before():
    statement = "Most falls on medical wards happen at night."
    found = _claims(f"{statement}\n[SOURCE NEEDED: falls audit] Keep the call bell within reach.")
    assert qc.MARKED in found[statement].kinds
    assert not any("call bell" in text for text in found)


def test_a_marked_question_stays_a_claim():
    question = "Do most falls really happen at night [SOURCE NEEDED]?"
    assert qc.MARKED in _claims(question)[question].kinds


def test_owner_cannot_pick_the_marked_kind_but_the_app_can_record_it():
    assert qc.MARKED in qc.KIND_LABELS and qc.MARKED not in qc.MANUAL_KINDS


# --- 4. claims picked up only by a word for a person -------------------------------------------------------------

def test_which_claims_may_be_dismissed():
    found = _claims(ROLE_ONLY, ROLE_FIGURE, CLINICAL)
    assert qc.may_dismiss(found[ROLE_ONLY])
    assert not qc.may_dismiss(found[ROLE_FIGURE])  # a figure
    assert not qc.may_dismiss(found[CLINICAL])  # a clinical term
    for claim in found.values():
        assert qc.must_verify(claim, False)
        assert qc.settled_by("VERIFIED", claim, False)
        assert not qc.settled_by("VERIFIED_TEXT", claim, False)
        assert qc.settled_by("NOT_A_CLAIM", claim, False) == qc.may_dismiss(claim)
        assert not qc.settled_by(None, claim, False)


def test_owner_may_record_a_role_word_claim_as_not_a_claim_with_a_note(session_factory, settings):
    pid, vid = _version_with(session_factory, ROLE_ONLY, ROLE_FIGURE, CLINICAL)
    with session_scope(session_factory) as s:
        with pytest.raises(svc.ClaimError, match="note"):
            svc.record_verdict(s, vid, qc.claim_key(ROLE_ONLY), svc.NOT_A_CLAIM)
        for text in (ROLE_FIGURE, CLINICAL):
            with pytest.raises(svc.ClaimError, match="can't be dismissed"):
                svc.record_verdict(s, vid, qc.claim_key(text), svc.NOT_A_CLAIM, note="Just an example sentence")
        row = svc.record_verdict(s, vid, qc.claim_key(ROLE_ONLY), svc.NOT_A_CLAIM,
                                 note="Professional courtesy, not a clinical fact")
        assert row.reviewed_by == svc.OWNER and row.note.startswith("Professional courtesy")
        audit = s.scalars(select(AuditLog).where(AuditLog.action == "claim_verdict_recorded")).all()[-1]
        assert json.loads(audit.details)["verdict"] == svc.NOT_A_CLAIM
        version = s.get(ManuscriptVersion, vid)
        statuses = {c.claim.text: c for c in svc.claims_for_version(s, version)}
        assert statuses[ROLE_ONLY].settled and not statuses[CLINICAL].settled
        # the quality check, the findings report and the citation check all count it as settled
        report = qsvc.run_review(s, vid, files_root=settings.resolved_data_dir)
        check = next(c for c in qsvc.report_checks(report) if c["key"] == "claims_verified")
        assert check["status"] == "FAIL" and not any(ROLE_ONLY[:40] in e for e in check["evidence"])
        assert any(CLINICAL[:30] in e for e in check["evidence"])
        rows = {f.passage: f for f in qc_reports.findings(s, version) if f.kind == "CLAIM"}
        assert rows[ROLE_ONLY].resolved and "not accepted" not in rows[ROLE_ONLY].status
        assert not rows[CLINICAL].resolved
        chapters, _, _ = og.version_texts(s, version)
        problems = qcit.problems(chapters, clinical=False, verdicts=svc.verdict_map(s, pid))
        assert not any(p.passage == ROLE_ONLY for p in problems)
        assert any(p.passage == CLINICAL for p in problems)
        # verifying the others settles everything; reopening the dismissed one brings it back
        for text in (ROLE_FIGURE, CLINICAL):
            verify(s, vid, qc.claim_key(text))
        fresh = qsvc.run_review(s, vid, files_root=settings.resolved_data_dir)
        assert next(c for c in qsvc.report_checks(fresh) if c["key"] == "claims_verified")["status"] != "FAIL"
        svc.record_verdict(s, vid, qc.claim_key(ROLE_ONLY), svc.REOPENED)
        again = qsvc.run_review(s, vid, files_root=settings.resolved_data_dir)
        assert next(c for c in qsvc.report_checks(again) if c["key"] == "claims_verified")["status"] == "FAIL"


# --- 3b. a correction that replaces a marker keeps the statement tracked -----------------------------------------

def test_replaced_marker_sentences():
    statement = "Pressure ulcers can form within hours in frail people."
    cited = "Pressure ulcers can form within a few hours in frail people (NICE, 2014)."
    old = f"# One\n\n{MARKED} Turn the person regularly."
    assert corr.replaced_marker_sentences(old, f"# One\n\n{cited} Turn the person regularly.") == [cited]
    assert corr.replaced_marker_sentences(old, f"# One\n\n{statement} Turn the person regularly.") == [statement]
    # deleted outright, or still marked: nothing to track
    assert corr.replaced_marker_sentences(old, "# One\n\nTurn the person regularly.") == []
    still = "Pressure ulcers can form within a few hours [SOURCE NEEDED: NICE]."
    assert corr.replaced_marker_sentences(old, f"# One\n\n{still} Turn the person regularly.") == []
    # a marker written after the full stop
    after = "# One\n\nMost falls on medical wards happen at night. [SOURCE NEEDED] Keep the bell close."
    new = "# One\n\nMost falls on medical wards happen at night (falls audit, 2024). Keep the bell close."
    assert corr.replaced_marker_sentences(after, new) == ["Most falls on medical wards happen at night "
                                                          "(falls audit, 2024)."]


def test_applying_a_correction_that_replaces_a_marker_tracks_the_new_sentence(session_factory, settings):
    cited = "Pressure ulcers can form within a few hours in frail people (NICE, 2014)."
    pid, vid = _version_with(session_factory, MARKED)
    with session_scope(session_factory) as s:
        version = og.get_version(s, vid)
        chapter_id = next(e["chapter_id"] for e, rev in ms.version_chapters(s, version) if rev and MARKED in
                          rev.content)
        row = corr.propose(s, vid, chapter_id, MARKED, cited, kind="CITATION")
        corr.accept(s, row.id)
        new = corr.apply_accepted(s, pid)
        tracked = s.scalars(select(ManualClaim)).all()
        assert len(tracked) == 1 and tracked[0].passage == cited and tracked[0].kinds == qc.MARKED
        assert tracked[0].recorded_by == f"system (correction {row.id})"
        assert "SOURCE NEEDED" in tracked[0].note and "checked source" in tracked[0].note
        status = next(c for c in svc.claims_for_version(s, new) if c.claim.text == cited)
        assert status.claim.manual and qc.tracked_after_correction(status.claim) and not status.settled
        assert qc.must_verify(status.claim, False) and not qc.may_dismiss(status.claim)
        with pytest.raises(svc.ClaimError):
            svc.record_verdict(s, new.id, status.claim.key, svc.NOT_A_CLAIM, note="It has a citation now")
        report = qsvc.run_review(s, new.id, files_root=settings.resolved_data_dir)
        check = next(c for c in qsvc.report_checks(report) if c["key"] == "claims_verified")
        assert check["status"] == "FAIL" and any(cited[:40] in e for e in check["evidence"])
        finding = next(f for f in qc_reports.findings(s, new) if f.passage == cited)
        assert finding.reason.startswith("Tracked after a correction")
        verify(s, new.id, status.claim.key, title="Pressure ulcers: prevention and management",
               section="Section 1.1, risk assessment")
        assert next(c for c in svc.claims_for_version(s, new) if c.claim.text == cited).settled


def test_a_correction_that_deletes_a_marked_sentence_tracks_nothing(session_factory):
    pid, vid = _version_with(session_factory, MARKED)
    with session_scope(session_factory) as s:
        version = og.get_version(s, vid)
        chapter_id = next(e["chapter_id"] for e, rev in ms.version_chapters(s, version) if rev and MARKED in
                          rev.content)
        corr.accept(s, corr.propose(s, vid, chapter_id, MARKED, "Turn frail people regularly.").id)
        corr.apply_accepted(s, pid)
        assert s.scalars(select(ManualClaim)).all() == []


# --- the claims tab ----------------------------------------------------------------------------------------------

def test_page_dismisses_a_role_word_claim_and_labels_a_tracked_one(page_ctx):  # noqa: F811
    from tests.test_qc_workspace import _page
    cited = "Pressure ulcers can form within a few hours in frail people (NICE, 2014)."
    pid, vid = _version_with(page_ctx.session_factory, ROLE_ONLY, CLINICAL, MARKED)
    with session_scope(page_ctx.session_factory) as s:
        version = og.get_version(s, vid)
        chapter_id = next(e["chapter_id"] for e, rev in ms.version_chapters(s, version) if rev and MARKED in
                          rev.content)
        corr.accept(s, corr.propose(s, vid, chapter_id, MARKED, cited).id)
        new = corr.apply_accepted(s, pid).id
    at = _page()
    assert not at.exception, at.exception
    assert any("Tracked after a correction" in h.proto.body for h in at.get("html"))
    # only the role-word claim offers the dismiss form; the owner can't pick the marked kind
    role, clinical = qc.claim_key(ROLE_ONLY), qc.claim_key(CLINICAL)
    assert any(t.key == f"claim_d_n_{role}" for t in at.text_input)
    assert not any(t.key in (f"claim_d_n_{clinical}", f"claim_d_n_{qc.claim_key(cited)}") for t in at.text_input)
    assert qc.MARKED not in next(m for m in at.multiselect if m.key == f"claim_m_k_{new}").options
    next(t for t in at.text_input if t.key == f"claim_d_n_{role}").set_value("Courtesy, not a clinical fact")
    next(b for b in at.button if b.label == "Mark not a factual claim").click().run()
    assert not at.exception, at.exception
    assert any("Verdict saved" in m.value for m in at.success)
    with session_scope(page_ctx.session_factory) as s:
        statuses = {c.claim.text: c for c in svc.claims_for_version(s, s.get(ManuscriptVersion, new))}
        assert statuses[ROLE_ONLY].verdict == svc.NOT_A_CLAIM and statuses[ROLE_ONLY].settled
        assert not statuses[CLINICAL].settled and not statuses[cited].settled


# --- v0.16.2: worked calculations and calculation exercises ------------------------------------------------------

CALCULATIONS = ["Convert 75 mg to g.", "0.5 × 1000 = **500 mg**", "1 g = 1000 mg; 1000 ÷ 500 = **2 tablets**",
                "62.5 ÷ 1000 = **0.0625 mg**", "Calculate: paracetamol 1 g prescribed; tablets are 500 mg."]
DOSING = ["Give 2 × 500 mg = 1 g of paracetamol every 4 hours.", "The maximum dose of paracetamol is 4 g a day.",
          "Paracetamol 1 g = 2 tablets of 500 mg for adults.", "Convert the dose: never exceed 4 g of paracetamol.",
          "Adults take 500 mg of paracetamol.", "Calculate the dose and give 500 mg of paracetamol [SOURCE NEEDED]."]


@pytest.mark.parametrize("sentence", CALCULATIONS)
def test_worked_calculations_may_be_dismissed(sentence):
    claim = _claims(sentence)[sentence]
    assert qc.must_verify(claim, True) and qc.may_dismiss(claim)
    assert "calculation" in qc.dismiss_reason(claim)
    assert qc.settled_by("NOT_A_CLAIM", claim, True) and not qc.settled_by(None, claim, True)


@pytest.mark.parametrize("sentence", DOSING)
def test_dosing_statements_still_cannot_be_dismissed(sentence):
    claim = _claims(sentence)[sentence]
    assert qc.must_verify(claim, True) and not qc.may_dismiss(claim) and qc.dismiss_reason(claim) is None


def test_owner_dismisses_a_calculation_with_a_note(session_factory):
    calc, dose = CALCULATIONS[1], DOSING[0]
    pid, vid = _version_with(session_factory, calc, dose)
    with session_scope(session_factory) as s:
        with pytest.raises(svc.ClaimError, match="note"):
            svc.record_verdict(s, vid, qc.claim_key(calc), svc.NOT_A_CLAIM)
        with pytest.raises(svc.ClaimError, match="can't be dismissed"):
            svc.record_verdict(s, vid, qc.claim_key(dose), svc.NOT_A_CLAIM, note="Just a worked example")
        svc.record_verdict(s, vid, qc.claim_key(calc), svc.NOT_A_CLAIM, note="Practice calculation for the reader")
        statuses = {c.claim.text: c for c in svc.claims_for_version(s, s.get(ManuscriptVersion, vid))}
        assert statuses[calc].settled and not statuses[dose].settled
