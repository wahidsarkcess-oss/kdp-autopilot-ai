"""Single-quoted passages and numeric (Vancouver) citations in the screens and in the quality report. Synthetic text
only."""

from __future__ import annotations

import pytest

from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.quality import citations as qcit
from kdp_autopilot.quality import quotations as qq
from kdp_autopilot.quality.checks import run_quality
from kdp_autopilot.quality.text import ChapterText
from tests.test_claims import by_key
from tests.test_quality_checks import data


def one(text: str, title: str = "One") -> ChapterText:
    return ChapterText(1, title, f"# {title}\n\n{text}")


def quotes(text: str, *, fiction: bool = False) -> list[qq.Quotation]:
    return qq.quotations([one(text)], fiction=fiction)


# --- single quotes ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Don't skip the hand-washing step; it's the one that matters and we'll come back to it.",
    "The nurses' station and the patients' lounge are on the same floor as James' office.",
    "In the '90s most wards used paper charts, and rock 'n' roll played in the staff room.",
    "It's what they'd call a ward's busiest hour, isn't it, when everyone's tired.",
    "We call this 'handover' and it happens twice a day.",
    "Some staff use the term 'early warning score' for it.",
    "Ask for the 'red tray' at the desk.",
])
def test_apostrophes_contractions_and_short_terms_are_not_flagged(text):
    assert [q for q in quotes(text) if q.category in qq.NEEDS_DECISION] == []


def test_an_elision_never_opens_a_quotation():
    # Without the rule, '80s would open a "quotation" that a dropped-g word (runnin') closes.
    assert quotes("In the '80s we were always runnin' between the two wards at night.") == []


def test_a_plural_possessive_does_not_end_a_single_quoted_passage():
    found = quotes("Ask the ward 'how many patients' notes are still missing today' before handover.")
    assert [q.passage for q in found] == ["how many patients' notes are still missing today"]


def test_single_quoted_dialogue_is_dialogue():
    found = quotes("'Wash your hands before you touch the dressing,' she said, and handed me the gloves.")
    assert [q.category for q in found] == [qq.DIALOGUE]
    assert "single quotes" in found[0].reason.lower()


def test_a_single_quoted_external_passage_needs_a_decision():
    text = ("The handbook puts it plainly: 'every patient who cannot move must be turned at least every two hours, "
            "and their skin checked at each turn' and we follow that.")
    found = quotes(text)
    assert len(found) == 1 and found[0].category in qq.NEEDS_DECISION
    assert found[0].passage.startswith("every patient who cannot move")
    assert "single quotes" in found[0].reason.lower()


def test_a_single_quoted_attributed_passage_is_attributed():
    text = "'Pressure injuries form within hours and are easier to prevent than to treat' (Smith, 2019)."
    found = quotes(text)
    assert [q.category for q in found] == [qq.ATTRIBUTED]


def test_single_quotes_nested_in_double_quotes_are_not_counted_twice():
    text = ("\"The ward sister told us 'always check the wristband before every single dose' on our first day, "
            "and we never forgot it,\" she said.")
    found = quotes(text)
    assert len(found) == 1 and "always check the wristband" in found[0].passage


def test_single_quote_screen_keeps_false_positives_low_on_ordinary_prose():
    prose = " ".join([
        "It's a long shift and the nurses' notes don't always say what's changed.",
        "Ask the patient how they're feeling; they'll often tell you more than the chart.",
        "We'd call that 'good practice' on most wards.",
        "Rock 'n' roll was on the radio in the '80s when the unit opened.",
        "Don't rush the handover, and don't skip the patient's own view of their care.",
    ] * 20)
    assert [q for q in quotes(prose) if q.category in qq.NEEDS_DECISION] == []


# --- numeric (Vancouver) citations -----------------------------------------------------------------------------

def vancouver(body: str, refs: list[str]) -> list[ChapterText]:
    return [one(body + "\n\n## References\n\n" + "\n".join(refs))]


REFS = [
    "1. Smith J, Brown K. Pressure injury prevention. J Nurs. 2019;12(3):45-50.",
    "2. Jones A. Hand hygiene on the ward. Infect Control. 2020;8:10-15.",
    "3. Patel R. Early warning scores. Crit Care. 2021;4:1-9.",
    "4. Lee M. Safe handover. Nurs Times. 2022;118:22-24.",
]


def kinds(chapters, kind):
    return [p for p in qcit.problems(chapters) if p.kind == kind]


def test_properly_cited_numbered_references_are_not_reported_unused():
    body = "Turn patients every two hours [1]. Wash hands before every contact [2,3]. Hand over in writing [4]."
    chapters = vancouver(body, REFS)
    assert kinds(chapters, qcit.UNCITED_ENTRY) == [] and kinds(chapters, qcit.MISSING_ENTRY) == []


@pytest.mark.parametrize("body", [
    "Turn patients every two hours [1-4].",
    "Turn patients every two hours [1–4].",
    "Turn patients every two hours [1, 2-3, 4].",
    "Turn patients every two hours<sup>1-4</sup>.",
    "Turn patients every two hours [1]. Wash hands<sup>2,3</sup>. Hand over in writing [4].",
])
def test_ranges_groups_and_superscripts_count_as_citations(body):
    chapters = vancouver(body, REFS)
    assert kinds(chapters, qcit.UNCITED_ENTRY) == [] and kinds(chapters, qcit.MISSING_ENTRY) == []
    assert qcit.numeric_citation_count(chapters) >= 1


def test_missing_unused_duplicate_and_malformed_references_are_found():
    body = "Turn patients every two hours [1]. Wash hands before every contact [5]."
    refs = [REFS[0], "2. Jones A. Hand hygiene on the ward. Infect Control. 2020;8:10-15.",
            "2. Duplicate entry with the same number. 2020.", "4. see the web"]
    chapters = vancouver(body, refs)
    missing = kinds(chapters, qcit.MISSING_ENTRY)
    assert len(missing) == 1 and "[5]" in missing[0].detail
    assert any("Jones" in p.passage for p in kinds(chapters, qcit.UNCITED_ENTRY))  # entry 2 is never cited
    assert any("numbered 2" in p.detail for p in kinds(chapters, qcit.DUPLICATE_ENTRY))
    malformed = kinds(chapters, qcit.MALFORMED_ENTRY)
    assert any("skips" in p.detail for p in malformed)  # 1, 2, 4: number 3 is missing from the list
    assert any("see the web" in p.passage for p in malformed)


def test_the_quality_report_uses_numeric_matching_not_author_year_only():
    body = "Turn patients every two hours [1]. Wash hands before every contact [2-4]."
    result = run_quality(data(chapters=vancouver(body, REFS), toc_titles=["One"]))
    check = by_key(result)["citations"]
    assert check.status == CheckStatus.PASS, check.detail
    assert not any("never cited" in e or "unused" in e.lower() for e in check.evidence), check.evidence


def test_the_quality_report_lists_a_missing_numbered_entry():
    body = "Turn patients every two hours [1]. Wash hands before every contact [2-4]. Hand over [7]."
    result = run_quality(data(chapters=vancouver(body, REFS), toc_titles=["One"]))
    check = by_key(result)["citations"]
    assert check.status == CheckStatus.WARNING
    assert "Reference [7] is cited but no entry is numbered 7." in " ".join(check.evidence)


# --- found in the rehearsal on the synthetic clinical manuscript -------------------------------------------------

def test_figures_in_words_after_a_time_word_count():
    found = qc_extract("Pressure injuries can form within two hours of lying still.")
    assert found and "MEDICAL" in found[0].kinds


def test_a_hedged_always_is_not_a_directive():
    assert qc_extract("It's a long shift and the nurses' notes don't always say what's changed.") == []
    assert qc_extract("Nurses must always check the wristband before a dose.")  # an unhedged directive still is


def test_care_instructions_are_offered_as_possible_misses_but_ordinary_ones_are_not():
    from kdp_autopilot.quality import claims as qc
    text = ("Lie the person on their side so they do not choke on vomit. Keep the injured arm raised above the heart. "
            "Keep your head up and your shoulders relaxed while you draw. Put a cushion behind your neck if needed.")
    hints = [t for _, t, _ in qc.possible_missed_claims([one(text)])]
    assert hints == ["Lie the person on their side so they do not choke on vomit.",
                     "Keep the injured arm raised above the heart."]


def test_numbering_gaps_and_duplicates_show_their_detail_in_the_report():
    refs = [REFS[0], REFS[1], "2. Second entry with number two. 2020.", REFS[3]]
    result = run_quality(data(chapters=vancouver("Turn patients [1]. Wash hands [2]. Hand over [4].", refs),
                              toc_titles=["One"]))
    items = " ".join(by_key(result)["citations"].evidence)
    assert "Two reference entries are numbered 2." in items and "skips" in items


def qc_extract(sentence: str):
    from kdp_autopilot.quality import claims as qc
    return qc.extract_claims([one(sentence)])


# --- repeated problems are listed once (a live crash: StreamlitDuplicateElementKey on the Citations tab) ----------

@pytest.mark.parametrize("body", [
    "Give 2 puffs of the inhaler [SOURCE NEEDED] when breathing is hard [SOURCE NEEDED].",
    "See http://example.org/a and again http://example.org/a for details.",
    "Cited [1].\n\n## References\n\n1. Smith J, Brown K. Title. J Nurs. 2019;1:1-2.\n2. see the web\n2. see the web",
    "Hand hygiene reduces infections on the ward.\n\nHand hygiene reduces infections on the ward.",
])
def test_identical_citation_problems_are_reported_once(body):
    found = qcit.problems([one(body)], clinical=True)
    assert found and len({p.key for p in found}) == len(found)
