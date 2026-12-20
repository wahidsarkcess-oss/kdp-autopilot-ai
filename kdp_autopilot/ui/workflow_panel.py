"""The sixteen stages of a written book, from research to the KDP status, under its Create a book page.

UI only: every status comes from ``kdp_autopilot.services.workflow``, which reads the records the other pages keep.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import rules_age as ra
from kdp_autopilot.services import workflow as wf
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme

BADGES = {wf.DONE: ("done", "Done"), wf.CURRENT: ("color", "Next"), wf.PROBLEM: ("wait", "Needs attention"),
          wf.TODO: ("", "To do"), wf.OPTIONAL: ("", "Recommended")}


def render_workflow(ctx: AppContext, project_id: str) -> None:
    with session_scope(ctx.session_factory) as session:
        flow = wf.book_workflow(session, project_id, ctx.settings.resolved_data_dir)
        old_rules = [ra.freshness(session, kind) for kind in (ra.LISTING, ra.SPEC)]
    nxt = flow.next_stage
    label = f"The whole way to Amazon: {flow.done} of 16 stages done"
    with st.expander(label, expanded=bool(flow.problems), icon=":material/route:"):
        for problem in flow.problems:
            st.warning(theme.no_images(problem), icon=":material/error:")
        rows = []
        for stage in flow.stages:
            kind, word = BADGES[stage.status]
            badge = theme.pill(word, kind)
            rows.append(f'<div class="kdp-muted" style="margin:0.25rem 0"><b>{stage.number}. '
                        f'{theme.esc(stage.name)}</b> {badge}'
                        + (f"<br>{theme.esc(stage.detail)}" if stage.detail else "") + "</div>")
        st.html("".join(rows))
        for fresh in old_rules:
            if fresh.status != ra.OK:
                st.caption(f":material/schedule: {fresh.message}")
        if nxt is not None:
            theme.link(nxt.page_key, f"Go to stage {nxt.number}: {nxt.name}")
        st.caption("Stages 1 and 2 are recommended, not required. Royalties anywhere in the app are estimates, "
                   "never guaranteed earnings. The app never uploads to KDP: stage 16 is your own step.")
