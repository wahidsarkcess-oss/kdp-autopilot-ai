"""Settings > Backups: restore a backup file by uploading it, and the online copy (cloud mode).

Both replace all current data, so both need the owner's password again and the word RESTORE.
They work on a PC as well as online, so a command window is no longer needed to restore.
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path

import streamlit as st

from kdp_autopilot import backup
from kdp_autopilot.cloud_sync import CloudSyncError
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import owner_auth
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui.kdp_pages import TOKEN_KEY

RESTORE_UPLOAD_MB = 200
NOTICE_KEY = "login_notice"  # shown on the sign-in page after the restore


def _confirmed(ctx: AppContext, password: str, word: str) -> bool:
    if word.strip() != "RESTORE":
        st.error("Type RESTORE in capital letters to confirm.")
        return False
    with session_scope(ctx.session_factory) as session:
        check = owner_auth.confirm_password(session, st.session_state.get(TOKEN_KEY), password)
    if not check.ok:
        st.error(check.message)
        return False
    return True


def replace_data(ctx: AppContext, action: Callable[[], object]) -> None:
    """Close the database, run the restore, then start the app again on the restored data."""
    sync = ctx.sync
    with sync.paused() if sync is not None else nullcontext():
        ctx.engine.dispose()
        action()
    if sync is not None:
        sync.mark_changed()  # the restored data becomes the online copy
    st.cache_resource.clear()  # the next run opens the restored database
    st.session_state.pop(TOKEN_KEY, None)


def _signed_out_note(ctx: AppContext) -> str:
    if ctx.settings.owner_password is not None:
        return "Sign in again with your owner password."
    return "Sign in again with the owner password saved in that backup."


def render_restore_upload(ctx: AppContext) -> None:
    st.subheader("Restore from a backup file")
    st.caption("Pick a backup zip made by this app (online or on a computer). It is checked first: "
               "every file hash, the database's integrity and its version. Your current data is backed up and "
               f"moved aside before anything is replaced. Files up to {RESTORE_UPLOAD_MB} MB.")
    upload = st.file_uploader("Backup file (.zip)", type=["zip"], key="restore_upload",
                              max_upload_size=RESTORE_UPLOAD_MB)
    if upload is None:
        return
    folder = Path(tempfile.mkdtemp(prefix="kdp-restore-upload-"))
    try:
        path = folder / "uploaded-backup.zip"
        path.write_bytes(upload.getvalue())
        check = backup.verify_backup(path)
        if not check.ok:
            st.error("This file failed its checks, so it cannot be restored: " + " ".join(check.problems))
            return
        made = (check.manifest or {}).get("created_at", "")[:16].replace("T", " ")
        st.success(f"The backup passed every check (made {made} UTC, database v{check.schema_version}).")
        with st.form("restore_upload_form"):
            password = st.text_input("Owner password", type="password")
            word = st.text_input("Type RESTORE to replace all current data with this backup")
            go = st.form_submit_button("Restore this backup", type="primary")
        if go and _confirmed(ctx, password, word):
            try:
                replace_data(ctx, lambda: backup.restore_backup(path, ctx.settings, force=True))
            except backup.BackupError as exc:
                st.error(str(exc))
                return
            st.session_state[NOTICE_KEY] = f"The backup was restored. {_signed_out_note(ctx)}"
            st.rerun()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def render_online_copy(ctx: AppContext) -> None:
    sync = ctx.sync
    if sync is None:
        return
    status = sync.status()
    st.subheader("Online copy of your data")
    when = f"{status.last_saved_at:%Y-%m-%d %H:%M} UTC" if status.last_saved_at else "not yet since the app started"
    st.caption(f"Your books and records are saved to your private GitHub repository {status.repo} a short while "
               "after each change, and loaded from it when the app starts. Online, files on this server are wiped "
               "when the app restarts, so this copy is what keeps your work.")
    c1, c2 = st.columns(2)
    c1.metric("Last saved", when)
    c2.metric("Waiting to save", "yes" if status.pending else "no")
    if status.last_error:
        st.error(status.last_error)
        if status.next_try_at:
            st.caption(f"Next automatic try at {status.next_try_at:%H:%M} UTC ({status.failures} failed in a row).")
    # While GitHub's rate limit holds, a manual save would only be refused again and make the wait longer.
    held = status.rate_limited and status.next_try_at is not None
    if st.button("Save now", icon=":material/cloud_upload:", disabled=held,
                 help="Not while GitHub's rate limit holds; the app tries again by itself." if held else None):
        try:
            written = sync.save(reason="saved by the owner")
        except CloudSyncError as exc:
            st.error(str(exc))
        else:
            # Drawn again, so the sidebar and the times above show the new state too.
            st.session_state["online_saved"] = "Saved." if written else "Nothing had changed since the last save."
            st.rerun()
    if notice := st.session_state.pop("online_saved", None):
        st.success(notice)

    with st.expander("Restore points (one a day, last 7 days)"):
        st.caption("Each day's first save is also kept as a restore point. Loading one replaces all current data "
                   "with that day's copy; the current data is kept in a backup on this server until it restarts.")
        if st.button("Show restore points", key="show_points"):
            try:
                st.session_state["restore_points"] = sync.restore_points()
            except CloudSyncError as exc:
                st.error(str(exc))
        points = st.session_state.get("restore_points")
        if points is None:
            return
        if not points:
            st.info("No restore points yet. The first one is made by today's first save.")
            return
        labels = {f"{p.branch.removeprefix('restore-').title()}, "
                  + (f"{p.saved_at:%Y-%m-%d %H:%M} UTC" if p.saved_at else "time unknown"): p for p in points}
        chosen = st.selectbox("Restore point", list(labels), key="point_pick")
        with st.form("restore_point_form"):
            password = st.text_input("Owner password", type="password")
            word = st.text_input("Type RESTORE to replace all current data with this restore point")
            go = st.form_submit_button("Load this restore point", type="primary")
        if go and _confirmed(ctx, password, word):
            point = labels[chosen]
            try:
                replace_data(ctx, lambda: sync.load_restore_point(point.branch))
            except CloudSyncError as exc:
                st.error(str(exc))
                return
            st.session_state.pop("restore_points", None)
            st.session_state[NOTICE_KEY] = f"The restore point was loaded. {_signed_out_note(ctx)}"
            st.rerun()
