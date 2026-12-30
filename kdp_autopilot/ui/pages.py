"""Page renderers. Each function draws one page from real data."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone

import streamlit as st

from kdp_autopilot import backup
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.makers.kinds import PAGE_KINDS
from kdp_autopilot.services import home, ui_prefs
from kdp_autopilot.services.audit import recent_audit_entries, record_audit
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.health import HealthReport, run_health_checks
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.navigation import Section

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


# Where a "Continue" button puts the chosen book, so the page it opens shows that book.
SELECT_KEYS = {("text", "create-book"): "cb_select_next", ("coloring", "coloring-book"): "cl_select_next",
               ("puzzle", "puzzle-book"): "pz_select_next", ("journal", "journal-maker"): "jr_select_next",
               ("tracing", "tracing-book"): "tr_select_next",
               **{(kind, "why-book"): "wb_select_next" for kind in PAGE_KINDS}}
_KIND_PILLS = {"coloring": "Coloring", "puzzle": "Puzzles", "journal": "Journal", "tracing": "Tracing"}


def _open_page(page_key: str, label: str, *, key: str, icon: str = ":material/arrow_forward:",
               primary: bool = False, select: tuple[str, str] | None = None,
               before: Callable[[], None] | None = None) -> None:
    """A button that opens another page of the menu (plain text where the menu isn't built, as in tests).

    ``select`` is (book kind, book id): that book is shown when the page opens. ``before`` runs
    just before the other page opens.
    """
    nav = st.session_state.get("_nav_pages") or {}
    if page_key not in nav:
        st.caption(f"→ {label}")
        return
    if st.button(label, key=key, icon=icon, type="primary" if primary else "secondary", width="stretch"):
        if before is not None:
            before()
        if select is not None and (select[0], page_key) in SELECT_KEYS:
            st.session_state[SELECT_KEYS[(select[0], page_key)]] = select[1]
        st.switch_page(nav[page_key])


def _ago(when: datetime | None) -> str:
    if when is None:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    seconds = max(0, int((datetime.now(timezone.utc) - when).total_seconds()))
    if seconds < 60:
        return "just now"
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            n = seconds // size
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    return ""



def _start_cards() -> None:
    left, right = st.columns(2)
    with left, st.container(border=True, key="card_start_book"):
        st.markdown("#### :material/auto_stories: Write a book")
        st.caption("Pick a topic and the app guides you through six steps to a finished interior, cover and "
                   "Kindle file. Claude writes the text with you, free.")
        _open_page("create-book", "Create a book", key="home_create", icon=":material/add:", primary=True)
    with right, st.container(border=True, key="card_start_coloring"):
        st.markdown("#### :material/brush: Make a coloring book")
        st.caption("The app draws mandala, geometric, doodle and quilt pages itself and makes the print PDF and a "
                   "colored cover. No AI or account needed.")
        _open_page("coloring-book", "Make a coloring book", key="home_coloring", icon=":material/add:")
    left, right = st.columns(2)
    with left, st.container(border=True, key="card_start_puzzle"):
        st.markdown("#### :material/extension: Make a puzzle book")
        st.caption("Word searches, sudoku and mazes made by the app itself, with the answers at the back. "
                   "Pick the difficulty and how many.")
        _open_page("puzzle-book", "Make a puzzle book", key="home_puzzle", icon=":material/add:")
    with right, st.container(border=True, key="card_start_journal"):
        st.markdown("#### :material/menu_book: Make a journal or planner")
        st.caption("Guided journals with painted flowers for nurses, new mothers, caregivers and more, or simple "
                   "lined, dotted and planner pages. With a matching cover.")
        _open_page("journal-maker", "Make a journal", key="home_journal", icon=":material/add:")
    with st.container(border=True, key="card_start_tracing"):
        st.markdown("#### :material/gesture: Make a tracing book")
        st.caption("Lines, shapes, letters, numbers and first words for ages 2 to 6, every page and picture drawn by the app. "
                   "Pick a ready-made book, type your author name and it is made.")
        _open_page("tracing-book", "Make a tracing book", key="home_tracing", icon=":material/add:")


def _sales_and_activity(ctx: AppContext) -> None:
    left, right = st.columns(2)
    with session_scope(ctx.session_factory) as session:
        summary = home.sales_summary(session)
        activity = home.recent_activity(session)
    with left, st.container(border=True, key="card_sales"):
        st.markdown("#### :material/monitoring: Sales")
        if summary is None:
            st.caption("No sales yet. Once a book is live, download its report on KDP and import it in Sales "
                       "Analytics to see royalties here.")
            _open_page("sales-analytics", "Open Sales Analytics", key="home_sales")
        else:
            a, b = st.columns(2)
            a.metric(f"Royalties ({summary.currency}, estimated)", summary.money(summary.royalty_micros))
            b.metric("Units sold", "unknown" if summary.units is None else f"{summary.units:,}")
            if summary.latest_month:
                st.caption(f"Latest month imported: {summary.latest_month}, "
                           f"{summary.money(summary.latest_royalty_micros)} estimated.")
            _open_page("sales-analytics", "See all sales", key="home_sales")
    with right, st.container(border=True, key="card_activity"):
        st.markdown("#### :material/history: Recent activity")
        if not activity:
            st.caption("Nothing yet. What you do on your books will show here.")
        for item in activity:
            st.markdown(f"{theme.md(item.text)} :gray[· {_ago(item.when)}]")


def render_dashboard(ctx: AppContext) -> None:
    """Home: the Creator Studio dashboard (ui/studio_page.py)."""
    from kdp_autopilot.ui.studio_page import render_studio

    render_studio(ctx)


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


SETTINGS_TAB = "_settings_tab"  # the tab a link asked for; kept until another page opens (ui/shell.py)


def render_settings(ctx: AppContext) -> None:
    st.title("Settings")
    names = ["Configuration", "AI models", "Backups", "Security"]
    asked = st.session_state.get(SETTINGS_TAB)
    config_tab, ai_tab, backup_tab, security_tab = st.tabs(names, default=asked if asked in names else None)
    with config_tab:
        _render_configuration(ctx)
    with ai_tab:
        from kdp_autopilot.ui.model_manager import render_model_manager

        render_model_manager(ctx)
    with backup_tab:
        _render_backups(ctx)
    with security_tab:
        _render_security(ctx)


def _render_menu_choice(ctx: AppContext) -> None:
    from kdp_autopilot.ui.navigation import all_sections, short_menu

    with session_scope(ctx.session_factory) as session:
        full = ui_prefs.every_page(session)
    st.markdown("**Appearance**")
    from kdp_autopilot.ui import appearance
    appearance.switch(ctx, key="theme_switch_settings")
    st.caption("Light or dark. Saved for every device you use.")
    st.markdown("**Menu**")
    st.caption(f"The short menu has {len(short_menu())} entries, and most of them open a list of pages. Turn this "
               f"on to have all {len(all_sections())} pages in the menu instead.")
    wanted = st.toggle("Always show every page in the menu", value=full, key="settings_full_menu")
    if wanted != full:
        with session_scope(ctx.session_factory) as session:
            ui_prefs.set_every_page(session, wanted)
        st.rerun()


def _render_configuration(ctx: AppContext) -> None:
    _render_menu_choice(ctx)
    st.divider()
    online = ctx.settings.cloud_mode
    st.caption("These values are set in the app's Settings > Secrets on share.streamlit.io. After changing one, "
               "reboot the app there." if online else
               "Change values with environment variables or a local .env file, then restart the app.")
    rows = [{"Setting": k, "Value": v} for k, v in ctx.settings.public_summary().items()]
    st.dataframe(rows, hide_index=True, width="stretch")
    st.markdown(
        "- External (paid) AI providers are **off** and the spend cap is **$0** unless you change both on purpose.\n"
        "- This app never asks for or stores Amazon or KDP passwords.\n"
        "- The owner password protects every page and every approval. It is stored only as a salted hash; change it "
        "on the Publishing Manager page"
        + (" or by changing `KDP_OWNER_PASSWORD` in the app's Secrets and rebooting it.\n" if online else
           " or with `python -m kdp_autopilot.owner_cli`.\n")
        + "- Optional API keys, if ever needed, are read only from "
        + ("the app's Secrets." if online else "environment variables.")
    )


def _size(n: int) -> str:
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


DOWNLOAD_LIMIT = 500 * 1024 * 1024


def _render_backups(ctx: AppContext) -> None:
    from kdp_autopilot.ui import restore_panel

    settings = ctx.settings
    if notice := st.session_state.pop("backup_notice", None):
        st.success(notice)
    if settings.cloud_mode:
        restore_panel.render_online_copy(ctx)
        st.subheader("Backup files")
        st.caption("Backup files made here stay on the online server only until it restarts. Download one to keep "
                   "it on your phone or computer.")
    else:
        st.caption(
            "A full backup is one zip file with the database and every manuscript, cover, production and listing file. "
            f"It is saved in {settings.full_backup_dir}. "
            + (f"One is made automatically each day when the app starts; the newest {settings.backup_keep} are "
               "kept. " if settings.auto_backup else "Automatic daily backups are off. ")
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
            c2.caption("Too large to download in the browser. Your online copy above keeps your work." if
                       settings.cloud_mode else
                       "Too large to download in the browser. Copy it from the backup folder on this computer.")
        elif c2.button("Prepare download", icon=":material/download:"):
            st.session_state["backup_download"] = (chosen, info.path.read_bytes())
            with session_scope(ctx.session_factory) as session:
                record_audit(session, "backup_downloaded", actor="owner", entity_type="database",
                             details={"file": chosen})
        ready = st.session_state.get("backup_download")
        if ready and ready[0] == chosen:
            st.download_button("Download the backup", ready[1], file_name=ready[0], mime="application/zip")

    st.divider()
    restore_panel.render_restore_upload(ctx)
    if settings.cloud_mode:
        return
    with st.expander("Other way to restore: from a command window"):
        st.markdown(
            "You can also restore on the computer running the app, with the app stopped:\n\n"
            "1. Close the window where the app is running and wait two minutes.\n"
            "2. On Windows, double-click `scripts\\windows\\restore.bat` and drag the backup file into the "
            "window, or run `python -m kdp_autopilot.backup_cli restore <backup file>`.\n"
            "3. Type RESTORE when asked. Your current data is backed up and moved to a `restore-previous-...` "
            "folder first; nothing is deleted.\n"
            "4. Start the app again and sign in with the owner password saved in that backup.\n\n"
            "To check a backup file without changing anything: `python -m kdp_autopilot.backup_cli verify <file>`."
        )


def _render_devices(ctx: AppContext) -> None:
    """Devices kept signed in ("keep me signed in on this device"), and a button that signs out everywhere."""
    from kdp_autopilot.services import owner_auth as auth
    from kdp_autopilot.ui import device_cookie
    from kdp_autopilot.ui.kdp_pages import TOKEN_KEY

    st.markdown("**Devices kept signed in**")
    token = st.session_state.get(TOKEN_KEY)
    with session_scope(ctx.session_factory) as session:
        here = auth.current_session(session, token)
        here_id = here.id if here else None
        rows = [{"Device": (r.device or "Unknown device") + (" (this device)" if r.id == here_id else ""),
                 "Signed in": f"{r.created_at:%Y-%m-%d %H:%M} UTC", "Last used": _ago(r.last_seen_at),
                 "Until (if not used)": f"{r.expires_at:%Y-%m-%d} UTC"} for r in auth.remembered_sessions(session)]
    if rows:
        st.dataframe(rows, hide_index=True, width="stretch")
    else:
        st.caption("None. Tick “Keep me signed in on this device” when you sign in to stay signed in on a device "
                   "for 7 days after you last use it.")
    st.caption("Lost a phone, or signed in on a computer that isn't yours? Sign out everywhere. Every device, this "
               "one included, then needs the password again.")
    sure = st.checkbox("Yes, sign out on every device", key="settings_signout_all_sure")
    if st.button("Sign out everywhere", key="settings_signout_all", icon=":material/logout:", disabled=not sure):
        try:
            with session_scope(ctx.session_factory) as session:
                auth.sign_out_everywhere(session, token)
        except auth.AuthError as exc:
            st.error(str(exc))
            return
        from kdp_autopilot import cloud_sync
        from kdp_autopilot.ui.login import NOTICE_KEY

        cloud_sync.save_soon()
        st.session_state.pop(TOKEN_KEY, None)
        device_cookie.forget()
        st.session_state[NOTICE_KEY] = "Signed out on every device."
        st.rerun()


def _render_security(ctx: AppContext) -> None:
    from kdp_autopilot.deploy_check import run_deploy_checks

    if ctx.settings.require_login:
        _render_devices(ctx)
        st.divider()
    online = ctx.settings.cloud_mode
    st.caption("How the online app and your data are protected." if online else
               "Checks to pass before other devices (such as your iPhone) can reach the app. "
               "See docs/DEPLOYMENT.md and SECURITY.md in the project folder.")
    report = run_deploy_checks(ctx.settings)
    for check in report.checks:
        st.markdown(f"**{check.name}** {STATUS_BADGE[check.status]}  \n{check.detail}")
    st.markdown(
        "**What protects your data**\n\n"
        "- Every page needs the owner password; five wrong tries lock sign-in for five minutes.\n"
        "- Sessions end after 30 idle minutes or 8 hours, on sign-out, or when the password changes.\n"
        "- “Keep me signed in on this device” (off unless you tick it) ends 7 days after you last use the app on "
        "that device, on sign-out, on “Sign out everywhere”, or when the password changes.\n"
        "- Approving a book needs the password typed again.\n"
        + ("- The app runs on Streamlit's server and keeps your data in your private GitHub repository.\n" if online
           else "- The app listens on this computer only unless you start it with the home Wi-Fi script.\n")
        + "- Uploads are limited by type and size and checked by content; file names are cleaned.\n"
        "- Every sign-in, approval, backup and change is in the audit log (System Health page)."
    )


def render_planned(section: Section) -> None:
    st.title(section.title)
    st.info(f"Not built yet. This section arrives in Phase {section.phase}.")
    st.markdown(f"**What it will do:** {section.summary}")
