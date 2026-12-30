"""No yes while competition is hard: the rule, its words, saved results and every page (made-up books)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import OpportunityScore, Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BookFormat, BsrStore, Confidence, Recommendation, ScoreFactor
from kdp_autopilot.research import verdict as plain
from kdp_autopilot.research.reports import render_markdown
from kdp_autopilot.research.schemas import DEFAULT_WEIGHTS, CompetitorInput, EvidenceInput, ScoringWeights
from kdp_autopilot.research.scoring import (
    HARD_RATINGS,
    HELD_BACK_REASON,
    CompetitorObservation,
    EvidenceItem,
    OpportunityResult,
    score_opportunity,
)
from kdp_autopilot.services import book_factory, dashboard, niche_verdict, opportunities, quick_book, research, studio
from kdp_autopilot.services.bootstrap import bootstrap

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
PAGE = ("from kdp_autopilot.services.bootstrap import bootstrap\nfrom kdp_autopilot.ui import {0}\n"
        "{0}.{1}(bootstrap())\n")


def books(ratings, rank=1_500, price=1499, n=12, **over) -> list[CompetitorObservation]:
    counts = [ratings] * n if isinstance(ratings, int) else ratings
    return [CompetitorObservation(title=f"Synthetic {i}", captured_at=NOW, book_format=BookFormat.PAPERBACK,
                                  price_cents=price, rating=4.6, review_count=c, best_sellers_rank=rank,
                                  bsr_store=BsrStore.BOOKS, **over) for i, c in enumerate(counts)]


def note(factor=ScoreFactor.CONTENT_GAPS, rating=5) -> EvidenceItem:
    return EvidenceItem(factor, rating, "Synthetic note", NOW)


def test_the_line_is_the_one_the_hard_message_uses():
    assert HARD_RATINGS == 1_000
    for ratings, level, rec in ((HARD_RATINGS - 1, "MEDIUM", Recommendation.PURSUE),
                                (HARD_RATINGS, "HIGH", Recommendation.INVESTIGATE_FURTHER)):
        result = score_opportunity(books(ratings), [note()], now=NOW)
        assert (result.competition_level, result.recommendation) == (level, rec) and result.overall_score >= 70


@pytest.mark.parametrize("ratings", [10, 60, 200, 700])
def test_a_smaller_niche_still_gets_its_yes(ratings):
    result = score_opportunity(books(ratings, rank=9_000), [note()], now=NOW)
    assert result.recommendation == Recommendation.PURSUE and not result.held_back
    assert plain.explain(result, books(ratings, rank=9_000)).kind == plain.YES


@pytest.mark.parametrize("ratings", [1_000, 2_300, 5_680, 60_000])
def test_a_crowded_niche_is_held_back_and_says_why(ratings):
    found = books(ratings)
    result = score_opportunity(found, [note()], now=NOW)
    assert result.held_back and HELD_BACK_REASON in result.reasons
    v = plain.explain(result, found)
    assert v.kind == plain.MAYBE and v.headline == "Maybe. Competition is too hard for a yes" and v.hard
    assert "which is enough, but the app gives no yes while competition is hard" in v.summary
    assert "typical book has fewer than 1,000 ratings" in v.summary
    assert f"{ratings:,} ratings" in v.signals[0].text
    assert v.ideas[0].kind == plain.SMALLER and plain.MAKE not in [i.kind for i in v.ideas]
    assert plain.short_result(result) == "Maybe, hard competition"


def test_only_a_yes_is_touched():
    poor = books(20_000, rank=900_000, price=599)
    no = score_opportunity(poor, [note(rating=1)], now=NOW)
    assert no.recommendation == Recommendation.NOT_RECOMMENDED and not no.held_back
    middling = books(2_000, rank=60_000, price=1099)
    maybe = score_opportunity(middling, [note(rating=3)], now=NOW)
    assert not maybe.held_back and HELD_BACK_REASON not in maybe.reasons
    assert plain.short_result(maybe) == "Maybe, look closer"
    assert "70 or more and easier competition" in plain.explain(maybe, middling).summary
    assert plain.short_result(None) == "Not scored yet"


def test_a_few_giants_do_not_make_a_small_niche_hard():
    mixed = books([40_000, 25_000, 12_000, 300, 250, 220, 180, 150, 120, 90, 60, 30], rank=9_000)
    assert score_opportunity(mixed, [note()], now=NOW).recommendation == Recommendation.PURSUE


def test_the_owners_own_competition_note_counts_both_ways():
    knows_better = [note(), note(ScoreFactor.COMPETITION, 5)]
    assert score_opportunity(books(1_500), knows_better, now=NOW).recommendation == Recommendation.PURSUE
    found = books(700)
    result = score_opportunity(found, [note(), note(ScoreFactor.COMPETITION, 1)], now=NOW)
    assert result.held_back
    summary = plain.explain(result, found).summary
    assert "Your own research note" in summary and "1,000" not in summary


def test_an_owner_who_gives_competition_no_weight_has_no_rule():
    weights = {**DEFAULT_WEIGHTS, ScoreFactor.COMPETITION: 0, ScoreFactor.READER_DEMAND: 45}
    result = score_opportunity(books(20_000), [note()], ScoringWeights(weights=weights), now=NOW)
    assert result.recommendation == Recommendation.PURSUE and not result.held_back


def test_old_numbers_and_hard_competition_are_both_said():
    found = books(20_000)
    result = score_opportunity(found, [note()], now=NOW + timedelta(days=120))
    v = plain.explain(result, found)
    assert result.confidence == Confidence.LOW and v.headline == plain.HELD_HEADLINE and "too old" in v.summary


def test_a_hard_list_without_ranks_says_a_maybe_is_the_best_it_can_get():
    waiting = [CompetitorObservation(title=str(i), captured_at=NOW, review_count=5_000) for i in range(10)]
    v = plain.explain(score_opportunity(waiting, [], now=NOW), waiting)
    assert v.kind == plain.WAIT and v.hard and any(i.kind == plain.SMALLER for i in v.ideas)
    easy = [CompetitorObservation(title=str(i), captured_at=NOW, review_count=50) for i in range(10)]
    assert not plain.explain(score_opportunity(easy, [], now=NOW), easy).hard


# --- saved niches -----------------------------------------------------------------------------------------------

def add_niche(s, name, ratings, rank=1_500, price="14.99") -> int:
    nid = research.create_niche(s, name).id
    for i in range(1, 13):
        research.save_competitor(s, nid, CompetitorInput(
            title=f"Synthetic book {i}", author="Alex Example", price_usd=price, rating=4.6, review_count=ratings,
            best_sellers_rank=rank, book_format="paperback", list_position=i))
    research.add_evidence(s, nid, EvidenceInput(factor=ScoreFactor.CONTENT_GAPS, rating=5, note="Synthetic note here"))
    opportunities.run_scoring(s, nid)
    return nid


def make_old_yes(s, nid, *, version="3.0") -> None:
    """Turn the newest score into what an older version saved: a plain yes, whatever the competition."""
    row = opportunities.latest_score(s, nid)
    data = json.loads(row.result_json)
    data["recommendation"] = "PURSUE"
    data["reasons"] = [r for r in data["reasons"] if r != HELD_BACK_REASON]
    data["engine_version"] = version
    if version == "2.0":
        data.pop("competition_level")
    row.recommendation, row.result_json = Recommendation.PURSUE, json.dumps(data)
    s.flush()


@pytest.mark.parametrize("version", ["3.0", "2.0"])
def test_a_yes_saved_earlier_is_read_with_the_rule_and_its_row_stays(session_factory, version):
    with session_scope(session_factory) as s:
        nid = add_niche(s, "Crowded", 4_000)
        make_old_yes(s, nid, version=version)
        row = opportunities.latest_score(s, nid)
        before = (row.overall_score, row.recommendation, row.result_json)
        result = opportunities.load_result(row)
        assert result.recommendation == Recommendation.INVESTIGATE_FURTHER and result.held_back
        assert result.reasons.count(HELD_BACK_REASON) == 1 and result.overall_score == before[0]
        view = niche_verdict.view(s, nid, result)
        assert view.verdict.headline == plain.HELD_HEADLINE and not view.outdated
        assert (row.overall_score, row.recommendation, row.result_json) == before
        assert s.query(OpportunityScore).count() == 1


def test_reading_a_result_twice_changes_nothing():
    result = score_opportunity(books(4_000), [note()], now=NOW)
    again = OpportunityResult.from_dict(json.loads(json.dumps(result.to_dict())))
    assert again.to_dict() == result.to_dict()


@pytest.mark.parametrize("old", [False, True])
def test_every_place_agrees_and_a_yes_comes_first(session_factory, old):
    with session_scope(session_factory) as s:
        crowded, small = add_niche(s, "Crowded", 4_000, rank=1_000), add_niche(s, "Small", 300, rank=60_000, price="9.99")
        if old:
            make_old_yes(s, crowded)
        scores = {n: opportunities.latest_score(s, n).overall_score for n in (crowded, small)}
        assert scores[crowded] > scores[small] >= 70  # the held-back one has the higher score
        held = "Maybe, hard competition"
        assert [(r.name, r.verdict) for r in opportunities.recommend_niches(s)] == [
            ("Small", "Yes, worth a book"), ("Crowded", held)]
        assert [(x.name, x.recommendation) for x in studio.spotlight(s)] == [
            ("Small", "Yes, worth a book"), ("Crowded", held)]
        assert dashboard.research_card(s).best_niche == "Small"
        board = dashboard.niche_dashboard(s, crowded)
        assert (board.recommendation, board.verdict) == ("INVESTIGATE_FURTHER", held)
        choice = next(c for c in book_factory.niche_choices(s) if c.niche_id == crowded)
        assert choice.recommendation == Recommendation.INVESTIGATE_FURTHER and choice.verdict == held
        assert quick_book.topic_status(s, crowded).describe().endswith("Verdict: maybe, hard competition.")
        report = render_markdown(opportunities.build_report_data(s, crowded))
        assert f"- Verdict: {held}" in report and "PURSUE" not in report


def test_a_book_can_still_be_started_and_one_already_started_is_left_alone(session_factory):
    with session_scope(session_factory) as s:
        nid = add_niche(s, "Crowded", 4_000)
        make_old_yes(s, nid)
        first = book_factory.create_project(s, nid)  # no extra tick is asked for
        status, title = first.status, first.working_title
        opportunities.run_scoring(s, nid)
        assert s.get(Project, first.id).status == status and first.working_title == title


# --- the pages --------------------------------------------------------------------------------------------------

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


def test_opportunities_shows_it_held_back_in_the_verdict_the_tables_and_the_history(env):
    with session_scope(env.session_factory) as s:
        make_old_yes(s, add_niche(s, "Crowded", 4_000, rank=1_000))
        add_niche(s, "Small", 300, rank=60_000, price="9.99")
    at = AppTest.from_string(PAGE.format("research_pages", "render_opportunities"), default_timeout=60).run()
    assert not at.exception, at.exception
    assert at.dataframe[0].value["Niche"].tolist() == ["Small", "Crowded"]
    pick = next(b for b in at.selectbox if b.key == "opp_niche")
    pick.select(next(v for v, o in zip((1, 2), pick.options) if o == "Crowded")).run()
    assert not at.exception, at.exception
    assert "Maybe. Competition is too hard for a yes" in html(at) and "Yes, this niche looks" not in html(at)
    shown = [v for d in at.dataframe if "Verdict" in d.value for v in d.value["Verdict"].tolist()]
    assert shown.count("Maybe, hard competition") == 3 and shown.count("Yes, worth a book") == 2
    assert any("Try a smaller category" in m.value for m in at.markdown)


def test_a_hard_pasted_list_says_so_before_any_typing(env):
    lines = ["Best Sellers in Self-Help"]
    for i in range(1, 21):
        lines += [f"#{i}", f"Synthetic Calm Habits Volume {i}", f"Alex Example{i}", "4.7 out of 5 stars",
                  f"{4_000 + i:,}", "Paperback", "$11.99"]
    at = AppTest.from_string(PAGE.format("research_pages", "render_market_scanner"), default_timeout=60).run()
    next(t for t in at.text_area if t.label == "Paste the list here").input("\n".join(lines)).run()
    next(b for b in at.button if b.label.endswith("books and score the niche")).click().run()
    assert not at.exception, at.exception
    assert any("the best it can get is a maybe" in i.value for i in at.info)
