"""v0.18.2: a handwriting book is not a medical book. "stroke" as a pen or pencil stroke and a practice time such as
"5–10 minutes" are not health claims; the illness and clinical times still are."""

from __future__ import annotations

import pytest

from kdp_autopilot.quality import claims as qc
from tests.test_claims import chapter

HANDWRITING = (
    "Every stroke has a ★ start dot and an ■ stop square.",
    "**Parent tip:** Schools teach slightly different letter styles and stroke orders.",
    "1. **Giant model:** a bold outline letter, 10 cm tall, with numbered ★ start dots and arrows for each stroke.",
    "**Down-and-up letters** start with a down stroke, then go back up: b, h, m, n, p and r.",
    "**Helpful habits:** - Keep sessions short: 5–10 minutes is plenty. - Stop while your child is still enjoying it.",
    "Practise for 2 to 3 minutes before you trace the next page.",
)
ILLNESS = (
    "A stroke happens when blood flow to the brain stops.",
    "Call 999 at once if you think someone is having a stroke.",
    "Facial droop and slurred speech are common stroke symptoms.",
    "After a stroke, a patient may be unable to hold a pencil or write letters.",
)


def _missed(*paragraphs):
    return qc.possible_missed_claims([chapter("Pencil Practice", *paragraphs)])


@pytest.mark.parametrize("sentence", HANDWRITING)
def test_handwriting_sentences_are_not_flagged(sentence):
    assert _missed(sentence) == []
    assert [m.group(0) for m in qc._MEDICAL_TERMS.finditer(sentence)] == []
    assert qc.MEDICAL not in qc._kinds(sentence)


@pytest.mark.parametrize("sentence", ILLNESS)
def test_the_illness_is_still_flagged(sentence):
    found = _missed(sentence) or [c for c in qc.extract_claims([chapter("Care", sentence)])]
    assert found, sentence
    assert "stroke" in [m.group(0).lower() for m in qc._MEDICAL_TERMS.finditer(sentence)]


@pytest.mark.parametrize("sentence", (
    "Press a clean pad on the wound for 10–15 minutes.",
    "The patient may need 20 to 30 minutes of observation after the injection.",
))
def test_a_clinical_time_still_counts(sentence):
    claims = qc.extract_claims([chapter("First aid", sentence)])
    assert claims or any("Clinical figure" in reason for _, _, reason in _missed(sentence))
