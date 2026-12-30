"""Progress through the guided "Research a niche" path, saved per niche.

The eight steps follow how a careful researcher works: choose why you are researching, pick the store and
category, bring in a best-seller list, check what was read, sort competitors, fill in missing ranks and
prices, look at the analysis, then save or export the report. Progress is kept in the settings table, so
leaving the page (or closing the app) and coming back starts where the owner stopped.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import Competitor, UserSetting
from kdp_autopilot.services.research import get_niche, list_competitors

STEPS: tuple[str, ...] = (
    "Objective",
    "Store and category",
    "Import books",
    "Review books",
    "Sort competitors",
    "Add ranks and prices",
    "Analysis",
    "Save or export",
)

STEP_HELP: tuple[str, ...] = (
    "Say why you are researching. It changes nothing in the score; it is kept with your notes.",
    "Pick the Amazon store and the category the best-seller list comes from, and describe the book you plan.",
    "Paste a Best Sellers page you copied, import a CSV file, or type books in by hand. Nothing is fetched "
    "from Amazon.",
    "Check every book the app read. Remove anything that is not a book or was read wrongly.",
    "The app sorts books into direct, related, indirect and unrelated competitors. Correct any it got wrong.",
    "Type in the Best Sellers Rank or price for books where the list did not show one. Copy them from each "
    "book's own Amazon page.",
    "Score the niche to get one plain verdict. With too little information it says No verdict yet and what to add, "
    "never a guess.",
    "Download the research report as Markdown, CSV, JSON or PDF. Everything is already saved in the app.",
)

OBJECTIVES: dict[str, str] = {
    "new": "Find out whether a new book idea is worth making",
    "compare": "Compare this niche with others I am considering",
    "check": "Check a niche I already publish in",
    "watch": "Watch how a best-seller list changes over time",
}

_KEY = "research_flow:{}"


@dataclass
class FlowState:
    niche_id: int
    objective: str | None = None
    step: int = 0  # index into STEPS
    done: set[int] = field(default_factory=set)

    @property
    def complete(self) -> bool:
        return len(self.done) == len(STEPS)

    @property
    def progress(self) -> float:
        return len(self.done) / len(STEPS)

    def to_json(self) -> str:
        return json.dumps({"objective": self.objective, "step": self.step, "done": sorted(self.done)})


def load_flow(session: Session, niche_id: int) -> FlowState:
    row = session.scalar(select(UserSetting).where(UserSetting.key == _KEY.format(niche_id)))
    if row is None:
        return FlowState(niche_id)
    try:
        data = json.loads(row.value)
        step = min(max(int(data.get("step", 0)), 0), len(STEPS) - 1)
        done = {int(i) for i in data.get("done", []) if 0 <= int(i) < len(STEPS)}
        objective = data.get("objective") if data.get("objective") in OBJECTIVES else None
    except (ValueError, TypeError, AttributeError):
        return FlowState(niche_id)  # a damaged value starts the path again rather than breaking the page
    return FlowState(niche_id, objective, step, done)


def save_flow(session: Session, state: FlowState) -> None:
    get_niche(session, state.niche_id)
    key = _KEY.format(state.niche_id)
    row = session.scalar(select(UserSetting).where(UserSetting.key == key))
    if row is None:
        session.add(UserSetting(key=key, value=state.to_json()))
    else:
        row.value = state.to_json()
    session.flush()


def finish_step(session: Session, state: FlowState, step: int, *, advance: bool = True) -> FlowState:
    """Mark a step done and, by default, move to the next one."""
    state.done.add(step)
    if advance and step + 1 < len(STEPS):
        state.step = step + 1
    save_flow(session, state)
    return state


def go_to(session: Session, state: FlowState, step: int) -> FlowState:
    state.step = min(max(step, 0), len(STEPS) - 1)
    save_flow(session, state)
    return state


def reset_flow(session: Session, niche_id: int) -> None:
    row = session.scalar(select(UserSetting).where(UserSetting.key == _KEY.format(niche_id)))
    if row is not None:
        session.delete(row)
        session.flush()


@dataclass(frozen=True)
class BookCheck:
    competitor_id: int
    title: str
    problems: tuple[str, ...]


def review_books(session: Session, niche_id: int) -> list[BookCheck]:
    """What each saved book is missing, for the review step. Nothing is guessed or filled in here."""
    checks = []
    for c in sorted(list_competitors(session, niche_id), key=_list_order):
        problems = []
        if c.book_format is None:
            problems.append("format unknown")
        if c.price_cents is None:
            problems.append("no price")
        if c.review_count is None:
            problems.append("no number of ratings")
        if c.best_sellers_rank is None:
            problems.append("no Best Sellers Rank")
        if len(c.title) < 4:
            problems.append("title looks too short")
        checks.append(BookCheck(c.id, c.title, tuple(problems)))
    return checks


def missing_market(session: Session, niche_id: int) -> list[Competitor]:
    """Competing books (not indirect or unrelated) with no rank or no price, in list order."""
    from kdp_autopilot.domain.enums import Relevance

    rows = [c for c in list_competitors(session, niche_id)
            if c.relevance not in (Relevance.INDIRECT, Relevance.UNRELATED)
            and (c.best_sellers_rank is None or c.price_cents is None)]
    return sorted(rows, key=_list_order)


def _list_order(c: Competitor) -> tuple:
    return (c.list_position is None, c.list_position or 0, c.id)
