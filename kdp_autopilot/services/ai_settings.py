"""Owner-editable AI settings, stored in ``user_settings`` (no secrets)."""

from __future__ import annotations

import json

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.ai.ollama import OllamaOptions
from kdp_autopilot.db.models import UserSetting
from kdp_autopilot.logging_setup import get_logger
from kdp_autopilot.services.audit import record_audit

OLLAMA_KEY = "ai.ollama_options"
log = get_logger("services.ai_settings")


def load_ollama_options(session: Session) -> OllamaOptions:
    row = session.scalar(select(UserSetting).where(UserSetting.key == OLLAMA_KEY))
    if row is None:
        return OllamaOptions()
    try:
        return OllamaOptions.model_validate(json.loads(row.value))
    except (ValueError, ValidationError):
        log.warning("Stored Ollama settings are invalid; using defaults")
        return OllamaOptions()


def save_ollama_options(session: Session, options: OllamaOptions, *, actor: str = "owner") -> OllamaOptions:
    options = OllamaOptions.model_validate(options.model_dump())
    value = options.model_dump_json()
    row = session.scalar(select(UserSetting).where(UserSetting.key == OLLAMA_KEY))
    if row is None:
        session.add(UserSetting(key=OLLAMA_KEY, value=value))
    else:
        row.value = value
    session.flush()
    record_audit(session, "ollama_settings_saved", actor=actor, entity_type="user_setting", entity_id=OLLAMA_KEY,
                 details=options.model_dump())
    return options
