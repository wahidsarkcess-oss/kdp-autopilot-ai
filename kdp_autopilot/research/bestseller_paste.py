"""Read a best-seller list that the owner copied from Amazon.com and pasted in.

The owner opens an Amazon.com Best Sellers page (or a search results page) in
their own browser, selects the list, copies it and pastes the text here. This
module only reads that text: it never contacts Amazon and it never keeps the
pasted text itself. Only book metadata is taken (title, author, rating, number
of ratings, format, price). Review text, descriptions and anything else on the
page are ignored.

Copied web pages are messy, so the reader is tolerant:

* Best-seller pages are split into books at the ``#1``, ``#2`` ... markers.
  Search pages have no markers, so books are found by their ``by Author`` line
  and keep their order on the page as a position (never as a rank).
* Lines that are page furniture (delivery dates, buttons, badges, offers,
  footers) are skipped.
* A field that is not on the page stays unknown (``None``), never zero.
* A block that has no readable title is listed as unread, never guessed.

The position on a best-seller list (#1, #2 ...) is **not** Amazon's Best
Sellers Rank (the "#12,345 in Kindle Store" number on a book's own page), and
neither one is a sales figure. The position is kept as its own field so it can
never feed the demand bands, which expect the overall rank.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from kdp_autopilot.domain.enums import BSR_STORE_LABELS, BookFormat, BsrStore, parse_bsr_store
from kdp_autopilot.research.amazon_urls import AmazonUrlError, clean_page_url
from kdp_autopilot.research.marketplaces import DEFAULT_MARKETPLACE, Marketplace, format_money, get_marketplace
from kdp_autopilot.research.schemas import CompetitorInput, clean_price_text

MAX_PASTE_CHARS = 300_000
MAX_BOOKS = 200
KEEP_LIMIT = 50  # books ticked to keep by default; more can be ticked by hand
MAX_TITLE = 500
MAX_AUTHOR = 300

MODE_BESTSELLER = "bestseller"
MODE_SEARCH = "search"

# --- line patterns --------------------------------------------------------------------

_INVISIBLE = dict.fromkeys(map(ord, "​‌‍‎‏⁠﻿­"), None)

# "#1" alone, or "#1 Title on the same line" (but not "#12,345 in Books").
_RANK_ALONE = re.compile(r"^#\s?(\d{1,4})\.?$")
_RANK_WITH_TITLE = re.compile(r"^#\s?(\d{1,4})[.:)]?\s+(?!in\s)(\S.*)$")
# Amazon's overall Best Sellers Rank as shown on a book's own page.
_OVERALL_BSR = re.compile(
    r"#\s?([\d,]{1,11})\s+(?:Paid\s+|Free\s+)?in\s+(Books|Kindle Store|Audible Books(?: & Originals)?)\b"
)
_ANY_CATEGORY_RANK = re.compile(r"^#\s?[\d,]+\s+in\s", re.IGNORECASE)

_RATING_IN_LINE = re.compile(r"(?<![\d.])([0-5](?:\.\d)?)\s*out of\s*5(?:\s*stars?)?", re.IGNORECASE)
_RATING_ALONE = re.compile(r"^([0-5]\.\d)$")
_COUNT = re.compile(r"^\(?\s*(\d{1,3}(?:,\d{3})+|\d{1,9}|\d+(?:\.\d+)?\s*[KkMm])\s*\)?$")
_CURRENCY_NAMES = {"USD": "US dollars", "GBP": "pounds", "CAD": "Canadian dollars",
                   "AUD": "Australian dollars", "EUR": "euros"}
_LOCAL_COUNT = re.compile(r"^\(?\s*\d{1,3}(?:[.\u00a0 ]\d{3})+\s*\)?$")
_COUNT_AFTER_RATING = re.compile(
    r"\(?\s*(\d{1,3}(?:[,.]\d{3})+|\d{1,9}|\d+(?:[.,]\d+)?\s*[KkMm])\s*\)?\s*$")

_PRICE = re.compile(r"(?<![A-Za-z])\$\s?(\d{1,4}(?:,\d{3})*(?:\.\d{1,2})?)")
_PRICE_RANGE = re.compile(r"\$\s?\d[\d,.]*\s*[-–—]\s*\$\s?\d")
_FOREIGN_MONEY = re.compile(r"(CDN\$|C\$|CA\$|A\$|AU\$|NZ\$|MX\$|HK\$|S\$|R\$|£|€|₹|¥|EUR\s?\d|GBP\s?\d|INR\s?\d)")

_DATE_WORD = (
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}"
)
_AUTHOR_BY = re.compile(r"^by\s+(\S.*)$", re.IGNORECASE)
_AUTHOR_DATE = re.compile(rf"^(\S.*?)\s*\|\s*{_DATE_WORD}\s*$")
_ROLE = re.compile(r"\s*\((?:Author|Editor|Illustrator|Narrator|Contributor|Translator|Foreword|Introduction)[^)]*\)",
                   re.IGNORECASE)
_AND_MORE = re.compile(r",?\s*and\s+\d+\s+more\s*$", re.IGNORECASE)

_LIST_HEADER = re.compile(
    r"^(Best Sellers|New Releases|Movers (?:&|and) Shakers|Most Wished For|Gift Ideas)\s+in\s+(\S.{0,200})$",
    re.IGNORECASE,
)

# Format names in the other Amazon stores (Germany, France, Spain, Italy).
_LOCAL_FORMATS_EARLY: tuple[tuple[str, BookFormat], ...] = (
    ("kindle ausgabe", BookFormat.KINDLE), ("kindle-ausgabe", BookFormat.KINDLE), ("taschenbuch", BookFormat.PAPERBACK),
    ("broschiert", BookFormat.PAPERBACK), ("gebundene ausgabe", BookFormat.HARDCOVER),
    ("gebundenes buch", BookFormat.HARDCOVER), ("audible hörbuch", BookFormat.AUDIOBOOK),
    ("hörbuch", BookFormat.AUDIOBOOK),
    ("format kindle", BookFormat.KINDLE), ("édition kindle", BookFormat.KINDLE), ("broché", BookFormat.PAPERBACK),
    ("poche", BookFormat.PAPERBACK), ("relié", BookFormat.HARDCOVER), ("livre audio audible", BookFormat.AUDIOBOOK),
    ("livre audio", BookFormat.AUDIOBOOK),
    ("versión kindle", BookFormat.KINDLE), ("tapa blanda", BookFormat.PAPERBACK), ("tapa dura", BookFormat.HARDCOVER),
    ("audiolibro", BookFormat.AUDIOBOOK),
    ("formato kindle", BookFormat.KINDLE), ("copertina flessibile", BookFormat.PAPERBACK),
    ("copertina rigida", BookFormat.HARDCOVER),
)

# Format names as Amazon shows them, longest first so "Mass Market Paperback" wins over "Paperback".
_FORMAT_NAMES: tuple[tuple[str, BookFormat], ...] = tuple(sorted((
    ("kindle edition", BookFormat.KINDLE), ("kindle ebook", BookFormat.KINDLE), ("kindle", BookFormat.KINDLE),
    ("ebook", BookFormat.KINDLE),
    ("mass market paperback", BookFormat.PAPERBACK), ("perfect paperback", BookFormat.PAPERBACK),
    ("paperback", BookFormat.PAPERBACK), ("softcover", BookFormat.PAPERBACK),
    ("hardcover", BookFormat.HARDCOVER), ("hardback", BookFormat.HARDCOVER),
    ("audible audiobook", BookFormat.AUDIOBOOK), ("audiobook", BookFormat.AUDIOBOOK),
    ("audio cd", BookFormat.AUDIOBOOK), ("mp3 cd", BookFormat.AUDIOBOOK),
    ("board book", BookFormat.OTHER), ("spiral-bound", BookFormat.OTHER), ("library binding", BookFormat.OTHER),
    ("flexibound", BookFormat.OTHER), ("loose leaf", BookFormat.OTHER), ("leather bound", BookFormat.OTHER),
    ("imitation leather", BookFormat.OTHER), ("diary", BookFormat.OTHER), ("calendar", BookFormat.OTHER),
    ("cards", BookFormat.OTHER), ("unknown binding", BookFormat.OTHER), ("textbook binding", BookFormat.OTHER),
) + _LOCAL_FORMATS_EARLY, key=lambda pair: -len(pair[0])))
_FORMAT_LINE = re.compile(
    r"^(" + "|".join(re.escape(name) for name, _ in _FORMAT_NAMES) + r")\b\s*(.*)$", re.IGNORECASE
)

# Page furniture. A line matching one of these is skipped (checked before prices,
# because delivery lines often carry a dollar amount). The patterns are narrow on
# purpose, so real titles such as "Labor and Delivery Nursing" or "Save the Cat!" survive.
_JUNK_PATTERNS = tuple(re.compile(p, re.IGNORECASE) for p in (
    r"\b(free|fastest|standard|expedited|same-day|one-day|two-day)\s+(delivery|shipping)\b",
    r"\bdelivery\s+(tomorrow|today|by|on|in)\b", r"\bships\s+(to|from|in|within)\b", r"\bshipped by\b",
    r"^(get it|arrives|usually ships|ships)\b", r"^(only )?\d+ left in stock", r"^(temporarily )?(in|out of) stock\b",
    r"\boffers? from\b", r"\bmore buying choices\b", r"\bsee all buying options\b", r"\bused (&|and) new\b",
    r"^add to (cart|list|basket|wish ?list)\b", r"^buy now$", r"^(see|show|view) (more|all|options)\b",
    r"\bkindle unlimited\b", r"\baudible trial\b", r"\bfree with (audible|kindle|prime)\b",
    r"^read (for free|with|it now)\b", r"\bprime (video|members)\b", r"^(list|was|typical|lowest)( price)?\s*:",
    r"^list price\b", r"\bprice, product page\b", r"\bsee top 100\b", r"^other formats?\s*:", r"^more formats?\b",
    r"\bcheck each product page\b", r"\bprice and other details may vary\b", r"\bavailable instantly\b",
    r"^pre-?order\b", r"\bback to top\b", r"\b(previous|next) page\b", r"^page \d+ of \d+", r"^sort by\b",
    r"^\d+\s*-\s*\d+ of\b", r"\bresults? for\b", r"^sign in\b", r"\bconditions of use\b", r"\bprivacy notice\b",
    r"©", r"\bamazon\.com,? inc\b", r"\blimited time deal\b", r"\bclimate pledge\b", r"\byou save\b",
    r"^save (\$|\d)", r"\bcoupon\b", r"\bupdated frequently\b", r"\bour most popular products\b",
    r"^any department$", r"^(language|print length|reading age|grade level|lexile measure|dimensions|publisher|"
    r"publication date|isbn-1[03]|item weight|file size|page numbers source|text-to-speech|enhanced typesetting|"
    r"x-ray|word wise|sticky notes|screen reader|simultaneous device usage)\b",
    r"^sponsored\b", r"^leave (ad )?feedback\b", r"^learn more$", r"^terms apply\b", r"^#1 (best seller|new release)\b",
    r"^(best seller|new release)$", r"^(top 100 (paid|free))$",
))
_JUNK_EXACT = frozenset(s.lower() for s in (
    "amazon's choice", "amazon charts", "editors' pick", "editors pick", "prime", "free", "new", "ad",
    "amazon best sellers", "best sellers", "results", "price", "rating", "customer reviews", "kindle store",
    "books", "audible books & originals", "options", "x", "close", "menu", "top rated", "trending",
    "hot new releases", "all", "filters", "feedback",
))
_SPONSORED_PREFIX = re.compile(r"^Sponsored(?: Ad)?\s*[-\u2013\u2014:]\s*(\S.*)$", re.IGNORECASE)
_STAR_GLYPHS = re.compile(r"^[\s★☆✩✪✫✬✭✮✯⭐½]+$")

# --- words and money of the other Amazon stores -------------------------------------------
# Only what the owner's copied text needs. Untested against live pages in every store: anything
# that is not read stays empty for the owner to type, and nothing is guessed.

_LIST_WORDS = {
    "en": r"Best Sellers|New Releases|Movers (?:&|and) Shakers|Most Wished For|Gift Ideas",
    "de": r"Bestseller|Neuerscheinungen|Aufsteiger",
    "fr": r"Meilleures ventes|Nouveautés|Les plus offerts",
    "es": r"Los más vendidos|Novedades más vendidas|Productos más deseados",
    "it": r"Bestseller|Novità",
}
_LIST_JOIN = {"en": r"in", "de": r"in", "fr": r"(?:en|dans)", "es": r"en", "it": r"in"}
_OUT_OF_FIVE = {
    "en": r"out of\s*5(?:\s*stars?)?",
    "de": r"von\s*5(?:\s*Sternen)?",
    "fr": r"sur\s*5(?:\s*étoiles)?",
    "es": r"de\s*5(?:\s*estrellas)?",
    "it": r"su\s*5(?:\s*stelle)?",
}
_AUTHOR_WORD = {"en": "by", "de": "von", "fr": "de", "es": "de", "it": "di"}
_BSR_STORES = (r"Books|Kindle Store|Audible Books(?: & Originals)?|Bücher|Kindle-Shop|Audible Hörbücher[^\s(]*"
               r"|Livres audio Audible|Livres|Boutique Kindle|Libros|Tienda Kindle|Audiolibros|Libri|Audiolibri")
_ALL_MONEY = (("CDN$", "CAD"), ("CA$", "CAD"), ("C$", "CAD"), ("AU$", "AUD"), ("A$", "AUD"), ("NZ$", None),
              ("MX$", None), ("HK$", None), ("S$", None), ("R$", None), ("US$", "USD"), ("£", "GBP"), ("€", "EUR"),
              ("₹", None), ("¥", None))


@dataclass(frozen=True)
class _Rules:
    """How one Amazon store writes the parts of a book on a list."""

    market: Marketplace
    price: re.Pattern
    price_range: re.Pattern
    foreign_money: re.Pattern
    rating_in_line: re.Pattern
    rating_alone: re.Pattern
    overall_bsr: re.Pattern
    any_category_rank: re.Pattern
    list_header: re.Pattern
    author_by: re.Pattern

    @property
    def decimal_comma(self) -> bool:
        return self.market.decimal_comma


def _build_rules(market: Marketplace) -> _Rules:
    number = r"\d{1,4}(?:[.\s]\d{3})*(?:,\d{1,2})?" if market.decimal_comma else r"\d{1,4}(?:,\d{3})*(?:\.\d{1,2})?"
    own_marks = [m for m in market.symbols]
    marks = "|".join(re.escape(m) for m in sorted(own_marks, key=len, reverse=True))
    if market.decimal_comma:  # "12,99 €", "12,99€" or "EUR 12,99"
        price = rf"(?:(?<![\d.,])({number})\s?(?:{marks})|EUR\s?({number}))"
    else:  # "$12.99", "£7.99", "CDN$ 14.50"
        price = rf"(?<![A-Za-z])(?:{marks})\s?({number})"
    foreign = [re.escape(mark) for mark, code in _ALL_MONEY if code != market.currency and mark not in own_marks]
    if market.currency != "USD":
        foreign.append(r"(?<![A-Z])\$(?=\s?\d)" if "$" not in own_marks else r"US\$")
    if market.currency == "USD":
        foreign += [r"EUR\s?\d", r"GBP\s?\d", r"INR\s?\d"]
    elif market.currency == "EUR":
        foreign += [r"GBP\s?\d", r"USD\s?\d"]
    else:
        foreign += [r"EUR\s?\d"]
    lang = market.language
    digit = r"[0-5](?:,\d)?" if market.decimal_comma else r"[0-5](?:\.\d)?"
    rank_prefix = r"(?:#\s?|Nr\.\s?|n[º°o.]\s?|n\.\s?)?"
    return _Rules(
        market=market,
        price=re.compile(price),
        price_range=re.compile(rf"(?:{marks}|EUR)?\s?\d[\d,.]*\s?(?:{marks})?\s*[-–—]\s*(?:{marks})?\s?\d"
                               if market.decimal_comma else rf"(?:{marks})\s?\d[\d,.]*\s*[-–—]\s*(?:{marks})\s?\d"),
        foreign_money=re.compile("(" + "|".join(foreign) + ")"),
        rating_in_line=re.compile(rf"(?<![\d.,])({digit})\s*{_OUT_OF_FIVE[lang]}", re.IGNORECASE),
        rating_alone=re.compile(r"^([0-5],\d)$" if market.decimal_comma else r"^([0-5]\.\d)$"),
        overall_bsr=re.compile(
            rf"(?:#\s?|Nr\.\s?|n[º°o.]\s?|n\.\s?|:\s?)([\d.,\u00a0 ]{{1,13}}?)\s+(?:Paid\s+|Free\s+)?"
            rf"(?:in|en)\s+({_BSR_STORES})\b"
        ),
        any_category_rank=re.compile(rf"^{rank_prefix}[\d.,]+\s+(?:in|en)\s", re.IGNORECASE),
        list_header=re.compile(rf"^({_LIST_WORDS[lang]})\s+{_LIST_JOIN[lang]}\s+(\S.{{0,200}})$", re.IGNORECASE),
        author_by=re.compile(rf"^(?:by|{_AUTHOR_WORD[lang]})\s+(\S.*)$", re.IGNORECASE),
    )


_RULES = {domain: None for domain in ()}  # filled on first use


def _rules(marketplace: str | None = None) -> _Rules:
    market = get_marketplace(marketplace)
    cached = _RULES.get(market.domain)
    if cached is None:
        cached = _RULES[market.domain] = _build_rules(market)
    return cached


@dataclass
class PastedBook:
    """One book read from the pasted text. Unknown fields are ``None``."""

    position: int  # order in the pasted text, 1 = first book
    list_rank: int | None  # #N on a best-seller list (not Amazon's overall Best Sellers Rank)
    title: str
    author: str | None = None
    rating: float | None = None
    rating_count: int | None = None
    rating_count_rounded: bool = False  # Amazon showed it as "12.3K"
    book_format: BookFormat | None = None
    format_text: str | None = None
    price_usd: Decimal | None = None
    overall_bsr: int | None = None  # only when the pasted text shows "#12,345 in Books" for this book
    bsr_store: BsrStore | None = None  # the store named next to that rank (Books, Kindle Store, Audible)
    sponsored: bool = False
    duplicate_of: int | None = None  # position of an earlier row with the same title and author
    problems: list[str] = field(default_factory=list)
    beyond_limit: bool = False  # after the first KEEP_LIMIT books that would be kept

    @property
    def keep_by_default(self) -> bool:
        return not self.sponsored and self.duplicate_of is None and not self.beyond_limit


@dataclass(frozen=True)
class UnreadBlock:
    label: str  # e.g. "#7" or "Block 3"
    first_line: str
    reason: str


@dataclass
class PastePreview:
    mode: str
    books: list[PastedBook] = field(default_factory=list)
    unread: list[UnreadBlock] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    list_name: str | None = None  # e.g. "Best Sellers in Self-Help"
    category: str | None = None  # e.g. "Self-Help"
    marketplace: str = DEFAULT_MARKETPLACE

    @property
    def ok(self) -> bool:
        return bool(self.books)


class PasteError(ValueError):
    """The pasted text could not be used at all (shown to the owner as is)."""


# --- helpers --------------------------------------------------------------------------

def clean_lines(text: str) -> list[str]:
    """Normalise copied text into non-empty, single-spaced lines."""
    text = unicodedata.normalize("NFKC", text.translate(_INVISIBLE))
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    lines = []
    for raw in text.split("\n"):
        line = re.sub(r"\s+", " ", raw).strip()
        ad = _SPONSORED_PREFIX.match(line)
        if ad:  # "Sponsored Ad - Book Title" -> "Sponsored" + "Book Title"
            lines.append("Sponsored")
            line = ad.group(1).strip()
        if line:
            lines.append(line)
    return lines


def _is_junk(line: str, rules: _Rules | None = None) -> bool:
    rules = rules or _rules()
    low = line.lower().strip(" .:")
    if low in _JUNK_EXACT or _STAR_GLYPHS.match(line):
        return True
    if any(p.search(line) for p in _JUNK_PATTERNS):
        return True
    if line.startswith("in ") and len(line) < 120:
        return True  # "in Nursing Test Preparation" under a badge (lower-case "in", unlike a title)
    if _ANY_CATEGORY_RANK.match(line) or rules.any_category_rank.match(line):
        return True  # "#3 in Nursing Test Preparation" (a category rank on a product page)
    return False


def parse_count(text: str, decimal_comma: bool = False) -> tuple[int | None, bool]:
    """'152,345' -> (152345, False); '12.3K' -> (12300, True); '1.234' in a euro store -> 1234."""
    raw = text.strip().strip("()").strip().replace(" ", "").replace("\u00a0", "")
    if decimal_comma and re.fullmatch(r"\d{1,3}(?:\.\d{3})+", raw):
        return int(raw.replace(".", "")), False
    if not raw:
        return None, False
    suffix = raw[-1].lower()
    if suffix in ("k", "m"):
        try:
            number = Decimal(raw[:-1].replace(",", ".") if decimal_comma else raw[:-1])
        except InvalidOperation:
            return None, False
        multiplier = 1_000 if suffix == "k" else 1_000_000
        return int(number * multiplier), True
    digits = raw.replace(",", "")
    if not digits.isdigit():
        return None, False
    return int(digits), False


def _parse_price(line: str, rules: _Rules | None = None) -> Decimal | None:
    rules = rules or _rules()
    match = rules.price.search(line)
    if not match:
        return None
    amount = next(g for g in match.groups() if g)
    try:
        value = Decimal(clean_price_text(amount, rules.decimal_comma))
    except (InvalidOperation, TypeError):
        return None
    return value.quantize(Decimal("0.01"))


def _format_of(line: str, rules: _Rules | None = None) -> tuple[BookFormat, str, str] | None:
    """Return (format, shown name, rest of the line) when the line starts with a format name."""
    rules = rules or _rules()
    match = _FORMAT_LINE.match(line)
    if not match:
        return None
    name = match.group(1)
    rest = match.group(2).strip()
    # "Kindle" followed by ordinary words is a title such as "Kindle Paperwhite Guide", not a format.
    if (rest and not rest.startswith(("$", "(", "-", "|", ":") + rules.market.symbols)
            and not rules.foreign_money.match(rest) and not rules.price.match(rest)):
        return None
    fmt = next(f for n, f in _FORMAT_NAMES if n == name.lower())
    return fmt, name, rest.lstrip("-|: ").strip()


def _clean_author(text: str, rules: _Rules | None = None) -> str | None:
    rules = rules or _rules()
    text = rules.author_by.sub(r"\1", text.strip())
    date_match = _AUTHOR_DATE.match(text)
    if date_match:
        text = date_match.group(1)
    text = text.split(" | ")[0]
    text = _ROLE.sub("", text)
    text = _AND_MORE.sub("", text)
    text = text.strip(" ,|-")
    return text or None


def _same_title(a: str, b: str) -> bool:
    """True when two lines are the same title, allowing for Amazon's '...' truncation."""
    def norm(s: str) -> str:
        s = s.lower().rstrip(" .…")
        return re.sub(r"\s+", " ", s)
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long_ = sorted((na, nb), key=len)
    return len(short) >= 12 and long_.startswith(short) and (a.endswith(("...", "…")) or b.endswith(("...", "…")))


def book_key(title: str, author: str | None) -> tuple[str, str]:
    """Key used to spot the same book twice (case, punctuation and spacing ignored)."""
    def norm(s: str | None) -> str:
        return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()
    return norm(title), norm(author)


# --- block reading --------------------------------------------------------------------

def _read_block(lines: list[str], *, position: int, list_rank: int | None, sponsored: bool,
                first_title: str | None = None, rules: _Rules | None = None) -> PastedBook | UnreadBlock:
    """Read one book from the lines that belong to it."""
    rules = rules or _rules()
    label = f"#{list_rank}" if list_rank is not None else f"Book {position}"
    title: str | None = first_title
    author: str | None = None
    rating: float | None = None
    count: int | None = None
    rounded = False
    fmt: BookFormat | None = None
    fmt_text: str | None = None
    price: Decimal | None = None
    overall_bsr: int | None = None
    bsr_store: BsrStore | None = None
    problems: list[str] = []
    structured = False  # once rating/format/price appear, later plain text is not title or author
    foreign_money = False
    price_range = False

    for line in lines:
        bsr = _OVERALL_BSR.search(line) or rules.overall_bsr.search(line)
        if bsr:
            digits = re.sub(r"\D", "", bsr.group(1))
            if overall_bsr is None and digits:
                overall_bsr = int(digits)
                bsr_store = _store_from_text(bsr.group(2))
            continue
        if line.lower() == "sponsored" or line.lower().startswith("sponsored "):
            sponsored = True
            continue
        if _is_junk(line, rules):
            continue

        rating_match = rules.rating_in_line.search(line)
        if rating_match:
            if rating is None:
                rating = float(rating_match.group(1).replace(",", "."))
                tail = line[rating_match.end():].strip()
                tail = re.sub(r"^stars?\b", "", tail, flags=re.IGNORECASE).strip()
                if tail:
                    tail_match = _COUNT_AFTER_RATING.search(tail)
                    if tail_match:
                        count, rounded = parse_count(tail_match.group(1), rules.decimal_comma)
            structured = True
            continue
        if title is not None and rating is None and rules.rating_alone.match(line):
            rating = float(line.replace(",", "."))
            structured = True
            continue
        if rating is not None and count is None and (_COUNT.match(line) or _LOCAL_COUNT.match(line)):
            count, rounded = parse_count(line, rules.decimal_comma)
            continue

        if rules.foreign_money.search(line) and not rules.price.search(line):
            foreign_money = True
            structured = True
            continue

        fmt_match = _format_of(line, rules)
        if fmt_match:
            if fmt is None:
                fmt, fmt_text, rest = fmt_match
                if rest and price is None:
                    if rules.price_range.search(rest):
                        price_range = True
                    else:
                        price = _parse_price(rest, rules)
            structured = True
            continue

        if rules.price.search(line):
            if price is None and not price_range:
                if rules.price_range.search(line):
                    price_range = True
                else:
                    price = _parse_price(line, rules)
            structured = True
            continue

        if _COUNT.match(line) and title is not None:
            continue  # a stray number (for example a count with no rating)

        # Plain text: the title, then the author, both before any structured data.
        if structured:
            continue
        if title is None:
            title = line
            continue
        if _same_title(title, line):
            if len(line) > len(title):
                title = line  # keep the longer, untruncated copy
            continue
        if author is None:
            author = _clean_author(line, rules)
            continue

    if title is None:
        first = lines[0] if lines else ""
        return UnreadBlock(label, first[:120], "No title found in this part of the text")

    author_line = _AUTHOR_BY.match(title) or _AUTHOR_DATE.match(title) or (
        rules.market.language == "de" and rules.author_by.match(title))
    if author_line:
        return UnreadBlock(label, title[:120], "Found an author line but no title before it")

    if len(title) > MAX_TITLE:
        problems.append(f"Title was longer than {MAX_TITLE} characters and was cut")
        title = title[:MAX_TITLE].rstrip()
    if title.endswith(("...", "…")):
        problems.append("Amazon cut the title short on the page; you can type the full title")
    if author is not None and len(author) > MAX_AUTHOR:
        problems.append("Author line was too long to be an author, so it was left out")
        author = None
    if author is not None and author.lower() == title.lower():
        author = None
    if rating is None:
        problems.append("No star rating found")
    elif count is None:
        problems.append("No number of ratings found")
    if rounded:
        problems.append("Number of ratings is rounded as Amazon showed it (for example 12.3K)")
    if foreign_money and price is None:
        problems.append(f"Price is not in {_CURRENCY_NAMES.get(rules.market.currency, rules.market.currency)}, so it was left out (check that the niche's "
                        f"Amazon store is {rules.market.label})")
    if price_range:
        problems.append("Price was shown as a range, so it was left out")
        price = None
    if price is None and not foreign_money and not price_range:
        problems.append("No price found")

    return PastedBook(
        position=position, list_rank=list_rank, title=title, author=author, rating=rating, rating_count=count,
        rating_count_rounded=rounded, book_format=fmt, format_text=fmt_text, price_usd=price,
        overall_bsr=overall_bsr, bsr_store=bsr_store, sponsored=sponsored, problems=problems,
    )


def _store_from_text(name: str) -> BsrStore:
    name = name.lower()
    if "kindle" in name:  # Kindle Store, Kindle-Shop, Boutique Kindle, Tienda Kindle
        return BsrStore.KINDLE_STORE
    if "audible" in name or name.startswith("audiolib"):  # Audible Books, Hörbücher, Livres audio, Audiolibros
        return BsrStore.AUDIBLE
    return BsrStore.BOOKS  # Books, Bücher, Livres, Libros, Libri


def _header_info(lines: list[str], rules: _Rules | None = None) -> tuple[str | None, str | None]:
    rules = rules or _rules()
    for line in lines:
        match = _LIST_HEADER.match(line) or rules.list_header.match(line)
        if match:
            category = match.group(2).strip(" .:")
            joiner = line[match.end(1):match.start(2)].strip()
            return (f"{match.group(1).title() if match.group(1).islower() else match.group(1)} {joiner} {category}",
                    category)
    return None, None


def _bestseller_blocks(lines: list[str], rules: _Rules | None = None
                       ) -> tuple[list[tuple[int, str | None, list[str]]], list[str]]:
    """Split at rank markers. Returns ([(rank, title on marker line, lines)], header lines)."""
    rules = rules or _rules()
    blocks: list[tuple[int, str | None, list[str]]] = []
    header: list[str] = []
    for line in lines:
        if _OVERALL_BSR.search(line) or rules.overall_bsr.search(line):
            if blocks:
                blocks[-1][2].append(line)
            continue
        alone = _RANK_ALONE.match(line)
        with_title = None if alone else _RANK_WITH_TITLE.match(line)
        if with_title and re.match(r"(best seller|new release)\b", with_title.group(2), re.IGNORECASE):
            with_title = None  # a "#1 Best Seller" badge, not a list position
        if alone:
            blocks.append((int(alone.group(1)), None, []))
        elif with_title:
            blocks.append((int(with_title.group(1)), with_title.group(2).strip(), []))
        elif blocks:
            blocks[-1][2].append(line)
        else:
            header.append(line)
    return blocks, header


def _is_author_anchor(line: str, rules: _Rules | None = None) -> bool:
    rules = rules or _rules()
    return bool(_AUTHOR_BY.match(line) or _AUTHOR_DATE.match(line)
                or (rules.market.language == "de" and rules.author_by.match(line)))


def _search_blocks(lines: list[str], rules: _Rules | None = None) -> list[tuple[list[str], bool]]:
    """Split a search page at each title that is followed by a 'by Author' line."""
    rules = rules or _rules()
    starts: list[int] = []
    for i, line in enumerate(lines):
        if not _is_author_anchor(line, rules) or i == 0:
            continue
        j = i - 1
        while j >= 0 and _is_junk(lines[j], rules):
            j -= 1
        if j < 0 or _is_author_anchor(lines[j], rules) or (starts and j <= starts[-1]):
            continue
        starts.append(j)
    blocks = []
    for n, start in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(lines)
        before = lines[max(0, start - 3):start]
        sponsored = any(b.lower() == "sponsored" or b.lower().startswith("sponsored ") for b in before)
        blocks.append((lines[start:end], sponsored))
    return blocks


def _mark_duplicates(books: list[PastedBook]) -> None:
    seen: dict[tuple[str, str], int] = {}
    for book in books:
        key = book_key(book.title, book.author) + ((book.book_format.value if book.book_format else ""),)
        if key in seen:
            book.duplicate_of = seen[key]
            book.problems.append(f"Same book as row {seen[key]}, so it is left out unless you tick it")
        else:
            seen[key] = book.position


# --- public entry point ---------------------------------------------------------------

def parse_bestseller_paste(text: str, marketplace: str = DEFAULT_MARKETPLACE) -> PastePreview:
    """Read pasted Amazon list text for the niche's store. Raises PasteError when nothing usable is found."""
    rules = _rules(marketplace)
    if text is None or not text.strip():
        raise PasteError("Nothing was pasted")
    if len(text) > MAX_PASTE_CHARS:
        raise PasteError(
            f"The pasted text is too long ({len(text):,} characters; the limit is {MAX_PASTE_CHARS:,}). "
            "Paste one list page at a time"
        )
    lines = clean_lines(text)
    blocks, header = _bestseller_blocks(lines, rules)
    list_name, category = _header_info(header if blocks else lines[:40], rules)

    preview: PastePreview
    if blocks:
        preview = PastePreview(mode=MODE_BESTSELLER, list_name=list_name, category=category,
                               marketplace=rules.market.domain)
        ranks = [rank for rank, _, _ in blocks]
        if len(set(ranks)) != len(ranks):
            preview.warnings.append(
                "Some list numbers appear twice. If you pasted the same page twice, untick the extra rows"
            )
        for position, (rank, first_title, block_lines) in enumerate(blocks, start=1):
            item = _read_block(block_lines, position=position, list_rank=rank, sponsored=False,
                               first_title=first_title, rules=rules)
            (preview.books if isinstance(item, PastedBook) else preview.unread).append(item)
    else:
        search = _search_blocks(lines, rules)
        if not search:
            raise PasteError(
                "No books were found in the pasted text. Copy the whole list, including the #1, #2 numbers "
                "on a Best Sellers page or the 'by Author' lines on a search page"
            )
        preview = PastePreview(mode=MODE_SEARCH, list_name=list_name, category=category,
                               marketplace=rules.market.domain)
        preview.warnings.append(
            "This looks like a search results page, not a Best Sellers list. Books keep their order on the page, "
            "but that order is not a sales rank"
        )
        for position, (block_lines, sponsored) in enumerate(search, start=1):
            item = _read_block(block_lines, position=position, list_rank=None, sponsored=sponsored, rules=rules)
            (preview.books if isinstance(item, PastedBook) else preview.unread).append(item)
        if any(b.sponsored for b in preview.books):
            preview.warnings.append("Sponsored results (paid ads) are left out unless you tick them")

    if len(preview.books) > MAX_BOOKS:
        preview.warnings.append(f"Only the first {MAX_BOOKS} books were read")
        preview.books = preview.books[:MAX_BOOKS]
    # Renumber positions so they match the rows the owner sees.
    for n, book in enumerate(preview.books, start=1):
        book.position = n
    _mark_duplicates(preview.books)
    kept = 0
    for book in preview.books:
        if book.keep_by_default:
            kept += 1
            if kept > KEEP_LIMIT:
                book.beyond_limit = True
    if kept > KEEP_LIMIT:
        preview.warnings.append(
            f"{kept} books were read. The first {KEEP_LIMIT} are ticked to keep; tick more by hand if you want them"
        )
    if not preview.books:
        raise PasteError(
            "Book markers were found, but no title could be read for any of them. Try copying the list again, "
            "starting just above #1"
        )
    if sum(1 for b in preview.books if b.rating is None and b.price_usd is None) > len(preview.books) / 2:
        preview.warnings.append(
            "Most books have no rating or price. The copy may have missed part of the page; try selecting the "
            "whole list again"
        )
    if any(b.overall_bsr is not None for b in preview.books):
        preview.warnings.append(
            "Amazon Best Sellers Rank numbers were found for some books and were filled in"
        )
    return preview


# --- quick read of a list ---------------------------------------------------------------

BEATABLE_RATINGS = 400  # competitors under this many ratings are realistic to compete with
WEAK_STARS = 4.0


@dataclass(frozen=True)
class ListSummary:
    books: int
    with_ratings: int
    median_ratings: float | None
    beatable: int  # books with fewer than BEATABLE_RATINGS ratings (of those with a count)
    weak_rated: int  # books rated under WEAK_STARS (of those with a rating)
    rated: int
    price_low: Decimal | None
    price_high: Decimal | None
    price_median: Decimal | None
    formats: dict[str, int]
    currency: str = "USD"

    def _price(self, value: Decimal) -> str:
        return format_money(int((value * 100).to_integral_value()), self.currency) or ""

    def lines(self) -> list[str]:
        out = [f"{self.books} books read from the list."]
        if self.median_ratings is not None:
            out.append(
                f"Median number of ratings: {self.median_ratings:,.0f}. {self.beatable} of {self.with_ratings} "
                f"books have fewer than {BEATABLE_RATINGS} ratings (easier to compete with)."
            )
        else:
            out.append("No rating counts were read, so competition cannot be judged from this list.")
        if self.rated:
            out.append(f"{self.weak_rated} of {self.rated} rated books are under {WEAK_STARS:.1f} stars "
                       "(readers may want something better).")
        if self.price_median is not None:
            out.append(f"Prices from {self._price(self.price_low)} to {self._price(self.price_high)}, "
                       f"median {self._price(self.price_median)}.")
        if self.formats:
            out.append("Formats: " + ", ".join(f"{name} {n}" for name, n in self.formats.items()) + ".")
        return out


def summarize_books(books: list[PastedBook], currency: str = "USD") -> ListSummary:
    return _summarize([(b.rating, b.rating_count, b.price_usd, b.book_format) for b in books], currency)


def summarize_inputs(items: list[CompetitorInput]) -> ListSummary:
    return _summarize([(i.rating, i.review_count, i.price_usd, i.book_format) for i in items],
                      items[0].currency if items else "USD")


def _summarize(values: list[tuple[float | None, int | None, Decimal | None, BookFormat | None]],
               currency: str = "USD") -> ListSummary:
    counts = [c for _, c, _, _ in values if c is not None]
    ratings = [r for r, _, _, _ in values if r is not None]
    prices = sorted(p for _, _, p, _ in values if p is not None)
    formats: dict[str, int] = {}
    for _, _, _, fmt in values:
        name = fmt.value.title() if fmt else "Unknown"
        formats[name] = formats.get(name, 0) + 1
    books = values
    median_price = None
    if prices:
        median_price = Decimal(str(statistics.median(prices))).quantize(Decimal("0.01"))
    return ListSummary(
        books=len(books), with_ratings=len(counts),
        median_ratings=statistics.median(counts) if counts else None,
        beatable=sum(1 for c in counts if c < BEATABLE_RATINGS),
        weak_rated=sum(1 for r in ratings if r < WEAK_STARS), rated=len(ratings),
        price_low=prices[0] if prices else None, price_high=prices[-1] if prices else None,
        price_median=median_price, formats=formats, currency=currency,
    )


# --- from the owner's checked table to saved records -------------------------------------

# Column names of the editable preview table (kept short for a phone screen).
COL_KEEP = "Keep"
COL_RANK = "List #"
COL_ROW = "Row"
COL_TITLE = "Title"
COL_AUTHOR = "Author"
COL_STARS = "Stars"
COL_RATINGS = "Ratings"
COL_PRICE = "Price"
COL_FORMAT = "Format"
COL_BSR = "Amazon BSR"
COL_BSR_STORE = "BSR in"
COL_NOTES = "Problems"
FORMAT_CHOICES = ["", "Kindle", "Paperback", "Hardcover", "Audiobook", "Other"]
BSR_STORE_CHOICES = [""] + list(BSR_STORE_LABELS.values())


def preview_rows(preview: PastePreview) -> list[dict[str, Any]]:
    """Rows for the editable preview table. Unknown values are None (shown empty)."""
    rows = []
    for b in preview.books:
        rows.append({
            COL_KEEP: b.keep_by_default,
            COL_ROW: b.position,
            COL_RANK: b.list_rank,
            COL_TITLE: b.title,
            COL_AUTHOR: b.author,
            COL_STARS: b.rating,
            COL_RATINGS: b.rating_count,
            COL_PRICE: None if b.price_usd is None else float(b.price_usd),
            COL_FORMAT: b.book_format.value.title() if b.book_format else "",
            COL_BSR: b.overall_bsr,
            COL_BSR_STORE: BSR_STORE_LABELS[b.bsr_store] if b.bsr_store else "",
            COL_NOTES: "; ".join(b.problems) or None,
        })
    return rows


def _cell(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and value != value:  # NaN from the table
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return value


def _whole(value: Any) -> Any:
    value = _cell(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def as_whole(value: Any) -> int | None:
    """A table cell as a whole number, or None when empty."""
    value = _whole(value)
    return value if isinstance(value, int) else None


def list_note(*, list_rank: int | None, row: int, list_name: str | None, mode: str, captured: datetime,
              rounded: bool = False) -> str:
    when = captured.strftime("%Y-%m-%d")
    if list_rank is not None:
        where = f"#{list_rank} on {list_name}" if list_name else f"#{list_rank} on a pasted Amazon best-seller list"
    elif mode == MODE_SEARCH:
        where = f"Position {row} in pasted Amazon search results (not a sales rank)"
    else:
        where = f"Row {row} of a pasted Amazon list"
    note = f"{where}, captured {when}."
    if rounded:
        note += " Number of ratings was shown rounded on the page."
    return note


@dataclass(frozen=True)
class RowProblem:
    row: int
    message: str


def rows_to_inputs(
    rows: list[dict[str, Any]],
    *,
    preview: PastePreview,
    category: str | None,
    captured_at: datetime,
) -> tuple[list[tuple[int, CompetitorInput]], list[RowProblem], int]:
    """Validate the ticked rows of the (possibly edited) table.

    Returns (row number and input for each valid ticked row, problems, number of unticked rows).
    """
    rounded = {b.position: b.rating_count_rounded for b in preview.books}
    original_counts = {b.position: b.rating_count for b in preview.books}
    valid: list[tuple[int, CompetitorInput]] = []
    problems: list[RowProblem] = []
    left_out = 0
    for index, row in enumerate(rows, start=1):
        if not bool(_cell(row.get(COL_KEEP))):
            left_out += 1
            continue
        row_no = _whole(row.get(COL_ROW)) or index
        rank = _whole(row.get(COL_RANK))
        count = _whole(row.get(COL_RATINGS))
        still_rounded = rounded.get(row_no, False) and count == original_counts.get(row_no)
        price = _cell(row.get(COL_PRICE))
        try:
            item = CompetitorInput(
                marketplace=preview.marketplace,
                title=_cell(row.get(COL_TITLE)) or "",
                author=_cell(row.get(COL_AUTHOR)),
                book_format=_cell(row.get(COL_FORMAT)),
                category=category,
                price_usd=None if price is None else f"{float(price):.2f}",
                rating=_cell(row.get(COL_STARS)),
                review_count=count,
                best_sellers_rank=_whole(row.get(COL_BSR)),
                bsr_store=parse_bsr_store(_cell(row.get(COL_BSR_STORE))),
                list_position=rank if isinstance(rank, int) and preview.mode == MODE_BESTSELLER else None,
                list_name=preview.list_name if preview.mode == MODE_BESTSELLER else None,
                captured_at=captured_at,
                import_note=list_note(list_rank=rank, row=row_no, list_name=preview.list_name, mode=preview.mode,
                                      captured=captured_at, rounded=still_rounded),
            )
        except (ValidationError, ValueError, TypeError) as exc:
            if isinstance(exc, ValidationError):
                message = "; ".join(
                    f"{'.'.join(str(x) for x in e['loc']) or 'row'}: {e['msg'].removeprefix('Value error, ')}"
                    for e in exc.errors()
                )
            else:
                message = str(exc)
            problems.append(RowProblem(row_no, message))
            continue
        valid.append((row_no, item))
    return valid, problems, left_out


def clean_source_url(raw: str | None, marketplace: str = DEFAULT_MARKETPLACE) -> str | None:
    """Check an optional Amazon list address for the niche's store. Stored, never opened. Tracking parts dropped."""
    try:
        return clean_page_url(raw, marketplace)
    except AmazonUrlError as exc:
        raise PasteError(str(exc)) from None


__all__ = [
    "COL_BSR",
    "COL_BSR_STORE",
    "BSR_STORE_CHOICES",
    "COL_KEEP",
    "KEEP_LIMIT",
    "FORMAT_CHOICES",
    "RowProblem",
    "clean_source_url",
    "as_whole",
    "list_note",
    "preview_rows",
    "rows_to_inputs",
    "ListSummary",
    "MODE_BESTSELLER",
    "MODE_SEARCH",
    "PasteError",
    "PastePreview",
    "PastedBook",
    "UnreadBlock",
    "book_key",
    "clean_lines",
    "parse_bestseller_paste",
    "parse_count",
    "summarize_books",
    "summarize_inputs",
]
