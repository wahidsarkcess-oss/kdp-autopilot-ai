"""v0.39.1: one test for each problem that the review of v0.22 to v0.39 found.

Books, readers, sources, answers and approvals here are test data for made-up books."""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from kdp_autopilot.analytics.ad_automation import SearchTermRow, classify_search_terms
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.listing.rules import DEFAULT_RULES, kindle_70_allowed, kindle_royalty
from kdp_autopilot.services import claim_records as rec
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import gate
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import second_opinion as so
from kdp_autopilot.verify import facts as fc
from kdp_autopilot.verify import model as md
from tests import coloring_flow as cf
from tests import kdp_flow as kf
from tests.gate_flow import confirm
from tests.test_claim_records import MINT, POLO, add, compared, one, shelf, suggest, visit  # noqa: F401  (shelf is a fixture)
from tests.test_coloring_publishing import approve as approve_made
from tests.test_profit_tools import PRICING, page  # noqa: F401  (page is a fixture)
from tests.test_publication_gate import approve as approve_written

MINT_URL = "https://herbs.example.org/mint"
BASIL_URL = "https://herbs.example.org/basil-history"


# --- 3. the Kindle royalty in the price calculator --------------------------------------------------------------------

def test_kdp_pays_70_percent_only_inside_its_price_band():
    low, high = DEFAULT_RULES.kindle_70_min_price, DEFAULT_RULES.kindle_70_max_price
    assert kindle_70_allowed(DEFAULT_RULES, low) and kindle_70_allowed(DEFAULT_RULES, high)
    assert not kindle_70_allowed(DEFAULT_RULES, round(low - 0.01, 2)) and not kindle_70_allowed(DEFAULT_RULES, round(high + 0.01, 2))


def test_the_price_calculator_works_out_35_percent_above_the_band(page):  # noqa: F811
    at = page(PRICING)

    def royalty() -> str:
        return {m.label: m.value for m in at.metric}["Estimated royalty per paid sale"]
    inside = kindle_royalty(DEFAULT_RULES, 4.99, True, 1024 * 1024)
    assert royalty() == f"${inside:.2f}" and not any("35% plan" in w.value for w in at.warning)
    at.number_input(key="pricing_ebook_price").set_value(19.99).run()
    assert not at.exception, at.exception
    assert royalty() == "$7.00"  # 35% of $19.99, not 70%
    assert any("35% plan" in w.value for w in at.warning)


# --- 4. ads advice per search term, over the whole report ----------------------------------------------------------------

def test_a_search_term_is_judged_on_all_the_days_of_the_report():
    rows = [SearchTermRow(date(2026, 11, day), "Test campaign", "cheap coloring book", 90, 3, Decimal("1.50"), 0, Decimal("0"), Decimal("0.50"))
            for day in range(1, 31)]
    rows.append(SearchTermRow(date(2026, 11, 30), "Test campaign", "other term", 40, 1, Decimal("0.40"), 0, Decimal("0"), Decimal("0.50")))
    changes = classify_search_terms(rows)
    assert [(c.term, c.action) for c in changes] == [("cheap coloring book", "NEGATE_EXACT")]  # 90 clicks, no order; each day alone had 3
    assert changes[0].rationale.startswith("90 clicks")
    assert changes[0].estimated_monthly_savings_or_gain == Decimal("45.00")  # $45 spent over the 30 days


def test_the_same_term_in_two_campaigns_is_judged_twice():
    rows = [SearchTermRow(date(2026, 11, day), campaign, "fox coloring", 50, 3, Decimal("1.00"), 0, Decimal("0"), Decimal("0.40"))
            for day in range(1, 5) for campaign in ("Campaign A", "Campaign B")]
    changes = classify_search_terms(rows)
    assert [(c.campaign, c.action) for c in changes] == [("Campaign A", "NEGATE_EXACT"), ("Campaign B", "NEGATE_EXACT")]
    assert all(c.rationale.startswith("12 clicks") for c in changes)


# --- 2. a comparison is a statement to look up -------------------------------------------------------------------------

def test_a_comparison_in_the_text_is_a_statement_to_look_up(shelf):  # noqa: F811
    assert fc._kind("A tomato contains more water than a cucumber.") == fc.CLAIM
    assert fc._kind("Parsley has more vitamin C than an orange.") == fc.CLAIM
    with shelf.copy("herbs") as w:
        add(w, "Parsley has more vitamin C than an orange.")
        assert one(w, "Parsley has more vitamin C").state == fc.NOT_CHECKED


# --- 1. a pasted answer counts for what its prompt held, not for the list of now -------------------------------------

# A paragraph long enough that a chapter which gets it waits for a new reading (a small correction does not: services.verification).
GARDEN = ("Test data. In the early morning the garden is quiet, and the leaves of the plants move a little in the wind that comes over the wall. "
          "The soil is still dark from the rain of the night, and the smell of it fills the small yard. A cat walks along the path, stops "
          "at the pots by the door and goes on. Later the sun reaches the beds, the last drops dry on the leaves, and the day begins.")
RAIN = GARDEN.replace("In the early morning", "On a grey afternoon").replace("the sun reaches", "a cloud covers").replace("A cat walks", "A bird hops")
LATER = ("Test data. Somebody opens the gate, carries a basket to the far bed and kneels there for a long while, pulling the weeds that grew "
         "between the rows since the week before. The basket fills slowly. When it is full, the weeds go on the heap behind the shed, the "
         "tools go back on their hooks, and the gate closes again with the same small sound as every evening of the summer.")


def _chapters(w) -> list[int]:
    with w.scope() as s:
        return [c.id for c in so.bf.get_project(s, w.pid).manuscript.chapters]


def test_a_cold_reading_counts_only_for_the_chapters_it_read_as_they_were(shelf):  # noqa: F811
    with shelf.copy("herbs") as w:
        ids = _chapters(w)
        w.change(1, "\n\n", f"\n\n{GARDEN}\n\n")
        w.change(2, "\n\n", f"\n\n{GARDEN.replace('Test data.', 'Test data, again.')}\n\n")
        with w.scope() as s:
            job = so.reading_request(s, w.pid)
        assert job is not None and set(job.chapter_ids) == {ids[1], ids[2]} and job.code in job.request.prompt
        w.change(2, "Test data, again.", f"{LATER} Test data, again.")  # a chapter changes before the answer comes back
        answer = (f"{job.code}\n=== PROBLEM 1 | chapter 2 | language ===\nFIND: the leaves of the plants move a little\nWHY: Test data.\nFIX: Test data.\n"
                  "=== PROBLEM 2 | chapter 3 | language ===\nFIND: Test data, again.\nWHY: Test data.\nFIX: Test data.\n=== END ===")
        changed: list[str] = []
        with w.scope() as s:
            now = so.reading_request(s, w.pid)  # the chapters that wait when the answer is pasted
            assert so.apply_reading(s, w.pid, now.chapter_ids, answer, changed=changed) == (1, 1)  # what it said of the changed chapter is left out
        assert len(changed) == 1
        with w.scope() as s:
            again = so.reading_request(s, w.pid)
        assert again is not None and again.chapter_ids == (ids[2],)  # the changed chapter still waits for a reading of its new words
        w.change(1, GARDEN, RAIN + " " + LATER)
        with w.scope() as s, pytest.raises(gate.GateError, match="changed after the prompt was made"):
            so.apply_reading(s, w.pid, (), job.code + "\n=== NOTHING FOUND ===")


def test_a_small_correction_after_the_prompt_leaves_the_reading_standing(shelf):  # noqa: F811
    with shelf.copy("herbs") as w:
        ids = _chapters(w)
        w.change(1, "\n\n", f"\n\n{GARDEN}\n\n")
        with w.scope() as s:
            job = so.reading_request(s, w.pid)
        assert job is not None and job.chapter_ids == (ids[1],)
        w.change(1, "the small yard", "the little yard")  # as after a reading, a small correction does not undo it
        changed: list[str] = []
        with w.scope() as s:
            so.apply_reading(s, w.pid, (), job.code + "\n=== NOTHING FOUND ===", changed=changed)
        with w.scope() as s:
            assert changed == [] and so.reading_request(s, w.pid) is None


def test_a_cold_reading_answer_without_its_line_keeps_the_old_way():
    assert so.read_code("=== NOTHING FOUND ===") is None
    assert so.read_code("**=== READING 12:abc123 13:0f0f0f ===**\n=== NOTHING FOUND ===") == [(12, "abc123"), (13, "0f0f0f")]


def _statement(text: str) -> fc.Statement:
    return fc.Statement(text, "Test chapter", fc.CLAIM)


def _list_line(prompt: str) -> str:
    return next(x for x in prompt.splitlines() if x.startswith("=== LIST"))


def test_a_look_up_answer_is_matched_through_its_list_line():
    a, b, c = _statement("Basil needs six hours of sun."), _statement("Mint spreads by runners."), _statement("Sage is a perennial herb.")
    line = _list_line(fc.lookup_prompt("Test book", [a, b, c]))
    answer = f"{line}\n2 | right | Example Herb Society | Mint | {MINT_URL} | none | Mint spreads by runners. |"
    assert [x.statement for x in fc.read_lookup(answer, [b, c])] == [b]  # a was set aside meanwhile: 2 is still b
    assert fc.read_lookup(answer, [a, c]) == []  # b is gone: its line is about nothing that stands now
    assert [x.statement for x in fc.read_lookup(answer.split("\n", 1)[1], [b, c])] == [c]  # no line: the numbers count down the list, as before


def test_a_look_up_answer_reaches_the_statement_it_was_about(shelf):  # noqa: F811
    with shelf.copy("herbs") as w:
        add(w, MINT, POLO)
        with w.scope() as s:
            waiting, request = so.lookup_request(s, w.pid)
        assert [x.text for x in waiting] == [MINT, POLO]
        line = _list_line(request.prompt)
        with w.scope() as s:
            rec.set_aside(s, w.pid, waiting[0].key, "Test data: an invented example of mine.")
        with w.scope() as s:
            now, _ = so.lookup_request(s, w.pid)  # the list when the answer is pasted: POLO alone
            so.apply_lookup(s, w.pid, now, f"{line}\n1 | right | Example Herb Society | Mint | {MINT_URL} | none | Mint lives long. |\n"
                                           f"2 | wrong | Example Herb Society | Basil history | {BASIL_URL} | none | Basil came from Asia. | Basil came from Asia.")
        polo = one(w, "Basil was brought")
        assert [x.url for x in polo.sources] == [BASIL_URL]  # not the mint page, which was about the statement set aside
        with w.scope() as s, pytest.raises(gate.GateError, match="after the prompt was made"):
            so.apply_lookup(s, w.pid, now, f"=== LIST {fc.short_key(waiting[0].key)} ===\n1 | right | Example | Mint | {MINT_URL} | none | x |")


def test_a_look_up_answer_still_counts_for_a_statement_dealt_with_meanwhile(shelf):  # noqa: F811
    with shelf.copy("herbs") as w:
        add(w, POLO)
        with w.scope() as s:
            waiting, request = so.lookup_request(s, w.pid)
        line = _list_line(request.prompt)
        with w.scope() as s:
            confirm(s, w.pid, waiting[0].key)  # a person read a source in the meantime: it no longer waits
        with w.scope() as s:
            so.apply_lookup(s, w.pid, [], f"{line}\n1 | right | Example Herb Society | Basil history | {BASIL_URL} | none | Basil came from Asia. |")
        polo = one(w, "Basil was brought")
        assert polo.state == fc.HUMAN and BASIL_URL in [x.url for x in polo.sources]  # kept as a suggestion; the person's word stands


def test_a_comparison_answer_is_matched_through_its_list_line():
    a = fc.Compare(_statement("Basil needs six hours of sun."), "Example Herb Society", ("Basil needs six hours of sun every day.",), 11)
    b = fc.Compare(_statement("Mint spreads by runners."), "Example Herb Society", ("Mint spreads by runners under the ground.",), 12)
    line = _list_line(fc.compare_prompt("Test book", [a, b]))
    assert line == "=== LIST 11 12 ==="
    answer = f"{line}\n2 | supports | Mint spreads by runners | The page says the same."
    verdicts, made_up = fc.read_compare(answer, [b])  # a was compared in another tab meanwhile
    assert [(v.item.ref, v.verdict) for v in verdicts] == [(12, "SUPPORTS")] and not made_up
    assert fc.read_compare(answer, [a])[0] == []
    verdicts, _ = fc.read_compare("1 | supports | Mint spreads by runners | same", [b])  # no line: as before
    assert [v.item.ref for v in verdicts] == [12]


# --- 5. Quality Control and the record say the same ------------------------------------------------------------------------

def test_a_statement_a_person_verified_stays_verified_when_another_source_does_not_settle_it(shelf):  # noqa: F811
    with shelf.copy("herbs") as w:
        first, second, third = w.check().made.evidence.records[:3]
        other = {"organisation": "Test data: another society", "title": "Another page", "url": "https://other.example.org/page"}
        with w.scope() as s:
            confirm(s, w.pid, first.key, rec.INSUFFICIENT, **other)
            confirm(s, w.pid, second.key, rec.CONTRADICTS, **other)
            rec.reopen(s, w.pid, third.key, "Test data: I want to look at it again.")
        with w.scope() as s:
            states = {r.key: r.state for r in rec.records(s, w.pid)}
            words, verdicts = rec.owner_words(s, w.pid), claims_svc.verdict_map(s, w.pid)
        assert states[first.key] == fc.HUMAN and words[first.key][0] == claims_svc.VERIFIED
        assert verdicts.get(first.key) in (claims_svc.VERIFIED, claims_svc.VERIFIED_TEXT)
        assert states[second.key] == fc.CONTRADICTED and words[second.key][0] == claims_svc.REOPENED and second.key not in verdicts
        assert words[third.key][0] == claims_svc.REOPENED and words[third.key][2] == "Test data: I want to look at it again." and third.key not in verdicts


# --- 9. a correction may keep the old words -----------------------------------------------------------------------------

def test_a_correction_may_keep_the_old_sentence_and_add_to_it(shelf):  # noqa: F811
    with shelf.copy("herbs") as w:
        add(w, MINT)
        r = one(w, "A mint plant")
        more = MINT + " Test data: after three years it needs a bigger pot."
        with w.scope() as s:
            done = rec.correct(s, w.pid, r.key, more, confirmed=True, acknowledge_locked=True, why="Test data: the owner adds a limit.")
        assert done.old_gone and done.new_there and more in w.text(3) and w.text(3).count(MINT) == 1


# --- 10. a new suggestion after a rejected one -------------------------------------------------------------------------

def test_a_new_suggestion_after_a_rejected_one_is_offered(shelf):  # noqa: F811
    with shelf.copy("herbs") as w:
        add(w, POLO)
        suggest(w, verdict="wrong", better="Test data: first suggested words.")
        with w.scope() as s:
            rec.reject(s, w.pid, one(w, "Basil was brought").key, "Test data: not these words.")
        assert one(w, "Basil was brought").better == ""
        visit(w)
        better = "Basil came to Europe from Asia in ancient times."
        compared(w, f"1 | contradicts | Basil came to Europe from tropical Asia in ancient times, long before Marco Polo was born in 1254 | Much earlier. | {better}")
        assert one(w, "Basil was brought").better == better


# --- 7 and 8. an explained weak score -----------------------------------------------------------------------------------

WEAK = md.Problem("weak_score", md.EDITING, md.STEP, "The quality score is 60, under 65", "A book this weak earns bad reviews, and those stay.",
                  "Give the weakest part another editing round.", mark="weak", keeps="why you publish it as it is")


def _weak_issue(r: gate.GateReport) -> gate.Issue:
    return next(i for i in r.issues if i.problem.check == "weak_score")


WORSE = md.Problem("test_worse", md.EDITING, md.BLOCKER, "Test data: something worse", "Test data.", "Test data.", mark="worse")


@pytest.mark.parametrize("critical", [False, True], ids=["something that stops the book", "a critical finding"])
def test_an_explained_weak_score_lets_the_book_be_ready_and_keeps_its_explanation(shelf, monkeypatch, critical):  # noqa: F811
    worse, report = [], gate.el.report
    # a score under the line, as test data; a critical finding makes the score say nothing, though it is still low
    monkeypatch.setattr(gate, "_weak", lambda made, under_worse=False: None if critical and worse and not under_worse else WEAK)
    monkeypatch.setattr(gate.el, "report", lambda *a, **k: replace(made := report(*a, **k), problems=(*made.problems, *worse)))
    with shelf.copy("herbs") as w:
        r = w.check()
        assert r.status == md.NEEDS_ATTENTION and _weak_issue(r).status == gate.OPEN
        with w.scope() as s:
            gate.accept(s, w.pid, _weak_issue(r).key, "Test data: a short gift book for my own family, on purpose.", confirmed=True)
        r = w.check()
        ready = r.status
        assert ready in (md.AWAITING_APPROVAL, md.TECHNICALLY_READY)
        worse.append(WORSE)  # something worse comes up
        r = w.check()
        assert r.status == md.BLOCKED
        assert _weak_issue(r).status == gate.ACCEPTED and _weak_issue(r).reason.startswith("Test data")
        worse.clear()  # and is dealt with
        r = w.check()
        assert r.status == ready and _weak_issue(r).status == gate.ACCEPTED and _weak_issue(r).reason.startswith("Test data")


# --- 11. a new engine of the publication check cancels no approval ----------------------------------------------------

def test_the_stamp_of_an_approval_is_compared_without_the_engine_number():
    then = {"engine": 2, "text": "abc", "files": {"pdf": "1"}, "explained": [], "against": []}
    assert gate.fits(then, {**then, "engine": 3}) == then
    assert gate.fits(then, {**then, "engine": 3, "pages": ["new"]}) == then  # something only a newer engine writes down
    assert gate.fits(then, {**then, "engine": 3, "text": "xyz"}) != then  # a new text still counts


def test_raising_the_engine_keeps_the_approvals(shelf, monkeypatch):  # noqa: F811
    with shelf.copy("herbs") as w:
        approval_id = approve_written(w, kf.owner_token(w.factory))
        monkeypatch.setattr(gate, "ENGINE", gate.ENGINE + 1)
        with w.scope() as s:
            approval = s.get(pub.PublicationApproval, approval_id)
            assert pub.approval_problems(s, approval, w.root) == []


# --- 6. made books: an update of the listing rules ------------------------------------------------------------------------

@pytest.fixture
def approved_made(session_factory, tmp_path):
    root = tmp_path / "files"
    book = cf.ready_book(session_factory, root)
    approve_made(session_factory, root, book["book"], kf.owner_token(session_factory))
    return session_factory, root, book["book"]


def _new_rules(factory, **change) -> None:
    """The rules of now differ from those the listing was saved under: an update of the app, or the owner's own edit."""
    with session_scope(factory) as s:
        lst.save_rules(s, DEFAULT_RULES.model_copy(update=change).model_dump_json())


def test_new_rules_that_the_listing_still_meets_keep_the_approval(approved_made):
    factory, root, book_id = approved_made
    _new_rules(factory, profile_note="Test data: the rules of a newer version of the app.")
    with session_scope(factory) as s:
        result = cp.sync(s, book_id, root)
        assert result.approval is not None and not result.invalidated_now
        assert cp.outdated_reasons(s, cp.latest_listing(s, book_id)) == []


def test_new_rules_that_the_listing_fails_cancel_the_approval_and_say_why(approved_made):
    factory, root, book_id = approved_made
    with session_scope(factory) as s:
        price = cp.listing_data(cp.latest_listing(s, book_id)).paperback_price
    assert price
    _new_rules(factory, paperback_max_price=round(price - 1, 2))
    with session_scope(factory) as s:
        result = cp.sync(s, book_id, root)
    assert result.approval is None
    assert any("no longer passes these checks" in p and "Save the listing again" in p for p in result.invalidated_now), result.invalidated_now
