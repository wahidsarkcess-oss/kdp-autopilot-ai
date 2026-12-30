"""Display preferences the owner chooses in Settings (non-secret, stored in the database).

Kept in the database rather than the browser, so the choice is the same on the phone and the computer, and it
is part of the backup and the online copy like every other setting.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import UserSetting

# v0.32 made the short menu the normal one. The older choice ("ui.full_menu", v0.18) was about a "View more" button
# that is gone, so it is neither read nor changed: an older version of the app still finds it.
EVERY_PAGE_KEY = "ui.menu_every_page"


def every_page(session: Session) -> bool:
    """True when the owner chose to have every page in the menu, not the short menu. Off until they choose it."""
    row = session.scalar(select(UserSetting).where(UserSetting.key == EVERY_PAGE_KEY))
    return row is not None and row.value == "1"


def set_every_page(session: Session, on: bool) -> None:
    row = session.scalar(select(UserSetting).where(UserSetting.key == EVERY_PAGE_KEY))
    value = "1" if on else "0"
    if row is None:
        session.add(UserSetting(key=EVERY_PAGE_KEY, value=value))
    elif row.value != value:
        row.value = value


THEME_KEY = "ui.theme"
THEMES = ("light", "dark")


def theme(session: Session) -> str | None:
    """The owner's light or dark choice (None until they choose: the browser's own setting is used)."""
    row = session.scalar(select(UserSetting).where(UserSetting.key == THEME_KEY))
    return row.value if row is not None and row.value in THEMES else None


def set_theme(session: Session, value: str) -> None:
    if value not in THEMES:
        raise ValueError("The theme is light or dark.")
    row = session.scalar(select(UserSetting).where(UserSetting.key == THEME_KEY))
    if row is None:
        session.add(UserSetting(key=THEME_KEY, value=value))
    elif row.value != value:
        row.value = value
