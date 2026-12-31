"""Shared fixtures. All tests use temporary folders and synthetic data only."""

from __future__ import annotations

from pathlib import Path

import pytest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.migrations import upgrade_database
from kdp_autopilot.db.session import create_db_engine, make_session_factory

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in list(__import__("os").environ):
        if key.startswith("KDP_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("kdp_autopilot.ai.openrouter.RETRY_SECONDS", 0)
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(environment="test", data_dir=tmp_path / "data")


@pytest.fixture
def engine(settings: Settings):
    eng = create_db_engine(settings.resolved_db_path)
    upgrade_database(eng, settings.resolved_db_path, settings.backup_dir)
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine):
    return make_session_factory(engine)
