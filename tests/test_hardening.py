"""Phase 8: security audit checks, deployment readiness checks and deployment scripts."""

from __future__ import annotations

import re
import tomllib
from datetime import datetime, timedelta, timezone

import pytest

from kdp_autopilot import backup, deploy_check
from kdp_autopilot.config import Settings
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services.bootstrap import bootstrap
from tests.conftest import PROJECT_ROOT

PACKAGE = PROJECT_ROOT / "kdp_autopilot"
SOURCES = sorted(PACKAGE.rglob("*.py")) + [PROJECT_ROOT / "app.py"]
SCRIPTS = PROJECT_ROOT / "scripts"


# --- static audit of the code ------------------------------------------------------------------

DANGEROUS = {
    r"\beval\(": "eval",
    r"(?<![\w.])exec\(": "exec",
    r"\bpickle\b": "pickle",
    r"\bmarshal\b": "marshal",
    r"shell\s*=\s*True": "shell=True",
    r"\bos\.system\(": "os.system",
    r"\bos\.popen\(": "os.popen",
    r"\bsubprocess\b": "subprocess",
    r"yaml\.load\(": "yaml.load",
    r"tempfile\.mktemp\(": "tempfile.mktemp",
    r"\.extractall\(": "extractall (zip slip)",
    r"unsafe_allow_html": "raw HTML in pages",
    r"\bverify\s*=\s*False": "TLS verification off",
}


@pytest.mark.parametrize("pattern,label", DANGEROUS.items())
def test_no_dangerous_calls_in_the_app(pattern, label):
    found = [str(p.relative_to(PROJECT_ROOT)) for p in SOURCES if re.search(pattern, p.read_text("utf-8"))]
    assert not found, f"{label} used in {found}"


def test_every_upload_is_limited_by_type():
    calls = []
    for path in SOURCES:
        for match in re.finditer(r"st\.file_uploader\((.*?)\)\n", path.read_text("utf-8"), re.S):
            calls.append((path.name, match.group(1)))
    assert len(calls) >= 6
    for name, args in calls:
        assert "type=" in args, name


def test_no_page_is_built_before_the_sign_in_check():
    source = (PACKAGE / "ui" / "shell.py").read_text("utf-8")
    gate = source.index("login.signed_in(ctx)")
    assert gate < source.index("st.navigation(")
    assert "require_login" in source[:source.index("st.navigation(")]


def test_streamlit_server_is_hardened():
    config = tomllib.loads((PROJECT_ROOT / ".streamlit" / "config.toml").read_text("utf-8"))
    server, client = config["server"], config["client"]
    # The address is left to the start scripts (localhost) and online hosts; it is never opened up here.
    assert server.get("address") in (None, "localhost")
    assert server["enableXsrfProtection"] is True and server["enableCORS"] is True
    assert server["enableStaticServing"] is False and server["maxUploadSize"] <= 200
    # Only the backup restore box takes large files; every other upload box keeps a 25 MB limit.
    for path in (PACKAGE / "ui").glob("*.py"):
        source = path.read_text("utf-8")
        for start in [i for i in range(len(source)) if source.startswith("st.file_uploader(", i)]:
            call = source[start:source.index(")", source.index("key=", start))]
            assert "max_upload_size=" in call, path.name
            if "restore_upload" not in call:
                assert "max_upload_size=25" in call, path.name
    assert client["showErrorDetails"] == "none" and client["toolbarMode"] == "viewer"
    assert config["browser"]["gatherUsageStats"] is False
    assert deploy_check._streamlit_check().status == CheckStatus.PASS


def test_weakened_server_settings_are_reported(tmp_path):
    (tmp_path / ".streamlit").mkdir()
    (tmp_path / ".streamlit" / "config.toml").write_text(
        '[server]\naddress = "0.0.0.0"\nenableXsrfProtection = false\nenableCORS = false\n'
        'enableStaticServing = true\n[client]\nshowErrorDetails = "full"\n', encoding="utf-8")
    check = deploy_check._streamlit_check(tmp_path)
    assert check.status == CheckStatus.FAIL
    for words in ("XSRF", "CORS", "static", "error details", "default address"):
        assert words in check.detail
    assert deploy_check._streamlit_check(tmp_path / "missing").status == CheckStatus.FAIL


def test_private_data_and_backups_stay_out_of_git():
    ignore = (PROJECT_ROOT / ".gitignore").read_text("utf-8").splitlines()
    for pattern in ("data/", ".env", "*.db", "*.zip", ".venv/"):
        assert pattern in ignore, pattern


def test_passwords_never_reach_the_log(tmp_path):
    settings = Settings(environment="test", data_dir=tmp_path / "data")
    ctx = bootstrap(settings)
    secret = "unique-owner-secret-7731"
    try:
        with session_scope(ctx.session_factory) as s:
            auth.set_password_locally(s, secret)
        with session_scope(ctx.session_factory) as s:
            auth.login(s, "wrong-but-secret-guess-99")
            token = auth.login(s, secret).token
        for handler in __import__("logging").getLogger("kdp_autopilot").handlers:
            handler.flush()
        logged = "".join(p.read_text("utf-8") for p in settings.log_dir.glob("*.log*"))
        assert secret not in logged and "wrong-but-secret-guess-99" not in logged and token not in logged
        from kdp_autopilot.db.models import AuditLog, OwnerAccount
        from sqlalchemy import select
        with session_scope(ctx.session_factory) as s:
            stored = " ".join(str(a.details) for a in s.scalars(select(AuditLog)))
            assert secret not in stored and secret not in s.get(OwnerAccount, 1).password_hash
    finally:
        ctx.engine.dispose()


# --- deployment readiness -------------------------------------------------------------------------

def _statuses(report) -> dict[str, CheckStatus]:
    return {c.name: c.status for c in report.checks}


def test_readiness_fails_until_the_owner_exists(tmp_path):
    settings = Settings(environment="production", data_dir=tmp_path / "data")
    assert _statuses(deploy_check.run_deploy_checks(settings))["Owner password"] == CheckStatus.FAIL  # no db yet
    ctx = bootstrap(settings)
    try:
        report = deploy_check.run_deploy_checks(settings)
        assert _statuses(report)["Owner password"] == CheckStatus.FAIL
        assert report.overall == CheckStatus.FAIL
        assert deploy_check.main(["--network"], settings=settings) == 1
        assert deploy_check.main([], settings=settings) == 0  # without --network it only reports
        with session_scope(ctx.session_factory) as s:
            auth.set_password_locally(s, "correct horse battery 1")
        backup.create_backup(settings, "manual")
        report = deploy_check.run_deploy_checks(settings)
        assert report.overall == CheckStatus.PASS, report.checks
        assert deploy_check.main(["--network"], settings=settings) == 0
    finally:
        ctx.engine.dispose()


def test_readiness_flags_login_off_old_backups_and_paid_ai(tmp_path):
    settings = Settings(environment="development", data_dir=tmp_path / "data", require_login=False,
                        external_ai_enabled=True, max_external_api_spend_usd=5)
    ctx = bootstrap(settings)
    try:
        statuses = _statuses(deploy_check.run_deploy_checks(settings))
        assert statuses["Sign-in on every page"] == CheckStatus.FAIL
        assert statuses["Environment"] == CheckStatus.WARNING
        assert statuses["Recent full backup"] == CheckStatus.WARNING
        assert statuses["Paid AI"] == CheckStatus.WARNING
        backup.create_backup(settings)
        later = datetime.now(timezone.utc) + timedelta(days=8)
        assert deploy_check._backup_check(settings, now=later).status == CheckStatus.WARNING
        assert deploy_check._backup_check(settings).status == CheckStatus.PASS
    finally:
        ctx.engine.dispose()


# --- deployment scripts ------------------------------------------------------------------------------

def _bat(name: str) -> str:
    return (SCRIPTS / "windows" / name).read_text("utf-8")


def test_windows_scripts_exist_and_call_real_modules():
    names = {p.name for p in (SCRIPTS / "windows").glob("*.bat")}
    assert names == {"install.bat", "start.bat", "start-home-wifi.bat", "backup.bat", "restore.bat",
                     "set-owner-password.bat", "check.bat"}
    modules = set()
    for name in names:
        modules |= set(re.findall(r"python -m (kdp_autopilot\.\w+)", _bat(name)))
    for module in modules:
        assert (PACKAGE / (module.split(".")[1] + ".py")).is_file(), module
    assert "*.bat text eol=crlf" in (PROJECT_ROOT / ".gitattributes").read_text("utf-8")


def test_local_start_listens_on_this_computer_only():
    start = _bat("start.bat")
    assert "--server.address localhost" in start and "0.0.0.0" not in start
    assert "KDP_ENVIRONMENT=production" in start


def test_home_wifi_start_runs_the_checks_first():
    wifi = _bat("start-home-wifi.bat")
    check = wifi.index("kdp_autopilot.deploy_check --network")
    listen = wifi.index("--server.address 0.0.0.0")
    assert check < listen and "|| (" in wifi[check:listen] and "exit /b 1" in wifi[check:listen]
    assert "KDP_ENVIRONMENT=production" in wifi
    run_sh = (SCRIPTS / "run.sh").read_text("utf-8")
    assert run_sh.index("deploy_check --network") < run_sh.index("ADDRESS=0.0.0.0") and "set -eu" in run_sh


def test_lan_address_helper_lists_private_addresses_only(monkeypatch):
    import importlib.util
    import socket

    spec = importlib.util.spec_from_file_location("lan_address", SCRIPTS / "lan_address.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(socket, "gethostbyname_ex",
                        lambda _: ("pc", [], ["127.0.0.1", "192.168.1.20", "8.8.8.8", "172.20.0.5", "10.0.0.7"]))
    assert module.lan_addresses() == ["10.0.0.7", "172.20.0.5", "192.168.1.20"]


# --- mobile layout ---------------------------------------------------------------------------------

def test_layouts_stay_narrow_enough_for_a_phone():
    """Streamlit stacks columns on screens under 640 px; rows of at most four keep each one readable there."""
    ui = sorted((PACKAGE / "ui").glob("*.py"))
    for path in ui:
        for count in re.findall(r"st\.columns\((\d+)\)", path.read_text("utf-8")):
            assert int(count) <= 4, path.name
        for spec in re.findall(r"st\.columns\(\[([^\]]*)\]", path.read_text("utf-8")):
            assert len(spec.split(",")) <= 4, path.name
    shell = (PACKAGE / "ui" / "shell.py").read_text("utf-8")
    assert 'initial_sidebar_state="auto"' in shell  # the menu folds away on a phone


def test_free_port_skips_a_busy_port(capsys):
    import importlib.util
    import socket

    spec = importlib.util.spec_from_file_location("free_port", SCRIPTS / "free_port.py")
    free_port = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(free_port)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        taken = busy.getsockname()[1]
        assert not free_port.port_is_free(taken)
        assert free_port.main(["--first", str(taken), "--last", str(taken)]) == 1
        assert "all in use" in capsys.readouterr().err
        found = free_port.find_free_port(taken, taken + 20)
        assert found is not None and found != taken
        assert free_port.main(["--first", str(taken), "--last", str(taken + 20)]) == 0
        out = capsys.readouterr()
        assert out.out.strip() == str(found) and "already in use" in out.err


def test_start_scripts_pick_a_free_port():
    for name in ("start.bat", "start-home-wifi.bat"):
        text = _bat(name)
        assert "scripts\\free_port.py" in text and "--server.port %PORT%" in text and "8501 " not in text
    assert "--host 0.0.0.0" in _bat("start-home-wifi.bat")
    run_sh = (SCRIPTS / "run.sh").read_text("utf-8")
    assert "scripts/free_port.py" in run_sh and '--server.port "$PORT"' in run_sh
