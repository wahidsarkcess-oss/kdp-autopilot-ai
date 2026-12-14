import pytest

from kdp_autopilot.research.providers import ProviderRegistry, ProviderUnavailable, ResearchDataProvider, default_registry
from kdp_autopilot.research.schemas import CompetitorInput


class FakeProvider(ResearchDataProvider):
    name = "fake"

    def __init__(self, configured=False, may_charge=False):
        self._configured = configured
        self.may_charge = may_charge

    def is_configured(self):
        return self._configured

    def lookup_asins(self, asins):
        if not self._configured:
            raise ProviderUnavailable("not configured")
        return [CompetitorInput(title=f"Synthetic {a}", asin=a) for a in asins]


def test_app_ships_with_no_providers():
    assert default_registry().all() == [] and default_registry().enabled() == []


def test_unconfigured_and_paid_providers_stay_off():
    registry = ProviderRegistry()
    registry.register(FakeProvider(configured=False))
    assert registry.enabled() == []
    paid = ProviderRegistry()
    paid.register(FakeProvider(configured=True, may_charge=True))
    assert paid.enabled() == [] and len(paid.enabled(allow_paid=True)) == 1


def test_provider_contract():
    provider = FakeProvider(configured=True)
    assert provider.lookup_asins(["B0TEST0001"])[0].asin == "B0TEST0001"
    with pytest.raises(ProviderUnavailable):
        FakeProvider().lookup_asins(["B0TEST0001"])
    registry = ProviderRegistry()
    registry.register(provider)
    with pytest.raises(ValueError):
        registry.register(FakeProvider())
    with pytest.raises(TypeError):
        ResearchDataProvider()  # abstract
