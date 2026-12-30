"""The list a short-menu entry opens (v0.32): every page of one group, each with a button and one plain line."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.ui.navigation import MORE, Hub, menu
from kdp_autopilot.ui.pages import SETTINGS_TAB, _open_page


def _entries(hub: Hub) -> list[tuple[str, str, str, str, str | None]]:
    """(page key, button label, icon, plain line, Settings tab to open) for each line of the list."""
    entries = [(s.key, s.title, s.icon, s.hint, None) for s in menu()[hub.title]]
    if hub.title == MORE:  # Backups is a tab of Settings; it was hard to find there
        entries.insert(1, ("settings", "Backups", ":material/backup:", "Make, download or restore a backup.", "Backups"))
    return entries


def render_hub(hub: Hub) -> None:
    st.title(hub.title)
    st.caption(hub.summary)
    entries = _entries(hub)
    for start in range(0, len(entries), 2):  # two by two, so a phone stacks them in the menu's order
        for column, (page, label, icon, hint, tab) in zip(st.columns(2), entries[start:start + 2]):
            with column, st.container(key=f"hub_item_{hub.key}_{label.lower().replace(' ', '_')}", gap="xsmall"):
                _open_page(page, label, key=f"hub_{hub.key}_{label}", icon=icon,
                           before=(lambda tab=tab: st.session_state.update({SETTINGS_TAB: tab})) if tab else None)
                st.caption(hint)
