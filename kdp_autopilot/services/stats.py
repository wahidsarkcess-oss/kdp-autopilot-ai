"""Read-only counts for the dashboard."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import AIUsage, Competitor, Niche, Project, ResearchSource


@dataclass(frozen=True)
class DashboardStats:
    projects: int
    niches: int
    research_sources: int
    competitors: int
    external_ai_spend_usd: Decimal


def dashboard_stats(session: Session) -> DashboardStats:
    def count(model) -> int:
        return int(session.scalar(select(func.count()).select_from(model)) or 0)

    micro = session.scalar(
        select(func.coalesce(func.sum(AIUsage.cost_microusd), 0)).where(AIUsage.is_external.is_(True))
    )
    return DashboardStats(
        projects=count(Project),
        niches=count(Niche),
        research_sources=count(ResearchSource),
        competitors=count(Competitor),
        external_ai_spend_usd=Decimal(int(micro or 0)) / Decimal(1_000_000),
    )
