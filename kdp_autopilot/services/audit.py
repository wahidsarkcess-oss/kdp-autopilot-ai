"""Audit trail helpers."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import AuditLog
from kdp_autopilot.logging_setup import redact

SYSTEM_ACTOR = "system"


def record_audit(
    session: Session,
    action: str,
    *,
    actor: str = SYSTEM_ACTOR,
    entity_type: str | None = None,
    entity_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    """Add an audit entry to the session. The caller's transaction commits it.

    Details are stored as JSON with secret-looking values redacted.
    """
    if not action or not action.strip():
        raise ValueError("audit action is required")
    payload = redact(json.dumps(details, default=str, sort_keys=True)) if details else None
    entry = AuditLog(
        actor=actor, action=action.strip(), entity_type=entity_type, entity_id=entity_id, details=payload
    )
    session.add(entry)
    return entry


def recent_audit_entries(session: Session, limit: int = 20) -> list[AuditLog]:
    stmt = select(AuditLog).order_by(AuditLog.occurred_at.desc(), AuditLog.id.desc()).limit(limit)
    return list(session.scalars(stmt))
