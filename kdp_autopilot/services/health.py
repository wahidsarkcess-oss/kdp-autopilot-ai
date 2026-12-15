"""Health/status checks shown on the System Health page.

Every check returns PASS, WARNING, FAIL or NOT_EVALUABLE. A check that
crashes is reported as FAIL with the error; it never silently passes.
"""

from __future__ import annotations

import importlib
import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import Engine, text

from kdp_autopilot.config import Settings
from kdp_autopilot.db.migrations import LATEST_VERSION, current_version
from kdp_autopilot.domain.enums import CheckStatus

REQUIRED_PACKAGES = ("streamlit", "sqlalchemy", "pydantic", "rapidfuzz", "sklearn", "spellchecker", "PIL", "docx",
                     "reportlab", "ebooklib", "pypdf")
MIN_PYTHON = (3, 11)

_SEVERITY = {
    CheckStatus.PASS: 0,
    CheckStatus.NOT_EVALUABLE: 1,
    CheckStatus.WARNING: 2,
    CheckStatus.FAIL: 3,
}


@dataclass(frozen=True)
class HealthCheck:
    name: str
    status: CheckStatus
    detail: str


@dataclass(frozen=True)
class HealthReport:
    checks: tuple[HealthCheck, ...] = field(default_factory=tuple)

    @property
    def overall(self) -> CheckStatus:
        if not self.checks:
            return CheckStatus.NOT_EVALUABLE
        return max((c.status for c in self.checks), key=_SEVERITY.__getitem__)

    def counts(self) -> dict[CheckStatus, int]:
        result = {s: 0 for s in CheckStatus}
        for check in self.checks:
            result[check.status] += 1
        return result


def check_python(version_info=sys.version_info) -> HealthCheck:
    found = f"{version_info[0]}.{version_info[1]}.{version_info[2]}"
    if tuple(version_info[:2]) >= MIN_PYTHON:
        return HealthCheck("Python version", CheckStatus.PASS, f"Python {found}")
    return HealthCheck("Python version", CheckStatus.FAIL, f"Python {found}; 3.11 or later is required")


def check_packages(packages=REQUIRED_PACKAGES) -> HealthCheck:
    missing, found = [], []
    for name in packages:
        try:
            module = importlib.import_module(name)
            found.append(f"{name} {getattr(module, '__version__', '?')}")
        except ImportError:
            missing.append(name)
    if missing:
        return HealthCheck("Required packages", CheckStatus.FAIL, "Missing: " + ", ".join(missing))
    return HealthCheck("Required packages", CheckStatus.PASS, ", ".join(found))


def check_data_dir(settings: Settings) -> HealthCheck:
    directory = settings.resolved_data_dir
    probe = directory / f".write-test-{uuid.uuid4().hex}"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return HealthCheck("Data directory", CheckStatus.FAIL, f"{directory} is not writable: {exc}")
    return HealthCheck("Data directory", CheckStatus.PASS, f"{directory} is writable")


def check_database(engine: Engine) -> HealthCheck:
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return HealthCheck("Database connection", CheckStatus.PASS, f"Connected to {engine.url.database}")


def check_foreign_keys(engine: Engine) -> HealthCheck:
    with engine.connect() as conn:
        enabled = conn.execute(text("PRAGMA foreign_keys")).scalar()
    if enabled == 1:
        return HealthCheck("Referential integrity", CheckStatus.PASS, "SQLite foreign keys are enforced")
    return HealthCheck("Referential integrity", CheckStatus.FAIL, "SQLite foreign keys are OFF")


def check_schema(engine: Engine) -> HealthCheck:
    version = current_version(engine)
    if version is None:
        return HealthCheck("Database schema", CheckStatus.FAIL, "No schema_version table; database not initialised")
    if version < LATEST_VERSION:
        return HealthCheck(
            "Database schema", CheckStatus.WARNING, f"Schema v{version}; v{LATEST_VERSION} available (restart to upgrade)"
        )
    return HealthCheck("Database schema", CheckStatus.PASS, f"Schema v{version} (latest)")


def check_cost_guard(settings: Settings) -> HealthCheck:
    if not settings.external_ai_enabled and settings.max_external_api_spend_usd == 0:
        return HealthCheck(
            "Cost control", CheckStatus.PASS, "External AI disabled; maximum external spend is $0"
        )
    return HealthCheck(
        "Cost control",
        CheckStatus.WARNING,
        f"External AI enabled with a cap of ${settings.max_external_api_spend_usd}",
    )


def _safe(name: str, fn: Callable[[], HealthCheck]) -> HealthCheck:
    try:
        return fn()
    except Exception as exc:  # a crashing check must never pass
        return HealthCheck(name, CheckStatus.FAIL, f"Check failed: {type(exc).__name__}: {exc}")


def run_health_checks(settings: Settings, engine: Engine) -> HealthReport:
    checks = (
        _safe("Python version", check_python),
        _safe("Required packages", check_packages),
        _safe("Data directory", lambda: check_data_dir(settings)),
        _safe("Database connection", lambda: check_database(engine)),
        _safe("Referential integrity", lambda: check_foreign_keys(engine)),
        _safe("Database schema", lambda: check_schema(engine)),
        _safe("Cost control", lambda: check_cost_guard(settings)),
    )
    return HealthReport(checks)
