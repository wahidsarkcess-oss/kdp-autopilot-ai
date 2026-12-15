"""Placeholder for future optional paid API providers.

No paid provider ships with the app. This class exists so the rest of the
code has one place to plug one in later; as shipped it refuses every request,
even if external AI were enabled, because it has no client and no pricing.
"""

from __future__ import annotations

from kdp_autopilot.ai.base import AIProvider, GenerationRequest, GenerationResult, ProviderKind, ProviderUnavailable


class DisabledExternalProvider(AIProvider):
    kind = ProviderKind.EXTERNAL_API
    is_external = True

    def generate(self, request: GenerationRequest) -> GenerationResult:
        raise ProviderUnavailable("No external AI provider is installed. Use manual Claude mode or Ollama.")
