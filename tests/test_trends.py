"""Opportunity trend between the owner's scoring runs: improving, declining, steady or insufficient data."""

from __future__ import annotations

import json
from datetime import timedelta

from kdp_autopilot.db.models import OpportunityScore
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import Confidence
from kdp_autopilot.services import opportunities as opp
from kdp_autopilot.services import trends
from tests.book_data import seed_scored_niche
from tests.test_research_ui import env, page  # noqa: F401  (env is a fixture)


def rescore(factory, niche_id, score, *, days=7, factor_shift=0.0, engine=None, weight_shift=0,
            confidence=None, competitors=None) -> None:
    """Store another score built from the latest one, with chosen changes (synthetic, for the comparison only)."""
    with session_scope(factory) as s:
        last = opp.latest_score(s, niche_id)
        data = json.loads(last.result_json)
        data["overall_score"] = score
        if engine:
            data["engine_version"] = engine
        if confidence:
            data["confidence"] = confidence.value
        if competitors is not None:
            data["competitor_count"] = competitors
        for f in data["factors"]:
            if f["score"] is not None:
                f["score"] = max(0.0, min(100.0, f["score"] + factor_shift))
                f["weight"] += weight_shift
                break
        s.add(OpportunityScore(
            niche_id=niche_id, scored_at=opp._aware(last.scored_at) + timedelta(days=days), status=last.status,
            overall_score=score, confidence=confidence or last.confidence, recommendation=last.recommendation,
            freshness=last.freshness, newest_evidence_at=last.newest_evidence_at,
            oldest_evidence_at=last.oldest_evidence_at, weight_coverage=last.weight_coverage,
            competitor_count=data["competitor_count"], engine_version=data["engine_version"],
            weights_json=last.weights_json, result_json=json.dumps(data)))


def trend(factory, niche_id) -> trends.Trend:
    with session_scope(factory) as s:
        return trends.opportunity_trend(s, niche_id)


def first_score(factory, niche_id) -> float:
    with session_scope(factory) as s:
        return opp.latest_score(s, niche_id).overall_score


def test_one_score_is_insufficient_data(session_factory):
    niche = seed_scored_niche(session_factory)
    t = trend(session_factory, niche)
    assert t.status == trends.INSUFFICIENT and t.change is None
    assert "Insufficient data" in t.summary and "at least twice" in t.summary


def test_improving_declining_and_steady(session_factory):
    niche = seed_scored_niche(session_factory)
    base = first_score(session_factory, niche)
    rescore(session_factory, niche, base + 12, factor_shift=15)
    t = trend(session_factory, niche)
    assert t.status == trends.IMPROVING and round(t.change) == 12 and t.days_between == 7
    assert t.factor_changes  # the factor that moved is named
    assert "not Amazon sales" in t.notes[-1]
    rescore(session_factory, niche, base + 2)
    assert trend(session_factory, niche).status == trends.DECLINING  # 12 points down from the last run
    rescore(session_factory, niche, base + 4)
    assert trend(session_factory, niche).status == trends.STEADY


def test_scores_from_different_engines_are_not_compared(session_factory):
    niche = seed_scored_niche(session_factory)
    rescore(session_factory, niche, first_score(session_factory, niche) - 20, engine="9.9")
    t = trend(session_factory, niche)
    assert t.status == trends.INSUFFICIENT and "different scoring engines" in t.summary


def test_changed_weights_low_confidence_and_books_are_noted(session_factory):
    niche = seed_scored_niche(session_factory)
    rescore(session_factory, niche, first_score(session_factory, niche) - 8, weight_shift=5,
            confidence=Confidence.LOW, competitors=2)
    t = trend(session_factory, niche)
    assert t.status == trends.DECLINING
    joined = " ".join(t.notes)
    assert "weights changed" in joined and "low confidence" in joined and "6 → 2" in joined


def test_a_run_without_a_score_is_skipped_not_counted_as_zero(session_factory):
    niche = seed_scored_niche(session_factory)
    base = first_score(session_factory, niche)
    rescore(session_factory, niche, None)
    t = trend(session_factory, niche)
    assert t.status == trends.INSUFFICIENT  # a missing score is never read as 0
    rescore(session_factory, niche, base + 6, days=14)
    t = trend(session_factory, niche)
    assert t.status == trends.IMPROVING and round(t.previous) == round(base)


def test_score_history_shows_the_trend(env):  # noqa: F811  (the imported fixture)
    niche = seed_scored_niche(env.session_factory)
    rescore(env.session_factory, niche, first_score(env.session_factory, niche) - 10)
    at = page("opportunities").run()
    assert not at.exception, at.exception
    labels = [e.proto.label for e in at.get("expander")]
    assert any(label.startswith("Score history (2)") and "trend: declining" in label for label in labels)
    assert any("Declining" in m.value for m in at.markdown)
