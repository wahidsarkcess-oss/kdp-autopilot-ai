"""Application configuration.

Settings come from environment variables prefixed with ``KDP_`` (optionally
loaded from a local ``.env`` file). Values are validated with Pydantic so a
bad setting fails loudly at start-up instead of silently later.

Cost control is enforced here: external (paid) AI providers are disabled by
default and the maximum external API spend defaults to zero. A non-zero spend
cap is rejected unless external AI has been explicitly enabled.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

ENV_PREFIX = "KDP_"
DEFAULT_DB_FILENAME = "kdp_autopilot.db"
SUPPORTED_MARKETPLACES = ("amazon.com",)
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class ConfigError(RuntimeError):
    """Raised when configuration is invalid."""


class Settings(BaseModel):
    """Validated, immutable application settings."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    environment: Literal["development", "test", "production"] = "development"
    data_dir: Path = Path("./data")
    db_path: Path | None = None
    log_level: str = "INFO"
    marketplace: str = "amazon.com"
    external_ai_enabled: bool = False
    max_external_api_spend_usd: Decimal = Field(default=Decimal("0"), ge=0)
    ollama_base_url: str = "http://localhost:11434"
    # Phase 8: every page needs the owner's sign-in. Can be switched off only outside production.
    require_login: bool = True
    # Phase 8: automatic full backup at start-up when the newest one is older than a day, and how many to keep.
    auto_backup: bool = True
    backup_keep: int = Field(default=14, ge=1, le=365)

    @field_validator("log_level")
    @classmethod
    def _valid_log_level(cls, value: str) -> str:
        value = value.strip().upper()
        if value not in LOG_LEVELS:
            raise ValueError(f"log_level must be one of {', '.join(LOG_LEVELS)}")
        return value

    @field_validator("marketplace")
    @classmethod
    def _valid_marketplace(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in SUPPORTED_MARKETPLACES:
            raise ValueError(f"marketplace must be one of {', '.join(SUPPORTED_MARKETPLACES)}")
        return value

    @field_validator("ollama_base_url")
    @classmethod
    def _valid_ollama_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("ollama_base_url must start with http:// or https://")
        return value

    @model_validator(mode="after")
    def _spend_requires_opt_in(self) -> "Settings":
        if self.max_external_api_spend_usd > 0 and not self.external_ai_enabled:
            raise ValueError(
                "max_external_api_spend_usd is above zero but external_ai_enabled is false; "
                "external spend must be explicitly enabled"
            )
        return self

    @model_validator(mode="after")
    def _production_requires_login(self) -> "Settings":
        if self.environment == "production" and not self.require_login:
            raise ValueError("require_login cannot be false when environment is production")
        return self

    # Derived paths -----------------------------------------------------
    @property
    def resolved_data_dir(self) -> Path:
        return self.data_dir.expanduser().resolve()

    @property
    def resolved_db_path(self) -> Path:
        if self.db_path is not None:
            return self.db_path.expanduser().resolve()
        return self.resolved_data_dir / DEFAULT_DB_FILENAME

    @property
    def log_dir(self) -> Path:
        return self.resolved_data_dir / "logs"

    @property
    def backup_dir(self) -> Path:
        return self.resolved_data_dir / "backups"

    @property
    def full_backup_dir(self) -> Path:
        return self.backup_dir / "full"

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.resolved_db_path}"

    def public_summary(self) -> dict[str, str]:
        """Settings that are safe to show in the UI (no secrets exist yet, but keep it explicit)."""
        return {
            "Environment": self.environment,
            "Data directory": str(self.resolved_data_dir),
            "Database file": str(self.resolved_db_path),
            "Log level": self.log_level,
            "Marketplace": self.marketplace,
            "External AI providers": "enabled" if self.external_ai_enabled else "disabled",
            "Max external API spend (USD)": str(self.max_external_api_spend_usd),
            "Ollama URL (optional, local only)": self.ollama_base_url,
            "Sign-in required on every page": "yes" if self.require_login else "no (development only)",
            "Automatic daily backup at start": "on" if self.auto_backup else "off",
            "Full backups kept": str(self.backup_keep),
        }


_FIELD_ENV = {
    "environment": "ENVIRONMENT",
    "data_dir": "DATA_DIR",
    "db_path": "DB_PATH",
    "log_level": "LOG_LEVEL",
    "marketplace": "MARKETPLACE",
    "external_ai_enabled": "EXTERNAL_AI_ENABLED",
    "max_external_api_spend_usd": "MAX_EXTERNAL_API_SPEND_USD",
    "ollama_base_url": "OLLAMA_BASE_URL",
    "require_login": "REQUIRE_LOGIN",
    "auto_backup": "AUTO_BACKUP",
    "backup_keep": "BACKUP_KEEP",
}
_BOOL_FIELDS = {"external_ai_enabled", "require_login", "auto_backup"}


def read_env_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file. Lines starting with # are ignored."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def load_settings(env: Mapping[str, str] | None = None, env_file: Path | None = None) -> Settings:
    """Build Settings from environment variables (real env wins over the .env file)."""
    merged: dict[str, str] = {}
    if env_file is not None:
        merged.update(read_env_file(env_file))
    merged.update(os.environ if env is None else env)

    kwargs: dict[str, object] = {}
    for field, suffix in _FIELD_ENV.items():
        raw = merged.get(ENV_PREFIX + suffix)
        if raw is None or raw == "":
            continue
        if field in _BOOL_FIELDS:
            lowered = raw.strip().lower()
            if lowered not in {"true", "false", "1", "0", "yes", "no"}:
                raise ConfigError(f"{ENV_PREFIX}{suffix} must be true or false")
            kwargs[field] = lowered in {"true", "1", "yes"}
        else:
            kwargs[field] = raw
    try:
        return Settings(**kwargs)
    except ValidationError as exc:
        raise ConfigError(f"Invalid configuration: {exc}") from exc


_settings: Settings | None = None


def get_settings() -> Settings:
    """Process-wide settings, loaded once from the environment and ./.env."""
    global _settings
    if _settings is None:
        _settings = load_settings(env_file=Path(".env"))
    return _settings


def reset_settings_cache() -> None:
    global _settings
    _settings = None
