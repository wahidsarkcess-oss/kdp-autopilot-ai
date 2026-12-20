"""Rehearsal benchmark: the screens on a synthetic clinical-nursing manuscript whose every finding is known in
advance. Guards against false positives and misses creeping back (v0.16 final round)."""

from __future__ import annotations

from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.quality import quotations as qq
from kdp_autopilot.quality.checks import run_quality
from tests.clinical_benchmark import CH1, CH2, chapters
from tests.test_claims import by_key
from tests.test_quality_checks import data

LABELS = {text: label for label, text in CH1 + CH2}


def norm(text: str) -> str:
    return " ".join(text.split())


def claim_for(found, text):
    return next((c for c in found if norm(c.text) in norm(text) or norm(text) in norm(c.text)), None)


def test_every_clinical_claim_is_found_and_must_be_verified():
    found = qc.extract_claims(chapters())
    for text, label in LABELS.items():
        if label == "C":
            claim = claim_for(found, text)
            assert claim is not None and qc.must_verify(claim, clinical=True), text


def test_plainly_worded_instructions_are_claims_or_offered_as_possible_misses():
    ch = chapters()
    found = qc.extract_claims(ch)
    hints = [norm(t) for _, t, _ in qc.possible_missed_claims(ch, found)]
    for text, label in LABELS.items():
        if label == "CP":
            assert claim_for(found, text) or norm(text) in hints, text


def test_ordinary_sentences_and_apostrophes_are_not_claims():
    found = qc.extract_claims(chapters())
    for text, label in LABELS.items():
        if label in ("N", "QN", "QD", "QT"):
            assert claim_for(found, text) is None, text


def test_external_quotations_need_a_decision_and_nothing_else_does():
    need = [norm(q.passage) for q in qq.quotations(chapters()) if q.category in qq.NEEDS_DECISION]
    external = [norm(t) for t, label in LABELS.items() if label == "QX"]
    assert all(any(p in t for p in need) for t in external)
    assert all(any(p in t for t in external) for p in need)


def test_citation_check_reports_exactly_the_planted_problems():
    result = run_quality(data(chapters=chapters(), toc_titles=[c.title for c in chapters()], clinical=True))
    check = by_key(result)["citations"]
    assert check.status == CheckStatus.WARNING
    items = " | ".join(check.evidence)
    assert "Reference [9] is cited but no entry is numbered 9." in items
    assert "Two reference entries are numbered 8." in items
    assert "skips" in items and "see the web" in items
    assert "An entry that is never cited" in items
    for cited in ("Perkins", "Pittet", "Jones A", "Patel", "Lee M", "Brown K", "Oliver"):  # [1], [2,3], [4-6], [7]
        assert f"Reference never cited: {cited}" not in items, cited
