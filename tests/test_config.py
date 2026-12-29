from decimal import Decimal
from pathlib import Path

import pytest

from kdp_autopilot.config import ConfigError, Settings, load_settings, read_env_file


def test_defaults_are_safe():
    s = load_settings(env={})
    assert s.external_ai_enabled is False
    assert s.max_external_api_spend_usd == Decimal("0")
    assert s.marketplace == "amazon.com"
    assert s.log_level == "INFO"
    assert s.resolved_db_path.name == "kdp_autopilot.db"
    assert s.feature_dataforseo_keywords is False
    assert s.feature_ad_automation is False
    assert all((s.feature_keyword_mining, s.feature_competitor_difficulty, s.feature_niche_recommendations,
                s.feature_royalty_calculator, s.feature_price_optimizer, s.feature_promo_simulator))


def test_profit_tool_feature_flags_are_independent():
    s = load_settings(env={"KDP_FEATURE_KEYWORD_MINING": "false", "KDP_FEATURE_PROMO_SIMULATOR": "0",
                           "KDP_FEATURE_DATAFORSEO_KEYWORDS": "true", "KDP_DATAFORSEO_LOGIN": "api-user",
                           "KDP_DATAFORSEO_PASSWORD": "api-pass"})
    assert not s.feature_keyword_mining and not s.feature_promo_simulator
    assert s.feature_dataforseo_keywords
    assert s.dataforseo_login.get_secret_value() == "api-user"
    assert s.dataforseo_password.get_secret_value() == "api-pass"
    assert s.feature_competitor_difficulty and s.feature_niche_recommendations
    assert s.feature_royalty_calculator and s.feature_price_optimizer


def test_ad_automation_flag_is_opt_in():
    assert not load_settings(env={}).feature_ad_automation
    assert load_settings(env={"KDP_FEATURE_AD_AUTOMATION": "true"}).feature_ad_automation


def test_env_values_are_read_and_normalised(tmp_path):
    s = load_settings(env={"KDP_DATA_DIR": str(tmp_path), "KDP_LOG_LEVEL": "debug", "KDP_MARKETPLACE": "Amazon.com"})
    assert s.resolved_data_dir == tmp_path.resolve()
    assert s.log_level == "DEBUG"
    assert s.marketplace == "amazon.com"
    assert s.database_url.endswith("kdp_autopilot.db")


def test_spend_above_zero_requires_explicit_opt_in():
    with pytest.raises(ConfigError, match="external_ai_enabled"):
        load_settings(env={"KDP_MAX_EXTERNAL_API_SPEND_USD": "5"})
    s = load_settings(env={"KDP_MAX_EXTERNAL_API_SPEND_USD": "5", "KDP_EXTERNAL_AI_ENABLED": "true"})
    assert s.max_external_api_spend_usd == Decimal("5")


@pytest.mark.parametrize(
    "env",
    [
        {"KDP_MAX_EXTERNAL_API_SPEND_USD": "-1"},
        {"KDP_LOG_LEVEL": "LOUD"},
        {"KDP_MARKETPLACE": "amazon.co.uk"},
        {"KDP_EXTERNAL_AI_ENABLED": "maybe"},
        {"KDP_OLLAMA_BASE_URL": "ftp://example"},
        {"KDP_ENVIRONMENT": "staging"},
    ],
)
def test_invalid_values_are_rejected(env):
    with pytest.raises(ConfigError):
        load_settings(env=env)


def test_settings_are_immutable_and_reject_unknown_fields():
    s = Settings()
    with pytest.raises(Exception):
        s.log_level = "DEBUG"  # type: ignore[misc]
    with pytest.raises(Exception):
        Settings(unknown_field=1)  # type: ignore[call-arg]


def test_env_file_parsing_and_precedence(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nKDP_LOG_LEVEL=WARNING\nKDP_MARKETPLACE='amazon.com'\nnot a pair\n", encoding="utf-8")
    assert read_env_file(env_file) == {"KDP_LOG_LEVEL": "WARNING", "KDP_MARKETPLACE": "amazon.com"}
    assert load_settings(env={}, env_file=env_file).log_level == "WARNING"
    # real environment wins over the file
    assert load_settings(env={"KDP_LOG_LEVEL": "ERROR"}, env_file=env_file).log_level == "ERROR"
    assert read_env_file(tmp_path / "missing.env") == {}


def test_public_summary_has_no_secret_fields():
    summary = Settings().public_summary()
    labels = " ".join(k for k in summary if not k.startswith(("Keyword", "DataForSEO keyword"))).lower()
    assert "password" not in labels and "key" not in labels and "token" not in labels
    secrets = {name: f"secret-{name}" for name, field in Settings.model_fields.items() if "SecretStr" in str(field.annotation)}
    assert {"owner_password", "sync_token", "openrouter_api_key", "dataforseo_login", "dataforseo_password"} <= set(secrets)
    assert "secret-" not in str(Settings(**secrets).public_summary())
    assert summary["Max external API spend (USD)"] == "0"
    assert summary["OpenRouter access set up (from a secret)"] == "no"


def test_env_file_comments_quotes_and_export(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\ufeffKDP_LOG_LEVEL=WARNING   # quieter log\n"
        "export KDP_DATA_DIR=./my data\n"
        "KDP_OLLAMA_BASE_URL=\"http://localhost:11434\"  \n"
        "OTHER_SETTING='kept # not a comment inside quotes'\n"
        "KDP_BACKUP_KEEP=\t# only a comment\n"
        "=no key\n",
        encoding="utf-8")
    assert read_env_file(env_file) == {
        "KDP_LOG_LEVEL": "WARNING",
        "KDP_DATA_DIR": "./my data",
        "KDP_OLLAMA_BASE_URL": "http://localhost:11434",
        "OTHER_SETTING": "kept # not a comment inside quotes",
        "KDP_BACKUP_KEEP": "",
    }
    settings = load_settings(env={}, env_file=env_file)
    assert settings.log_level == "WARNING" and settings.backup_keep == 14  # empty value keeps the default


def _cloud_env(**extra):
    env = {
        "KDP_CLOUD_MODE": "true",
        "KDP_SYNC_REPO": "someone/kdp-autopilot-data",
        "KDP_SYNC_TOKEN": "github_pat_example",
        "KDP_OWNER_PASSWORD": "harbour-lantern-42",
    }
    env.update(extra)
    return env


def test_sync_token_is_trimmed_of_pasted_spaces_and_newlines():
    settings = load_settings(env=_cloud_env(KDP_SYNC_TOKEN="  github_pat_example \n"))
    assert settings.sync_token is not None
    assert settings.sync_token.get_secret_value() == "github_pat_example"


def test_owner_password_keeps_its_spaces_when_the_token_is_trimmed():
    settings = load_settings(env=_cloud_env(KDP_SYNC_TOKEN=" github_pat_example ",
                                            KDP_OWNER_PASSWORD="  harbour-lantern-42  "))
    assert settings.owner_password.get_secret_value() == "  harbour-lantern-42  "
    assert settings.sync_token.get_secret_value() == "github_pat_example"


def test_sync_token_that_is_only_spaces_counts_as_missing():
    with pytest.raises(ConfigError) as err:
        load_settings(env=_cloud_env(KDP_SYNC_TOKEN="   "))
    assert "KDP_SYNC_TOKEN" in str(err.value)
