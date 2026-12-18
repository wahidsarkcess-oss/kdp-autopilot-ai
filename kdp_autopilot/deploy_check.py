"""Checks to run before opening the app to another device (Phase 8).

Usage:  python -m kdp_autopilot.deploy_check [--network]

Each check is PASS, WARNING, FAIL or NOT_EVALUABLE. With ``--network`` (used
by the "start on home Wi-Fi" script) the exit code is 1 when any check fails,
so the script refuses to listen on the network. The same checks are shown on
the Settings page under Security.
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from kdp_autopilot.backup import list_backups
from kdp_autopilot.config import ConfigError, Settings, get_settings
from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.services.health import HealthCheck, HealthReport

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKUP_MAX_AGE = timedelta(days=7)


def _owner_check(settings: Settings) -> HealthCheck:
    from kdp_autopilot.db.migrations import current_version
    from kdp_autopilot.db.session import create_db_engine

    name = "Owner password"
    if not settings.resolved_db_path.is_file():
        return HealthCheck(name, CheckStatus.FAIL, "No database yet. Start the app once and set the owner password.")
    engine = create_db_engine(settings.resolved_db_path)
    try:
        if (current_version(engine) or 0) < 6:
            return HealthCheck(name, CheckStatus.FAIL, "The database is older than the owner login. Start the app "
                                                       "once so it upgrades.")
        with engine.connect() as conn:
            from sqlalchemy import text
            exists = conn.execute(text("SELECT COUNT(*) FROM owner_accounts")).scalar()
    finally:
        engine.dispose()
    if exists:
        return HealthCheck(name, CheckStatus.PASS, "Set (stored only as a salted hash).")
    return HealthCheck(name, CheckStatus.FAIL, "Not set. Anyone who opened the app could claim it with the setup "
                                               "code, so set it on this computer first.")


def _login_check(settings: Settings) -> HealthCheck:
    if settings.require_login:
        return HealthCheck("Sign-in on every page", CheckStatus.PASS, "On. No page shows before the owner signs in.")
    return HealthCheck("Sign-in on every page", CheckStatus.FAIL,
                       "Off (KDP_REQUIRE_LOGIN=false). Turn it on before other devices can reach the app.")


def _environment_check(settings: Settings) -> HealthCheck:
    if settings.environment == "production":
        return HealthCheck("Environment", CheckStatus.PASS, "production (sign-in cannot be switched off).")
    return HealthCheck("Environment", CheckStatus.WARNING,
                       f"{settings.environment}. Set KDP_ENVIRONMENT=production when other devices use the app.")


def _backup_check(settings: Settings, now: datetime | None = None) -> HealthCheck:
    if settings.cloud_mode:
        return _cloud_copy_check(settings)
    now = now or datetime.now(timezone.utc)
    items = list_backups(settings)
    if not items:
        return HealthCheck("Recent full backup", CheckStatus.WARNING,
                           "No full backup yet. Make one on Settings > Backups or with backup.bat.")
    age = now - items[0].created_at
    if age > BACKUP_MAX_AGE:
        return HealthCheck("Recent full backup", CheckStatus.WARNING, f"The newest is {age.days} days old.")
    return HealthCheck("Recent full backup", CheckStatus.PASS,
                       f"Newest: {items[0].created_at:%Y-%m-%d %H:%M} UTC ({items[0].label}). "
                       f"Automatic daily backup: {'on' if settings.auto_backup else 'off'}.")


def read_streamlit_config(root: Path = PROJECT_ROOT) -> dict:
    path = root / ".streamlit" / "config.toml"
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _streamlit_check(root: Path = PROJECT_ROOT) -> HealthCheck:
    name = "Web server settings"
    try:
        config = read_streamlit_config(root)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return HealthCheck(name, CheckStatus.FAIL, f".streamlit/config.toml cannot be read: {exc}")
    server, client = config.get("server", {}), config.get("client", {})
    problems = []
    if server.get("enableXsrfProtection") is not True:
        problems.append("XSRF protection is not on")
    if server.get("enableCORS") is not True:
        problems.append("CORS protection is not on")
    if server.get("enableStaticServing") is True:
        problems.append("static file serving is on")
    if client.get("showErrorDetails") not in ("none", "type"):
        problems.append("error details are shown in the browser")
    # No address here means the start scripts choose it (this computer only) or the online host does.
    if server.get("address") not in (None, "localhost", "127.0.0.1"):
        problems.append("the default address is not this computer only")
    if problems:
        return HealthCheck(name, CheckStatus.FAIL, "; ".join(problems) + ".")
    return HealthCheck(name, CheckStatus.PASS, "Local-only on a PC (set by the start scripts), XSRF and CORS protection on, error details "
                                               "hidden from the browser, no static file serving.")


def _cloud_copy_check(settings: Settings) -> HealthCheck:
    """Online: the data is kept in the private data repository, not in local backup files."""
    from kdp_autopilot.cloud_sync import current_sync

    name = "Online copy of your data"
    sync = current_sync()
    if sync is None or not settings.sync_enabled:
        return HealthCheck(name, CheckStatus.NOT_EVALUABLE, "Shown while the app is running online.")
    status = sync.status()
    if not status.loaded:
        return HealthCheck(name, CheckStatus.FAIL, "The saved copy was not loaded, so nothing is being saved.")
    if status.last_error:
        return HealthCheck(name, CheckStatus.FAIL, status.last_error)
    when = f"{status.last_saved_at:%Y-%m-%d %H:%M} UTC" if status.last_saved_at else "not yet in this run"
    return HealthCheck(name, CheckStatus.PASS,
                       f"Saved to the private repository {status.repo} after each change. Last save: {when}."
                       + (" A change is waiting to be saved." if status.pending else ""))


def _cost_check(settings: Settings) -> HealthCheck:
    if not settings.external_ai_enabled and settings.max_external_api_spend_usd == 0:
        return HealthCheck("Paid AI", CheckStatus.PASS, "Off, spend cap $0.")
    return HealthCheck("Paid AI", CheckStatus.WARNING,
                       f"External AI is enabled with a cap of ${settings.max_external_api_spend_usd}.")


def run_deploy_checks(settings: Settings, root: Path = PROJECT_ROOT) -> HealthReport:
    checks = []
    for fn in (_owner_check, _login_check, _environment_check, _backup_check, _cost_check):
        try:
            checks.append(fn(settings))
        except Exception as exc:  # a crashing check is a failure, never a pass
            checks.append(HealthCheck(fn.__name__.strip("_").replace("_", " "), CheckStatus.FAIL, str(exc)))
    checks.append(_streamlit_check(root))
    return HealthReport(tuple(checks))


def main(argv: list[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kdp_autopilot.deploy_check")
    parser.add_argument("--network", action="store_true", help="exit 1 if the app is not ready to listen on a network")
    args = parser.parse_args(argv)
    try:
        settings = settings or get_settings()
    except ConfigError as exc:
        print(f"FAIL  Configuration: {exc}")
        return 1
    report = run_deploy_checks(settings)
    for check in report.checks:
        print(f"{check.status.value:<14} {check.name}: {check.detail}")
    failed = report.overall == CheckStatus.FAIL
    if failed:
        print("\nNot ready to open to other devices. Fix the FAIL lines above.")
    return 1 if (failed and args.network) else 0


if __name__ == "__main__":
    raise SystemExit(main())
