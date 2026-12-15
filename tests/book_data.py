"""Synthetic Book Factory answers and a scored niche. Every title and name here is made up."""

from __future__ import annotations

import json

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import ScoreFactor
from kdp_autopilot.research.schemas import CompetitorInput, EvidenceInput
from kdp_autopilot.services import opportunities, research
from tests.factories import fake_asin

COMPETITOR_TITLES = ["Garden Pond Basics for Beginners", "The Complete Backyard Pond Handbook"]
COMPETITOR_AUTHOR = "Imaginary Writer"


def seed_scored_niche(factory, name="Synthetic pond keeping", *, notes=True) -> int:
    with session_scope(factory) as s:
        niche_id = research.create_niche(s, name, "Small garden ponds for first-time owners").id
        for i in range(6):
            title = COMPETITOR_TITLES[i] if i < len(COMPETITOR_TITLES) else f"Synthetic Competitor {i}"
            research.save_competitor(s, niche_id, CompetitorInput(
                title=title, author=COMPETITOR_AUTHOR if i == 0 else None, asin=fake_asin(500 + i),
                price_usd="14.99", rating=4.2, review_count=90, best_sellers_rank=22_000, book_format="paperback"))
        if notes:
            for f in (ScoreFactor.CONTENT_GAPS, ScoreFactor.PRODUCTION_FEASIBILITY, ScoreFactor.LONG_TERM_RELEVANCE):
                research.add_evidence(s, niche_id, EvidenceInput(
                    factor=f, rating=4, note="Readers ask about winter care and pumps"))
        opportunities.run_scoring(s, niche_id)
    return niche_id


def concepts_json(titles=None, **override) -> str:
    titles = titles or [f"Synthetic Pond Plan {i}" for i in range(1, 6)]
    items = [{
        "working_title": t,
        "premise": "A step-by-step plan for building and caring for a small wildlife pond in one season.",
        "target_reader": "First-time pond owners with a small yard",
        "angle": "Focuses on low-cost, low-maintenance choices and seasonal checklists.",
        "book_type": "NONFICTION_GUIDE",
        "estimated_pages": 140,
        **override,
    } for t in titles]
    return "```json\n" + json.dumps({"concepts": items}) + "\n```"


def titles_json(titles=None) -> str:
    titles = titles or ["Pond in a Season", "Quiet Water at Home", "The Weekend Pond Plan"]
    return json.dumps({"candidates": [{"title": t, "subtitle": "A Practical Guide for First-Time Pond Owners",
                                       "rationale": "Clear benefit"} for t in titles]})


def reader_json() -> str:
    return json.dumps({
        "target_reader": "Homeowners with a small yard who want a wildlife pond but have never built one",
        "reader_needs": ["Pick a safe spot", "Keep water clear without chemicals"],
        "learning_outcomes": ["Plan a pond layout", "Choose a liner", "Keep the pond healthy through winter"],
        "reading_level": "general adult", "age_range": None, "tone": "warm and practical",
    })


def outline_json(n=3) -> str:
    return json.dumps({"chapters": [{
        "title": f"Stage {i}: {'Planning Layout Liner Winter Wildlife'.split()[i - 1]}",
        "summary": "What the reader decides and does at this stage of the project.",
        "key_points": [f"{'planning layout liner winter wildlife'.split()[i - 1]} choices", "safety"],
    } for i in range(1, n + 1)]})


def briefs_json(n=3, target=200) -> str:
    return json.dumps({"briefs": [{
        "chapter_number": i,
        "purpose": "Explain this stage clearly with a worked example.",
        "points_to_cover": [f"{'planning layout liner winter wildlife'.split()[i - 1]} choices", "safety checks"],
        "activities": ["A short checklist"],
        "target_words": target,
    } for i in range(1, n + 1)]})


def chapter_text(title: str, words: int = 200, keyword: str = "planning") -> str:
    sentence = f"This section covers {keyword} choices and simple safety checks for a small garden pond."
    body_words = sentence.split()
    paragraphs, count, i = [], 0, 0
    while count < words:
        para = f"Paragraph {i} explains another detail. " + sentence
        paragraphs.append(para)
        count += len(para.split())
        i += 1
    return f"# {title}\n\n" + "\n\n".join(paragraphs) + "\n"
