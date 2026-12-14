"""Repository-level safety checks."""

import re

from tests.conftest import PROJECT_ROOT

PAID_API_CLIENTS = ("openai", "anthropic", "google-generativeai", "cohere", "mistralai", "boto3")


def test_no_paid_api_clients_in_requirements():
    text = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    for name in PAID_API_CLIENTS:
        assert not re.search(rf"^\s*{re.escape(name)}\b", text, re.M), name


def test_gitignore_excludes_private_data():
    ignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in (".env", "data/", "*.db", "*.sqlite", "secrets.toml"):
        assert pattern in ignore.splitlines(), pattern


def test_no_hardcoded_secrets_in_source():
    pattern = re.compile(r"(sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
    for path in list((PROJECT_ROOT / "kdp_autopilot").rglob("*.py")) + [PROJECT_ROOT / "app.py"]:
        assert not pattern.search(path.read_text(encoding="utf-8")), path


def test_no_network_calls_in_phase1_code():
    # Phase 1 must not contact Amazon, KDP or any AI service.
    banned = ("requests.", "httpx.", "urllib.request", "socket.connect", "amazon.com/", "kdp.amazon")
    for path in (PROJECT_ROOT / "kdp_autopilot").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for token in banned:
            assert token not in source, f"{token} in {path}"


def test_streamlit_binds_to_localhost_by_default():
    config = (PROJECT_ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert 'address = "localhost"' in config
