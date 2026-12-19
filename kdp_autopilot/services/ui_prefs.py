"""Display preferences the owner chooses in Settings (non-secret, stored in the database).

Kept in the database rather than the browser, so the choice is the same on the phone and the computer, and it
is part of the backup and the online copy like every other setting.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import UserSetting

FULL_MENU_KEY = "ui.full_menu"


def full_menu(session: Session) -> bool:
    """True when the owner wants every page in the menu, without the "View more" button."""
    row = session.scalar(select(UserSetting).where(UserSetting.key == FULL_MENU_KEY))
    return row is not None and row.value == "1"


def set_full_menu(session: Session, on: bool) -> None:
    row = session.scalar(select(UserSetting).where(UserSetting.key == FULL_MENU_KEY))
    value = "1" if on else "0"
    if row is None:
        session.add(UserSetting(key=FULL_MENU_KEY, value=value))
    elif row.value != value:
        row.value = value
