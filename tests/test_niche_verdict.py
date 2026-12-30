"""The plain verdict on a niche: what it says, what it asks for, and typing it in on the spot (made-up books)."""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import Competitor, NicheEvidence, OpportunityScore
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BookFormat, BsrStore, Recommendation, Relevance, ScoreFactor
from kdp_autopilot.research import verdict as plain
from kdp_autopilot.research.schemas import CompetitorInput, EvidenceInput, ScoringWeights
from kdp_autopilot.research.scoring import CompetitorObservation, EvidenceItem, score_opportunity
from kdp_autopilot.services import niche_verdict, opportunities, research
from kdp_autopilot.services import research_flow as flow
from kdp_autopilot.services.bootstrap import bootstrap

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
SCANNER = ("from kdp_autopilot.services.bootstrap import bootstrap\nfrom kdp_autopilot.ui import research_pages\n"
           "research_pages.render_{}(bootstrap())\n")
FLOW = ("from kdp_autopilot.services.bootstrap import bootstrap\nfrom kdp_autopilot.ui import research_flow_page\n"
        "research_flow_page.render_research_flow(bootstrap())\n")


def pasted(low: int = 3_500, high: int = 60_000, books: int = 50) -> str:
    """A made-up best-seller list in the shape Amazon's page copies to."""
    r = random.Random(7)
    lines = ["Best Sellers in Self-Help", "Top 100 Paid"]
    for i in range(1, books + 1):
        lines += [f"#{i}", f"Synthetic Calm Habits Volume {i}", f"Alex Example{i}", "4.7 out of 5 stars",
                  f"{r.randint(low, high):,}", "Kindle Edition" if i % 6 == 0 else "Paperback", "$11.99"]
    return "\n".join(lines)


def book(i: int, **over) -> CompetitorObservation:
    values = dict(title=f"Synthetic {i}", captured_at=NOW, book_format=BookFormat.PAPERBACK, price_cents=1499,
                  rating=4.6, review_count=90, best_sellers_rank=8_000, bsr_store=BsrStore.BOOKS, list_position=i)
    return CompetitorObservation(**{**values, **over})


def note(factor=ScoreFactor.CONTENT_GAPS, rating=5) -> EvidenceItem:
    return EvidenceItem(factor, rating, "Synthetic note", NOW)


def verdict_for(books, notes=(), weights=None, now=NOW) -> plain.Verdict:
    return plain.explain(score_opportunity(books, notes, weights, now=now), books)


# --- the words -------------------------------------------------------------------------------------------------

def test_a_pasted_list_alone_has_no_verdict_and_says_the_two_things_missing():
    books = [book(i, review_count=6_000 + i, best_sellers_rank=None, bsr_store=None) for i in range(1, 51)]
    v = verdict_for(books)
    assert v.kind == plain.WAIT and v.headline == "No verdict yet" and v.summary.startswith("Two things are missing.")
    assert [s.kind for s in v.needed] == [plain.RANKS, plain.NOTE]
    assert v.ranks_needed == 3 and v.rank_store == BsrStore.BOOKS and v.needed[1].factor == ScoreFactor.CONTENT_GAPS
    assert v.signals[0].state == plain.BAD and "6,026 ratings" in v.signals[0].text
    assert any(i.kind == plain.SMALLER for i in v.ideas)  # a hard list is told before the typing


@pytest.mark.parametrize("notes", [[], [note()], [note(ScoreFactor.LONG_TERM_RELEVANCE)]])
@pytest.mark.parametrize("ranked", [0, 1, 2, 3])
def test_doing_what_is_asked_always_gives_a_verdict(ranked, notes):
    books = [book(i, best_sellers_rank=9_000 if i <= ranked else None,
                  bsr_store=BsrStore.BOOKS if i <= ranked else None) for i in range(1, 11)]
    v = verdict_for(books, notes)
    if v.kind != plain.WAIT:
        assert not v.needed
        return
    assert v.needed
    todo = {s.factor for s in v.needed if s.kind == plain.NOTE}
    fixed = [book(i, best_sellers_rank=9_000 if i <= ranked + v.ranks_needed else None,
                  bsr_store=BsrStore.BOOKS if i <= ranked + v.ranks_needed else None) for i in range(1, 11)]
    assert verdict_for(fixed, [*notes, *(note(f) for f in todo)]).kind != plain.WAIT


def test_what_is_asked_follows_the_owners_own_weights():
    weights = ScoringWeights(weights={
        ScoreFactor.READER_DEMAND: 20, ScoreFactor.COMPETITION: 10, ScoreFactor.CONTENT_GAPS: 0,
        ScoreFactor.PRICING: 0, ScoreFactor.EVIDENCE_QUALITY: 0, ScoreFactor.PRODUCTION_FEASIBILITY: 30,
        ScoreFactor.LONG_TERM_RELEVANCE: 40})
    v = verdict_for([book(i) for i in range(1, 11)], weights=weights)
    assert [s.factor for s in v.needed] == [ScoreFactor.LONG_TERM_RELEVANCE]


def test_a_list_without_ratings_is_asked_for_again():
    v = verdict_for([book(i, review_count=None) for i in range(1, 11)])
    assert plain.RATINGS in [s.kind for s in v.needed]
    assert v.signals[0].state == plain.UNKNOWN


def test_too_few_books_and_no_books():
    assert verdict_for([book(1)]).needed[0].title == "Add 2 more books"
    empty = verdict_for([])
    assert empty.needed[0].title == "Add 3 more books" and not empty.signals and "no books" in empty.summary
    sorted_away = [book(1, relevance=Relevance.DIRECT), *(book(i, relevance=Relevance.UNRELATED) for i in range(2, 9))]
    first = verdict_for(sorted_away).needed[0]
    assert first.title == "Add 2 more books like the one you plan" and "Only 1 of the 8" in first.how


def test_yes_maybe_and_no():
    yes = verdict_for([book(i) for i in range(1, 11)], [note()])
    assert yes.kind == plain.YES and "70 or more is a yes" in yes.summary and yes.ideas[0].kind == plain.MAKE
    hard = verdict_for([book(i, review_count=20_000, best_sellers_rank=1_000) for i in range(1, 11)], [note()])
    assert hard.kind == plain.YES and [i.kind for i in hard.ideas][:2] == [plain.MAKE, plain.SMALLER]  # says so too
    middling = [book(i, review_count=2_000, best_sellers_rank=60_000, price_cents=1099) for i in range(1, 11)]
    maybe = verdict_for(middling, [note(rating=3)])
    assert maybe.kind == plain.MAYBE and "under 50 is a no" in maybe.summary
    poor = [book(i, review_count=20_000, best_sellers_rank=900_000, price_cents=599) for i in range(1, 11)]
    no = verdict_for(poor, [note(rating=1)])
    assert no.kind == plain.NO and no.ideas[0].kind == plain.SMALLER
    assert [s.state for s in no.signals] == [plain.BAD] * 4


def test_a_high_score_on_old_numbers_is_not_a_plain_yes():
    v = verdict_for([book(i) for i in range(1, 11)], [note()], now=NOW + timedelta(days=120))
    assert v.kind == plain.MAYBE and "too old" in v.summary
    assert any(i.kind == plain.FRESHEN for i in v.ideas)


def test_the_verdict_never_differs_from_the_engines_recommendation():
    assert {plain.kind_of(r) for r in Recommendation} == {plain.YES, plain.MAYBE, plain.NO, plain.WAIT}
    assert plain.short(None) == "Not scored yet"


def test_prices_in_another_currency_are_shown_but_not_judged():
    v = verdict_for([book(i, currency="GBP") for i in range(1, 11)])
    price = next(s for s in v.signals if s.name.startswith("Prices"))
    assert price.state == plain.UNKNOWN and "£14.99" in price.text and "US dollars" in price.text


# --- the saved niche -------------------------------------------------------------------------------------------

def _save(s, niche_id, count=12, **over):
    for i in range(1, count + 1):
        research.save_competitor(s, niche_id, CompetitorInput(**{**dict(
            title=f"Synthetic book {i}", author="Alex Example", price_usd="14.99", rating=4.6, review_count=90,
            book_format="paperback", list_position=i), **over}))


def test_offered_books_are_spread_over_the_list_and_only_from_one_store(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic niche").id
        _save(s, nid)
        research.save_competitor(s, nid, CompetitorInput(title="Synthetic ebook", book_format="kindle", list_position=13))
        offered = niche_verdict.rank_books(s, nid, BsrStore.BOOKS, 4)
        assert [b.list_position for b in offered] == [2, 5, 8, 11]
        assert all(b.url.startswith("https://www.amazon.com/s?k=Synthetic+book+") and not b.is_page for b in offered)
        assert [b.title for b in niche_verdict.rank_books(s, nid, BsrStore.KINDLE_STORE, 4)] == ["Synthetic ebook"]


def test_a_title_cannot_change_the_amazon_address(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic niche", marketplace="amazon.co.uk").id
        research.save_competitor(s, nid, CompetitorInput(
            marketplace="amazon.co.uk", title="Cats & Dogs? #1 @evil.example/../x", book_format="paperback"))
        [offered] = niche_verdict.rank_books(s, nid, BsrStore.BOOKS, 4)
    assert offered.url == "https://www.amazon.co.uk/s?k=Cats+%26+Dogs%3F+%231+%40evil.example%2F..%2Fx"


def test_a_change_after_scoring_is_noticed_and_reading_saves_nothing(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic niche").id
        _save(s, nid)
        _, result = opportunities.run_scoring(s, nid)
        stored = opportunities.load_result(opportunities.latest_score(s, nid))
        assert not niche_verdict.view(s, nid, stored).outdated
        research.add_evidence(s, nid, EvidenceInput(factor=ScoreFactor.CONTENT_GAPS, rating=4, note="Synthetic note here"))
        assert niche_verdict.view(s, nid, stored).outdated
        assert s.query(OpportunityScore).count() == 1


# --- the pages -------------------------------------------------------------------------------------------------

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    yield ctx
    ctx.engine.dispose()


def html(at) -> str:
    return " ".join(str(e.value) for e in at.get("html"))


def button(at, start):
    return next(b for b in at.button if b.label.startswith(start))


def paste_and_save(text) -> AppTest:
    at = AppTest.from_string(SCANNER.format("market_scanner"), default_timeout=60).run()
    next(t for t in at.text_area if t.label == "Paste the list here").input(text).run()
    next(b for b in at.button if b.label.endswith("books and score the niche")).click().run()
    assert not at.exception, at.exception
    return at


@pytest.mark.parametrize("other_niche", [False, True])
def test_paste_fifty_then_add_what_is_missing_on_the_same_page(env, other_niche):
    if other_niche:  # the page then opens on another niche than the one the list is saved in
        with session_scope(env.session_factory) as s:
            research.create_niche(s, "A first niche")
        at = AppTest.from_string(SCANNER.format("market_scanner"), default_timeout=60).run()
        next(t for t in at.text_area if t.label == "Paste the list here").input(pasted()).run()
        next(r for r in at.radio if r.label == "Save into").set_value("new").run()
        next(b for b in at.button if b.label.endswith("books and score the niche")).click().run()
    else:
        at = paste_and_save(pasted())
    assert "No verdict yet" in html(at) and "Competition: hard" in html(at)
    top = [m.label for m in at.metric]
    assert "Competition difficulty (100 is the hardest)" in top
    assert not any("INSUFFICIENT_DATA" in str(m.value) for m in at.metric)
    ranks = [n for n in at.number_input if n.key and n.key.startswith("verdict_rank_")]
    assert len(ranks) == 4

    # nothing typed, then half an answer: nothing is saved
    button(at, "Save and check again").click().run()
    assert any("at least one rank" in w.value for w in at.warning)
    next(t for t in at.text_area if (t.key or "").startswith("verdict_note_")).input("People want bigger print")
    button(at, "Save and check again").click().run()
    assert any("Pick a rating" in e.value for e in at.error)
    with session_scope(env.session_factory) as s:
        assert s.query(NicheEvidence).count() == 0

    # the ranks first: the page still shows this list, with one thing left
    for field, rank in zip(ranks, (5_000, 20_000, 90_000)):
        at.number_input(key=field.key).set_value(rank)
    next(t for t in at.text_area if (t.key or "").startswith("verdict_note_")).input("")
    button(at, "Save and check again").click().run()
    assert not at.exception, at.exception
    assert "One thing is missing." in html(at) and any("A little more is needed" in x.value for x in at.success)
    with session_scope(env.session_factory) as s:
        saved = s.query(Competitor).filter(Competitor.best_sellers_rank.is_not(None)).all()
        assert sorted(c.best_sellers_rank for c in saved) == [5_000, 20_000, 90_000]
        assert {c.bsr_store for c in saved} == {BsrStore.BOOKS}

    # then the answer: a verdict
    next(t for t in at.text_area if (t.key or "").startswith("verdict_note_")).input("People want bigger print")
    next(r for r in at.radio if r.key and r.key.startswith("verdict_rating_")).set_value(4)
    button(at, "Save and check again").click().run()
    assert not at.exception, at.exception
    assert "Maybe. Look closer" in html(at) and any("Here is your verdict" in x.value for x in at.success)
    assert not [b for b in at.button if b.label == "Save and check again"]
    with session_scope(env.session_factory) as s:
        assert s.query(OpportunityScore).count() == 3 and s.query(Competitor).count() == 50


def test_the_same_verdict_stands_on_opportunities_and_research_a_niche(env):
    paste_and_save(pasted())
    with session_scope(env.session_factory) as s:
        flow.save_flow(s, flow.FlowState(1, "new", 6, {0, 1, 2, 3, 4, 5}))
    pages = [AppTest.from_string(SCANNER.format("opportunities"), default_timeout=60).run()]
    guided = AppTest.from_string(FLOW, default_timeout=60).run()
    pages.append(guided.selectbox(key="flow_niche").select(1).run())
    for at in pages:
        assert not at.exception, at.exception
        assert "No verdict yet" in html(at) and button(at, "Save and check again")
    assert pages[0].dataframe[0].value["Verdict"].tolist() == ["No verdict yet"]


def test_opportunities_offers_to_update_an_outdated_verdict(env):
    paste_and_save(pasted())
    with session_scope(env.session_factory) as s:
        research.add_evidence(s, 1, EvidenceInput(factor=ScoreFactor.CONTENT_GAPS, rating=4, note="Synthetic note here"))
    at = AppTest.from_string(SCANNER.format("opportunities"), default_timeout=60).run()
    assert any("after this verdict was made" in w.value for w in at.warning)
    button(at, "Update the verdict").click().run()
    assert not at.exception, at.exception
    assert "One thing is missing." in html(at)
    assert not any("after this verdict was made" in w.value for w in at.warning)


def test_a_title_is_shown_as_typed(env):
    paste_and_save(pasted().replace("Synthetic Calm Habits", "<b>Bold</b> ![x](http://example.com/x.png)"))
    at = AppTest.from_string(SCANNER.format("opportunities"), default_timeout=60).run()
    labels = [n.label for n in at.number_input if n.key and n.key.startswith("verdict_rank_")]
    assert labels and all("![" not in x.replace("\\!\\[", "") and "\\<b" in x for x in labels)
