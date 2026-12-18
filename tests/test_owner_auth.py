"""Phase 6 owner sign-in: setup code, password rules, lockout, session expiry and re-entry (synthetic only)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from kdp_autopilot.db.models import AuditLog, OwnerAccount, OwnerSession, UserSetting
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import owner_auth as auth
from tests.kdp_flow import PASSWORD


def test_hashes_are_salted_scrypt_and_verify():
    one, two = auth.hash_secret(PASSWORD), auth.hash_secret(PASSWORD)
    assert one != two and one.startswith("scrypt$") and PASSWORD not in one
    assert auth.verify_secret(PASSWORD, one) and not auth.verify_secret("wrong password!!", one)
    assert not auth.verify_secret(PASSWORD, "garbage")


def test_password_rules():
    assert auth.password_problem("short")
    assert auth.password_problem("x" * 300)
    assert auth.password_problem(PASSWORD) is None


def test_setup_needs_the_newest_one_time_code(session_factory):
    with session_scope(session_factory) as s:
        old = auth.issue_setup_code(s)
        new = auth.issue_setup_code(s)
        stored = s.scalar(select(UserSetting).where(UserSetting.key == auth.SETUP_CODE_KEY)).value
        assert new not in stored and old != new
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError, match="setup code"):
            auth.create_owner(s, PASSWORD, old)
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError):
            auth.create_owner(s, "short", new)
    with session_scope(session_factory) as s:
        auth.create_owner(s, PASSWORD, new.lower())
        assert auth.issue_setup_code(s) is None
        assert s.scalar(select(UserSetting).where(UserSetting.key == auth.SETUP_CODE_KEY)) is None
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError, match="already"):
            auth.create_owner(s, PASSWORD, new)


def test_wrong_setup_codes_cancel_the_code(session_factory):
    with session_scope(session_factory) as s:
        code = auth.issue_setup_code(s)
    for _ in range(auth.MAX_FAILED_ATTEMPTS - 1):
        with session_scope(session_factory) as s:  # rolled back by the error, but the count is kept
            with pytest.raises(auth.AuthError, match="not right"):
                auth.create_owner(s, PASSWORD, "AAAAAA-BBBBBB-CCCCCC")
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError, match="cancelled"):
            auth.create_owner(s, PASSWORD, "AAAAAA-BBBBBB-CCCCCC")
    with session_scope(session_factory) as s:
        # Even the right code no longer works: a restart (or the command line) is needed.
        with pytest.raises(auth.AuthError, match="no setup code"):
            auth.create_owner(s, PASSWORD, code)
        failed = s.scalars(select(AuditLog).where(AuditLog.action == "owner_setup_failed")).all()
        assert len(failed) == auth.MAX_FAILED_ATTEMPTS
    with session_scope(session_factory) as s:
        fresh = auth.issue_setup_code(s)  # what the next start does
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError, match="not right"):
            auth.create_owner(s, PASSWORD, "AAAAAA-BBBBBB-CCCCCC")  # a fresh code starts a fresh count
    with session_scope(session_factory) as s:
        auth.create_owner(s, PASSWORD, fresh)
        assert s.scalar(select(UserSetting).where(UserSetting.key == auth.SETUP_FAILURES_KEY)) is None


def test_single_owner_row_only(session_factory):
    import sqlalchemy.exc
    with pytest.raises(sqlalchemy.exc.IntegrityError):
        with session_scope(session_factory) as s:
            s.add(OwnerAccount(id=2, password_hash="x"))


def test_login_logout_and_token_is_stored_hashed(session_factory):
    with session_scope(session_factory) as s:
        assert not auth.login(s, PASSWORD).ok  # no owner yet
        auth.set_password_locally(s, PASSWORD)
    with session_scope(session_factory) as s:
        result = auth.login(s, PASSWORD)
        assert result.ok and result.token
        assert result.token not in [row.token_sha256 for row in s.scalars(select(OwnerSession))]
    with session_scope(session_factory) as s:
        assert auth.current_session(s, result.token) is not None
        assert auth.current_session(s, "made-up-token") is None
        assert auth.current_session(s, None) is None
        auth.logout(s, result.token)
    with session_scope(session_factory) as s:
        assert auth.current_session(s, result.token) is None
        with pytest.raises(auth.AuthError):
            auth.require_owner(s, result.token)


def test_wrong_passwords_are_counted_and_lock_the_owner_out(session_factory):
    with session_scope(session_factory) as s:
        auth.set_password_locally(s, PASSWORD)
    for _ in range(auth.MAX_FAILED_ATTEMPTS):
        with session_scope(session_factory) as s:
            assert not auth.login(s, "wrong password here").ok
    with session_scope(session_factory) as s:
        result = auth.login(s, PASSWORD)  # right password, but locked
        assert not result.ok and "Too many" in result.message
        owner = auth.get_owner(s)
        owner.locked_until = owner.locked_until - auth.LOCKOUT - timedelta(seconds=1)
    with session_scope(session_factory) as s:
        assert auth.login(s, PASSWORD).ok
        failed = [a.action for a in s.scalars(select(AuditLog)) if a.action == "owner_login_failed"]
        assert len(failed) == auth.MAX_FAILED_ATTEMPTS


def _age(factory, token, **delta):
    with session_scope(factory) as s:
        row = s.scalar(select(OwnerSession).where(OwnerSession.token_sha256 == auth._token_hash(token)))
        row.last_seen_at = row.last_seen_at - timedelta(**delta)
        row.created_at = row.created_at - timedelta(**delta)
        row.expires_at = row.expires_at - timedelta(**delta)


def test_idle_and_absolute_session_expiry(session_factory):
    with session_scope(session_factory) as s:
        auth.set_password_locally(s, PASSWORD)
        idle = auth.login(s, PASSWORD).token
        old = auth.login(s, PASSWORD).token
    _age(session_factory, idle, minutes=31)
    with session_scope(session_factory) as s:
        assert auth.current_session(s, idle) is None
    with session_scope(session_factory) as s:
        row = s.scalar(select(OwnerSession).where(OwnerSession.token_sha256 == auth._token_hash(old)))
        row.expires_at = row.expires_at - auth.ABSOLUTE_TIMEOUT
    with session_scope(session_factory) as s:
        assert auth.current_session(s, old) is None


def test_reauth_is_needed_and_expires(session_factory):
    with session_scope(session_factory) as s:
        auth.set_password_locally(s, PASSWORD)
        token = auth.login(s, PASSWORD).token
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError, match="Re-enter"):
            auth.require_owner(s, token, fresh_password=True)
        assert not auth.confirm_password(s, token, "wrong password here").ok
        assert not auth.confirm_password(s, None, PASSWORD).ok
        assert auth.confirm_password(s, token, PASSWORD).ok
        auth.require_owner(s, token, fresh_password=True)
    with session_scope(session_factory) as s:
        row = auth.require_owner(s, token)
        row.reauth_at = row.reauth_at - auth.REAUTH_WINDOW
    with session_scope(session_factory) as s:
        with pytest.raises(auth.AuthError):
            auth.require_owner(s, token, fresh_password=True)


def test_change_password_ends_every_session(session_factory):
    with session_scope(session_factory) as s:
        auth.set_password_locally(s, PASSWORD)
        one, two = auth.login(s, PASSWORD).token, auth.login(s, PASSWORD).token
    with session_scope(session_factory) as s:
        assert not auth.change_password(s, one, "wrong password here", "another long password").ok
        assert not auth.change_password(s, one, PASSWORD, "short").ok
    with session_scope(session_factory) as s:
        assert auth.get_owner(s).failed_attempts == 1  # the wrong answer was kept
        assert auth.change_password(s, one, PASSWORD, "another long password").ok
    with session_scope(session_factory) as s:
        assert auth.current_session(s, one) is None and auth.current_session(s, two) is None
        assert not auth.login(s, PASSWORD).ok
        assert auth.login(s, "another long password").ok


def test_local_reset_ends_sessions_and_clears_lockout(session_factory):
    with session_scope(session_factory) as s:
        auth.issue_setup_code(s)
        auth.set_password_locally(s, PASSWORD)
        token = auth.login(s, PASSWORD).token
        auth.get_owner(s).locked_until = auth._now() + auth.LOCKOUT
        auth.set_password_locally(s, "brand new long password")
    with session_scope(session_factory) as s:
        assert auth.current_session(s, token) is None
        assert auth.login(s, "brand new long password").ok


def test_cli_sets_the_password(settings, monkeypatch, capsys):
    from kdp_autopilot import owner_cli
    from kdp_autopilot.services.bootstrap import bootstrap
    monkeypatch.setattr(owner_cli, "bootstrap", lambda: bootstrap(settings))
    answers = iter([PASSWORD, "different password!!"])
    monkeypatch.setattr(owner_cli.getpass, "getpass", lambda prompt="": next(answers))
    assert owner_cli.main() == 1
    answers = iter([PASSWORD, PASSWORD])
    assert owner_cli.main() == 0
    assert PASSWORD not in capsys.readouterr().out
    with session_scope(bootstrap(settings).session_factory) as s:
        assert auth.login(s, PASSWORD).ok
