import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

import kdp_autopilot.research.keyword_intelligence as keyword_module
from kdp_autopilot.research.keyword_intelligence import (CsvKeywordMetricsProvider, DataForSEOKeywordProvider,
                                                          DataForSEOProviderError, KeywordDataError, KeywordMetric,
                                                          mine_keywords)


def provider(text: str) -> CsvKeywordMetricsProvider:
    return CsvKeywordMetricsProvider("metrics.csv", text.encode())


def test_keyword_mining_computes_title_density_and_documented_score():
    source = provider("keyword,monthly_searches\ncontainer gardening,1000\ncontainer gardening for beginners,10000\n"
                      "small container gardening,500\nraised bed gardening,9000\n")
    results = mine_keywords("container gardening", source, [
        "Container Gardening for Beginners", "Small Container Gardening Ideas", "Apartment Garden Plan",
    ])
    assert [r.phrase for r in results] == ["container gardening for beginners", "small container gardening"]
    first, second = results
    assert (first.title_density, first.title_density_percent, first.competitor_title_count) == (1, 33.3, 3)
    expected = round(100 * math.sqrt(1 * (1 / 2)), 1)
    assert first.opportunity_score == expected
    assert second.title_density == 1


def test_keyword_score_is_withheld_without_competitor_title_sample():
    result = mine_keywords("garden", provider("phrase,volume\ncontainer garden,500\n"), [])[0]
    assert result.opportunity_score is None and result.title_density is None


def test_keyword_csv_rejects_duplicate_phrases_and_non_integer_volume():
    with pytest.raises(KeywordDataError, match="duplicate"):
        provider("keyword,volume\ncontainer gardening,10\nContainer Gardening,20\n")
    with pytest.raises(KeywordDataError, match="whole number"):
        provider("keyword,volume\ncontainer gardening,1.5\n")


def test_keyword_provider_requires_seed_and_long_tail_phrase():
    source = provider("keyword,volume\ngardening,1000\ngardening tools,500\n")
    assert [x.phrase for x in source.suggestions("gardening")] == ["gardening tools"]
    with pytest.raises(KeywordDataError, match="seed"):
        source.suggestions("  ")


def test_keyword_csv_is_bounded_and_requires_expected_columns():
    with pytest.raises(KeywordDataError, match="needs a keyword"):
        provider("name,metric\nhello,2\n")
    with pytest.raises(KeywordDataError, match="larger"):
        CsvKeywordMetricsProvider("metrics.csv", b"x" * (2 * 1024 * 1024 + 1))


def test_dataforseo_adapter_uses_live_endpoint_and_maps_google_volume():
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"status_code": 20000, "tasks": [{"status_code": 20000, "result": [
                {"keyword": "container gardening for beginners", "search_volume": 8100},
                {"keyword": "raised bed gardening", "search_volume": 1200},
                {"keyword": "container gardening", "search_volume": 10000},
                {"keyword": "container gardening plan", "search_volume": None},
            ]}]}

    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    provider = DataForSEOKeywordProvider("api-user", "api-pass", post=post)
    rows = provider.suggestions("container gardening")
    assert [(r.phrase, r.monthly_searches) for r in rows] == [("container gardening for beginners", 8100)]
    url, kwargs = calls[0]
    assert url == provider.ENDPOINT
    assert kwargs["auth"] == ("api-user", "api-pass")
    assert kwargs["json"][0]["location_code"] == 2840
    assert kwargs["timeout"] == 20


def test_dataforseo_adapter_without_credentials_fails_clearly_without_calling_api():
    def should_not_run(*_args, **_kwargs):
        raise AssertionError("request should not happen without credentials")

    provider = DataForSEOKeywordProvider(None, None, post=should_not_run)
    with pytest.raises(DataForSEOProviderError, match="KDP_DATAFORSEO_LOGIN and KDP_DATAFORSEO_PASSWORD") as error:
        provider.suggestions("container gardening")
    assert error.value.code == "missing_credentials"


@pytest.mark.parametrize("status", [401, 403])
def test_dataforseo_invalid_credentials_are_distinct_and_never_echoed(status, caplog):
    login, password = "secret-login-value", "secret-password-value"

    def reject(*_args, **_kwargs):
        raise requests.HTTPError("provider echoed secret-login-value secret-password-value",
                                 response=SimpleNamespace(status_code=status))

    provider = DataForSEOKeywordProvider(login, password, post=reject)
    with pytest.raises(DataForSEOProviderError) as error:
        provider.suggestions("container gardening")
    assert error.value.code == "invalid_credentials"
    assert f"HTTP {status}" in str(error.value)
    assert login not in str(error.value) and password not in str(error.value)
    assert login not in caplog.text and password not in caplog.text


def test_dataforseo_timeout_is_explicit_unavailable_error():
    login, password = "secret-login-value", "secret-password-value"

    def timeout(*_args, **_kwargs):
        raise requests.Timeout("provider echoed secret-login-value secret-password-value")

    provider = DataForSEOKeywordProvider(login, password, post=timeout)
    with pytest.raises(DataForSEOProviderError, match="timed out after 20 seconds") as error:
        provider.suggestions("container gardening")
    assert error.value.code == "timeout"
    assert "unavailable" in str(error.value)
    assert login not in str(error.value) and password not in str(error.value)


def test_dataforseo_rate_limit_is_shared_by_adapter_instances(monkeypatch):
    keyword_module._DATAFORSEO_RECENT_CALLS.clear()
    monkeypatch.setattr(keyword_module, "DATAFORSEO_MAX_CALLS_PER_MINUTE", 1)

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"status_code": 20000, "tasks": [{"status_code": 20000, "result": [
                {"keyword": "container gardening for beginners", "search_volume": 100},
            ]}]}

    calls = []
    first = DataForSEOKeywordProvider("user1", "pass1", post=lambda *_a, **_k: (calls.append("first") or Response()))
    second = DataForSEOKeywordProvider("user2", "pass2", post=lambda *_a, **_k: calls.append("second"))
    try:
        assert first.suggestions("container gardening")[0].monthly_searches == 100
        with pytest.raises(DataForSEOProviderError) as error:
            second.suggestions("container gardening")
        assert error.value.code == "rate_limited"
        assert calls == ["first"]
    finally:
        keyword_module._DATAFORSEO_RECENT_CALLS.clear()


def test_dataforseo_parses_sanitized_live_response_fixture():
    fixture_path = Path(__file__).parent / "fixtures" / "dataforseo_google_ads_live.json"
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return payload

    rows = DataForSEOKeywordProvider("fixture-user", "fixture-password", post=lambda *_a, **_k: Response()).suggestions("adsense")
    assert rows == [KeywordMetric("average page rpm adsense", 10), KeywordMetric("adsense rpm average", 20)]
