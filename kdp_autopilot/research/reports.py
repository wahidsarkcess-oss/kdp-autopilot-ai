"""Research reports for one niche: Markdown, CSV and JSON.

The PDF version of the same report is made from this Markdown by
``kdp_autopilot.production.report_pdf`` (Phase 5).
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from kdp_autopilot.files import sanitize_filename, spreadsheet_safe
from kdp_autopilot.research.marketplaces import format_money
from kdp_autopilot.research.scoring import DISCLAIMER, OpportunityResult
from kdp_autopilot.research.verdict import short


@dataclass(frozen=True)
class ReportCompetitor:
    title: str
    author: str | None
    asin: str | None
    book_format: str | None
    category: str | None
    price_cents: int | None
    rating: float | None
    review_count: int | None
    best_sellers_rank: int | None
    page_count: int | None
    publication_date: date | None
    amazon_url: str | None
    captured_at: datetime
    source_type: str | None
    snapshot_count: int
    currency: str = "USD"
    relevance: str | None = None  # Direct, Related, Indirect, Unrelated, or None when not sorted
    list_position: int | None = None
    bsr_store: str | None = None  # Books, Kindle Store, Audible


@dataclass(frozen=True)
class ReportSource:
    source_type: str
    url: str | None
    captured_at: datetime
    notes: str | None


@dataclass(frozen=True)
class ReportNote:
    factor: str
    rating: int
    note: str
    observed_at: datetime
    source_url: str | None


@dataclass(frozen=True)
class NicheReportData:
    niche_name: str
    niche_description: str | None
    marketplace: str
    generated_at: datetime
    competitors: list[ReportCompetitor] = field(default_factory=list)
    sources: list[ReportSource] = field(default_factory=list)
    notes: list[ReportNote] = field(default_factory=list)
    score: OpportunityResult | None = None
    planned_book: str | None = None
    category_name: str | None = None
    changes: list[str] = field(default_factory=list)  # what changed since the previous research session


def _unknown(value: Any, fmt: str = "{}") -> str:
    return "unknown" if value is None else fmt.format(value)


def _money(cents: int | None, currency: str = "USD") -> str:
    return "unknown" if cents is None else format_money(cents, currency)


def _md_cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def report_filename(niche_name: str, extension: str, generated_at: datetime) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", niche_name).strip("-").lower()[:60] or "niche"
    return sanitize_filename(f"research-{slug}-{generated_at:%Y%m%d}.{extension}", default="research")


def render_markdown(data: NicheReportData) -> str:
    lines = [
        f"# Research report: {data.niche_name}",
        "",
        f"Marketplace: {data.marketplace} · Generated {data.generated_at:%Y-%m-%d %H:%M} UTC",
        "",
    ]
    if data.niche_description:
        lines += [data.niche_description, ""]
    if data.category_name:
        lines += [f"Amazon category: {_md_cell(data.category_name)}", ""]
    if data.planned_book:
        lines += [f"Planned book: {_md_cell(data.planned_book)}", ""]

    lines += ["## Opportunity score", ""]
    score = data.score
    if score is None:
        lines += ["Not scored yet.", ""]
    else:
        headline = (f"**{score.overall_score:.1f} / 100**" if score.overall_score is not None
                    else "**INSUFFICIENT_DATA** (no overall score)")
        lines += [
            f"- Verdict: {short(score.recommendation)}",
            f"- Result: {headline}",
            f"- Recommendation: {score.recommendation.value}",
            f"- Confidence: {score.confidence.value}",
            f"- Research freshness: {score.freshness.value}"
            + (f" (newest evidence {score.newest_age_days} days old)" if score.newest_age_days is not None else ""),
            f"- Weight covered by scored factors: {score.weight_coverage:.0%}",
            f"- Scored on {score.scored_at:%Y-%m-%d %H:%M} UTC (engine {score.engine_version})",
        ]
        if score.competition_level:
            lines.append(f"- Competition level: {score.competition_level}")
        if score.market_relevance is not None:
            lines.append(f"- Direct or related books: {score.market_relevance:.0%} of the sorted list")
        lines += [
            "",
            "Reasons:",
            "",
        ]
        lines += [f"- {_md_cell(r)}" for r in score.reasons] + [""]
        lines += ["| Factor | Weight | Score | Method |", "| --- | ---: | ---: | --- |"]
        for f in score.factors:
            shown = f"{f.score:.1f}" if f.score is not None else "NOT_EVALUABLE"
            lines.append(f"| {f.label} | {f.weight}% | {shown} | {_md_cell(f.method)} |")
        lines.append("")
        for f in score.factors:
            if f.evidence:
                lines += [f"**{f.label}: evidence**", ""] + [f"- {_md_cell(e)}" for e in f.evidence] + [""]
        if score.demand_indicators:
            lines += ["### Demand indicators (not sales figures)", ""] + [
                f"- {_md_cell(d)}" for d in score.demand_indicators] + [""]
        if score.missing_information:
            lines += ["### Missing information", ""] + [f"- {_md_cell(m)}" for m in score.missing_information] + [""]

    if data.changes:
        lines += ["## Changes since the last research session", ""] + [f"- {_md_cell(c)}" for c in data.changes] + [""]

    lines += [f"## Competitors ({len(data.competitors)})", ""]
    if data.competitors:
        order = ("Direct", "Related", "Indirect", "Unrelated", "Not sorted")
        counts = [(name, sum(1 for c in data.competitors if (c.relevance or "Not sorted") == name)) for name in order]
        lines += ["Classes: " + ", ".join(f"{name} {n}" for name, n in counts if n), ""]
        lines += [
            "| Title | Author | ASIN | Class | List # | Format | Price | Rating | Reviews | BSR | Captured |",
            "| --- | --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | --- |",
        ]
        for c in data.competitors:
            bsr = _unknown(c.best_sellers_rank, '{:,}') + (f" ({c.bsr_store})" if c.best_sellers_rank and c.bsr_store else "")
            lines.append(
                f"| {_md_cell(c.title)} | {_md_cell(c.author or '')} | {c.asin or ''} | {c.relevance or ''} | "
                f"{_unknown(c.list_position)} | {c.book_format or ''} | "
                f"{_money(c.price_cents, c.currency)} | {_unknown(c.rating, '{:.1f}')} | {_unknown(c.review_count, '{:,}')} | "
                f"{bsr} | {c.captured_at:%Y-%m-%d} |"
            )
        lines.append("")
    else:
        lines += ["No competitors recorded.", ""]

    lines += [f"## Owner research notes ({len(data.notes)})", ""]
    for n in data.notes:
        src = f" Source: {n.source_url}" if n.source_url else ""
        lines.append(f"- {n.factor}, {n.rating}/5, {n.observed_at:%Y-%m-%d}: {_md_cell(n.note)}{src}")
    if not data.notes:
        lines.append("No notes recorded.")
    lines.append("")

    lines += [f"## Research sources ({len(data.sources)})", ""]
    for s in data.sources:
        lines.append(f"- {s.captured_at:%Y-%m-%d} {s.source_type}: {s.url or 'no URL'}"
                     + (f" ({_md_cell(s.notes)})" if s.notes else ""))
    if not data.sources:
        lines.append("No sources recorded.")
    lines += ["", "---", "", DISCLAIMER,
              "Competitor data is metadata recorded by the owner; no reviews or book content are included.", ""]
    return "\n".join(lines)


COMPETITOR_CSV_COLUMNS = (
    "title", "author", "asin", "format", "category", "price", "currency", "rating", "review_count", "best_sellers_rank",
    "page_count", "publication_date", "amazon_url", "captured_at", "source_type", "snapshots", "bsr_store",
    "list_position", "competitor_class",
)


def render_competitors_csv(competitors: list[ReportCompetitor]) -> str:
    """CSV in the same column names the importer accepts. Unknown values stay empty."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(COMPETITOR_CSV_COLUMNS)
    for c in competitors:
        row = [
            c.title, c.author, c.asin, c.book_format, c.category,
            None if c.price_cents is None else f"{c.price_cents / 100:.2f}", c.currency,
            c.rating, c.review_count, c.best_sellers_rank, c.page_count,
            c.publication_date.isoformat() if c.publication_date else None,
            c.amazon_url, c.captured_at.isoformat(), c.source_type, c.snapshot_count, c.bsr_store,
            c.list_position, c.relevance,
        ]
        writer.writerow(["" if v is None else spreadsheet_safe(v) for v in row])
    return buffer.getvalue()


def render_json(data: NicheReportData) -> str:
    def conv(v: Any) -> Any:
        if isinstance(v, (datetime, date)):
            return v.isoformat()
        raise TypeError(type(v))

    payload = {
        "niche": data.niche_name,
        "description": data.niche_description,
        "marketplace": data.marketplace,
        "generated_at": data.generated_at,
        "disclaimer": DISCLAIMER,
        "opportunity_score": data.score.to_dict() if data.score else None,
        "competitors": [c.__dict__ for c in data.competitors],
        "notes": [n.__dict__ for n in data.notes],
        "sources": [s.__dict__ for s in data.sources],
    }
    return json.dumps(payload, default=conv, indent=2)
