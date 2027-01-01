"""Online copy of the app's data in a private GitHub repository (cloud mode).

Free hosts such as Streamlit Community Cloud do not keep the app's data
folder: a restart or a sleep wipes it. In cloud mode the app therefore keeps
its data in a second, **private** GitHub repository (the "data repository"):

* **Load on start.** When the app starts and has no local copy of the newest
  saved data, it downloads the snapshot from the data repository, checks it
  exactly like a backup file (hashes, SQLite integrity, schema version) and
  restores it before the database is opened.
* **Save after changes.** Every database commit marks the data as changed. A
  background thread waits until the changes settle (15 seconds, at most one
  save every 30 seconds; every 90 seconds when only drafts changed) and then
  saves a snapshot. After an approval or a sign-out the app asks for a save
  at once (``save_soon``). A failed save is tried again after 1, 2, 4 ...
  minutes (at most an hour), or later if GitHub's rate limit says so.
  Only files that changed are uploaded; an unchanged snapshot sends nothing.
* **One snapshot, not a growing history.** Each save is a single commit with
  no parent, so the repository stays about the size of the data. Once a day
  the save is also kept on a ``restore-<weekday>`` branch, which gives seven
  daily restore points.

The snapshot uses the same layout as a full backup (``manifest.json``,
``database/<file>``, ``files/...``), so the same checks protect both.

Safety rules:

* Nothing is ever saved to a repository that is not private.
* If the data could not be loaded at start, nothing is saved, so a failed
  start can never overwrite the good copy.
* If the data repository changed since this copy loaded it (another copy of
  the app saved to it), saving stops and says so instead of overwriting.
* The token is never logged, shown or written to disk.

Saving and loading happen only in cloud mode, so a copy on a PC never
touches the online data.
"""

from __future__ import annotations

import atexit
import base64
import hashlib
import json
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from kdp_autopilot import __version__
from kdp_autopilot.backup import (DB_PREFIX, FILES_PREFIX, FORMAT, FORMAT_VERSION, MANIFEST, BackupError,
                                  _data_files, _schema_version_of, restore_backup)
from kdp_autopilot.config import Settings
from kdp_autopilot.logging_setup import get_logger

log = get_logger("cloud_sync")

API = "https://api.github.com"
STATE_FILE = ".cloud-sync.json"
POINT_PREFIX = "restore-"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# Save this long after the last change, and not more often than every MIN_GAP seconds. Phones lose a page
# quickly (Safari drops a backgrounded tab, a free host restarts), so the gap is kept short for real work.
SETTLE_SECONDS = 15.0
MIN_GAP_SECONDS = 30.0
# Drafts (text kept while typing, services/drafts.py) change often and each save uploads the whole database, so
# when only drafts changed the copy is saved at most every DRAFT_GAP seconds. GitHub limits how many writes an
# app may make (about 500 an hour); this keeps a busy writing session well inside that.
DRAFT_GAP_SECONDS = 90.0
# After an important step (approval, sign-out) a save is asked for at once; this is the only wait left.
URGENT_SECONDS = 2.0
# After a failed save: wait RETRY_SECONDS, then twice as long after each further failure, up to MAX_BACKOFF.
# When GitHub says how long to wait (Retry-After, or the time its rate limit resets) that is used if longer.
RETRY_SECONDS = 60.0
MAX_BACKOFF_SECONDS = 3600.0
PRIVACY_RECHECK_SECONDS = 3600.0
MAX_BLOB_BYTES = 95 * 1024 * 1024  # GitHub refuses blobs of 100 MB and more
_SNAPSHOT_KINDS = (MANIFEST, DB_PREFIX, FILES_PREFIX)


class CloudSyncError(RuntimeError):
    """The online copy could not be loaded or saved (message is shown to the owner as is)."""


class GitHubError(CloudSyncError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class GitHubRateLimited(GitHubError):
    """GitHub asked the app to slow down (HTTP 429, or 403 with a rate-limit answer)."""

    def __init__(self, status: int, retry_after: float | None):
        wait = f" It asked to wait {int(retry_after)} seconds." if retry_after else ""
        super().__init__(status, "GitHub asked the app to slow down (rate limit)." + wait
                         + " Nothing was lost; the app waits before it tries GitHub again.")
        self.retry_after = retry_after


# --- talking to GitHub --------------------------------------------------------------------------

# transport(method, path, body, raw) -> (status, payload) or (status, payload, headers). Headers (names in lower
# case) are optional so a simple transport still works; they let the app honour GitHub's Retry-After.
Transport = Callable[[str, str, "dict | None", bool], "tuple[int, bytes] | tuple[int, bytes, dict[str, str]]"]


def _rate_limit_wait(status: int, payload: bytes, headers: dict[str, str], now: float | None = None) -> float | None:
    """Seconds GitHub asked to wait when this answer is a rate limit; -1.0 when it is one without a time; else None.

    GitHub answers a rate limit with 429, or with 403 and either ``x-ratelimit-remaining: 0`` (primary limit) or a
    message about a (secondary) rate limit. A 403 for missing access is not a rate limit.
    """
    if status not in (403, 429):
        return None
    try:
        message = str(json.loads(payload.decode("utf-8")).get("message", "")).lower()
    except (ValueError, UnicodeDecodeError, AttributeError):
        message = ""
    limited = (status == 429 or headers.get("x-ratelimit-remaining") == "0" or "rate limit" in message
               or "retry-after" in headers)
    if not limited:
        return None
    retry_after = headers.get("retry-after", "").strip()
    if retry_after.isdigit():
        return float(retry_after)
    reset = headers.get("x-ratelimit-reset", "").strip()
    if reset.isdigit():
        return max(0.0, float(reset) - (time.time() if now is None else now))
    return -1.0


def urllib_transport(token: str, timeout: float = 60.0) -> Transport:
    """HTTP calls to the GitHub REST API with the standard library (no extra package)."""

    def call(method: str, path: str, body: dict | None, raw: bool) -> tuple[int, bytes]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(API + path, data=data, method=method)
        request.add_header("Authorization", f"Bearer {token}")
        request.add_header("Accept", "application/vnd.github.raw+json" if raw else "application/vnd.github+json")
        request.add_header("X-GitHub-Api-Version", "2022-11-28")
        request.add_header("User-Agent", "kdp-autopilot-ai")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (fixed https host)
                return response.status, response.read(), {k.lower(): v for k, v in response.headers.items()}
        except urllib.error.HTTPError as exc:
            headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
            return exc.code, exc.read(), headers

    return call


def git_blob_sha(content: bytes) -> str:
    """The id Git gives a file's content (lets us skip uploading files GitHub already has)."""
    return hashlib.sha1(b"blob %d\x00" % len(content) + content, usedforsecurity=False).hexdigest()


class GitHub:
    """The few Git Data API calls the sync needs, with retries for passing network errors."""

    def __init__(self, repo: str, transport: Transport, retries: int = 2, pause: float = 2.0):
        self.repo = repo
        self._transport = transport
        self._retries = retries
        self._pause = pause

    def _call(self, method: str, path: str, body: dict | None = None, *, raw: bool = False,
              ok: tuple[int, ...] = (200, 201)) -> tuple[int, bytes]:
        last: Exception | None = None
        for attempt in range(self._retries + 1):
            try:
                answer = self._transport(method, f"/repos/{self.repo}{path}", body, raw)
            except (OSError, TimeoutError) as exc:  # network trouble: try again
                last = exc
            else:
                status, payload = answer[0], answer[1]
                headers = answer[2] if len(answer) > 2 else {}
                wait = _rate_limit_wait(status, payload, headers)
                if wait is not None:
                    # Never retried here: retrying at once is what GitHub forbids. CloudSync waits and tries later.
                    raise GitHubRateLimited(status, wait if wait >= 0 else None)
                if status in ok or status < 500:
                    return status, payload
                last = GitHubError(status, f"GitHub answered {status}")
            if attempt < self._retries:
                time.sleep(self._pause * (attempt + 1))
        raise CloudSyncError(f"GitHub could not be reached: {last}")

    def _json(self, method: str, path: str, body: dict | None = None, *, ok=(200, 201)) -> dict | list:
        status, payload = self._call(method, path, body, ok=ok)
        if status not in ok:
            raise GitHubError(status, _github_problem(status, payload, self.repo))
        return json.loads(payload.decode("utf-8"))

    def is_private(self) -> bool:
        status, payload = self._call("GET", "")
        if status != 200:
            raise GitHubError(status, _github_problem(status, payload, self.repo))
        return bool(json.loads(payload.decode("utf-8")).get("private"))

    def head(self, branch: str) -> str | None:
        status, payload = self._call("GET", f"/git/ref/heads/{urllib.parse.quote(branch)}")
        if status in (404, 409):  # no such branch, or an empty repository
            return None
        if status != 200:
            raise GitHubError(status, _github_problem(status, payload, self.repo))
        return json.loads(payload.decode("utf-8"))["object"]["sha"]

    def commit(self, sha: str) -> dict:
        return self._json("GET", f"/git/commits/{sha}")

    def tree(self, commit_sha: str) -> dict[str, str]:
        """Path -> blob id of every file in a commit."""
        tree_sha = self.commit(commit_sha)["tree"]["sha"]
        data = self._json("GET", f"/git/trees/{tree_sha}?recursive=1")
        if data.get("truncated"):
            raise CloudSyncError("The data repository holds too many files to read in one go.")
        return {item["path"]: item["sha"] for item in data.get("tree", []) if item.get("type") == "blob"}

    def blob(self, sha: str) -> bytes:
        status, payload = self._call("GET", f"/git/blobs/{sha}", raw=True)
        if status != 200:
            raise GitHubError(status, _github_problem(status, payload, self.repo))
        return payload

    def upload(self, content: bytes) -> str:
        body = {"content": base64.b64encode(content).decode("ascii"), "encoding": "base64"}
        return self._json("POST", "/git/blobs", body)["sha"]

    def make_tree(self, entries: dict[str, str]) -> str:
        tree = [{"path": path, "mode": "100644", "type": "blob", "sha": sha} for path, sha in sorted(entries.items())]
        return self._json("POST", "/git/trees", {"tree": tree})["sha"]

    def make_commit(self, tree_sha: str, message: str) -> str:
        return self._json("POST", "/git/commits", {"message": message, "tree": tree_sha, "parents": []})["sha"]

    def set_branch(self, branch: str, sha: str, *, exists: bool | None = None) -> None:
        quoted = urllib.parse.quote(branch)
        if exists is not False:
            status, payload = self._call("PATCH", f"/git/refs/heads/{quoted}", {"sha": sha, "force": True})
            if status == 200:
                return
            if exists or status not in (404, 422):
                raise GitHubError(status, _github_problem(status, payload, self.repo))
        self._json("POST", "/git/refs", {"ref": f"refs/heads/{branch}", "sha": sha})

    def branches_with_prefix(self, prefix: str) -> list[tuple[str, str]]:
        data = self._json("GET", f"/git/matching-refs/heads/{urllib.parse.quote(prefix)}")
        return [(item["ref"].removeprefix("refs/heads/"), item["object"]["sha"]) for item in data]


def _github_problem(status: int, payload: bytes, repo: str) -> str:
    try:
        detail = str(json.loads(payload.decode("utf-8")).get("message", ""))[:200]
    except (ValueError, UnicodeDecodeError, AttributeError):
        detail = ""
    if status == 401:
        # GitHub's own reason ("Bad credentials", "Requires authentication") tells a wrong or expired token apart
        # from one that never arrived. GitHub never repeats the token in it; it is still cut short and kept to
        # plain printable characters before it is shown.
        reason = "".join(ch for ch in detail if ch.isprintable())[:120].strip()
        said = f" (GitHub said: {reason})" if reason else ""
        return (f"GitHub did not accept the token in KDP_SYNC_TOKEN{said}. Check that the token has not expired "
                "and was pasted whole, or make a new token and paste it in the app's secrets.")
    if status in (403, 404):
        return (f"The token cannot reach the data repository {repo} (GitHub answered {status}). Check KDP_SYNC_REPO "
                "and that the token has Contents: Read and write for that repository.")
    return f"GitHub answered {status} for the data repository {repo}" + (f": {detail}" if detail else ".")


# --- status shown in the app ----------------------------------------------------------------------

@dataclass(frozen=True)
class SyncStatus:
    enabled: bool
    repo: str | None
    branch: str
    start_result: str | None  # "loaded", "current", "empty" or None before start
    loaded: bool
    pending: bool
    saving: bool
    last_saved_at: datetime | None
    last_checked_at: datetime | None
    last_error: str | None
    rate_limited: bool = False  # the last failure was GitHub's rate limit
    next_try_at: datetime | None = None  # when the next save may be tried after a failure
    failures: int = 0  # failed saves in a row


@dataclass(frozen=True)
class RestorePoint:
    branch: str
    sha: str
    saved_at: datetime | None


@dataclass
class _Snapshot:
    entries: dict[str, str]  # path -> blob id, without the manifest
    sources: dict[str, Path]  # path -> local file to read when uploading
    manifest: bytes


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_snapshot_path(path: str) -> bool:
    return path == MANIFEST or path.startswith((DB_PREFIX, FILES_PREFIX))


class CloudSync:
    """Keeps the data folder and the private data repository in step. One per running app."""

    def __init__(self, settings: Settings, transport: Transport | None = None, *, clock=time.monotonic):
        if not settings.sync_enabled:
            raise CloudSyncError("Cloud saving is off (KDP_CLOUD_MODE with KDP_SYNC_REPO and KDP_SYNC_TOKEN).")
        self.settings = settings
        token = settings.sync_token.get_secret_value() if settings.sync_token else ""
        self.github = GitHub(settings.sync_repo or "", transport or urllib_transport(token))
        self.branch = settings.sync_branch
        self._clock = clock
        self._lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._loaded = False
        self._start_result: str | None = None
        self._known_head: str | None = None
        self._remote_tree: dict[str, str] = {}
        self._other_files: dict[str, str] = {}  # files in the repository that are not app data (README)
        self._changes = 0
        self._saved_changes = 0
        self._last_change = 0.0
        self._urgent = False
        # Changes that are more than drafts (books, research, settings, approvals) get the short gap.
        self._real_changes = 0
        self._saved_real_changes = 0
        self._failures = 0
        self._retry_at = -1e12  # clock time before which no save is tried after a failure
        self._rate_limited = False
        self._last_attempt = -1e12
        self._saving = False
        self._last_saved_at: datetime | None = None
        self._last_checked_at: datetime | None = None
        self._last_error: str | None = None
        self._private_checked = -1e12
        self._point_day: str | None = None
        self._hash_cache: dict[str, tuple[int, int, str, str]] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._exit_hook = False
        self._stopped_for_good = False

    # --- state --------------------------------------------------------------------------------
    def status(self) -> SyncStatus:
        next_try = None
        if self._failures and self._retry_at > self._clock():
            next_try = _now() + timedelta(seconds=self._retry_at - self._clock())
        return SyncStatus(enabled=True, repo=self.github.repo, branch=self.branch, start_result=self._start_result,
                          loaded=self._loaded, pending=self.pending, saving=self._saving,
                          last_saved_at=self._last_saved_at, last_checked_at=self._last_checked_at,
                          last_error=self._last_error, rate_limited=self._rate_limited, next_try_at=next_try,
                          failures=self._failures)

    @property
    def pending(self) -> bool:
        return self._changes != self._saved_changes

    @property
    def pending_real(self) -> bool:
        """Changes other than drafts are waiting to be saved."""
        return self._real_changes != self._saved_real_changes

    def mark_changed(self, *, draft_only: bool = False) -> None:
        """Note a database change. ``draft_only`` when the commit only kept drafts (they get a longer gap)."""
        with self._state_lock:
            self._changes += 1
            if not draft_only:
                self._real_changes += 1
            self._last_change = self._clock()

    def save_soon(self) -> None:
        """Ask the background thread to save the pending changes now, without the usual waits.

        Used after an approval or a sign-out, so the step is online within seconds. After a failed save the
        retry wait still applies, so a broken token or network is not hammered.
        """
        with self._state_lock:
            self._urgent = True

    def _state_path(self) -> Path:
        return self.settings.resolved_data_dir / STATE_FILE

    def _read_state(self) -> dict:
        try:
            data = json.loads(self._state_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if data.get("repo") != self.github.repo or data.get("branch") != self.branch:
            return {}
        return data

    def _write_state(self) -> None:
        data = {"repo": self.github.repo, "branch": self.branch, "head": self._known_head,
                "point_day": self._point_day}
        try:
            self._state_path().write_text(json.dumps(data), encoding="utf-8")
        except OSError as exc:
            log.warning("Could not write the cloud sync state file: %s", exc)

    def _check_private(self, *, force: bool = False) -> None:
        if not force and self._clock() - self._private_checked < PRIVACY_RECHECK_SECONDS:
            return
        if not self.github.is_private():
            raise CloudSyncError(f"The data repository {self.github.repo} is public. Your books and records are "
                                 "never saved to a public repository: make it private on GitHub (Settings, Danger "
                                 "zone, Change visibility), then restart the app.")
        self._private_checked = self._clock()

    # --- loading ------------------------------------------------------------------------------
    def load_on_start(self) -> str:
        """Bring the data folder up to the saved copy before the database is opened.

        Returns "loaded" (downloaded and restored), "current" (this copy already has it) or "empty"
        (nothing saved yet). Raises CloudSyncError when the saved copy exists but cannot be loaded.
        """
        with self._lock:
            if self._loaded:
                return self._start_result or "current"
            self._check_private(force=True)
            head = self.github.head(self.branch)
            tree = self.github.tree(head) if head else {}
            state = self._read_state()
            self._point_day = state.get("point_day")
            if MANIFEST not in tree:
                result = "empty"
            elif state.get("head") == head and self.settings.resolved_db_path.is_file():
                result = "current"
            else:
                self._download_and_restore(tree)
                result = "loaded"
            self._known_head = head
            self._remote_tree = {p: s for p, s in tree.items() if _is_snapshot_path(p)}
            self._other_files = {p: s for p, s in tree.items() if not _is_snapshot_path(p)}
            self._loaded = True
            self._start_result = result
            self._last_checked_at = _now()
            if result in ("empty", "current"):
                # "empty": the first save makes the online copy. "current": this disk's copy was last in step with
                # the online one, but the app may have stopped (crash, out of memory) after changing it and before
                # saving, and that change would otherwise wait for the next one. The next save compares the
                # snapshot with the online copy first, so unchanged data sends nothing (not even a request).
                self.mark_changed()
            self._write_state()
            log.info("Cloud data copy at start: %s (%s, branch %s)", result, self.github.repo, self.branch)
            return result

    def _download_and_restore(self, tree: dict[str, str]) -> None:
        wanted = {p: s for p, s in tree.items() if _is_snapshot_path(p)}
        with tempfile.TemporaryDirectory(prefix="kdp-cloud-load-") as tmp:
            archive_path = Path(tmp) / "cloud-snapshot.zip"
            with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                for path, sha in sorted(wanted.items()):
                    content = self.github.blob(sha)
                    if git_blob_sha(content) != sha:
                        raise CloudSyncError(f"{path} in the data repository did not download correctly.")
                    archive.writestr(path, content)
            try:
                restore_backup(archive_path, self.settings, force=True)
            except BackupError as exc:
                raise CloudSyncError(f"The saved online copy failed its checks, so it was not loaded and nothing "
                                     f"was saved over it. {exc}") from exc

    # --- saving -------------------------------------------------------------------------------
    def _file_ids(self, path: Path) -> tuple[int, str, str]:
        """Size, Git blob id and SHA-256 of a file, remembered while the file is unchanged."""
        info = path.stat()
        key = str(path)
        cached = self._hash_cache.get(key)
        if cached and cached[0] == info.st_size and cached[1] == info.st_mtime_ns:
            return info.st_size, cached[2], cached[3]
        if info.st_size > MAX_BLOB_BYTES:
            raise CloudSyncError(f"{path.name} is larger than 95 MB, which GitHub does not accept. Delete or "
                                 "shrink it to keep saving online.")
        data = path.read_bytes()
        ids = (len(data), git_blob_sha(data), hashlib.sha256(data).hexdigest())
        self._hash_cache[key] = (info.st_size, info.st_mtime_ns, ids[1], ids[2])
        return ids

    def _snapshot(self, work: Path) -> _Snapshot:
        db_path = self.settings.resolved_db_path
        if not db_path.is_file():
            raise CloudSyncError("There is no database to save yet.")
        copy = work / db_path.name
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(copy))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        db_bytes = copy.read_bytes()
        db_entry = DB_PREFIX + db_path.name
        entries = {db_entry: git_blob_sha(db_bytes)}
        sources = {db_entry: copy}
        files = []
        for path, relative in _data_files(self.settings):
            size, blob_id, sha256 = self._file_ids(path)
            name = FILES_PREFIX + relative.as_posix()
            entries[name] = blob_id
            sources[name] = path
            files.append({"path": name, "size": size, "sha256": sha256})
        from kdp_autopilot.db.migrations import LATEST_VERSION

        manifest = {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "app_version": __version__,
            "schema_version": _schema_version_of(copy),
            "app_schema_version": LATEST_VERSION,
            "created_at": _now().isoformat(),
            "label": "cloud",
            "database": {"path": db_entry, "size": len(db_bytes), "sha256": hashlib.sha256(db_bytes).hexdigest()},
            "files": files,
        }
        return _Snapshot(entries=entries, sources=sources,
                         manifest=json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"))

    def save(self, *, reason: str = "change") -> bool:
        """Save a snapshot when something changed. Returns True when a new copy was written."""
        with self._lock:
            if not self._loaded:
                raise CloudSyncError("The online copy was not loaded at start, so nothing is saved over it.")
            with self._state_lock:
                changes, real_changes = self._changes, self._real_changes
            self._last_attempt = self._clock()
            self._urgent = False
            self._saving = True
            try:
                written = self._save_locked(reason)
            except CloudSyncError as exc:
                self._failed(exc)
                raise
            except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
                error = CloudSyncError(f"Saving the online copy failed: {exc}")
                self._failed(error)
                raise error from exc
            finally:
                self._saving = False
            with self._state_lock:
                # Only what was counted before the snapshot is marked saved; later changes stay pending.
                self._saved_changes = max(self._saved_changes, changes)
                self._saved_real_changes = max(self._saved_real_changes, real_changes)
            self._last_error = None
            self._failures = 0
            self._rate_limited = False
            self._retry_at = -1e12
            self._last_checked_at = _now()
            return written

    def _failed(self, exc: CloudSyncError) -> None:
        """Remember a failed save and when to try again: exponential backoff, or longer if GitHub asked."""
        self._failures += 1
        self._last_error = str(exc)
        self._rate_limited = isinstance(exc, GitHubRateLimited)
        wait = min(RETRY_SECONDS * 2 ** (self._failures - 1), MAX_BACKOFF_SECONDS)
        if isinstance(exc, GitHubRateLimited) and exc.retry_after:
            wait = max(wait, min(exc.retry_after, MAX_BACKOFF_SECONDS))
        self._retry_at = self._clock() + wait
        log.error("Saving the online copy failed (%s in a row, next try in %d s): %s", self._failures, wait, exc)

    def _save_locked(self, reason: str) -> bool:
        with tempfile.TemporaryDirectory(prefix="kdp-cloud-save-") as tmp:
            snap = self._snapshot(Path(tmp))
            remote_data = {p: s for p, s in self._remote_tree.items() if p != MANIFEST}
            if snap.entries == remote_data and MANIFEST in self._remote_tree:
                return False
            self._check_private()
            head = self.github.head(self.branch)
            if head != self._known_head:
                raise CloudSyncError("The online copy was changed by another copy of the app since this one loaded "
                                     "it, so this copy did not save over it. Restart the app (Manage app, Reboot) "
                                     "to load the newest copy.")
            have = set(self._remote_tree.values()) | set(self._other_files.values())
            for path, sha in sorted(snap.entries.items()):
                if sha in have:
                    continue
                content = snap.sources[path].read_bytes()
                if git_blob_sha(content) != sha:  # changed while saving: try again on the next round
                    raise CloudSyncError(f"{path} changed while it was being saved; it will be saved again.")
                if self.github.upload(content) != sha:
                    raise CloudSyncError(f"GitHub stored {path} differently from this copy.")
                have.add(sha)
            manifest_sha = self.github.upload(snap.manifest)
            tree = dict(self._other_files) | snap.entries | {MANIFEST: manifest_sha}
            tree_sha = self.github.make_tree(tree)
            stamp = _now()
            commit = self.github.make_commit(
                tree_sha, f"Saved by KDP Autopilot AI {__version__} at {stamp:%Y-%m-%d %H:%M} UTC ({reason})")
            self.github.set_branch(self.branch, commit, exists=head is not None)
            self._known_head = commit
            self._remote_tree = snap.entries | {MANIFEST: manifest_sha}
            self._last_saved_at = stamp
            self._keep_restore_point(commit, stamp)
            self._write_state()
            log.info("Online copy saved (%s files)", len(tree))
            return True

    def _keep_restore_point(self, commit: str, stamp: datetime) -> None:
        day = stamp.strftime("%Y-%m-%d")
        branch = POINT_PREFIX + WEEKDAYS[stamp.weekday()]
        if self._point_day is None:
            # A restart wipes the app's files, and the note of today's restore point with them; GitHub still knows.
            # Without this, the first save after a restart took the place of the restore point kept earlier that day.
            self._point_day = self._kept_on(branch)
        if self._point_day == day:
            return
        try:
            self.github.set_branch(branch, commit)
        except CloudSyncError as exc:  # the save itself worked; a missed restore point is only logged
            log.warning("Could not keep today's restore point: %s", exc)
            return
        self._point_day = day

    def _kept_on(self, branch: str) -> str | None:
        """The day (UTC) a restore point was last kept, from the date of its commit. None when there is none or GitHub
        can't say: then today's first save keeps it, as before."""
        try:
            sha = self.github.head(branch)
            if sha is None:
                return None
            date = self.github.commit(sha)["committer"]["date"]
            return datetime.fromisoformat(date.replace("Z", "+00:00")).astimezone(timezone.utc).strftime("%Y-%m-%d")
        except (CloudSyncError, KeyError, ValueError, TypeError):
            return None

    # --- restore points -----------------------------------------------------------------------
    def restore_points(self) -> list[RestorePoint]:
        points = []
        for branch, sha in self.github.branches_with_prefix(POINT_PREFIX):
            if branch.removeprefix(POINT_PREFIX) not in WEEKDAYS:
                continue
            try:
                date = self.github.commit(sha)["committer"]["date"]
                saved = datetime.fromisoformat(date.replace("Z", "+00:00"))
            except (CloudSyncError, KeyError, ValueError):
                saved = None
            points.append(RestorePoint(branch=branch, sha=sha, saved_at=saved))
        return sorted(points, key=lambda p: p.saved_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True)

    def load_restore_point(self, branch: str) -> None:
        """Replace the current data with a restore point. The caller closes the database first."""
        if not branch.startswith(POINT_PREFIX) or branch.removeprefix(POINT_PREFIX) not in WEEKDAYS:
            raise CloudSyncError("That is not one of the app's restore points.")
        with self._lock:
            sha = self.github.head(branch)
            if sha is None:
                raise CloudSyncError("That restore point no longer exists.")
            tree = self.github.tree(sha)
            if MANIFEST not in tree:
                raise CloudSyncError("That restore point holds no saved data.")
            self._download_and_restore(tree)
            self.mark_changed()

    @contextmanager
    def paused(self) -> Iterator[None]:
        """Hold off saving while the data folder is being replaced."""
        with self._lock:
            yield

    # --- background saving --------------------------------------------------------------------
    def due(self) -> bool:
        if not self._loaded or not self.pending:
            return False
        now = self._clock()
        if self._failures:
            return now >= self._retry_at  # backing off after a failure: not even an urgent save goes sooner
        if self._urgent:
            return now - self._last_attempt >= URGENT_SECONDS
        gap = MIN_GAP_SECONDS if self.pending_real else DRAFT_GAP_SECONDS
        return now - self._last_change >= SETTLE_SECONDS and now - self._last_attempt >= gap

    def save_if_due(self) -> bool:
        """Save when due. Never waits behind a save that is already running (it would only queue a second one)."""
        if not self.due():
            return False
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if not self.due():  # another save finished while this one checked
                return False
            return self.save(reason="change")
        except CloudSyncError:
            return False
        finally:
            self._lock.release()

    def start_background(self, interval: float = 5.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return

        def loop() -> None:
            while not self._stop.wait(interval):
                self.save_if_due()

        self._thread = threading.Thread(target=loop, name="kdp-cloud-sync", daemon=True)
        self._thread.start()
        if not self._exit_hook:
            atexit.register(self.save_at_exit)
            self._exit_hook = True

    def stop_background(self, *, for_good: bool = False) -> None:
        self._stopped_for_good = self._stopped_for_good or for_good
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        self._thread = None
        self._stop = threading.Event()

    def save_at_exit(self) -> None:
        if self._loaded and self.pending and not self._stopped_for_good:
            try:
                self.save(reason="app stopping")
            except CloudSyncError:
                pass


# --- one instance per running app ---------------------------------------------------------------

_instance: CloudSync | None = None
_instance_lock = threading.Lock()


def get_sync(settings: Settings, transport: Transport | None = None) -> CloudSync | None:
    """The running app's CloudSync, or None outside cloud mode. Kept across Streamlit reruns."""
    global _instance
    if not settings.sync_enabled:
        return None
    with _instance_lock:
        current = _instance
        if (current is None or current.github.repo != settings.sync_repo or current.branch != settings.sync_branch
                or current.settings.resolved_data_dir != settings.resolved_data_dir):
            if current is not None:
                current.stop_background(for_good=True)
            _instance = CloudSync(settings, transport)
        return _instance


def current_sync() -> CloudSync | None:
    return _instance


def save_soon() -> None:
    """Ask for an online save at once, if this copy saves online (does nothing on a PC)."""
    sync = _instance
    if sync is not None:
        sync.save_soon()


def reset_sync() -> None:
    """Forget the instance (tests)."""
    global _instance
    with _instance_lock:
        if _instance is not None:
            _instance.stop_background(for_good=True)
        _instance = None


def _only_drafts(objects) -> bool:
    """True when every changed row is a kept draft (``user_settings`` key ``draft:...``)."""
    from kdp_autopilot.db.models import UserSetting
    from kdp_autopilot.services.drafts import PREFIX

    return all(isinstance(o, UserSetting) and (o.key or "").startswith(PREFIX) for o in objects)


_TOUCH_FIELDS = frozenset({"last_seen_at", "expires_at"})


def _only_session_touches(objects) -> bool:
    """True when every changed row is a sign-in whose "last seen" time (and, for a remembered sign-in, its end
    time) moved forward. Such commits are not worth an online save of their own: they go with the next one.
    A sign-in, sign-out, renewed token or anything else is a real change."""
    from sqlalchemy import inspect as sa_inspect

    from kdp_autopilot.db.models import OwnerSession

    if not objects:
        return False
    for o in objects:
        if not isinstance(o, OwnerSession):
            return False
        state = sa_inspect(o)
        if state.pending or state.deleted:
            return False
        changed = {a.key for a in state.attrs if a.history.has_changes()}
        if not changed or not changed <= _TOUCH_FIELDS:
            return False
    return True


def watch_sessions(session_factory, sync: CloudSync) -> None:
    """Mark the data as changed after every database commit that wrote something.

    A commit that only kept drafts is marked ``draft_only``, so it is saved online on the longer draft gap. A
    commit that only moved a sign-in's "last seen" time is not marked at all.
    """
    from sqlalchemy import event

    def after_flush(session, _context) -> None:
        changed = [*session.new, *session.dirty, *session.deleted]
        if _only_session_touches(changed):
            return  # saved with the next real change
        session.info["kdp_wrote"] = True
        if not _only_drafts(changed):
            session.info["kdp_real_write"] = True

    def after_commit(session) -> None:
        real = session.info.pop("kdp_real_write", False)
        if session.info.pop("kdp_wrote", False):
            sync.mark_changed(draft_only=not real)

    def after_rollback(session) -> None:
        session.info.pop("kdp_wrote", None)
        session.info.pop("kdp_real_write", None)

    def do_orm_execute(state) -> None:
        if state.is_update or state.is_delete or state.is_insert:  # bulk statements: never only drafts
            state.session.info["kdp_wrote"] = True
            state.session.info["kdp_real_write"] = True

    event.listen(session_factory, "after_flush", after_flush)
    event.listen(session_factory, "after_commit", after_commit)
    event.listen(session_factory, "after_rollback", after_rollback)
    event.listen(session_factory, "do_orm_execute", do_orm_execute)

