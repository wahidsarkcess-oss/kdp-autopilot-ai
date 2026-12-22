"""Provider interface shared by every AI provider."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum


class ProviderKind(str, Enum):
    MANUAL_CLAUDE = "manual_claude"
    OLLAMA = "ollama"
    EXTERNAL_API = "external_api"
    OPENROUTER = "openrouter"


PROVIDER_LABELS = {
    ProviderKind.MANUAL_CLAUDE: "Manual Claude (copy and paste, no API)",
    ProviderKind.OLLAMA: "Ollama (local, optional)",
    ProviderKind.EXTERNAL_API: "External API (disabled)",
    ProviderKind.OPENROUTER: "OpenRouter (optional, free models first)",
}


class ProviderError(RuntimeError):
    """A provider could not produce a result. The message is safe to show to the owner."""


class ProviderUnavailable(ProviderError):
    """The provider cannot be reached or is not configured."""


class CostLimitExceeded(ProviderError):
    """A request was refused by the cost guard."""


@dataclass(frozen=True)
class GenerationRequest:
    """What to ask a model. ``system`` holds the fixed rules, ``prompt`` the task."""

    operation: str
    system: str
    prompt: str
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class GenerationResult:
    """Text a model produced, with whatever usage figures the provider reported.

    Unknown token counts stay ``None``; they are never filled in as zero.
    """

    text: str
    provider: ProviderKind
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_microusd: int = 0
    details: dict[str, object] = field(default_factory=dict)


class AIProvider(ABC):
    """A source of generated text.

    ``is_interactive`` providers (manual Claude) do not answer immediately:
    the owner carries the prompt to Claude and pastes the answer back, so
    ``generate`` is never called on them.
    """

    kind: ProviderKind
    is_external: bool = False
    is_interactive: bool = False

    @abstractmethod
    def generate(self, request: GenerationRequest) -> GenerationResult:
        raise NotImplementedError
