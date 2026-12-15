"""Manual Claude-assisted mode.

The app builds a complete, self-contained prompt. The owner copies it into
Claude (any plan, in the browser or app), then pastes Claude's answer back.
The answer is validated before anything is saved. No Claude API key, SDK or
network call is involved, and nothing here assumes Claude Code gives free
runtime API access.
"""

from __future__ import annotations

from kdp_autopilot.ai.base import AIProvider, GenerationRequest, GenerationResult, ProviderError, ProviderKind

MAX_PASTE_CHARS = 400_000


def format_prompt_for_copy(request: GenerationRequest) -> str:
    """One block of text the owner pastes into Claude: rules first, then the task."""
    return f"{request.system.strip()}\n\n---\n\n{request.prompt.strip()}\n"


class ManualClaudeProvider(AIProvider):
    kind = ProviderKind.MANUAL_CLAUDE
    is_external = False
    is_interactive = True

    def generate(self, request: GenerationRequest) -> GenerationResult:  # pragma: no cover - guarded by design
        raise ProviderError("Manual Claude mode has no automatic generation; paste Claude's answer instead.")

    @staticmethod
    def accept_pasted(text: str) -> GenerationResult:
        """Wrap pasted text as a result after basic size checks (content is validated by the caller)."""
        if text is None or not text.strip():
            raise ProviderError("Paste Claude's answer first; the box is empty.")
        if len(text) > MAX_PASTE_CHARS:
            raise ProviderError(f"The pasted answer is longer than {MAX_PASTE_CHARS:,} characters.")
        if "\x00" in text:
            raise ProviderError("The pasted answer contains a NUL byte and was refused.")
        return GenerationResult(text=text.strip(), provider=ProviderKind.MANUAL_CLAUDE, model="claude (manual)")
