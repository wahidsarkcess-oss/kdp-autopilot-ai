"""Local parsing of owner-supplied Amazon book URLs.

The URL is never requested. We only check that it points at the Amazon store
the niche is researched in (Amazon.com unless the niche says otherwise), pull
out the ASIN, and build a clean canonical link without tracking parameters.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

from kdp_autopilot.research.marketplaces import DEFAULT_MARKETPLACE, get_marketplace, marketplace_for_host

ALLOWED_HOSTS = frozenset({"amazon.com", "www.amazon.com", "smile.amazon.com", "m.amazon.com"})
ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
_PATH_PATTERNS = (
    re.compile(r"/dp/([A-Za-z0-9]{10})(?:[/?]|$)"),
    re.compile(r"/gp/product/([A-Za-z0-9]{10})(?:[/?]|$)"),
    re.compile(r"/gp/aw/d/([A-Za-z0-9]{10})(?:[/?]|$)"),
    re.compile(r"/exec/obidos/asin/([A-Za-z0-9]{10})(?:[/?]|$)"),
)
MAX_URL_LENGTH = 2000
# The official KDP website, shown to the owner as text to open themselves. The app never requests it.
KDP_URL = "https://kdp.amazon.com/"


@dataclass(frozen=True)
class BestsellerPage:
    """One Best Sellers page the owner can open in their own browser. The app never requests it."""

    label: str  # what the button says
    path: str  # the page's address after the store's own domain, without tracking parts
    marketplace: str = DEFAULT_MARKETPLACE

    @property
    def url(self) -> str:
        return f"https://www.{get_marketplace(self.marketplace).domain}{self.path}"


# Each address is copied from a web search result for that store (December 2026). None is guessed: a category
# with no address found for a store is left out, and a store with none has only its whole Books list.
ALL_BOOKS = "All books"
_BESTSELLER_PATHS: dict[str, tuple[tuple[str, str], ...]] = {
    "amazon.com": (
        ("Journals", "/Best-Sellers-Journal-Writing-Self-Help/zgbs/books/4742"),
        ("Puzzles and games", "/gp/bestsellers/books/4402"),
        ("Word search", "/Best-Sellers-Word-Search-Games/zgbs/books/4455"),
        ("Adult coloring", "/Best-Sellers-Coloring-Books-for-Grown-Ups/zgbs/books/11357541011"),
        ("Children's books", "/Best-Sellers-Children's-Books/zgbs/books/4"),
        ("Kids' activity books", "/Best-Sellers-Children's-Activity-Books/zgbs/books/3373"),
        ("Self-help", "/Best-Sellers-Self-Help/zgbs/books/4736"),
        ("Nursing", "/Best-Sellers-Nursing/zgbs/books/227640"),
        (ALL_BOOKS, "/Best-Sellers-Books/zgbs/books"),
    ),
    "amazon.co.uk": (
        ("Puzzles and quizzes", "/Best-Sellers-Puzzles-Quizzes/zgbs/books/270496"),
        ("Word games", "/Best-Sellers-Word-Games/zgbs/books/270521"),
        ("Adult coloring", "/Best-Sellers-Colouring-Books-for-Grown-Ups/zgbs/books/266870"),
        ("Children's books", "/Best-Sellers-Children's-Books/zgbs/books/69"),
        ("Kids' activity books", "/Best-Sellers-Activity-Books-for-Children/zgbs/books/492672"),
        ("Self-help", "/Best-Sellers-Health,-Family-Lifestyle-Self-Help/zgbs/books/532458"),
        ("Nursing", "/Best-Sellers-Nursing/zgbs/books/922778"),
        (ALL_BOOKS, "/Best-Sellers-Books/zgbs/books"),
    ),
    "amazon.ca": ((ALL_BOOKS, "/Best-Sellers-Books/zgbs/books"),),
    "amazon.com.au": ((ALL_BOOKS, "/gp/bestsellers/books"),),
    "amazon.de": ((ALL_BOOKS, "/gp/bestsellers/books"),),
    "amazon.fr": ((ALL_BOOKS, "/gp/bestsellers/books"),),
    "amazon.es": ((ALL_BOOKS, "/gp/bestsellers/books"),),
    "amazon.it": ((ALL_BOOKS, "/gp/bestsellers/books"),),
}


def bestseller_pages(marketplace: str | None = DEFAULT_MARKETPLACE) -> tuple[BestsellerPage, ...]:
    """The Best Sellers pages offered as buttons for a store, the whole Books list last."""
    domain = get_marketplace(marketplace).domain
    return tuple(BestsellerPage(label, path, domain) for label, path in _BESTSELLER_PATHS[domain])


class AmazonUrlError(ValueError):
    """The text is not a usable Amazon.com book URL."""


@dataclass(frozen=True)
class AmazonBookUrl:
    asin: str
    canonical_url: str


def canonical_url(asin: str, marketplace: str = DEFAULT_MARKETPLACE) -> str:
    """Clean product link for an ASIN in a store (built locally, never requested)."""
    return f"https://www.{get_marketplace(marketplace).domain}/dp/{normalize_asin(asin)}"


def _check_host(host: str, marketplace: str, what: str) -> None:
    market = get_marketplace(marketplace)
    if host in market.hosts:
        return
    other = marketplace_for_host(host)
    if other is not None:
        raise AmazonUrlError(f"This {what} is from {other.domain}, but this niche is researched on {market.label}. "
                             f"Use a link from {market.domain}, or change the niche's Amazon store")
    if "amazon." in host:
        raise AmazonUrlError(f"{host} is not one of the Amazon stores this app reads")
    raise AmazonUrlError(f"Not an Amazon link: {host or 'no host'}")


def normalize_asin(value: str) -> str:
    asin = value.strip().upper()
    if not ASIN_RE.match(asin):
        raise AmazonUrlError(f"'{value}' is not a valid ASIN (10 letters or digits)")
    return asin


def parse_amazon_url(raw: str, marketplace: str = DEFAULT_MARKETPLACE) -> AmazonBookUrl:
    """Validate an Amazon product URL for the niche's store and extract its ASIN. Never fetches it."""
    text = (raw or "").strip()
    if not text:
        raise AmazonUrlError("URL is empty")
    if len(text) > MAX_URL_LENGTH:
        raise AmazonUrlError("URL is too long")
    if any(ch.isspace() for ch in text):
        raise AmazonUrlError("URL must not contain spaces")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https"):
        raise AmazonUrlError("URL must start with http:// or https://")
    if parts.username or parts.password or parts.port:
        raise AmazonUrlError("URL must not contain a user name, password or port")
    host = (parts.hostname or "").lower()
    _check_host(host, marketplace, "link")
    for pattern in _PATH_PATTERNS:
        match = pattern.search(parts.path + ("?" if parts.query else ""))
        if match:
            asin = normalize_asin(match.group(1))
            return AmazonBookUrl(asin=asin, canonical_url=canonical_url(asin, marketplace))
    raise AmazonUrlError("No book ID (ASIN) found. Use the book's product page link, which contains /dp/ followed by 10 characters")


def clean_page_url(raw: str | None, marketplace: str = DEFAULT_MARKETPLACE) -> str | None:
    """Check an optional Amazon.com page address (for example a Best Sellers list) and drop tracking parts.

    Used to record where a pasted list came from. The address is stored, never requested.
    """
    text = (raw or "").strip()
    if not text:
        return None
    if len(text) > MAX_URL_LENGTH or any(ch.isspace() for ch in text):
        raise AmazonUrlError("The page link must be one web address with no spaces")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https"):
        raise AmazonUrlError("The page link must start with http:// or https://")
    _check_host((parts.hostname or "").lower(), marketplace, "page link")
    if parts.username or parts.password:
        raise AmazonUrlError("The page link must not contain a user name or password")
    return urlunsplit(("https", parts.hostname.lower(), parts.path or "/", "", ""))
