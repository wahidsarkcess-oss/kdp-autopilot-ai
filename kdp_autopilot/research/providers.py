"""Adapter interface for future authorised research-data providers.

The app works with no provider and no Amazon credentials: research comes from
URLs the owner supplies, manual entry and CSV import. A future provider (for
example a licensed data service the owner subscribes to) plugs in here.

Rules every provider must follow:
* Disabled until the owner configures it; ``is_configured`` must be False
  without explicit settings, and a provider must never run by default.
* Return book metadata only, never review text, descriptions or interiors.
* Respect the provider's terms and rate limits; no CAPTCHA solving, proxies
  or authentication bypass.
* Never return sales figures that are not supplied by the provider itself.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable

from kdp_autopilot.domain.enums import SourceType
from kdp_autopilot.research.schemas import CompetitorInput


class ProviderUnavailable(RuntimeError):
    """The provider is not configured or cannot be reached."""


class ResearchDataProvider(ABC):
    """Base class for an authorised data provider."""

    #: Short machine name, for audit entries.
    name: str = "provider"
    #: Shown in the UI.
    display_name: str = "Data provider"
    source_type: SourceType = SourceType.AUTHORIZED_PROVIDER
    #: True only if calls may cost money; such providers also need the cost guard.
    may_charge: bool = False

    @abstractmethod
    def is_configured(self) -> bool:
        """True only when the owner has supplied the settings this provider needs."""

    @abstractmethod
    def lookup_asins(self, asins: Iterable[str]) -> list[CompetitorInput]:
        """Return metadata for the given ASINs. Raise ProviderUnavailable if not configured."""


class ProviderRegistry:
    """Holds the providers the app knows about. Empty by default."""

    def __init__(self) -> None:
        self._providers: dict[str, ResearchDataProvider] = {}

    def register(self, provider: ResearchDataProvider) -> None:
        if provider.name in self._providers:
            raise ValueError(f"provider {provider.name} is already registered")
        self._providers[provider.name] = provider

    def all(self) -> list[ResearchDataProvider]:
        return list(self._providers.values())

    def enabled(self, *, allow_paid: bool = False) -> list[ResearchDataProvider]:
        """Configured providers. Paid ones are left out unless the owner allowed spending."""
        return [p for p in self._providers.values() if p.is_configured() and (allow_paid or not p.may_charge)]


def default_registry() -> ProviderRegistry:
    """The registry used by the app. No providers ship with Phase 2."""
    return ProviderRegistry()
