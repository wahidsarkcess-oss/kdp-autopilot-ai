"""The note beside the app's KDP numbers: when the owner last compared them with KDP's own help pages."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import rules_age as ra
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui.research_pages import _flash


def rules_freshness(ctx: AppContext, kind: str, key: str) -> None:
    """When the owner last compared these KDP numbers with KDP's help pages, and a button to record today."""
    with session_scope(ctx.session_factory) as session:
        fresh = ra.freshness(session, kind)
    if fresh.status == ra.OK:
        st.caption(f":material/verified: {fresh.message}")
    else:
        st.warning(fresh.message, icon=":material/schedule:")
    if st.button("I checked these against KDP's help pages today", key=key, icon=":material/event_available:"):
        with session_scope(ctx.session_factory) as session:
            ra.mark_verified(session, kind)
        _flash("Recorded. Check again whenever KDP announces changes, and at least every six months.")

