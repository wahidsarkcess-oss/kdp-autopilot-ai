"""A first draft of the listing, built from the book itself. The owner edits every field.

Nothing is invented: the description is assembled from the book's own premise,
target reader, learning outcomes and chapter titles; keywords are phrases that
appear in the book; categories and prices come only from competitor listings
recorded in research. When there is not enough data, the field is left empty.
"""

from __future__ import annotations

import html
import re
from collections import Counter
from dataclasses import dataclass, field

from kdp_autopilot.domain.enums import BookType, KindleRoyaltyPlan
from kdp_autopilot.listing.model import ListingContext, ListingData
from kdp_autopilot.listing.rules import ListingRules, median_price, minimum_paperback_price
from kdp_autopilot.listing.validate import (
    CHILDRENS_TYPES,
    GUARANTEE,
    PROMO,
    STOPWORDS,
    STORE_TERMS,
    _competitor_titles_in,
    names_in,
)
from kdp_autopilot.quality.text import normalize, word_tokens

MAX_DESCRIPTION_CHAPTERS = 12


@dataclass
class Draft:
    listing: ListingData
    notes: list[str] = field(default_factory=list)  # where each suggestion came from


def _sentence(text: str) -> str:
    text = " ".join((text or "").split())
    if text and text[-1] not in ".!?":
        text += "."
    return text


def draft_description(ctx: ListingContext, rules: ListingRules) -> str:
    parts = []
    if ctx.premise:
        parts.append(f"<p>{html.escape(_sentence(ctx.premise))}</p>")
    if ctx.target_reader:
        reader = ctx.target_reader.strip().rstrip(".")
        parts.append(f"<p>Written for {html.escape(reader[0].lower() + reader[1:] if reader else reader)}.</p>")
    if ctx.learning_outcomes:
        items = "".join(f"<li>{html.escape(o.strip().rstrip('.'))}</li>" for o in ctx.learning_outcomes[:8]
                        if o.strip())
        if items:
            parts.append(f"<p><b>In this book you will:</b></p><ul>{items}</ul>")
    if ctx.chapter_titles:
        items = "".join(f"<li>{html.escape(t)}</li>" for t in ctx.chapter_titles[:MAX_DESCRIPTION_CHAPTERS])
        parts.append(f"<p><b>Inside:</b></p><ul>{items}</ul>")
    out = "".join(parts)
    return out[: rules.description_max_chars]


def _phrases(text: str, sizes=(2, 3)) -> list[str]:
    tokens = word_tokens(text)
    out = []
    for n in sizes:
        for i in range(len(tokens) - n + 1):
            gram = tokens[i:i + n]
            if gram[0] in STOPWORDS or gram[-1] in STOPWORDS or any(t.isdigit() for t in gram):
                continue
            out.append(" ".join(gram))
    return out


def _allowed_keyword(phrase: str, ctx: ListingContext, title_words: set[str]) -> bool:
    if PROMO.search(phrase) or STORE_TERMS.search(phrase) or GUARANTEE.search(phrase):
        return False
    if names_in(phrase, ctx.competitor_authors) or _competitor_titles_in(phrase, ctx.competitor_titles):
        return False
    if names_in(phrase, ctx.trademarks) or any(normalize(t) in phrase.split() for t in ctx.trademarks):
        return False
    return not set(phrase.split()) <= title_words  # repeating the title adds nothing


def draft_keywords(ctx: ListingContext, rules: ListingRules, title: str, subtitle: str | None) -> list[str]:
    """Phrases from the niche, chapter titles and outcomes, ranked by how often the book uses them."""
    sources = " . ".join([ctx.niche_name or "", *ctx.chapter_titles, *ctx.learning_outcomes])
    candidates = list(dict.fromkeys(_phrases(sources)))
    book = " " + " ".join(word_tokens(ctx.book_text)) + " "
    counts = Counter({p: book.count(f" {p} ") for p in candidates})
    title_words = set(word_tokens(f"{title} {subtitle or ''}"))
    out: list[str] = []
    for phrase, n in counts.most_common():
        if n < 2 or len(out) >= rules.keyword_slots:
            break
        if len(phrase) > rules.keyword_max_chars or not _allowed_keyword(phrase, ctx, title_words):
            continue
        if any(phrase in kept or kept in phrase for kept in out):
            continue
        out.append(phrase)
    return out


def draft_categories(ctx: ListingContext, rules: ListingRules) -> list[str]:
    counts = Counter(" ".join(c.category.split()) for c in ctx.competitors if c.category and c.category.strip())
    return [c for c, _ in counts.most_common(rules.max_categories)]


def suggested_prices(ctx: ListingContext, rules: ListingRules) -> tuple[float | None, float | None]:
    """(Kindle, paperback) medians of competitor prices by format, or None without enough data."""
    kindle = median_price([c.price_cents for c in ctx.competitors if c.is_kindle and c.price_cents],
                          rules.min_competitor_prices)
    paper = median_price([c.price_cents for c in ctx.competitors if c.is_paperback and c.price_cents],
                         rules.min_competitor_prices)
    if kindle is not None:
        kindle = min(max(kindle, rules.kindle_min_price), rules.kindle_max_price)
    if paper is not None and ctx.build is not None:
        paper = max(paper, minimum_paperback_price(rules, ctx.build.paper, ctx.build.page_count,
                                                   ctx.build.trim_key))
    return kindle, paper


def build_draft(ctx: ListingContext, rules: ListingRules) -> Draft:
    notes = []
    title, subtitle = " ".join(ctx.version_title.split()), " ".join((ctx.version_subtitle or "").split()) or None
    description = draft_description(ctx, rules)
    notes.append("Description: put together from the book's premise, target reader, outcomes and chapter titles. "
                 "Read and rewrite it in your own words.")
    keywords = draft_keywords(ctx, rules, title, subtitle)
    notes.append(f"Keywords: {len(keywords)} phrase(s) the book itself uses often." if keywords else
                 "Keywords: no phrase is used often enough in the book to suggest one. Add your own.")
    categories = draft_categories(ctx, rules)
    notes.append("Categories: the most common ones on competitor listings in your research." if categories else
                 "Categories: no competitor categories recorded, so none suggested.")
    kindle, paper = suggested_prices(ctx, rules)
    for label, value in (("Kindle", kindle), ("Paperback", paper)):
        notes.append(f"{label} price: median of competitor prices in your research (${value:.2f})." if value else
                     f"{label} price: fewer than {rules.min_competitor_prices} competitor prices recorded, "
                     "so none suggested.")
    lo = hi = None
    nums = [int(n) for n in re.findall(r"\d+", ctx.age_range or "")]
    if nums and (ctx.book_type in CHILDRENS_TYPES or ctx.book_type == BookType.EDUCATIONAL):
        lo, hi = max(min(nums), rules.reading_age_min), min(max(nums), rules.reading_age_max)
    plan = KindleRoyaltyPlan.SEVENTY if kindle is None or \
        rules.kindle_70_min_price <= kindle <= rules.kindle_70_max_price else KindleRoyaltyPlan.THIRTY_FIVE
    listing = ListingData(title=title, subtitle=subtitle, author=ctx.cover_author or "", description=description,
                          keywords=keywords, categories=categories, reading_age_min=lo, reading_age_max=hi,
                          marketplace=rules.marketplace, language=rules.language, kindle_price=kindle,
                          kindle_royalty_plan=plan, paperback_price=paper)
    return Draft(listing, notes)
