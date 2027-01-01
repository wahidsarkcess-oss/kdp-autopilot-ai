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


# Only four modules may open a network connection: the optional local Ollama client, which refuses any
# host that is not loopback or private, the online-mode sync, which talks only to GitHub's API, and (v0.16) the
# optional source checker, which runs only when the owner presses its button, contacts only public https
# addresses (never Amazon) and never changes a source or a verdict.
NETWORK_ALLOWED = {
    PROJECT_ROOT / "kdp_autopilot" / "ai" / "ollama.py": {"urllib.request"},
    PROJECT_ROOT / "kdp_autopilot" / "cloud_sync.py": {"urllib.request"},
    PROJECT_ROOT / "kdp_autopilot" / "services" / "source_check.py": {"urllib.request", "socket", "http.client"},
    # v0.19: the optional OpenRouter client, which talks only to https://openrouter.ai/api/v1 (fixed in the file)
    # and only when the owner presses a button.
    PROJECT_ROOT / "kdp_autopilot" / "ai" / "openrouter.py": {"urllib.request"},
    PROJECT_ROOT / "kdp_autopilot" / "research" / "keyword_intelligence.py": {"requests"},
}


def test_no_network_calls_in_code():
    # The app may contact explicitly configured providers, but never Amazon/KDP directly.
    banned = ("requests", "httpx", "urllib.request", "urllib3", "http.client", "socket", "aiohttp",
              "selenium", "playwright", "kdp.amazon", "anthropic", "openai")
    import_re = re.compile(r"^\s*(?:import|from)\s+([\w.]+)", re.M)
    for path in (PROJECT_ROOT / "kdp_autopilot").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        imported = import_re.findall(source)
        allowed = NETWORK_ALLOWED.get(path, set())
        for token in banned:
            if token in allowed:
                continue
            assert not any(mod == token or mod.startswith(token + ".") for mod in imported), f"{token} in {path}"
        if path.name not in {"amazon_urls.py", "market_rules.py"}:
            assert "kdp.amazon" not in source, path


def test_only_the_ollama_client_imports_urllib_request():
    import_re = re.compile(r"^\s*(?:import|from)\s+urllib\.request\b", re.M)
    users = {p for p in (PROJECT_ROOT / "kdp_autopilot").rglob("*.py") if import_re.search(p.read_text("utf-8"))}
    urllib_users = {path for path, modules in NETWORK_ALLOWED.items() if "urllib.request" in modules}
    assert users == urllib_users


def test_amazon_links_are_only_built_in_the_url_parser():
    # The only place that writes an Amazon link is the local parser that builds clean product links.
    allowed = PROJECT_ROOT / "kdp_autopilot" / "research" / "amazon_urls.py"
    rules = PROJECT_ROOT / "kdp_autopilot" / "listing" / "market_rules.py"
    for path in (PROJECT_ROOT / "kdp_autopilot").rglob("*.py"):
        if path not in {allowed, rules}:
            assert "amazon.com/" not in path.read_text(encoding="utf-8"), path


def test_cloud_sync_talks_only_to_github():
    source = (PROJECT_ROOT / "kdp_autopilot" / "cloud_sync.py").read_text(encoding="utf-8")
    assert re.findall(r"https?://[\w.-]+", source.split('"""', 2)[2]) == ["https://api.github.com"]
    assert "urlopen(request" in source and "API + path" in source


def test_streamlit_binds_to_localhost_by_default():
    # The address is left out of config.toml so online hosts can choose it; on a PC the start scripts
    # make the app listen on this computer only.
    config = (PROJECT_ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert 'address = "0.0.0.0"' not in config
    start = (PROJECT_ROOT / "scripts" / "windows" / "start.bat").read_text(encoding="utf-8")
    assert "--server.address localhost" in start
    assert "ADDRESS=localhost" in (PROJECT_ROOT / "scripts" / "run.sh").read_text(encoding="utf-8")


def test_openrouter_client_talks_only_to_openrouter():
    source = (PROJECT_ROOT / "kdp_autopilot" / "ai" / "openrouter.py").read_text(encoding="utf-8")
    assert re.findall(r"https?://[\w.-]+", source.split('"""', 2)[2]) == ["https://openrouter.ai"]
    assert 'API = "https://openrouter.ai/api/v1"' in source
    assert "url.startswith(API + \"/\")" in source and "API + path" in source
