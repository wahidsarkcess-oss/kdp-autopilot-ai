"""Global AI usage and cost control.

Rules (spec section 6):
* Default maximum external API spend is ZERO.
* External providers are disabled unless ``KDP_EXTERNAL_AI_ENABLED=true``
  *and* a spend cap above zero is set *and* the owner confirms the single
  request. Local providers (manual Claude, Ollama) cost nothing and are
  always allowed.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import CostLimitExceeded, GenerationResult, ProviderKind
from kdp_autopilot.config import Settings
from kdp_autopilot.db.models import AIUsage

MICRO = Decimal(1_000_000)


@dataclass(frozen=True)
class SpendStatus:
    cap_usd: Decimal
    spent_usd: Decimal
    external_enabled: bool

    @property
    def remaining_usd(self) -> Decimal:
        return max(Decimal(0), self.cap_usd - self.spent_usd)


def external_spend_usd(session: Session) -> Decimal:
    micro = session.scalar(
        select(func.coalesce(func.sum(AIUsage.cost_microusd), 0)).where(AIUsage.is_external.is_(True))
    )
    return Decimal(int(micro or 0)) / MICRO


def spend_status(session: Session, settings: Settings) -> SpendStatus:
    return SpendStatus(settings.max_external_api_spend_usd, external_spend_usd(session), settings.external_ai_enabled)


def authorize(
    session: Session,
    settings: Settings,
    *,
    is_external: bool,
    estimated_cost_usd: Decimal | None = None,
    owner_confirmed: bool = False,
) -> None:
    """Raise CostLimitExceeded unless this request is allowed. Local providers always pass."""
    if not is_external:
        return
    if not settings.external_ai_enabled:
        raise CostLimitExceeded("External AI providers are disabled (KDP_EXTERNAL_AI_ENABLED is false).")
    status = spend_status(session, settings)
    if status.cap_usd <= 0:
        raise CostLimitExceeded("The external AI spend cap is $0, so no paid request can be made.")
    if estimated_cost_usd is None:
        raise CostLimitExceeded("A paid request needs a cost estimate before it can run.")
    if estimated_cost_usd < 0:
        raise CostLimitExceeded("A cost estimate cannot be negative.")
    if status.spent_usd + estimated_cost_usd > status.cap_usd:
        raise CostLimitExceeded(
            f"This request (about ${estimated_cost_usd}) would go over the ${status.cap_usd} cap "
            f"(${status.spent_usd} already spent)."
        )
    if not owner_confirmed:
        raise CostLimitExceeded("Every paid request needs the owner's confirmation first.")


def record_usage(session: Session, result: GenerationResult, operation: str) -> AIUsage:
    """Add one ledger row. Local providers are recorded with zero cost."""
    external = result.provider in (ProviderKind.EXTERNAL_API, ProviderKind.OPENROUTER)
    if not external and result.cost_microusd:
        raise ValueError("A local provider cannot have a cost")
    row = AIUsage(
        provider=result.provider.value,
        operation=operation[:100],
        model=(result.model or None) and result.model[:100],
        is_external=external,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cost_microusd=result.cost_microusd,
    )
    session.add(row)
    return row
