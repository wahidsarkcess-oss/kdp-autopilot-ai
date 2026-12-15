"""Local parsing of owner-supplied Amazon.com book URLs.

The URL is never requested. We only check that it points at Amazon.com (the
supported US marketplace), pull out the ASIN, and build a clean canonical
link without tracking parameters.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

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


class AmazonUrlError(ValueError):
    """The text is not a usable Amazon.com book URL."""


@dataclass(frozen=True)
class AmazonBookUrl:
    asin: str
    canonical_url: str


def canonical_url(asin: str) -> str:
    """Clean product link for an ASIN (built locally, never requested)."""
    return f"https://www.amazon.com/dp/{normalize_asin(asin)}"


def normalize_asin(value: str) -> str:
    asin = value.strip().upper()
    if not ASIN_RE.match(asin):
        raise AmazonUrlError(f"'{value}' is not a valid ASIN (10 letters or digits)")
    return asin


def parse_amazon_url(raw: str) -> AmazonBookUrl:
    """Validate an Amazon.com product URL and extract its ASIN. Never fetches it."""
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
    if host not in ALLOWED_HOSTS:
        if "amazon." in host:
            raise AmazonUrlError(f"Only Amazon.com (US) is supported; got {host}")
        raise AmazonUrlError(f"Not an Amazon.com URL: {host or 'no host'}")
    for pattern in _PATH_PATTERNS:
        match = pattern.search(parts.path + ("?" if parts.query else ""))
        if match:
            asin = normalize_asin(match.group(1))
            return AmazonBookUrl(asin=asin, canonical_url=canonical_url(asin))
    raise AmazonUrlError("No book ID (ASIN) found. Use the book's product page link, which contains /dp/ followed by 10 characters")


def clean_page_url(raw: str | None) -> str | None:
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
    if parts.scheme.lower() not in ("http", "https") or (parts.hostname or "").lower() not in ALLOWED_HOSTS:
        raise AmazonUrlError("The page link must be an Amazon.com address (for example a www.amazon.com page)")
    if parts.username or parts.password:
        raise AmazonUrlError("The page link must not contain a user name or password")
    return urlunsplit(("https", parts.hostname.lower(), parts.path or "/", "", ""))
