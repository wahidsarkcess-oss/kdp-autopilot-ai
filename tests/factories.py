"""Synthetic test data for Phase 2. Every title, author and ASIN here is made up."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from kdp_autopilot.domain.enums import BookFormat, ScoreFactor
from kdp_autopilot.research.scoring import CompetitorObservation, EvidenceItem

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def fake_asin(i: int) -> str:
    return f"B0TEST{i:04d}"


def observations(n: int, *, days_old: int = 2, bsr: int = 20_000, reviews: int = 100, rating: float = 4.3,
                 price_cents: int = 1499, book_format=BookFormat.PAPERBACK, now=NOW) -> list[CompetitorObservation]:
    return [
        CompetitorObservation(
            title=f"Synthetic Book {i}", captured_at=now - timedelta(days=days_old), book_format=book_format,
            price_cents=price_cents, rating=rating, review_count=reviews, best_sellers_rank=bsr, has_source=True,
        )
        for i in range(n)
    ]


def notes(*pairs: tuple[ScoreFactor, int], days_old: int = 1, now=NOW) -> list[EvidenceItem]:
    return [
        EvidenceItem(factor=f, rating=r, note=f"Synthetic note about {f.value.lower()}", observed_at=now - timedelta(days=days_old))
        for f, r in pairs
    ]


ALL_OWNER_NOTES = (
    (ScoreFactor.CONTENT_GAPS, 4),
    (ScoreFactor.PRODUCTION_FEASIBILITY, 4),
    (ScoreFactor.LONG_TERM_RELEVANCE, 4),
)


def csv_bytes(rows: list[dict[str, object]], header: list[str] | None = None) -> bytes:
    header = header or list(rows[0])
    lines = [",".join(header)]
    for row in rows:
        cells = []
        for h in header:
            value = "" if row.get(h) is None else str(row.get(h))
            if any(ch in value for ch in ',"\n'):
                value = '"' + value.replace('"', '""') + '"'
            cells.append(value)
        lines.append(",".join(cells))
    return ("\n".join(lines) + "\n").encode("utf-8")
