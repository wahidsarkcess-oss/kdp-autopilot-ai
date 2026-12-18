"""Autosaved drafts of long text the owner types or pastes (v0.14.1).

On a phone a page is easily lost: Safari drops a tab it put in the background, a
free host restarts the app, or the sign-in ends. Text pasted from Claude or typed
into the chapter editor would then be gone. So the boxes that hold such text save
it as a draft each time it changes (when the box loses focus), and put it back
when the page is opened again, also after signing in again or on another device.

Drafts are kept in ``user_settings`` under ``draft:<scope>`` as JSON with the
text, the time and an optional ``base`` (for example the revision the editor
started from), so they are part of backups and of the online copy. A draft is
removed when its text is saved for real, when it is discarded, or when it is
emptied. Nothing here is shown to anyone but the signed-in owner.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import UserSetting

PREFIX = "draft:"
MAX_KEY_LENGTH = 100  # user_settings.key
MAX_DRAFT_CHARS = 500_000  # far more than one Claude answer; protects the database from a runaway paste


class DraftError(ValueError):
    """A draft could not be saved (message is shown to the owner as is)."""


@dataclass(frozen=True)
class Draft:
    text: str
    saved_at: datetime
    base: str | None = None


def _key(scope: str) -> str:
    key = PREFIX + scope
    if not scope or len(key) > MAX_KEY_LENGTH:
        raise DraftError(f"Draft names must be 1 to {MAX_KEY_LENGTH - len(PREFIX)} characters.")
    return key


def _row(session: Session, scope: str) -> UserSetting | None:
    return session.scalar(select(UserSetting).where(UserSetting.key == _key(scope)))


def save_draft(session: Session, scope: str, text: str, *, base: str | None = None) -> Draft | None:
    """Keep ``text`` as the draft for ``scope``. Empty text removes the draft (returns None)."""
    text = text or ""
    if not text.strip():
        clear_draft(session, scope)
        return None
    if len(text) > MAX_DRAFT_CHARS:
        raise DraftError(f"This text is too long to keep as a draft ({len(text):,} characters; the limit is "
                         f"{MAX_DRAFT_CHARS:,}).")
    draft = Draft(text=text, saved_at=datetime.now(timezone.utc), base=base)
    value = json.dumps({"text": draft.text, "saved_at": draft.saved_at.isoformat(), "base": base})
    row = _row(session, scope)
    if row is None:
        session.add(UserSetting(key=_key(scope), value=value))
    elif row.value != value:
        row.value = value
    session.flush()
    return draft


def load_draft(session: Session, scope: str) -> Draft | None:
    row = _row(session, scope)
    if row is None:
        return None
    try:
        data = json.loads(row.value)
        saved_at = datetime.fromisoformat(data["saved_at"])
        text = data["text"]
    except (ValueError, KeyError, TypeError):
        return None  # a damaged draft is ignored, never shown half-read
    if not isinstance(text, str) or not text.strip():
        return None
    if saved_at.tzinfo is None:
        saved_at = saved_at.replace(tzinfo=timezone.utc)
    base = data.get("base")
    return Draft(text=text, saved_at=saved_at, base=base if isinstance(base, str) else None)


def clear_draft(session: Session, scope: str) -> bool:
    """Remove the draft. True when there was one."""
    row = _row(session, scope)
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True


def draft_scopes(session: Session) -> list[str]:
    """Every scope that has a draft (for tests and housekeeping)."""
    keys = session.scalars(select(UserSetting.key).where(UserSetting.key.startswith(PREFIX))).all()
    return sorted(k[len(PREFIX):] for k in keys)
