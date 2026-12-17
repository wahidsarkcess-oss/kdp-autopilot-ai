"""Competitor history between research sessions (pure functions, no database).

A research session is one import (a pasted list, a CSV file, a public source) or, for books typed in by hand,
one calendar day. Each book's latest observation inside a session stands for that session. Comparing two
sessions shows what changed per book, and which books are new or dropped off. Nothing here estimates sales.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from kdp_autopilot.domain.enums import BsrStore, Relevance
from kdp_autopilot.research.marketplaces import format_money

SOURCE_WORDS = {
    "PASTE": "pasted list", "CSV_IMPORT": "CSV import", "MANUAL": "typed in", "MANUAL_ENTRY": "typed in",
    "USER_PROVIDED_URL": "book link", "PUBLIC_SOURCE": "public source", "AUTHORIZED_PROVIDER": "data provider",
}


@dataclass(frozen=True)
class Observation:
    competitor_id: int
    title: str
    session_key: str  # "source:12" or "day:2026-12-16"
    session_kind: str  # source type value, or "MANUAL"
    captured_at: datetime
    snapshot_id: int = 0
    relevance: Relevance | None = None
    best_sellers_rank: int | None = None
    bsr_store: BsrStore | None = None
    price_cents: int | None = None
    currency: str = "USD"
    rating: float | None = None
    review_count: int | None = None
    list_position: int | None = None


@dataclass(frozen=True)
class SessionInfo:
    key: str
    started_at: datetime
    kind: str
    book_count: int

    @property
    def label(self) -> str:
        word = SOURCE_WORDS.get(self.kind, self.kind.replace("_", " ").lower())
        return f"{self.started_at:%Y-%m-%d %H:%M} · {word} · {self.book_count} book{'s' if self.book_count != 1 else ''}"


@dataclass
class BookChange:
    competitor_id: int
    title: str
    relevance: Relevance | None
    before: Observation
    after: Observation
    notes: list[str] = field(default_factory=list)

    def delta(self, attr: str) -> float | None:
        a, b = getattr(self.before, attr), getattr(self.after, attr)
        if a is None or b is None:
            return None
        if attr == "best_sellers_rank" and self.before.bsr_store != self.after.bsr_store:
            return None  # ranks from different stores cannot be compared
        return round(b - a, 2)

    @property
    def changed(self) -> bool:
        return any(self.delta(a) for a in ("best_sellers_rank", "price_cents", "rating", "review_count",
                                           "list_position"))


@dataclass
class Comparison:
    before: SessionInfo
    after: SessionInfo
    changes: list[BookChange]
    new_books: list[Observation]
    dropped_books: list[Observation]

    @property
    def days(self) -> int:
        return max(0, (self.after.started_at - self.before.started_at).days)


def session_key(source_id: int | None, captured_at: datetime) -> str:
    return f"source:{source_id}" if source_id is not None else f"day:{captured_at:%Y-%m-%d}"


def _latest_per_book(observations: Sequence[Observation]) -> dict[int, Observation]:
    latest: dict[int, Observation] = {}
    for o in sorted(observations, key=lambda o: (o.captured_at, o.snapshot_id)):
        latest[o.competitor_id] = o
    return latest


def sessions(observations: Sequence[Observation]) -> list[SessionInfo]:
    """Every session, oldest first."""
    grouped: dict[str, list[Observation]] = {}
    for o in observations:
        grouped.setdefault(o.session_key, []).append(o)
    infos = [SessionInfo(key, min(o.captured_at for o in obs), obs[0].session_kind,
                         len({o.competitor_id for o in obs})) for key, obs in grouped.items()]
    return sorted(infos, key=lambda s: (s.started_at, s.key))


def compare(observations: Sequence[Observation], before_key: str, after_key: str) -> Comparison:
    """What changed between two sessions. A book seen in only one of them is new or dropped."""
    by_key = {s.key: s for s in sessions(observations)}
    if before_key not in by_key or after_key not in by_key:
        raise KeyError("Unknown research session")
    before = _latest_per_book([o for o in observations if o.session_key == before_key])
    after = _latest_per_book([o for o in observations if o.session_key == after_key])
    changes = []
    for cid in sorted(set(before) & set(after), key=lambda c: (after[c].list_position or 10**9, after[c].title)):
        change = BookChange(cid, after[cid].title, after[cid].relevance, before[cid], after[cid])
        if before[cid].bsr_store != after[cid].bsr_store and before[cid].best_sellers_rank and after[cid].best_sellers_rank:
            change.notes.append("Ranks are from different Amazon stores, so they are not compared")
        if before[cid].currency != after[cid].currency:
            change.notes.append("Prices are in different currencies, so they are not compared")
        changes.append(change)
    new = sorted((after[c] for c in set(after) - set(before)), key=lambda o: (o.list_position or 10**9, o.title))
    dropped = sorted((before[c] for c in set(before) - set(after)), key=lambda o: (o.list_position or 10**9, o.title))
    return Comparison(by_key[before_key], by_key[after_key], changes, new, dropped)


def trend(observations: Sequence[Observation], attr: str, competitor_ids: Sequence[int] | None = None
          ) -> list[dict]:
    """One row per book per session for a line chart: session time, book title and the value (None left out)."""
    rows = []
    wanted = set(competitor_ids) if competitor_ids is not None else None
    for info in sessions(observations):
        latest = _latest_per_book([o for o in observations if o.session_key == info.key])
        for cid, o in latest.items():
            if wanted is not None and cid not in wanted:
                continue
            value = getattr(o, attr)
            if value is not None:
                rows.append({"Session": info.started_at, "Book": o.title, "Value": value})
    return rows


def summary_lines(comparison: Comparison, limit: int = 10) -> list[str]:
    """Plain sentences about what changed between two sessions, for reports. Only supplied values are used."""
    lines = [f"Compared {comparison.before.label} with {comparison.after.label} ({comparison.days} days apart)."]
    if comparison.new_books:
        lines.append(f"New on the list ({len(comparison.new_books)}): "
                     + "; ".join(o.title for o in comparison.new_books[:limit]))
    if comparison.dropped_books:
        lines.append(f"Dropped off the list ({len(comparison.dropped_books)}): "
                     + "; ".join(o.title for o in comparison.dropped_books[:limit]))
    shown = 0
    for change in comparison.changes:
        parts = []
        rank = change.delta("best_sellers_rank")
        if rank:
            parts.append(f"rank {change.before.best_sellers_rank:,} to {change.after.best_sellers_rank:,}")
        if change.before.currency == change.after.currency:
            price = change.delta("price_cents")
            if price:
                parts.append(f"price {format_money(change.before.price_cents, change.before.currency)} to "
                             f"{format_money(change.after.price_cents, change.after.currency)}")
        reviews = change.delta("review_count")
        if reviews:
            parts.append(f"ratings {change.before.review_count:,} to {change.after.review_count:,}")
        position = change.delta("list_position")
        if position:
            parts.append(f"list position {change.before.list_position} to {change.after.list_position}")
        if parts:
            if shown < limit:
                lines.append(f"{change.title}: " + ", ".join(parts))
            shown += 1
    if shown > limit:
        lines.append(f"{shown - limit} more book(s) changed; see the Research Dashboard's History tab.")
    if shown == 0 and not comparison.new_books and not comparison.dropped_books:
        lines.append("No changes in the values that were supplied.")
    return lines
