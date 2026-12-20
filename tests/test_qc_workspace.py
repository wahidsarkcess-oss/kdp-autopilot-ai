"""v0.16 quality-control workspaces: claim evidence and the reference library, citation integrity, quotation
review, chapter corrections, reports, and the publishing gate. Synthetic data only."""

from __future__ import annotations

import csv
import io
import json
from datetime import date, timedelta

import pytest
import sqlalchemy.exc
from sqlalchemy import func, select, text

from kdp_autopilot.db.models import (
    AuditLog,
    ChapterRevision,
    ClaimEvidence,
    EvidenceSource,
    ManuscriptCorrection,
    ManualClaim,
    ManuscriptVersion,
    OriginalityFinding,
    QuotationReview,
)
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BookType, CheckStatus
from kdp_autopilot.quality import citations as qcit
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.quality import quotations as qq
from kdp_autopilot.quality.checks import run_quality
from kdp_autopilot.quality.text import ChapterText
from kdp_autopilot.services import claims as svc
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import evidence as ev
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import qc_reports as rep
from kdp_autopilot.services import quality as qsvc
from kdp_autopilot.services import quotations as quotes_svc
from tests.test_claims import MEDICAL, STAT, _version_with, by_key, chapter, verify
from tests.test_quality_checks import data

LONG_QUOTE = ("The guidance says \"patients who cannot move themselves must be turned at least every two hours, day "
              "and night, and their skin checked at each turn for redness, warmth, swelling or broken areas, because "
              "pressure injuries can form within hours and are far easier to prevent than to treat once the skin "
              "has broken down\".")
DIALOGUE = "\"Wash your hands before you touch the dressing,\" she said."


def source(session, title="Clinical skills handbook", **changes):
    fields = {"author_org": "Royal College of Nursing", "title": title, "published": "2024",
              "locator": "https://www.example.org/handbook", "source_type": "PROFESSIONAL_BODY"}
    fields.update(changes)
    return ev.add_source(session, **fields)


# --- claim detection --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("sentence", [
    "Check blood pressure every 4 hours after surgery.",
    "Start chest compressions at 100 to 120 per minute.",
    "Give 2 puffs of the inhaler when breathing is hard.",
    "Normal respiratory rate is 12 to 20 breaths per minute.",
    "Paracetamol is safe in pregnancy at normal doses.",
    "Hand hygiene reduces infections on the ward.",
])
def test_nursing_and_clinical_statements_are_claims_that_must_be_verified(sentence):
    found = qc.extract_claims([chapter("One", sentence)])
    assert len(found) == 1 and qc.MEDICAL in found[0].kinds
    assert qc.must_verify(found[0], clinical=False) and qc.severity(found[0], False) == qc.BLOCKING
    assert any("Health or medical term" in r for r in qc.detection_reasons(found[0].text))


@pytest.mark.parametrize("sentence", [
    "Water lilies need 6 hours of sun to flower well.",
    "Choose a sunny spot away from large trees and their roots.",
    "In chapter 3 we cover twelve kinds of knot.",
])
def test_ordinary_sentences_are_not_claims(sentence):
    assert qc.extract_claims([chapter("One", sentence)]) == []


def test_possible_false_positives_get_hints_but_stay_claims():
    # A question is not a claim (v0.16.1) unless the text marks it SOURCE NEEDED; then it stays one, with the hint.
    question = "Would 40% of patients really rest at home [SOURCE NEEDED]?"
    found = qc.extract_claims([chapter("One", "A healthy garden should always have bees.", question,
                                       "In chapter 12 we cover 30% of the steps.")])
    hints = {c.text: qc.false_positive_hints(c) for c in found}
    assert len(found) == 3  # a hint never removes a claim
    assert any("general one" in h for h in hints["A healthy garden should always have bees."])
    assert any("question" in h for h in hints[question])


def test_figures_count_as_must_verify_only_in_clinical_material():
    claim = qc.extract_claims([chapter("One", STAT)])[0]
    assert not qc.must_verify(claim, False) and qc.severity(claim, False) == qc.MEDIUM
    assert qc.must_verify(claim, True) and qc.severity(claim, True) == qc.BLOCKING


def test_possible_missed_claims_are_listed_as_hints_only():
    chapters = [chapter("One", "Nurses work in teams on the ward.", "Keep the room at about 21 degrees.",
                        "Choose a sunny spot away from large trees.")]
    missed = qc.possible_missed_claims(chapters, qc.extract_claims(chapters))
    assert [m[1] for m in missed] == ["Nurses work in teams on the ward.", "Keep the room at about 21 degrees."]
    result = run_quality(data(chapters=chapters, toc_titles=["One"]))
    assert by_key(result)["claims_verified"].status == CheckStatus.PASS  # hints never block


# --- evidence and verdicts --------------------------------------------------------------------------------------

def test_must_verify_claims_need_a_checked_library_source(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL)
    key = qc.claim_key(MEDICAL)
    with session_scope(session_factory) as s:
        with pytest.raises(svc.ClaimError, match="reference library"):
            svc.record_verdict(s, vid, key, svc.VERIFIED, source="National formulary, 2026 edition, p. 40")
        src = source(s)
        supplied = ev.attach(s, vid, key, src.id, checked=False)
        assert supplied.status == ev.SUPPLIED
        with pytest.raises(svc.ClaimError, match="not marked as checked"):
            svc.record_verdict(s, vid, key, svc.VERIFIED, evidence_id=supplied.id)
        with pytest.raises(ev.EvidenceError, match="page, section"):
            ev.attach(s, vid, key, src.id, checked=True)
        checked = ev.attach(s, vid, key, src.id, checked=True, section="Chapter 7, table 2")
        row = svc.record_verdict(s, vid, key, svc.VERIFIED, evidence_id=checked.id)
        assert row.evidence_id == checked.id and row.source.endswith("At: Chapter 7, table 2")
        assert "Royal College of Nursing (2024). Clinical skills handbook." in row.source


def test_clinical_figures_cannot_be_dismissed_and_old_dismissals_do_not_count(session_factory):
    pid, vid = _version_with(session_factory, STAT)
    key = qc.claim_key(STAT)
    with session_scope(session_factory) as s:
        svc.record_verdict(s, vid, key, svc.NOT_A_CLAIM, note="Illustrative, marked as an example")  # not clinical yet
        svc.set_clinical(s, pid, True)
        svc.record_verdict(s, vid, key, svc.REOPENED)
        with pytest.raises(svc.ClaimError, match="clinical or health material can't be dismissed"):
            svc.record_verdict(s, vid, key, svc.NOT_A_CLAIM, note="Still an example")
        version = og.get_version(s, vid)
        chapters, _, _ = og.version_texts(s, version)
    # The quality check accepts only VERIFIED for a clinical figure, whatever verdict it had before.
    result = run_quality(data(chapters=chapters, toc_titles=[c.title for c in chapters],
                              claim_verdicts={key: "NOT_A_CLAIM"}, clinical=True))
    assert by_key(result)["claims_verified"].status == CheckStatus.FAIL


def test_withdrawing_the_checked_source_reopens_the_claim(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL)
    key = qc.claim_key(MEDICAL)
    with session_scope(session_factory) as s:
        review = verify(s, vid, key)
        evidence_row = s.get(ClaimEvidence, review.evidence_id)
        ev.withdraw(s, vid, key, evidence_row.source_id, note="Edition superseded")
        status = next(c for c in svc.claims_for_version(s, og.get_version(s, vid)) if c.claim.key == key)
        assert status.verdict is None  # reopened, never silently kept
        assert ev.evidence_by_claim(s, pid) == {}
        assert {r.verdict for r in s.scalars(select(svc.ClaimReview))} == {"VERIFIED", "REOPENED"}


def test_one_source_supports_several_claims_but_each_is_confirmed_separately(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL, "Hand hygiene reduces infections on the ward.")
    k1, k2 = qc.claim_key(MEDICAL), qc.claim_key("Hand hygiene reduces infections on the ward.")
    with session_scope(session_factory) as s:
        src = source(s)
        e1 = ev.attach(s, vid, k1, src.id, checked=True, section="p. 12")
        svc.record_verdict(s, vid, k1, svc.VERIFIED, evidence_id=e1.id)
        with pytest.raises(svc.ClaimError, match="not marked as checked"):  # evidence for k1 does not verify k2
            svc.record_verdict(s, vid, k2, svc.VERIFIED, evidence_id=e1.id)
        ev.attach(s, vid, k2, src.id, checked=False)
        assert sorted(st for _, _, st in ev.claims_supported(s, src.id)) == [ev.CHECKED, ev.SUPPLIED]


def test_library_validates_and_never_fills_in_details(session_factory):
    with session_scope(session_factory) as s:
        assert ev.normalize_locator("doi: 10.1000/xyz123") == "10.1000/xyz123"
        assert ev.normalize_locator("https://doi.org/10.1000/ABC.9") == "10.1000/ABC.9"
        with pytest.raises(ev.EvidenceError, match="https"):
            source(s, locator="http://example.org/x")
        with pytest.raises(ev.EvidenceError, match="DOI"):
            source(s, locator="see the handbook")
        with pytest.raises(ev.EvidenceError, match="year"):
            source(s, published="spring")
        with pytest.raises(ev.EvidenceError, match="future"):
            source(s, last_checked_on=date.today() + timedelta(days=1))
        with pytest.raises(ev.EvidenceError, match="author or organisation"):
            source(s, author_org="")
        bare = source(s, published=None, locator=None, title="Ward notes")
        assert ev.format_citation(bare) == "Royal College of Nursing (no date given). Ward notes."
        assert set(ev.source_problems(bare)) == {"No publication date entered", "No URL or DOI entered",
                                                 "No passage or page recorded", "Never marked as checked"}
        old = source(s, title="Old guide", last_checked_on=date.today() - timedelta(days=400), passage="p. 3")
        assert any("over a year ago" in p for p in ev.source_problems(old))


def test_evidence_is_append_only_and_sources_keep_their_snapshot(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL)
    key = qc.claim_key(MEDICAL)
    with session_scope(session_factory) as s:
        src = source(s)
        ev.attach(s, vid, key, src.id, checked=True, section="p. 12")
        ev.update_source(s, src.id, author_org="Royal College of Nursing", title="Clinical skills handbook, 3rd ed",
                         published="2024", locator="https://www.example.org/handbook", source_type="BOOK")
        assert "3rd ed" not in s.scalar(select(ClaimEvidence)).citation  # the link keeps what was checked
        assert s.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "evidence_source_corrected")) == 1
    for statement, message in (("UPDATE claim_evidence SET status = 'CHECKED'", "append-only"),
                               ("DELETE FROM claim_evidence", "cannot be deleted"),
                               ("DELETE FROM evidence_sources", "cannot be deleted")):
        with pytest.raises(sqlalchemy.exc.DatabaseError, match=message), session_scope(session_factory) as s:
            s.execute(text(statement))


# --- citations --------------------------------------------------------------------------------------------------

CITED = ChapterText(1, "One", """# One

Hand hygiene reduces infections on the ward (World Health Organization, 2023). Gloves are not a substitute (WHO, 2023).

Smith (2020) found the same. Pressure injuries form within hours [1]. Wounds heal faster when kept moist [2-3].

Insulin must be stored in the fridge. Patients should be told why.

Also see doi:10.123/bad, http://example.com, [^a] and [^b].

[^a]: A footnote.
[^c]: Never used.

[SOURCE NEEDED: storage temperature]

## References

- World Health Organization (WHO). (2023). Guidelines on hand hygiene in health care. https://www.example.org/x
- Smith, J. A. (2020). Wound care basics. Nursing Press.
- Smith, J. A. (2020). Wound care basics. Nursing Press.
- Lee, K. (2018). A book that the text never cites.
- Untitled thing
1. Brown AB, Green C. Pressure injuries in older adults. J Nurs. 2019;12:1-5.
""")


def test_citation_problems_cover_every_supported_format():
    problems = qcit.problems([CITED], clinical=True)
    kinds = {}
    for p in problems:
        kinds.setdefault(p.kind, []).append(p)
    assert {p.detail for p in kinds[qcit.MISSING_ENTRY]} == {
        "Reference [2] is cited but no entry is numbered 2.", "Reference [3] is cited but no entry is numbered 3."}
    assert [p.passage for p in kinds[qcit.MISSING_FOOTNOTE]][0].startswith("Also see")
    assert kinds[qcit.SOURCE_NEEDED][0].blocking and kinds[qcit.MISSING_FOOTNOTE][0].blocking
    assert [p.passage for p in kinds[qcit.BAD_LINK]] == ["http://example.com"]
    assert [p.passage for p in kinds[qcit.BAD_DOI]] == ["doi:10.123/bad,"]
    assert len(kinds[qcit.DUPLICATE_ENTRY]) == 1
    assert {p.passage for p in kinds[qcit.UNCITED_ENTRY]} == {"Lee, K. (2018). A book that the text never cites.",
                                                               "Untitled thing"}
    assert [p.passage for p in kinds[qcit.MALFORMED_ENTRY]] == ["Untitled thing"]
    assert [p.passage for p in kinds[qcit.UNUSED_FOOTNOTE]] == ["[^c]: Never used."]
    assert [p.passage for p in kinds[qcit.CLAIM_NO_CITATION]] == ["Insulin must be stored in the fridge.",
                                                                  "Patients should be told why."]
    styles = qcit.style_summary([CITED])
    assert styles[qcit.INSTITUTIONAL] == 1 and styles[qcit.NUMERIC] == 1 and styles[qcit.APA] == 3
    assert len({p.key for p in problems}) == len(problems)  # stable keys for correction tracking


def test_institutional_acronyms_match_their_entry_in_the_reference_check():
    assert not any("Who" in p or "World" in p for p in qc.reference_problems([CITED]))


def test_a_cited_claim_still_needs_a_verdict():
    """A citation or reference entry next to a claim is not evidence that the source says it."""
    cited = ChapterText(1, "One", "# One\n\nAdults should take no more than 4000 mg of paracetamol in one day "
                                  "(Smith, 2020).\n\n## References\n\n- Smith, J. (2020). Dosing guide. Press.\n")
    result = run_quality(data(chapters=[cited], toc_titles=["One"]))
    assert by_key(result)["claims_verified"].status == CheckStatus.FAIL
    assert not [p for p in qcit.problems([cited]) if p.kind == qcit.CLAIM_NO_CITATION]


def test_citation_check_reports_the_new_problems_as_warnings_and_markers_as_failures():
    check = by_key(run_quality(data(chapters=[CITED], toc_titles=["One"], clinical=True)))["citations"]
    assert check.status == CheckStatus.FAIL  # SOURCE NEEDED and an undefined footnote
    assert any("Duplicate reference" in e for e in check.evidence)
    assert any("Malformed DOI" in e for e in check.evidence)
    assert any("no citation nearby" in e for e in check.evidence)


# --- quotations -------------------------------------------------------------------------------------------------

QUOTES = ChapterText(1, "One", f"""# One

{DIALOGUE}

This is known as "aseptic technique" in most wards. Nurses call it the "golden hour" of care.

Some people say "a stitch in time saves nine" about prevention.

As Florence Nightingale wrote, "The very first requirement in a hospital is that it should do the sick no harm."

{LONG_QUOTE}

> A block quotation from somewhere else that is long enough to count as one.
""")


def test_quotations_are_classified_with_reasons():
    found = {q.passage[:20]: q for q in qq.quotations([QUOTES])}
    categories = {k: q.category for k, q in found.items()}
    assert categories == {"Wash your hands befo": qq.DIALOGUE, "aseptic technique": qq.TERM, "golden hour": qq.TERM,
                          "a stitch in time sav": qq.EMPHASIS, "The very first requi": qq.ATTRIBUTED,
                          "patients who cannot ": qq.DIRECT, "A block quotation fr": qq.BLOCK}
    long = next(q for q in found.values() if q.category == qq.DIRECT)
    assert long.long and long.words >= 40 and "Long" in long.reason and long.needs_decision
    assert not any(q.needs_decision for q in found.values() if q.category in (qq.DIALOGUE, qq.TERM, qq.EMPHASIS))


def test_quotation_decisions_feed_the_quality_check():
    found = qq.quotations([QUOTES])
    base = {"chapters": [QUOTES], "toc_titles": ["One"]}
    assert by_key(run_quality(data(**base)))["quotations_reviewed"].status == CheckStatus.WARNING
    decided = {q.key: "ORIGINAL" for q in found if q.needs_decision}
    assert by_key(run_quality(data(**base, quote_dispositions=decided)))["quotations_reviewed"].status == \
        CheckStatus.PASS
    long = next(q for q in found if q.long)
    flagged = {**decided, long.key: "NEEDS_REWRITE"}
    check = by_key(run_quality(data(**base, quote_dispositions=flagged)))["quotations_reviewed"]
    assert check.status == CheckStatus.FAIL and long.passage[:60] in " ".join(check.evidence)


def test_fiction_dialogue_needs_no_decision():
    story = ChapterText(1, "One", "# One\n\n\"We should go down to the river before the sun sets tonight.\"\n\n"
                                  "Tom nodded.")
    assert qq.quotations([story], fiction=True)[0].category == qq.DIALOGUE
    assert qq.quotations([story], fiction=False)[0].category == qq.DIRECT


def test_recording_a_decision_needs_details_and_never_dismisses_findings(session_factory):
    pid, vid = _version_with(session_factory, LONG_QUOTE)
    with session_scope(session_factory) as s:
        report = og.run_review(s, vid)
        open_before = [(f.id, f.resolution) for f in s.scalars(select(OriginalityFinding))]
        status = next(q for q in quotes_svc.quotations_for_version(s, og.get_version(s, vid)) if q.quote.long)
        with pytest.raises(quotes_svc.QuotationError, match="permission"):
            quotes_svc.record_decision(s, vid, status.quote.key, quotes_svc.PERMISSION)
        with pytest.raises(quotes_svc.QuotationError, match="no decision to reopen"):
            quotes_svc.record_decision(s, vid, status.quote.key, quotes_svc.REOPENED)
        quotes_svc.record_decision(s, vid, status.quote.key, quotes_svc.PERMISSION,
                                   note="Email from the publisher, 3 May 2026, filed in rights folder")
        assert [(f.id, f.resolution) for f in s.scalars(select(OriginalityFinding))] == open_before
        assert report.id
    with pytest.raises(sqlalchemy.exc.DatabaseError, match="append-only"), session_scope(session_factory) as s:
        s.execute(text("UPDATE quotation_reviews SET disposition = 'ORIGINAL'"))
    with pytest.raises(sqlalchemy.exc.DatabaseError, match="cannot be deleted"), session_scope(session_factory) as s:
        s.execute(text("DELETE FROM quotation_reviews"))


# --- corrections ------------------------------------------------------------------------------------------------

def _lock(factory, vid):
    with session_scope(factory) as s:
        ms.lock_version(s, vid)
        version = s.get(ManuscriptVersion, vid)
        return version.content_hash, version.chapters_json


def test_corrections_are_proposed_decided_and_applied_as_a_new_version(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL, STAT)
    approved_hash, approved_chapters = _lock(session_factory, vid)
    with session_scope(session_factory) as s:
        version = og.get_version(s, vid)
        chapter_id = next(e["chapter_id"] for e, rev in ms.version_chapters(s, version) if rev and MEDICAL in
                          rev.content)
        with pytest.raises(corr.CorrectionError, match="not in this chapter"):
            corr.propose(s, vid, chapter_id, "A sentence that is nowhere.", "x")
        with pytest.raises(corr.CorrectionError, match="same as the original"):
            corr.propose(s, vid, chapter_id, MEDICAL, MEDICAL)
        reword = "Adults should follow the dose on the label [SOURCE NEEDED: national formulary]."
        c1 = corr.propose(s, vid, chapter_id, MEDICAL, reword, kind="CLAIM", finding_key=qc.claim_key(MEDICAL))
        c2 = corr.propose(s, vid, chapter_id, STAT, "Many new ponds are built in spring.", kind="CLAIM")
        corr.edit(s, c2.id, "Many new ponds are built in the spring.")
        corr.accept(s, c1.id)
        corr.reject(s, c2.id, note="Keep the figure; I will verify it.")
        with pytest.raises(corr.CorrectionError, match="already"):
            corr.accept(s, c2.id)
        new = corr.apply_accepted(s, pid)
        assert new.version_no == version.version_no + 1 and new.locked_at is None
        chapters, _, _ = og.version_texts(s, new)
        joined = "\n".join(c.content for c in chapters)
        assert reword in joined and MEDICAL not in joined and STAT in joined
        assert s.get(ManuscriptCorrection, c1.id).status == corr.APPLIED
        assert s.get(ManuscriptCorrection, c1.id).applied_version_id == new.id
        assert s.get(ManuscriptCorrection, c2.id).status == corr.REJECTED
        actions = set(s.scalars(select(AuditLog.action)))
        assert {"correction_proposed", "correction_edited", "correction_accepted", "correction_rejected",
                "corrections_applied"} <= actions
    with session_scope(session_factory) as s:  # the approved version is exactly as it was
        old = s.get(ManuscriptVersion, vid)
        assert (old.content_hash, old.chapters_json) == (approved_hash, approved_chapters) and old.locked_at
        for _entry, rev in ms.version_chapters(s, old):
            if rev is not None:
                assert rev.content_hash == ms._sha(rev.content)
        with pytest.raises(corr.CorrectionError, match="No accepted corrections"):
            corr.apply_accepted(s, pid)


def test_applying_is_all_or_nothing_when_the_text_moved_on(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL, STAT)
    with session_scope(session_factory) as s:
        version = og.get_version(s, vid)
        chapter_id = next(e["chapter_id"] for e, rev in ms.version_chapters(s, version) if rev and MEDICAL in
                          rev.content)
        c1 = corr.propose(s, vid, chapter_id, MEDICAL, "Follow the dose on the label.")
        c2 = corr.propose(s, vid, chapter_id, STAT, "Many ponds are built in spring.")
        corr.accept(s, c1.id)
        corr.accept(s, c2.id)
        current = ms.latest_revision(s, chapter_id).content
        from kdp_autopilot.domain.enums import RevisionSource
        ms.add_revision(s, chapter_id, current.replace(STAT, "Most ponds are built in summer."),
                        source=RevisionSource.OWNER_EDIT)
        revisions = s.scalar(select(func.count()).select_from(ChapterRevision))
        versions = s.scalar(select(func.count()).select_from(ManuscriptVersion))
        with pytest.raises(corr.CorrectionError, match=f"Correction {c2.id}: the original passage is no longer"):
            corr.apply_accepted(s, pid)
        assert s.scalar(select(func.count()).select_from(ChapterRevision)) == revisions
        assert s.scalar(select(func.count()).select_from(ManuscriptVersion)) == versions


def test_correction_rows_are_protected_by_triggers(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL)
    with session_scope(session_factory) as s:
        version = og.get_version(s, vid)
        chapter_id = next(e["chapter_id"] for e, rev in ms.version_chapters(s, version) if rev and MEDICAL in
                          rev.content)
        c = corr.propose(s, vid, chapter_id, MEDICAL, "Follow the dose on the label.")
    with pytest.raises(sqlalchemy.exc.DatabaseError, match="original passage"), session_scope(session_factory) as s:
        s.execute(text("UPDATE manuscript_corrections SET original_text = 'changed'"))  # even while proposed
    with session_scope(session_factory) as s:
        corr.reject(s, c.id)
    for statement, message in (
            ("UPDATE manuscript_corrections SET original_text = 'changed'", "cannot be changed"),
            ("UPDATE manuscript_corrections SET status = 'ACCEPTED'", "decided correction"),
            ("UPDATE manuscript_corrections SET proposed_text = 'x'", "decided correction"),
            ("DELETE FROM manuscript_corrections", "cannot be deleted")):
        with pytest.raises(sqlalchemy.exc.DatabaseError, match=message), session_scope(session_factory) as s:
            s.execute(text(statement))


# --- reports ----------------------------------------------------------------------------------------------------

def test_reports_and_csv_name_the_version_and_its_hash(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL, "=HYPERLINK(\"x\") Studies show that 40% of frogs return.")
    with session_scope(session_factory) as s:
        version = og.get_version(s, vid)
        items = rep.findings(s, version)
        rows = list(csv.DictReader(io.StringIO(rep.findings_csv(version, items).decode("utf-8-sig"))))
        assert rows and all(r["content_hash"] == version.content_hash for r in rows)
        assert all(not r["passage"].startswith("=") for r in rows)
        medical = next(r for r in rows if r["passage"] == MEDICAL)
        assert medical["severity"] == "BLOCKING" and medical["resolved"] == "no" and medical["status"] == "Open"
        for key in rep.REPORTS:
            markdown = rep.report_markdown(s, version, key)
            assert version.content_hash in markdown and f"Manuscript version {version.version_no}" in markdown
        assert MEDICAL in rep.report_markdown(s, version, "claims")
        verify(s, vid, qc.claim_key(MEDICAL))
        assert MEDICAL not in rep.report_markdown(s, version, "claims")
        assert "Section 4.2" in rep.report_markdown(s, version, "sources")


# --- the publishing gate ----------------------------------------------------------------------------------------

def test_owner_review_never_overrides_an_unverified_clinical_claim(session_factory, settings):
    pid, vid = _version_with(session_factory, MEDICAL)
    _lock(session_factory, vid)
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        orig = og.run_review(s, vid)
        og.mark_reviewed(s, orig.id, note="Read it.")
        report = qsvc.run_review(s, vid, files_root=root)
        qsvc.mark_reviewed(s, report.id, confirmed=True, note="I reviewed everything.")
        gate = qsvc.readiness(s, pid)
        assert not gate.ready and gate.failed
        assert any(r.startswith("Claims verified: FAIL") for r in gate.reasons)
        # Verifying makes the report stale: the stale report can't authorise publishing until it is run again.
        verify(s, vid, qc.claim_key(MEDICAL))
        gate = qsvc.readiness(s, pid)
        assert not gate.ready and "Claim verdicts changed after this report." in gate.reasons
        fresh = qsvc.run_review(s, vid, files_root=root)
        assert next(c for c in qsvc.report_checks(fresh) if c["key"] == "claims_verified")["status"] != "FAIL"


def test_quotation_decisions_and_the_clinical_setting_make_reports_stale(session_factory, settings):
    pid, vid = _version_with(session_factory, LONG_QUOTE)
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        report = qsvc.run_review(s, vid, files_root=root)
        assert qsvc.stale_reasons(s, report) == []
        key = next(q.quote.key for q in quotes_svc.quotations_for_version(s, og.get_version(s, vid)) if q.quote.long)
        quotes_svc.record_decision(s, vid, key, quotes_svc.NEEDS_REVIEW)
        assert "Quotation decisions changed after this report." in qsvc.stale_reasons(s, report)
        svc.set_clinical(s, pid, True)
        assert "The clinical or health material setting changed after this report." in qsvc.stale_reasons(s, report)
        with pytest.raises(qsvc.QualityError, match="out of date"):
            qsvc.mark_reviewed(s, report.id, confirmed=True)
        fresh = qsvc.run_review(s, vid, files_root=root)
        check = next(c for c in qsvc.report_checks(fresh) if c["key"] == "quotations_reviewed")
        assert check["status"] == "FAIL" and check["blocks_approval"]


def test_missing_metadata_stays_not_evaluable():
    result = run_quality(data(chapters=[], toc_titles=["One"]))
    assert by_key(result)["quotations_reviewed"].status == CheckStatus.NOT_EVALUABLE
    assert by_key(result)["claims_verified"].status == CheckStatus.NOT_EVALUABLE


def test_fiction_books_use_the_story_rules(session_factory):
    assert BookType.CHILDRENS_STORY  # the quality check passes the book type through to the classifier
    story = ChapterText(1, "One", "# One\n\n\"We should go down to the river before the sun sets tonight.\"")
    result = run_quality(data(chapters=[story], toc_titles=["One"], book_type=BookType.CHILDRENS_STORY))
    assert by_key(result)["quotations_reviewed"].status == CheckStatus.PASS


def test_audit_details_are_json(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL)
    with session_scope(session_factory) as s:
        verify(s, vid, qc.claim_key(MEDICAL))
        for row in s.scalars(select(AuditLog).where(AuditLog.action.in_(
                ("claim_evidence_recorded", "evidence_source_added", "claim_verdict_recorded")))):
            assert isinstance(json.loads(row.details), dict)
        assert s.scalar(select(func.count()).select_from(EvidenceSource)) == 1
        assert s.scalar(select(func.count()).select_from(QuotationReview)) == 0


# --- the Quality Control page -----------------------------------------------------------------------------------

@pytest.fixture
def page_ctx(tmp_path, monkeypatch):
    import streamlit as st

    from kdp_autopilot.config import Settings, reset_settings_cache
    from kdp_autopilot.services.bootstrap import bootstrap

    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    yield ctx
    ctx.engine.dispose()


def _page():
    from streamlit.testing.v1 import AppTest
    script = ("from kdp_autopilot.services.bootstrap import bootstrap\n"
              "from kdp_autopilot.ui import quality_pages\nquality_pages.render_quality_control(bootstrap())\n")
    return AppTest.from_string(script, default_timeout=60).run()


def test_page_has_the_workspaces_and_records_a_quotation_decision(page_ctx):
    _version_with(page_ctx.session_factory, LONG_QUOTE, DIALOGUE, CITED.content.split("## References")[0])
    at = _page()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs][:8] == ["Report", "Claims to verify", "Rights and AI declaration", "Citations",
                                              "Quotations", "Corrections", "Reference library", "Exports"]
    assert any("Still marked SOURCE NEEDED" in h.proto.body for h in at.get("html"))  # citations tab
    with session_scope(page_ctx.session_factory) as s:
        key = next(q.quote.key for q in quotes_svc.quotations_for_version(s, s.query(ManuscriptVersion).one())
                   if q.quote.long)
    next(r for r in at.radio if r.key == f"quote_d_{key}").set_value(quotes_svc.NEEDS_REWRITE)
    form_button = [b for b in at.button if b.label == "Save decision"]
    form_button[0].click().run()
    assert not at.exception, at.exception
    assert any("Quotation decision saved" in m.value for m in at.success)
    with session_scope(page_ctx.session_factory) as s:
        assert s.scalar(select(QuotationReview)).disposition == quotes_svc.NEEDS_REWRITE


def test_page_proposes_accepts_and_applies_a_correction(page_ctx):
    pid, vid = _version_with(page_ctx.session_factory, MEDICAL)
    at = _page()
    key = qc.claim_key(MEDICAL)
    next(t for t in at.text_area if t.key == f"claim_fix_{vid}_{key}_text").set_value(
        "Follow the dose printed on the label.")
    next(b for b in at.button if b.label == "Propose correction" and b.proto.form_id == f"claim_fix_{vid}_{key}") \
        .click().run()
    assert not at.exception, at.exception
    assert any("Correction proposed" in m.value for m in at.success)
    with session_scope(page_ctx.session_factory) as s:
        cid = s.scalar(select(ManuscriptCorrection)).id
    chapter = next(sb for sb in at.selectbox if sb.key == f"corr_ch_{vid}")
    target = next(o for o in chapter.options if "correction(s) to decide" in o)
    chapter.set_value(target.split(" · ")[0]).run()
    assert not at.exception, at.exception
    next(b for b in at.button if b.label == "Accept" and b.proto.form_id == f"corr_{cid}").click().run()
    assert not at.exception, at.exception
    next(c for c in at.checkbox if c.key == f"corr_sure_{pid}").check()
    next(b for b in at.button if b.label == "Apply as a new version").click().run()
    assert not at.exception, at.exception
    with session_scope(page_ctx.session_factory) as s:
        assert s.get(ManuscriptCorrection, cid).status == corr.APPLIED
        assert s.query(ManuscriptVersion).count() == 2


def test_library_tab_adds_a_source(page_ctx):
    _version_with(page_ctx.session_factory, MEDICAL)
    at = _page()
    next(t for t in at.text_input if t.key == "lib_new_author").set_value("World Health Organization")
    next(t for t in at.text_input if t.key == "lib_new_title").set_value("Hand hygiene guidelines")
    next(t for t in at.text_input if t.key == "lib_new_published").set_value("2009")
    next(t for t in at.text_input if t.key == "lib_new_locator").set_value("doi:10.1000/who.2009")
    next(b for b in at.button if b.label == "Add to the library").click().run()
    assert not at.exception, at.exception
    with session_scope(page_ctx.session_factory) as s:
        row = s.scalar(select(EvidenceSource))
        assert row.locator == "10.1000/who.2009" and row.last_checked_on is None
    assert any("Hand hygiene guidelines" in m.value and "who\\.2009" in m.value for m in at.markdown)


# --- v18: manual claims, legacy sources and source checks on the page --------------------------------------------



def test_page_adds_and_withdraws_a_manual_claim_and_shows_a_legacy_source(page_ctx):
    from tests.test_manual_claims import MISSED, _chapter_title
    pid, vid = _version_with(page_ctx.session_factory, MISSED, MEDICAL)
    with session_scope(page_ctx.session_factory) as s:
        title = _chapter_title(s, vid)
        from kdp_autopilot.db.models import ClaimReview
        s.add(ClaimReview(project_id=pid, claim_key=qc.claim_key(MEDICAL), chapter_title=title, claim_text=MEDICAL,
                          kinds="MEDICAL", verdict="VERIFIED", source="BNF typed by hand", reviewed_by="owner"))
    at = _page()
    assert not at.exception, at.exception
    assert any("Verified earlier with a typed source: BNF typed by hand" in w.value for w in at.warning)
    next(sb for sb in at.selectbox if sb.key == f"claim_m_ch_{vid}").set_value(title)
    next(t for t in at.text_area if t.key == f"claim_m_t_{vid}").set_value(MISSED)
    next(m for m in at.multiselect if m.key == f"claim_m_k_{vid}").set_value([qc.MEDICAL])
    next(b for b in at.button if b.label == "Add claim").click().run()
    assert not at.exception, at.exception
    assert any("Claim added" in m.value for m in at.success)
    assert any("Added by you" in h.proto.body for h in at.get("html"))
    key = qc.claim_key(MISSED)
    next(t for t in at.text_input if t.key == f"claim_w_n_{key}").set_value("Added the wrong sentence")
    next(b for b in at.button if b.label == "Withdraw this added claim").click().run()
    assert not at.exception, at.exception
    with session_scope(page_ctx.session_factory) as s:
        assert [r.action for r in s.scalars(select(ManualClaim).order_by(ManualClaim.id))] == ["ADDED", "WITHDRAWN"]


def test_page_source_checks_are_off_until_switched_on(page_ctx, monkeypatch):
    from kdp_autopilot.db.models import SourceCheck
    from kdp_autopilot.services import evidence as ev
    from kdp_autopilot.services import source_check as sc
    _version_with(page_ctx.session_factory, MEDICAL)
    with session_scope(page_ctx.session_factory) as s:
        ev.add_source(s, author_org="World Health Organization", title="Hand hygiene guidelines", published="2009",
                      locator="https://www.example.org/hh", source_type="GUIDELINE")
    calls = []
    monkeypatch.setattr(sc, "urllib_fetcher", lambda resolve=None: (
        lambda method, url: calls.append(url) or sc.Response(200)))
    monkeypatch.setattr(sc, "_resolve", lambda host: ["93.184.216.34"])
    at = _page()
    assert not at.exception, at.exception
    assert not [b for b in at.button if b.label == "Check link or DOI now"]
    next(t for t in at.toggle if t.key == "lib_online").set_value(True).run()
    assert not at.exception, at.exception
    next(b for b in at.button if b.label == "Check link or DOI now").click().run()
    assert not at.exception, at.exception
    with session_scope(page_ctx.session_factory) as s:
        assert s.scalar(select(SourceCheck)).outcome == sc.REACHABLE
    assert calls == ["https://www.example.org/hh"]
    assert any("Reachable" in c.value and "does not show that the source supports" in c.value for c in at.caption)


def test_citations_tab_survives_repeated_problems(page_ctx):
    """A repeated marker, link or sentence used to give two repair forms the same key and crash the page."""
    _version_with(page_ctx.session_factory,
                  "Give 2 puffs of the inhaler [SOURCE NEEDED] when breathing is hard [SOURCE NEEDED].",
                  "See http://example.org/a and again http://example.org/a for details.",
                  "Hand hygiene reduces infections on the ward.", "Hand hygiene reduces infections on the ward.")
    at = _page()
    assert not at.exception, at.exception
    assert any("Still marked SOURCE NEEDED" in h.proto.body for h in at.get("html"))
