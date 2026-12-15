"""Page renderers. Each function draws one page from real data."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot import APP_NAME, CURRENT_PHASE, __version__
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.services.audit import recent_audit_entries
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.health import HealthReport, run_health_checks
from kdp_autopilot.services.stats import dashboard_stats
from kdp_autopilot.ui.navigation import PHASES, Section

STATUS_BADGE = {
    CheckStatus.PASS: ":green-badge[PASS]",
    CheckStatus.WARNING: ":orange-badge[WARNING]",
    CheckStatus.FAIL: ":red-badge[FAIL]",
    CheckStatus.NOT_EVALUABLE: ":gray-badge[NOT EVALUABLE]",
}


def _health_summary(report: HealthReport) -> None:
    counts = report.counts()
    text = (
        f"{counts[CheckStatus.PASS]} passed, {counts[CheckStatus.WARNING]} warnings, "
        f"{counts[CheckStatus.FAIL]} failed, {counts[CheckStatus.NOT_EVALUABLE]} not evaluable"
    )
    overall = report.overall
    if overall == CheckStatus.FAIL:
        st.error(f"System status: FAIL. {text}.")
    elif overall in (CheckStatus.WARNING, CheckStatus.NOT_EVALUABLE):
        st.warning(f"System status: {overall.value}. {text}.")
    else:
        st.success(f"System status: PASS. {text}.")


def render_dashboard(ctx: AppContext) -> None:
    st.title("Dashboard")
    st.caption(f"{APP_NAME} v{__version__} · Phases 1-{CURRENT_PHASE} built · Marketplace: {ctx.settings.marketplace}")

    with session_scope(ctx.session_factory) as session:
        stats = dashboard_stats(session)

    cols = st.columns(4)
    cols[0].metric("Book projects", stats.projects)
    cols[1].metric("Niches", stats.niches)
    cols[2].metric("Competitors recorded", stats.competitors)
    cols[3].metric("External AI spend", f"${stats.external_ai_spend_usd:.2f}")

    _health_summary(run_health_checks(ctx.settings, ctx.engine))
    st.caption("Full details are on the System Health page.")

    st.subheader("Build progress")
    st.progress(CURRENT_PHASE / len(PHASES), text=f"Phase {CURRENT_PHASE} of {len(PHASES)}")
    rows = [
        {"Phase": n, "Area": name, "Status": "Built" if n <= CURRENT_PHASE else "Planned"}
        for n, name in PHASES
    ]
    st.dataframe(rows, hide_index=True, width="stretch")

    st.info(
        "Nothing is ever published automatically. Every book needs your explicit approval, "
        "and you submit it yourself on the official KDP website."
    )


def render_health(ctx: AppContext) -> None:
    st.title("System Health")
    report = run_health_checks(ctx.settings, ctx.engine)
    _health_summary(report)
    for check in report.checks:
        with st.container(border=True):
            st.markdown(f"**{check.name}** {STATUS_BADGE[check.status]}")
            st.caption(check.detail)

    st.subheader("Recent audit log")
    with session_scope(ctx.session_factory) as session:
        entries = recent_audit_entries(session, limit=20)
        rows = [
            {
                "When (UTC)": e.occurred_at.strftime("%Y-%m-%d %H:%M:%S"),
                "Actor": e.actor,
                "Action": e.action,
                "Entity": f"{e.entity_type or ''} {e.entity_id or ''}".strip(),
            }
            for e in entries
        ]
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.caption("No audit entries yet.")
    if st.button("Re-run checks", icon=":material/refresh:"):
        st.rerun()


def render_settings(ctx: AppContext) -> None:
    st.title("Settings")
    st.caption("Read-only in Phase 1. Change values with environment variables or a local .env file, then restart.")
    rows = [{"Setting": k, "Value": v} for k, v in ctx.settings.public_summary().items()]
    st.dataframe(rows, hide_index=True, width="stretch")
    st.markdown(
        "- External (paid) AI providers are **off** and the spend cap is **$0** unless you change both on purpose.\n"
        "- This app never asks for or stores Amazon or KDP passwords.\n"
        "- The owner password (for approving publication) is set, used and changed on the Publishing Manager "
        "page. It is stored only as a salted hash.\n"
        "- Optional API keys, when later phases need them, are read only from environment variables."
    )


def render_planned(section: Section) -> None:
    st.title(section.title)
    st.info(f"Not built yet. This section arrives in Phase {section.phase}.")
    st.markdown(f"**What it will do:** {section.summary}")
