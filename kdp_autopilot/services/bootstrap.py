"""Application start-up: settings, logging, database and schema upgrade."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from kdp_autopilot import __version__
from kdp_autopilot.config import Settings, get_settings
from kdp_autopilot.db.migrations import UpgradeResult, upgrade_database
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.logging_setup import configure_logging
from kdp_autopilot.services import owner_auth
from kdp_autopilot.services.audit import record_audit


@dataclass(frozen=True)
class AppContext:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    upgrade: UpgradeResult


def bootstrap(settings: Settings | None = None) -> AppContext:
    """Prepare everything the app needs. Raises ConfigError / MigrationError on failure."""
    settings = settings or get_settings()
    settings.resolved_data_dir.mkdir(parents=True, exist_ok=True)
    logger = configure_logging(settings.log_level, settings.log_dir)

    engine = create_db_engine(settings.resolved_db_path)
    result = upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)
    factory = make_session_factory(engine)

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
    with session_scope(factory) as session:
        code = owner_auth.issue_setup_code(session)
    if code:
        # Shown only on the computer running the app, so only its user can claim the owner login.
        logger.warning("No owner password is set. One-time owner setup code: %s (enter it on the Publishing "
                       "Manager page; a new code is made at each start until the owner is set up)", code)
    logger.info("KDP Autopilot AI %s ready (schema v%s)", __version__, result.to_version)
    return AppContext(settings=settings, engine=engine, session_factory=factory, upgrade=result)
