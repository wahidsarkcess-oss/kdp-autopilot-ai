"""The Amazon stores the research pages understand, and how each one writes prices and ranks.

Nothing here is fetched. These are the words and money formats the owner's own copied text,
links and CSV files use, so the app can read them for the store a niche is researched in.
Prices are kept in the store's own currency and never converted.
"""

from __future__ import annotations

from dataclasses import dataclass

DEFAULT_MARKETPLACE = "amazon.com"


@dataclass(frozen=True)
class Marketplace:
    domain: str  # "amazon.co.uk"
    label: str  # "Amazon.co.uk (UK)"
    currency: str  # ISO code, "GBP"
    symbols: tuple[str, ...]  # how prices are written, "£"
    decimal_comma: bool  # "12,99 €"
    language: str  # "en", "de", "fr", "es", "it"

    @property
    def name(self) -> str:
        """'Amazon.com', 'Amazon.co.uk', 'Amazon.de'."""
        return "Amazon" + self.domain.removeprefix("amazon")

    @property
    def symbol(self) -> str:
        return self.symbols[0]

    @property
    def hosts(self) -> frozenset[str]:
        return frozenset({self.domain, f"www.{self.domain}", f"m.{self.domain}", f"smile.{self.domain}"})

    def format_price(self, cents: int | None) -> str | None:
        return format_money(cents, self.currency)


MARKETPLACES: dict[str, Marketplace] = {m.domain: m for m in (
    Marketplace("amazon.com", "Amazon.com (US)", "USD", ("$", "US$"), False, "en"),
    Marketplace("amazon.co.uk", "Amazon.co.uk (UK)", "GBP", ("£",), False, "en"),
    Marketplace("amazon.ca", "Amazon.ca (Canada)", "CAD", ("$", "CDN$", "C$", "CA$"), False, "en"),
    Marketplace("amazon.com.au", "Amazon.com.au (Australia)", "AUD", ("$", "A$", "AU$"), False, "en"),
    Marketplace("amazon.de", "Amazon.de (Germany)", "EUR", ("€",), True, "de"),
    Marketplace("amazon.fr", "Amazon.fr (France)", "EUR", ("€",), True, "fr"),
    Marketplace("amazon.es", "Amazon.es (Spain)", "EUR", ("€",), True, "es"),
    Marketplace("amazon.it", "Amazon.it (Italy)", "EUR", ("€",), True, "it"),
)}
MARKETPLACE_CHOICES: tuple[str, ...] = tuple(MARKETPLACES)


_SHOWN_SYMBOL = {"USD": "$", "GBP": "£", "CAD": "CA$", "AUD": "A$", "EUR": "€"}


def format_money(cents: int | None, currency: str | None = "USD") -> str | None:
    """'$14.99', '£7.99', 'CA$14.50', '12,99 €'. Unknown currencies show their code. None stays None."""
    if cents is None:
        return None
    code = (currency or "USD").upper()
    whole, part = divmod(int(cents), 100)
    if code == "EUR":
        return f"{whole},{part:02d} €"
    symbol = _SHOWN_SYMBOL.get(code)
    return f"{symbol}{whole}.{part:02d}" if symbol else f"{whole}.{part:02d} {code}"


def get_marketplace(domain: str | None) -> Marketplace:
    """The marketplace for a stored domain. Unknown or empty values fall back to Amazon.com."""
    key = (domain or "").strip().lower().removeprefix("www.")
    return MARKETPLACES.get(key, MARKETPLACES[DEFAULT_MARKETPLACE])


def marketplace_for_host(host: str) -> Marketplace | None:
    host = (host or "").lower()
    for market in MARKETPLACES.values():
        if host in market.hosts:
            return market
    return None


def all_hosts() -> frozenset[str]:
    hosts: set[str] = set()
    for market in MARKETPLACES.values():
        hosts |= market.hosts
    return frozenset(hosts)


__all__ = ["DEFAULT_MARKETPLACE", "MARKETPLACES", "MARKETPLACE_CHOICES", "Marketplace", "all_hosts", "format_money",
           "get_marketplace", "marketplace_for_host"]
