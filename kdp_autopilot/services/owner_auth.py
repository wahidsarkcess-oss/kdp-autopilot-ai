"""Owner authentication (spec sections 12 and 16).

Only the authenticated owner can approve publication or change a book's
publishing status. This is a single-owner login for an app that runs on the
owner's own computer:

* The password is stored only as a salted scrypt hash (Python's standard
  library); it is never logged, shown or stored in plain text.
* The first password can only be set with a one-time setup code. While no
  owner exists, a new code is made at every start-up and written to the
  terminal and the log file, so only someone with access to the computer
  running the app can claim it. ``python -m kdp_autopilot.owner_cli`` sets or
  resets the password from that computer too. Five wrong setup codes cancel
  the code; a new one is made when the app is started again.
* Sign-in creates a random session token kept only in the browser session's
  memory; the database stores just its SHA-256. Sessions end after 30 idle
  minutes or 8 hours, on sign-out, or when the password changes.
* "Keep me signed in on this device" also keeps the token in a cookie on that
  device. Such a session ends 7 days after it was last used, on sign-out, on
  "Sign out everywhere", or when the password changes. Its token is replaced at
  most once a day when the app is opened again, so an old copy stops working.
* Five wrong passwords lock sign-in for five minutes.
* Approving publication also needs the password re-entered within the last
  five minutes.

This app never asks for, stores or handles Amazon or KDP passwords.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import OwnerAccount, OwnerSession, UserSetting
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
SETUP_CODE_KEY = "owner.setup_code_hash"
SETUP_FAILURES_KEY = "owner.setup_code_failures"
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 256
MAX_FAILED_ATTEMPTS = 5
LOCKOUT = timedelta(minutes=5)
IDLE_TIMEOUT = timedelta(minutes=30)
ABSOLUTE_TIMEOUT = timedelta(hours=8)
REAUTH_WINDOW = timedelta(minutes=5)
REMEMBER_FOR = timedelta(days=7)  # a remembered session ends this long after it was last used
TOKEN_RENEW_EVERY = timedelta(days=1)  # a remembered session's token is replaced at most this often
TOUCH_EVERY = timedelta(minutes=1)  # "last seen" is written at most this often (fewer database writes)
DEVICE_MAX = 100
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1


class AuthError(PermissionError):
    """The owner is not signed in, or the password was not confirmed (shown to the owner as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


# --- hashing ---------------------------------------------------------------------------------

def hash_secret(secret: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(secret.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    enc = base64.b64encode
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${enc(salt).decode()}${enc(digest).decode()}"


def verify_secret(secret: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(secret.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r),
                                p=int(p), dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def password_problem(password: str) -> str | None:
    if len(password or "") < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters."
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"Use at most {MAX_PASSWORD_LENGTH} characters."
    if len(set(password)) < 5:
        return "Use a less repetitive password."
    return None


# --- the owner account -------------------------------------------------------------------------

def get_owner(session: Session) -> OwnerAccount | None:
    return session.get(OwnerAccount, 1)


def owner_exists(session: Session) -> bool:
    return get_owner(session) is not None


def issue_setup_code(session: Session) -> str | None:
    """A new one-time setup code while no owner exists (None once the owner is set up)."""
    if owner_exists(session):
        return None
    code = "-".join(secrets.token_hex(3).upper() for _ in range(3))
    row = session.scalar(select(UserSetting).where(UserSetting.key == SETUP_CODE_KEY))
    if row is None:
        session.add(UserSetting(key=SETUP_CODE_KEY, value=hash_secret(code)))
    else:
        row.value = hash_secret(code)
    _clear_setup_failures(session)
    session.flush()
    record_audit(session, "owner_setup_code_issued", entity_type="owner")
    return code


def _clear_setup_failures(session: Session) -> None:
    row = session.scalar(select(UserSetting).where(UserSetting.key == SETUP_FAILURES_KEY))
    if row is not None:
        session.delete(row)


def _setup_code_failed(session: Session) -> bool:
    """Count a wrong setup code; True when that was the last try and the code is now cancelled.

    Committed at once, because the caller's transaction is rolled back by the AuthError that follows.
    """
    row = session.scalar(select(UserSetting).where(UserSetting.key == SETUP_FAILURES_KEY))
    count = (int(row.value) if row is not None and row.value.isdigit() else 0) + 1
    cancelled = count >= MAX_FAILED_ATTEMPTS
    if cancelled:
        code_row = session.scalar(select(UserSetting).where(UserSetting.key == SETUP_CODE_KEY))
        if code_row is not None:
            session.delete(code_row)
        if row is not None:
            session.delete(row)
    elif row is None:
        session.add(UserSetting(key=SETUP_FAILURES_KEY, value=str(count)))
    else:
        row.value = str(count)
    session.flush()
    record_audit(session, "owner_setup_failed", entity_type="owner",
                 details={"reason": "setup code", "code_cancelled": cancelled})
    session.commit()
    return cancelled


def _revoke_all(session: Session) -> None:
    session.execute(update(OwnerSession).where(OwnerSession.revoked_at.is_(None)).values(revoked_at=_now()))


def create_owner(session: Session, password: str, setup_code: str) -> OwnerAccount:
    if owner_exists(session):
        raise AuthError("An owner password is already set.")
    row = session.scalar(select(UserSetting).where(UserSetting.key == SETUP_CODE_KEY))
    if row is None:
        raise AuthError("There is no setup code right now. Restart the app to get a new one (it is shown in the "
                        "terminal and the log), or run `python -m kdp_autopilot.owner_cli` on this computer.")
    if not verify_secret((setup_code or "").strip().upper(), row.value):
        if _setup_code_failed(session):
            raise AuthError("Too many wrong setup codes, so that code is cancelled. Restart the app to get a new "
                            "one, or run `python -m kdp_autopilot.owner_cli` on this computer.")
        raise AuthError("The setup code is not right. Use the newest code shown in the terminal or log when the "
                        "app started.")
    if problem := password_problem(password):
        raise AuthError(problem)
    owner = OwnerAccount(id=1, password_hash=hash_secret(password))
    session.add(owner)
    session.delete(row)
    _clear_setup_failures(session)
    session.flush()
    record_audit(session, "owner_created", actor=OWNER, entity_type="owner")
    return owner


def set_password_locally(session: Session, password: str) -> OwnerAccount:
    """Set or reset the owner password from the computer running the app (command line). Ends every session."""
    if problem := password_problem(password):
        raise AuthError(problem)
    owner = get_owner(session)
    if owner is None:
        owner = OwnerAccount(id=1, password_hash=hash_secret(password))
        session.add(owner)
    else:
        owner.password_hash = hash_secret(password)
        owner.password_changed_at = _now()
        owner.failed_attempts = 0
        owner.locked_until = None
    row = session.scalar(select(UserSetting).where(UserSetting.key == SETUP_CODE_KEY))
    if row is not None:
        session.delete(row)
    _clear_setup_failures(session)
    _revoke_all(session)
    session.flush()
    record_audit(session, "owner_password_set_locally", actor=OWNER, entity_type="owner")
    return owner


SECRET_APPLIED_KEY = "owner.secret_password_hash"


def apply_password_secret(session: Session, password: str) -> bool:
    """Use the password given as a secret (KDP_OWNER_PASSWORD) when it is new or has changed.

    The secret sets the owner password the first time and whenever the secret itself changes. A password
    changed later in the app is kept until the secret changes again, so changing the secret is also the
    way to reset a forgotten password. Returns True when the password was set.
    """
    row = session.scalar(select(UserSetting).where(UserSetting.key == SECRET_APPLIED_KEY))
    if row is not None and owner_exists(session) and verify_secret(password, row.value):
        return False
    set_password_locally(session, password)
    if row is None:
        session.add(UserSetting(key=SECRET_APPLIED_KEY, value=hash_secret(password)))
    else:
        row.value = hash_secret(password)
    session.flush()
    record_audit(session, "owner_password_set_from_secret", actor=OWNER, entity_type="owner")
    return True


def locked_for(owner: OwnerAccount) -> timedelta | None:
    until = _aware(owner.locked_until)
    if until is not None and until > _now():
        return until - _now()
    return None


def _check_password(session: Session, owner: OwnerAccount, password: str, action: str) -> bool:
    """True when right. Wrong answers are counted; the caller must commit so the count is kept."""
    wait = locked_for(owner)
    if wait is not None:
        raise AuthError(f"Too many wrong passwords. Try again in {max(1, int(wait.total_seconds() // 60) + 1)} "
                        "minute(s).")
    if verify_secret(password or "", owner.password_hash):
        owner.failed_attempts = 0
        owner.locked_until = None
        return True
    owner.failed_attempts += 1
    locked = owner.failed_attempts >= MAX_FAILED_ATTEMPTS
    if locked:
        owner.locked_until = _now() + LOCKOUT
        owner.failed_attempts = 0
    session.flush()
    record_audit(session, f"{action}_failed", entity_type="owner", details={"locked": locked})
    return False


@dataclass(frozen=True)
class LoginResult:
    ok: bool
    message: str
    token: str | None = None


def login(session: Session, password: str, *, remember: bool = False, device: str | None = None) -> LoginResult:
    """Sign in. Never raises for a wrong password, so the caller's transaction keeps the failure count."""
    owner = get_owner(session)
    if owner is None:
        return LoginResult(False, "No owner password is set yet.")
    try:
        if not _check_password(session, owner, password, "owner_login"):
            return LoginResult(False, "Wrong password.")
    except AuthError as exc:
        return LoginResult(False, str(exc))
    token = secrets.token_urlsafe(32)
    now = _now()
    session.add(OwnerSession(token_sha256=_token_hash(token), created_at=now, last_seen_at=now,
                             expires_at=now + (REMEMBER_FOR if remember else ABSOLUTE_TIMEOUT),
                             remembered=remember, device=_device(device), token_set_at=now))
    owner.last_login_at = now
    session.flush()
    record_audit(session, "owner_login", actor=OWNER, entity_type="owner", details={"remembered": remember})
    return LoginResult(True, "Signed in.", token)


def _device(label: str | None) -> str | None:
    label = " ".join((label or "").split())[:DEVICE_MAX]
    return label or None


@dataclass(frozen=True)
class Restored:
    token: str  # the token to keep from now on (a new one when it was replaced)
    renewed: bool


def restore(session: Session, token: str | None, device: str | None = None) -> Restored | None:
    """Sign in again from the token in a "keep me signed in" cookie, or None when it no longer works.

    Opening the app counts as using it, so the session lasts another 7 days. The token is replaced when it is
    older than a day; the cookie must then be written with the new token, and the old one stops working.
    """
    row = _live_session(session, token, touch=False)
    if row is None or not row.remembered:
        return None
    now = _now()
    renewed = row.token_set_at is None or _aware(row.token_set_at) + TOKEN_RENEW_EVERY <= now
    if renewed:
        token = secrets.token_urlsafe(32)
        row.token_sha256 = _token_hash(token)
        row.token_set_at = now
    row.last_seen_at = now
    row.expires_at = now + REMEMBER_FOR
    if device := _device(device):
        row.device = device
    session.flush()
    if renewed:
        record_audit(session, "owner_remembered_token_renewed", actor=OWNER, entity_type="owner")
    return Restored(token, renewed)


def remembered_sessions(session: Session) -> list[OwnerSession]:
    """Live "keep me signed in" sessions, most recently used first."""
    now = _now()
    rows = session.scalars(select(OwnerSession).where(OwnerSession.remembered.is_(True),
                                                      OwnerSession.revoked_at.is_(None))).all()
    live = [r for r in rows if _aware(r.expires_at) > now]
    return sorted(live, key=lambda r: _aware(r.last_seen_at), reverse=True)


def sign_out_everywhere(session: Session, token: str | None) -> int:
    """End every session on every device, this one included. Returns how many were ended."""
    require_owner(session, token)
    count = len(session.scalars(select(OwnerSession.id).where(OwnerSession.revoked_at.is_(None))).all())
    _revoke_all(session)
    session.flush()
    record_audit(session, "owner_signed_out_everywhere", actor=OWNER, entity_type="owner",
                 details={"sessions": count})
    return count


def _live_session(session: Session, token: str | None, *, touch: bool = True) -> OwnerSession | None:
    if not token:
        return None
    row = session.scalar(select(OwnerSession).where(OwnerSession.token_sha256 == _token_hash(token)))
    if row is None or row.revoked_at is not None:
        return None
    now = _now()
    if _aware(row.expires_at) <= now:
        return None
    if not row.remembered and _aware(row.last_seen_at) + IDLE_TIMEOUT <= now:
        return None
    if touch and _aware(row.last_seen_at) + TOUCH_EVERY <= now:
        row.last_seen_at = now
        if row.remembered:
            row.expires_at = now + REMEMBER_FOR  # 7 days from the last use
        session.flush()
    return row


def current_session(session: Session, token: str | None) -> OwnerSession | None:
    """The signed-in session for this token, or None when signed out or expired."""
    return _live_session(session, token)


def logout(session: Session, token: str | None) -> None:
    row = _live_session(session, token, touch=False)
    if row is not None:
        row.revoked_at = _now()
        session.flush()
        record_audit(session, "owner_logout", actor=OWNER, entity_type="owner")


def confirm_password(session: Session, token: str | None, password: str) -> LoginResult:
    """Re-enter the password before an approval. Never raises for a wrong password (the caller commits)."""
    row = _live_session(session, token)
    owner = get_owner(session)
    if row is None or owner is None:
        return LoginResult(False, "Sign in as the owner first.")
    try:
        if not _check_password(session, owner, password, "owner_reauth"):
            return LoginResult(False, "Wrong password.")
    except AuthError as exc:
        return LoginResult(False, str(exc))
    row.reauth_at = _now()
    session.flush()
    record_audit(session, "owner_reauth", actor=OWNER, entity_type="owner")
    return LoginResult(True, "Password confirmed.")


def require_owner(session: Session, token: str | None, *, fresh_password: bool = False) -> OwnerSession:
    """The owner's live session, or AuthError. With ``fresh_password`` the password must be re-entered recently."""
    row = _live_session(session, token)
    if row is None:
        raise AuthError("Only the signed-in owner can do this. Sign in on this page first.")
    if fresh_password:
        when = _aware(row.reauth_at)
        if when is None or when + REAUTH_WINDOW <= _now():
            raise AuthError("Re-enter your owner password to confirm this approval.")
    return row


def change_password(session: Session, token: str | None, current: str, new: str) -> LoginResult:
    """Change the password. Ends every session, this one included.

    A wrong current password is returned, not raised, so the caller's transaction keeps the failure count.
    """
    if _live_session(session, token) is None:
        return LoginResult(False, "Sign in as the owner first.")
    if problem := password_problem(new):
        return LoginResult(False, problem)
    owner = get_owner(session)
    try:
        if not _check_password(session, owner, current, "owner_password_change"):
            return LoginResult(False, "The current password is wrong.")
    except AuthError as exc:
        return LoginResult(False, str(exc))
    owner.password_hash = hash_secret(new)
    owner.password_changed_at = _now()
    _revoke_all(session)
    session.flush()
    record_audit(session, "owner_password_changed", actor=OWNER, entity_type="owner")
    return LoginResult(True, "Password changed. Sign in again.")
