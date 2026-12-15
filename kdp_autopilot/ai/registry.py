"""Build the provider the owner picked."""

from __future__ import annotations

from kdp_autopilot.ai.base import AIProvider, ProviderKind, ProviderUnavailable
from kdp_autopilot.ai.external import DisabledExternalProvider
from kdp_autopilot.ai.manual import ManualClaudeProvider
from kdp_autopilot.ai.ollama import OllamaOptions, OllamaProvider, Transport
from kdp_autopilot.config import Settings


def build_provider(
    kind: ProviderKind,
    settings: Settings,
    ollama_options: OllamaOptions | None = None,
    transport: Transport | None = None,
) -> AIProvider:
    if kind == ProviderKind.MANUAL_CLAUDE:
        return ManualClaudeProvider()
    if kind == ProviderKind.OLLAMA:
        return OllamaProvider(settings.ollama_base_url, ollama_options or OllamaOptions(), transport)
    if kind == ProviderKind.EXTERNAL_API:
        return DisabledExternalProvider()
    raise ProviderUnavailable(f"Unknown provider {kind}")
