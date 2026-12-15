"""AI provider layer: manual Claude, Ollama (mocked, never a real server), disabled external, cost guard."""

from __future__ import annotations

import json
import urllib.error
from decimal import Decimal

import pytest

from kdp_autopilot.ai import cost
from kdp_autopilot.ai.base import (
    CostLimitExceeded,
    GenerationRequest,
    GenerationResult,
    ProviderError,
    ProviderKind,
    ProviderUnavailable,
)
from kdp_autopilot.ai.external import DisabledExternalProvider
from kdp_autopilot.ai.manual import MAX_PASTE_CHARS, ManualClaudeProvider, format_prompt_for_copy
from kdp_autopilot.ai.ollama import OllamaOptions, OllamaProvider, validate_base_url
from kdp_autopilot.ai.registry import build_provider
from kdp_autopilot.config import Settings
from kdp_autopilot.db.models import AIUsage
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services.ai_settings import load_ollama_options, save_ollama_options

REQ = GenerationRequest("TEST", "Rules here", "Task here", max_output_tokens=500)


class FakeOllama:
    """Records calls and answers like an Ollama server."""

    def __init__(self, *, models=("llama3.2:latest",), response="Generated text.", fail=None, status=200,
                 generate_payload=None):
        self.calls = []
        self.models, self.response, self.fail, self.status = models, response, fail, status
        self.generate_payload = generate_payload

    def __call__(self, method, url, body, timeout):
        self.calls.append((method, url, body, timeout))
        if self.fail is not None:
            raise self.fail
        if url.endswith("/api/version"):
            return 200, b'{"version": "0.9.0"}'
        if url.endswith("/api/tags"):
            return 200, json.dumps({"models": [{"name": m} for m in self.models]}).encode()
        if url.endswith("/api/generate"):
            payload = self.generate_payload or {"model": body["model"], "response": self.response, "done": True,
                                                "prompt_eval_count": 120, "eval_count": 40, "done_reason": "stop"}
            return self.status, json.dumps(payload).encode()
        return 404, b"{}"


def provider(fake, **opts):
    return OllamaProvider("http://localhost:11434", OllamaOptions(model="llama3.2", **opts), transport=fake)


# --- manual Claude --------------------------------------------------------------------

def test_manual_prompt_is_self_contained():
    text = format_prompt_for_copy(REQ)
    assert text.startswith("Rules here") and "Task here" in text


def test_manual_accepts_and_checks_pasted_text():
    result = ManualClaudeProvider.accept_pasted("  answer  ")
    assert result.text == "answer" and result.provider == ProviderKind.MANUAL_CLAUDE and result.cost_microusd == 0
    for bad in ("", "   ", "x" * (MAX_PASTE_CHARS + 1), "a\x00b"):
        with pytest.raises(ProviderError):
            ManualClaudeProvider.accept_pasted(bad)


def test_manual_provider_is_local_and_interactive():
    p = ManualClaudeProvider()
    assert p.is_interactive and not p.is_external


# --- Ollama ---------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["http://localhost:11434", "http://127.0.0.1:11434/", "http://192.168.1.20:11434",
                                 "http://10.0.0.5:11434", "http://[::1]:11434"])
def test_ollama_accepts_local_and_private_addresses(url):
    assert validate_base_url(url).startswith("http")


@pytest.mark.parametrize("url", ["https://api.example.com", "http://8.8.8.8:11434", "http://ollama.example.com",
                                 "http://user:pw@localhost:11434", "http://localhost:11434/api", "ftp://localhost",
                                 "http://0.0.0.0:11434", "http://localhost:11434/?x=1"])
def test_ollama_refuses_public_or_odd_addresses(url):
    with pytest.raises(ProviderUnavailable):
        validate_base_url(url)


def test_ollama_generate_sends_settings_and_reads_usage():
    fake = FakeOllama()
    result = provider(fake, context_length=4096, temperature=0.3, max_output_tokens=1000).generate(REQ)
    method, url, body, timeout = fake.calls[-1]
    assert (method, url) == ("POST", "http://localhost:11434/api/generate")
    assert body["stream"] is False and body["system"] == "Rules here" and body["prompt"] == "Task here"
    assert body["options"] == {"num_ctx": 4096, "temperature": 0.3, "top_p": 0.9, "num_predict": 500}
    assert result.text == "Generated text." and result.input_tokens == 120 and result.output_tokens == 40
    assert result.provider == ProviderKind.OLLAMA and result.cost_microusd == 0


def test_ollama_flags_length_cutoff_and_keeps_unknown_tokens_unknown():
    fake = FakeOllama(generate_payload={"model": "m", "response": "Partial", "done_reason": "length"})
    result = provider(fake).generate(REQ)
    assert result.details["truncated"] is True and result.input_tokens is None and result.output_tokens is None


@pytest.mark.parametrize("error", [urllib.error.URLError("Connection refused"), ConnectionRefusedError(),
                                   TimeoutError()])
def test_ollama_unavailable_fails_gracefully(error):
    p = provider(FakeOllama(fail=error))
    with pytest.raises(ProviderUnavailable):
        p.generate(REQ)
    report = p.test_connection()
    assert report.reachable is False and report.message


def test_ollama_missing_model_message():
    fake = FakeOllama(status=404, generate_payload={"error": "model 'llama3.2' not found"})
    with pytest.raises(ProviderUnavailable, match="ollama pull llama3.2"):
        provider(fake).generate(REQ)


def test_ollama_bad_replies_are_errors():
    for payload in ({"response": ""}, {"nothing": True}):
        with pytest.raises(ProviderError):
            provider(FakeOllama(generate_payload=payload)).generate(REQ)

    def garbage(*_):
        return 200, b"<html>not json</html>"

    with pytest.raises(ProviderError, match="not valid JSON"):
        provider(garbage).generate(REQ)


def test_ollama_needs_a_model():
    p = OllamaProvider("http://localhost:11434", OllamaOptions(), transport=FakeOllama())
    with pytest.raises(ProviderUnavailable, match="Choose an Ollama model"):
        p.generate(REQ)


def test_ollama_connection_test_and_model_detection():
    report = provider(FakeOllama(models=("llama3.2:latest", "qwen2.5:7b"))).test_connection()
    assert report.reachable and report.version == "0.9.0" and report.configured_model_available is True
    report = provider(FakeOllama(models=("qwen2.5:7b",))).test_connection()
    assert report.reachable and report.configured_model_available is False and "not installed" in report.message
    report = provider(FakeOllama(models=())).test_connection()
    assert "no models installed" in report.message


def test_ollama_options_validation():
    with pytest.raises(ValueError):
        OllamaOptions(model="bad model; rm -rf")
    with pytest.raises(ValueError):
        OllamaOptions(context_length=100)
    with pytest.raises(ValueError):
        OllamaOptions(temperature=3)


def test_ollama_settings_persist(session_factory):
    with session_scope(session_factory) as s:
        assert load_ollama_options(s) == OllamaOptions()
        save_ollama_options(s, OllamaOptions(model="llama3.2", context_length=16384))
    with session_scope(session_factory) as s:
        assert load_ollama_options(s).context_length == 16384
        save_ollama_options(s, OllamaOptions(model="qwen2.5"))
    with session_scope(session_factory) as s:
        assert load_ollama_options(s).model == "qwen2.5"


# --- external and cost guard ----------------------------------------------------------

def test_external_provider_never_runs():
    p = DisabledExternalProvider()
    assert p.is_external
    with pytest.raises(ProviderUnavailable):
        p.generate(REQ)


def test_registry_builds_each_provider():
    settings = Settings(environment="test")
    assert isinstance(build_provider(ProviderKind.MANUAL_CLAUDE, settings), ManualClaudeProvider)
    assert isinstance(build_provider(ProviderKind.OLLAMA, settings), OllamaProvider)
    assert isinstance(build_provider(ProviderKind.EXTERNAL_API, settings), DisabledExternalProvider)


def test_cost_guard_allows_local_and_blocks_external_by_default(session_factory):
    default = Settings(environment="test")
    with session_scope(session_factory) as s:
        cost.authorize(s, default, is_external=False)
        with pytest.raises(CostLimitExceeded, match="disabled"):
            cost.authorize(s, default, is_external=True, estimated_cost_usd=Decimal("0.01"), owner_confirmed=True)


def test_cost_guard_needs_cap_estimate_and_confirmation(session_factory):
    zero_cap = Settings(environment="test", external_ai_enabled=True)
    capped = Settings(environment="test", external_ai_enabled=True, max_external_api_spend_usd=Decimal("1.00"))
    with session_scope(session_factory) as s:
        with pytest.raises(CostLimitExceeded, match=r"\$0"):
            cost.authorize(s, zero_cap, is_external=True, estimated_cost_usd=Decimal("0.01"), owner_confirmed=True)
        with pytest.raises(CostLimitExceeded, match="estimate"):
            cost.authorize(s, capped, is_external=True, owner_confirmed=True)
        with pytest.raises(CostLimitExceeded, match="confirmation"):
            cost.authorize(s, capped, is_external=True, estimated_cost_usd=Decimal("0.10"))
        cost.authorize(s, capped, is_external=True, estimated_cost_usd=Decimal("0.10"), owner_confirmed=True)
        s.add(AIUsage(provider="external_api", operation="t", is_external=True, cost_microusd=950_000))
        s.flush()
        with pytest.raises(CostLimitExceeded, match="over the"):
            cost.authorize(s, capped, is_external=True, estimated_cost_usd=Decimal("0.10"), owner_confirmed=True)


def test_usage_ledger_records_local_calls_at_zero_cost(session_factory):
    with session_scope(session_factory) as s:
        cost.record_usage(s, GenerationResult("t", ProviderKind.OLLAMA, "m", 10, 5), "op")
        with pytest.raises(ValueError):
            cost.record_usage(s, GenerationResult("t", ProviderKind.OLLAMA, cost_microusd=5), "op")
    with session_scope(session_factory) as s:
        row = s.query(AIUsage).one()
        assert (row.provider, row.is_external, row.cost_microusd, row.input_tokens) == ("ollama", False, 0, 10)
        assert cost.external_spend_usd(s) == 0
