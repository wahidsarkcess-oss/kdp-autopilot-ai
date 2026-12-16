"""Page renderers. Each function draws one page from real data."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot import APP_NAME, CURRENT_PHASE, __version__, backup
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.services.audit import recent_audit_entries, record_audit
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
    nav = st.session_state.get("_nav_pages") or {}
    if "create-book" in nav:
        with st.container(border=True):
            st.markdown("**Want to make a book?** The guided page takes you from a topic to finished book files, "
                        "one step at a time.")
            st.page_link(nav["create-book"], label="Create a book", icon=":material/auto_stories:")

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
    config_tab, backup_tab, security_tab = st.tabs(["Configuration", "Backups", "Security"])
    with config_tab:
        _render_configuration(ctx)
    with backup_tab:
        _render_backups(ctx)
    with security_tab:
        _render_security(ctx)


def _render_configuration(ctx: AppContext) -> None:
    st.caption("Change values with environment variables or a local .env file, then restart the app.")
    rows = [{"Setting": k, "Value": v} for k, v in ctx.settings.public_summary().items()]
    st.dataframe(rows, hide_index=True, width="stretch")
    st.markdown(
        "- External (paid) AI providers are **off** and the spend cap is **$0** unless you change both on purpose.\n"
        "- This app never asks for or stores Amazon or KDP passwords.\n"
        "- The owner password protects every page and every approval. It is stored only as a salted hash; change it "
        "on the Publishing Manager page or with `python -m kdp_autopilot.owner_cli`.\n"
        "- Optional API keys, if ever needed, are read only from environment variables."
    )


def _size(n: int) -> str:
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


DOWNLOAD_LIMIT = 500 * 1024 * 1024


def _render_backups(ctx: AppContext) -> None:
    settings = ctx.settings
    if notice := st.session_state.pop("backup_notice", None):
        st.success(notice)
    st.caption(
        "A full backup is one zip file with the database and every manuscript, cover, production and listing file. "
        f"It is saved in {settings.full_backup_dir}. "
        + (f"One is made automatically each day when the app starts; the newest {settings.backup_keep} are kept. "
           if settings.auto_backup else "Automatic daily backups are off. ")
        + "Backups hold your private work and are not encrypted, so keep copies somewhere private."
    )
    if st.button("Create a full backup now", type="primary", icon=":material/backup:"):
        try:
            path = backup.create_backup(settings, "manual")
            backup.prune_backups(settings)
        except backup.BackupError as exc:
            st.error(str(exc))
        else:
            with session_scope(ctx.session_factory) as session:
                record_audit(session, "backup_created", actor="owner", entity_type="database",
                             details={"file": path.name, "label": "manual"})
            st.session_state["backup_notice"] = f"Backup saved: {path.name}"
            st.rerun()

    items = backup.list_backups(settings)
    if not items:
        st.info("No full backups yet.")
    else:
        st.dataframe(
            [{"Made (UTC)": f"{b.created_at:%Y-%m-%d %H:%M}", "Kind": b.label, "Size": _size(b.size),
              "File": b.path.name} for b in items],
            hide_index=True, width="stretch",
        )
        names = [b.path.name for b in items]
        chosen = st.selectbox("Backup", names, key="backup_pick")
        info = items[names.index(chosen)]
        c1, c2 = st.columns(2)
        if c1.button("Check this backup", icon=":material/verified:"):
            result = backup.verify_backup(info.path)
            if result.ok:
                st.success(f"{chosen} passed every check: all file hashes match and the database is intact "
                           f"(schema v{result.schema_version}).")
            else:
                st.error(f"{chosen} failed its checks: " + " ".join(result.problems))
        if info.size > DOWNLOAD_LIMIT:
            c2.caption("Too large to download in the browser. Copy it from the backup folder on this computer.")
        elif c2.button("Prepare download", icon=":material/download:"):
            st.session_state["backup_download"] = (chosen, info.path.read_bytes())
            with session_scope(ctx.session_factory) as session:
                record_audit(session, "backup_downloaded", actor="owner", entity_type="database",
                             details={"file": chosen})
        ready = st.session_state.get("backup_download")
        if ready and ready[0] == chosen:
            st.download_button("Download the backup", ready[1], file_name=ready[0], mime="application/zip")

    with st.expander("How to restore a backup"):
        st.markdown(
            "Restoring replaces the current database and files, so it is done on the computer running the app, "
            "with the app stopped:\n\n"
            "1. Close the window where the app is running and wait two minutes.\n"
            "2. On Windows, double-click `scripts\\windows\\restore.bat` and drag the backup file into the "
            "window, or run `python -m kdp_autopilot.backup_cli restore <backup file>`.\n"
            "3. Type RESTORE when asked. Your current data is backed up and moved to a `restore-previous-...` "
            "folder first; nothing is deleted.\n"
            "4. Start the app again and sign in with the owner password saved in that backup.\n\n"
            "To check a backup file without changing anything: `python -m kdp_autopilot.backup_cli verify <file>`."
        )


def _render_security(ctx: AppContext) -> None:
    from kdp_autopilot.deploy_check import run_deploy_checks

    st.caption("Checks to pass before other devices (such as your iPhone) can reach the app. "
               "See docs/DEPLOYMENT.md and SECURITY.md in the project folder.")
    report = run_deploy_checks(ctx.settings)
    for check in report.checks:
        st.markdown(f"**{check.name}** {STATUS_BADGE[check.status]}  \n{check.detail}")
    st.markdown(
        "**What protects your data**\n\n"
        "- Every page needs the owner password; five wrong tries lock sign-in for five minutes.\n"
        "- Sessions end after 30 idle minutes or 8 hours, on sign-out, or when the password changes.\n"
        "- Approving a book needs the password typed again.\n"
        "- The app listens on this computer only unless you start it with the home Wi-Fi script.\n"
        "- Uploads are limited by type and size and checked by content; file names are cleaned.\n"
        "- Every sign-in, approval, backup and change is in the audit log (System Health page)."
    )


def render_planned(section: Section) -> None:
    st.title(section.title)
    st.info(f"Not built yet. This section arrives in Phase {section.phase}.")
    st.markdown(f"**What it will do:** {section.summary}")
