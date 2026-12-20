"""When the owner last compared the app's KDP numbers with KDP's own help pages.

KDP changes its limits, royalty rates and printing costs from time to time, and the app cannot fetch them (it never
scrapes Amazon). So the owner checks them by hand and records the day here. A date older than ``MAX_AGE_DAYS``, or
none at all, shows as a warning beside the numbers: never as a pass, and it never blocks anything on its own.

The date is kept in its own setting, not inside the rules, so recording it does not change the saved rules (each
listing compares its copy of the rules with the current ones, and a change there would make every listing stale).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import UserSetting
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
MAX_AGE_DAYS = 180
LISTING, SPEC = "listing", "spec"
LABELS = {LISTING: "KDP listing rules (limits, royalty rates, printing costs)",
          SPEC: "KDP print spec profile (trim sizes, page limits, paper)"}
OK, OLD, NEVER = "OK", "OLD", "NEVER"
_KEY = "rules.verified_on:"


@dataclass(frozen=True)
class Freshness:
    kind: str
    verified_on: date | None
    age_days: int | None
    status: str  # OK, OLD or NEVER

    @property
    def message(self) -> str:
        label = LABELS[self.kind]
        if self.status == NEVER:
            return (f"You have not yet recorded checking the {label} against KDP's current help pages. "
                    "Compare them before you publish, then record the date.")
        if self.status == OLD:
            return (f"You last checked the {label} against KDP's help pages on {self.verified_on:%d %b %Y}, "
                    f"{self.age_days} days ago. KDP may have changed them: check again before you publish.")
        return f"You checked the {label} against KDP's help pages on {self.verified_on:%d %b %Y}."


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _row(session: Session, kind: str) -> UserSetting | None:
    if kind not in LABELS:
        raise ValueError(f"Unknown rules kind: {kind}")
    return session.scalar(select(UserSetting).where(UserSetting.key == _KEY + kind))


def verified_on(session: Session, kind: str) -> date | None:
    row = _row(session, kind)
    if row is None:
        return None
    try:
        return date.fromisoformat(row.value)
    except ValueError:
        return None  # an unreadable date counts as never checked, not as a pass


def freshness(session: Session, kind: str, today: date | None = None) -> Freshness:
    when = verified_on(session, kind)
    if when is None:
        return Freshness(kind, None, None, NEVER)
    age = ((today or _today()) - when).days
    return Freshness(kind, when, age, OLD if age > MAX_AGE_DAYS or age < 0 else OK)


def mark_verified(session: Session, kind: str, *, today: date | None = None, actor: str = OWNER) -> date:
    """Record that the owner compared these numbers with KDP's help pages today (audited)."""
    day = today or _today()
    row = _row(session, kind)
    before = row.value if row else None
    if row is None:
        session.add(UserSetting(key=_KEY + kind, value=day.isoformat()))
    else:
        row.value = day.isoformat()
    record_audit(session, "kdp_rules_verified", actor=actor, entity_type="setting", entity_id=_KEY + kind,
                 details={"before": before, "after": day.isoformat()})
    session.flush()
    return day
