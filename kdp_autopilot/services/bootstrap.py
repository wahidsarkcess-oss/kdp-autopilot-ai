"""Application start-up: settings, logging, database and schema upgrade."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from kdp_autopilot import __version__, cloud_sync
from kdp_autopilot.backup import BackupError, auto_backup_if_due, heartbeat
from kdp_autopilot.cloud_sync import CloudSync
from kdp_autopilot.config import ConfigError, Settings, get_settings
from kdp_autopilot.db.migrations import UpgradeResult, upgrade_database
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.logging_setup import configure_logging
from kdp_autopilot.services import owner_auth
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.publishing import recheck_approvals


@dataclass(frozen=True)
class AppContext:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    upgrade: UpgradeResult
    sync: CloudSync | None = None


def bootstrap(settings: Settings | None = None) -> AppContext:
    """Prepare everything the app needs. Raises ConfigError / MigrationError on failure."""
    settings = settings or get_settings()
    settings.resolved_data_dir.mkdir(parents=True, exist_ok=True)
    logger = configure_logging(settings.log_level, settings.log_dir)

    # Cloud mode: bring back the saved online copy before the database is opened (raises CloudSyncError).
    sync = cloud_sync.get_sync(settings)
    if sync is not None:
        sync.load_on_start()

    engine = create_db_engine(settings.resolved_db_path)
    result = upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)
    factory = make_session_factory(engine)
    if sync is not None:
        cloud_sync.watch_sessions(factory, sync)

    if result.created_fresh or result.applied:
        with session_scope(factory) as session:
            record_audit(
                session,
                "database_created" if result.created_fresh else "database_upgraded",
                entity_type="database",
                details={
                    "from_version": result.from_version,
                    "to_version": result.to_version,
                    "backup": str(result.backup_path) if result.backup_path else None,
                    "app_version": __version__,
                },
            )
    if not result.created_fresh:
        try:
            made = auto_backup_if_due(settings)
        except BackupError as exc:  # a failed backup must not stop the app; it is logged and shown in health
            logger.error("Automatic backup failed: %s", exc)
        else:
            if made is not None:
                with session_scope(factory) as session:
                    record_audit(session, "backup_created", entity_type="database",
                                 details={"file": made.name, "label": "auto"})
    heartbeat(settings)
    if settings.owner_password is not None:
        with session_scope(factory) as session:
            try:
                changed = owner_auth.apply_password_secret(session, settings.owner_password.get_secret_value())
            except owner_auth.AuthError as exc:
                raise ConfigError(f"KDP_OWNER_PASSWORD cannot be used: {exc}") from exc
        if changed:
            logger.warning("The owner password was set from KDP_OWNER_PASSWORD.")
    with session_scope(factory) as session:
        code = owner_auth.issue_setup_code(session)
    if code:
        # Shown only on the computer running the app, so only its user can claim the owner login.
        logger.warning("No owner password is set. One-time owner setup code: %s (enter it on the sign-in "
                       "page; a new code is made at each start until the owner is set up)", code)
    if not result.created_fresh:
        cancelled = recheck_approvals(factory, settings.resolved_data_dir)
        if cancelled:
            logger.warning("%d approval(s) no longer meet the checks of this version and were cancelled.",
                           len(cancelled))
    if sync is not None:
        if result.created_fresh or result.applied:
            sync.mark_changed()
        sync.start_background()
    logger.info("KDP Autopilot AI %s ready (schema v%s)", __version__, result.to_version)
    return AppContext(settings=settings, engine=engine, session_factory=factory, upgrade=result, sync=sync)
