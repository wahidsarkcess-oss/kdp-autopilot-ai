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
import re
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import (BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator,
                      model_validator)

ENV_PREFIX = "KDP_"
DEFAULT_DB_FILENAME = "kdp_autopilot.db"
# KDP listing rules, prices and royalties are written for this store only. Research is separate: each niche
# picks its own Amazon store (research/marketplaces.py).
SUPPORTED_MARKETPLACES = ("amazon.com",)
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")
# Cloud mode turns these on or sets these values unless the setting is given on purpose.
CLOUD_DEFAULTS = {"environment": "production", "auto_backup": False, "backup_keep": 3}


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
    # Online hosting (Streamlit Community Cloud): the data folder is not kept there, so a copy of the data is
    # saved to a second, private GitHub repository after each change and loaded back when the app starts.
    cloud_mode: bool = False
    sync_repo: str | None = None
    sync_token: SecretStr | None = None
    sync_branch: str = "main"
    # Optional owner password given as a secret. Applied at start-up when it is new or has changed.
    owner_password: SecretStr | None = None
    # Optional OpenRouter key (v0.19), read only from the OPENROUTER_API_KEY secret or environment variable. It is
    # never stored in the database, written to a log, put in a prompt or a backup, or shown on screen.
    openrouter_api_key: SecretStr | None = None
    # Independent gates for the optional profit-focused tools.
    feature_keyword_mining: bool = True
    feature_competitor_difficulty: bool = True
    feature_niche_recommendations: bool = True
    feature_royalty_calculator: bool = True
    feature_price_optimizer: bool = True
    feature_promo_simulator: bool = True
    feature_dataforseo_keywords: bool = False
    feature_ad_automation: bool = False
    dataforseo_login: SecretStr | None = None
    dataforseo_password: SecretStr | None = None

    @field_validator("sync_repo")
    @classmethod
    def _valid_sync_repo(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().removeprefix("https://github.com/").removesuffix(".git").strip("/")
        if not _REPO_RE.match(value) or ".." in value:
            raise ValueError("sync_repo must look like owner/repository-name")
        return value

    @field_validator("sync_branch")
    @classmethod
    def _valid_sync_branch(cls, value: str) -> str:
        value = value.strip()
        if not _BRANCH_RE.match(value) or ".." in value or value.endswith((".lock", "/")):
            raise ValueError("sync_branch is not a valid branch name")
        return value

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

    @model_validator(mode="after")
    def _cloud_needs_sync(self) -> "Settings":
        if not self.cloud_mode:
            return self
        missing = [name for name, value in (("KDP_SYNC_REPO", self.sync_repo), ("KDP_SYNC_TOKEN", self.sync_token),
                                            ("KDP_OWNER_PASSWORD", self.owner_password)) if not value]
        if missing:
            raise ValueError("cloud mode needs these secrets: " + ", ".join(missing))
        if self.environment != "production":
            raise ValueError("cloud mode runs only with environment production")
        return self

    @property
    def sync_enabled(self) -> bool:
        """Saving to and loading from the private data repository happens only in cloud mode."""
        return bool(self.cloud_mode and self.sync_repo and self.sync_token)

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
            "Marketplace for listings and prices (research picks its store per niche)": self.marketplace,
            "External AI providers": "enabled" if self.external_ai_enabled else "disabled",
            "Max external API spend (USD)": str(self.max_external_api_spend_usd),
            "Ollama URL (optional, local only)": self.ollama_base_url,
            "Sign-in required on every page": "yes" if self.require_login else "no (development only)",
            "Automatic daily backup at start": "on" if self.auto_backup else "off",
            "Full backups kept": str(self.backup_keep),
            "Online (cloud) mode": "on" if self.cloud_mode else "off",
            "Private data repository": (f"{self.sync_repo} (branch {self.sync_branch})"
                                        if self.sync_enabled else "not used"),
            "Owner sign-in set from a secret": "yes" if self.owner_password else "no",
            "OpenRouter access set up (from a secret)": "yes" if self.openrouter_api_key else "no",
            "Keyword mining": "on" if self.feature_keyword_mining else "off",
            "Competition difficulty score": "on" if self.feature_competitor_difficulty else "off",
            "Niche recommendations": "on" if self.feature_niche_recommendations else "off",
            "Royalty calculator": "on" if self.feature_royalty_calculator else "off",
            "Target-margin pricing": "on" if self.feature_price_optimizer else "off",
            "Promotion simulator": "on" if self.feature_promo_simulator else "off",
            "DataForSEO keyword provider": "on" if self.feature_dataforseo_keywords else "off",
            "Ad automation and profit tracking": "on" if self.feature_ad_automation else "off",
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
    "cloud_mode": "CLOUD_MODE",
    "sync_repo": "SYNC_REPO",
    "sync_token": "SYNC_TOKEN",
    "sync_branch": "SYNC_BRANCH",
    "owner_password": "OWNER_PASSWORD",
    "feature_keyword_mining": "FEATURE_KEYWORD_MINING",
    "feature_competitor_difficulty": "FEATURE_COMPETITOR_DIFFICULTY",
    "feature_niche_recommendations": "FEATURE_NICHE_RECOMMENDATIONS",
    "feature_royalty_calculator": "FEATURE_ROYALTY_CALCULATOR",
    "feature_price_optimizer": "FEATURE_PRICE_OPTIMIZER",
    "feature_promo_simulator": "FEATURE_PROMO_SIMULATOR",
    "feature_dataforseo_keywords": "FEATURE_DATAFORSEO_KEYWORDS",
    "feature_ad_automation": "FEATURE_AD_AUTOMATION",
    "dataforseo_login": "DATAFORSEO_LOGIN",
    "dataforseo_password": "DATAFORSEO_PASSWORD",
}
_BOOL_FIELDS = {
    "external_ai_enabled", "require_login", "auto_backup", "cloud_mode", "feature_keyword_mining",
    "feature_competitor_difficulty", "feature_niche_recommendations", "feature_royalty_calculator",
    "feature_price_optimizer", "feature_promo_simulator",
    "feature_dataforseo_keywords",
    "feature_ad_automation",
}
# Values that are never stripped, so a password with spaces at either end still works. The sync token is stripped
# like other settings: GitHub tokens never contain spaces, and a space pasted around one makes GitHub refuse it.
_RAW_FIELDS = {"owner_password"}


def _env_value(raw: str) -> str:
    """One value: quoted ("..." or '...', kept exactly) or plain (a ' #' starts a comment)."""
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    if value.startswith("#"):
        return ""
    comment = value.find(" #")
    if comment == -1:
        comment = value.find("\t#")
    return (value[:comment] if comment != -1 else value).strip()


def read_env_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE .env file.

    Lines starting with # are ignored, an optional ``export`` before the key is allowed, quoted values are
    kept exactly, and in a plain value a `` #`` starts a comment (``KDP_LOG_LEVEL=INFO  # quieter``).
    """
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        if key:
            values[key] = _env_value(value)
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
            kwargs[field] = raw if field in _RAW_FIELDS else raw.strip()
    # The OpenRouter key keeps the name OpenRouter documents (no KDP_ prefix); KDP_OPENROUTER_API_KEY also works.
    key = (merged.get("OPENROUTER_API_KEY") or merged.get(ENV_PREFIX + "OPENROUTER_API_KEY") or "").strip()
    if key:
        kwargs["openrouter_api_key"] = key
    if kwargs.get("cloud_mode"):
        for field, value in CLOUD_DEFAULTS.items():
            kwargs.setdefault(field, value)
    try:
        return Settings(**kwargs)
    except ValidationError as exc:
        # Never echo the values: a secret could be part of the error text.
        problems = "; ".join(f"{'.'.join(str(p) for p in e['loc']) or 'settings'}: {e['msg']}"
                             for e in exc.errors(include_input=False, include_url=False))
        raise ConfigError(f"Invalid configuration: {problems}") from exc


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
