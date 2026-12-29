"""Full backups and restore (Phase 8).

A full backup is one zip file holding:

* ``manifest.json``: format, app version, schema version, time, and the size
  and SHA-256 of every other entry;
* ``database/<name>.db``: a consistent copy of the SQLite database made with
  SQLite's online backup API (safe while the app is running);
* ``files/...``: every file under the data folder (manuscript files,
  production files, listings, exports) except logs, earlier backups and
  restore leftovers.

A backup is checked before it is trusted: entry names must be plain relative
paths (no ``..``, no absolute or drive paths, no links), sizes are capped
("zip bombs" are refused), every hash must match the manifest, and the
database must pass SQLite's integrity and foreign-key checks and must not be
newer than this app.

Restore is done from the command line while the app is stopped
(``python -m kdp_autopilot.backup_cli restore <file>``). It makes a safety
backup of the current data first, then moves the current database and files
aside to ``restore-previous-<time>/`` (never deleting them) and puts the
backup's copies in their place. If anything fails part-way, the moved files
are put back.

Backups contain private manuscripts and records. They are written to
``<data>/backups/full/`` (excluded from Git) and are not encrypted: keep
copies somewhere private.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

from kdp_autopilot import __version__
from kdp_autopilot.config import Settings
from kdp_autopilot.logging_setup import get_logger

log = get_logger("backup")

FORMAT = "kdp-autopilot-backup"
FORMAT_VERSION = 1
MANIFEST = "manifest.json"
DB_PREFIX = "database/"
FILES_PREFIX = "files/"
NAME_PREFIX = "kdp-backup-"
HEARTBEAT_FILE = "app.heartbeat"
HEARTBEAT_FRESH = timedelta(seconds=120)
AUTO_INTERVAL = timedelta(hours=24)
# Folders and files in the data folder that are never part of a backup.
EXCLUDED_TOP = {"backups", "logs", HEARTBEAT_FILE, ".cloud-sync.json"}
EXCLUDED_PREFIXES = ("restore-previous-", ".restore-staging-", ".backup-tmp-")
MAX_ENTRIES = 200_000
MAX_TOTAL_BYTES = 20 * 1024 ** 3  # 20 GB uncompressed
MAX_RATIO = 200  # refuse entries that expand more than 200x (and are over 10 MB)
_CHUNK = 1024 * 1024
LABELS = ("manual", "auto", "pre-restore", "cli")


class BackupError(RuntimeError):
    """A backup could not be made, read or restored (message is shown as is)."""


@dataclass(frozen=True)
class BackupInfo:
    path: Path
    label: str
    created_at: datetime
    size: int


@dataclass
class VerifyResult:
    path: Path
    problems: list[str] = field(default_factory=list)
    manifest: dict | None = None

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def schema_version(self) -> int | None:
        return (self.manifest or {}).get("schema_version")


@dataclass(frozen=True)
class RestoreResult:
    restored_from: Path
    safety_backup: Path | None
    previous_dir: Path | None
    schema_version: int | None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _excluded(relative: PurePosixPath, db_names: set[str]) -> bool:
    top = relative.parts[0]
    if top in EXCLUDED_TOP or top.startswith(EXCLUDED_PREFIXES):
        return True
    # The live database (and its journal files) is copied through SQLite's backup API, not as a file.
    return len(relative.parts) == 1 and top in db_names


def _db_names(settings: Settings) -> set[str]:
    name = settings.resolved_db_path.name
    return {name, f"{name}-journal", f"{name}-wal", f"{name}-shm"}


def _data_files(settings: Settings) -> list[tuple[Path, PurePosixPath]]:
    root = settings.resolved_data_dir
    names = _db_names(settings) if settings.resolved_db_path.parent == root else set()
    found: list[tuple[Path, PurePosixPath]] = []
    if not root.is_dir():
        return found
    for path in sorted(root.rglob("*")):
        relative = PurePosixPath(path.relative_to(root).as_posix())
        if _excluded(relative, names) or path.is_symlink() or not path.is_file():
            continue
        found.append((path, relative))
    return found


def heartbeat(settings: Settings) -> None:
    """Note that the app is running (restore refuses while this is fresh)."""
    try:
        settings.resolved_data_dir.mkdir(parents=True, exist_ok=True)
        (settings.resolved_data_dir / HEARTBEAT_FILE).write_text(_now().isoformat(), encoding="utf-8")
    except OSError:  # never stop a page because of the heartbeat
        pass


def app_seems_running(settings: Settings, now: float | None = None) -> bool:
    path = settings.resolved_data_dir / HEARTBEAT_FILE
    if not path.is_file():
        return False
    age = (now if now is not None else time.time()) - path.stat().st_mtime
    return age < HEARTBEAT_FRESH.total_seconds()


def _schema_version_of(db_file: Path) -> int | None:
    # Path.as_uri percent-escapes '#', spaces and other URI-reserved characters.
    # Without that, valid Windows paths can be truncated as SQLite URI fragments.
    con = sqlite3.connect(f"{db_file.resolve().as_uri()}?mode=ro", uri=True)
    try:
        exists = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_version'").fetchone()
        if not exists:
            return None
        value = con.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
        return int(value) if value is not None else None
    finally:
        con.close()


def create_backup(settings: Settings, label: str = "manual") -> Path:
    """Write a full backup zip and return its path. Safe while the app is running."""
    if label not in LABELS:
        raise BackupError(f"Unknown backup label {label!r}")
    db_path = settings.resolved_db_path
    if not db_path.is_file():
        raise BackupError("There is no database to back up yet. Start the app once first.")
    out_dir = settings.full_backup_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = _now().strftime("%Y%m%dT%H%M%S%fZ")
    target = out_dir / f"{NAME_PREFIX}{stamp}-{label}.zip"
    work = Path(tempfile.mkdtemp(prefix=".backup-tmp-", dir=settings.resolved_data_dir))
    partial = target.with_suffix(".zip.partial")
    try:
        snapshot = work / db_path.name
        src = sqlite3.connect(str(db_path))
        dst = sqlite3.connect(str(snapshot))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        db_hash, db_size = _sha256_file(snapshot)
        files = []
        entries: list[tuple[Path, str]] = [(snapshot, DB_PREFIX + db_path.name)]
        for path, relative in _data_files(settings):
            digest, size = _sha256_file(path)
            arcname = FILES_PREFIX + relative.as_posix()
            files.append({"path": arcname, "size": size, "sha256": digest})
            entries.append((path, arcname))
        from kdp_autopilot.db.migrations import LATEST_VERSION  # local import: migrations imports models

        manifest = {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "app_version": __version__,
            "schema_version": _schema_version_of(snapshot),
            "app_schema_version": LATEST_VERSION,
            "created_at": _now().isoformat(),
            "label": label,
            "database": {"path": DB_PREFIX + db_path.name, "size": db_size, "sha256": db_hash},
            "files": files,
        }
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
            archive.writestr(MANIFEST, json.dumps(manifest, indent=2, sort_keys=True))
            for path, arcname in entries:
                archive.write(path, arcname)
        os.replace(partial, target)
        try:
            os.chmod(target, stat.S_IRUSR | stat.S_IWUSR)  # owner only (POSIX; ignored on Windows)
        except OSError:
            pass
    except (OSError, sqlite3.Error, zipfile.BadZipFile) as exc:
        partial.unlink(missing_ok=True)
        raise BackupError(f"The backup could not be written: {exc}") from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
    log.info("Full backup written to %s", target)
    return target


def list_backups(settings: Settings) -> list[BackupInfo]:
    """Full backups in the backup folder, newest first."""
    folder = settings.full_backup_dir
    result: list[BackupInfo] = []
    if not folder.is_dir():
        return result
    for path in folder.glob(f"{NAME_PREFIX}*.zip"):
        stem = path.stem[len(NAME_PREFIX):]
        stamp, _, label = stem.partition("-")
        try:
            created = datetime.strptime(stamp, "%Y%m%dT%H%M%S%fZ").replace(tzinfo=timezone.utc)
        except ValueError:
            created = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc)
        result.append(BackupInfo(path=path, label=label or "unknown", created_at=created, size=path.stat().st_size))
    return sorted(result, key=lambda b: b.created_at, reverse=True)


def prune_backups(settings: Settings, keep: int | None = None) -> list[Path]:
    """Delete the oldest automatic and manual backups beyond ``keep``. Safety backups made before a restore stay."""
    keep = settings.backup_keep if keep is None else keep
    candidates = [b for b in list_backups(settings) if b.label != "pre-restore"]
    removed = []
    for info in candidates[keep:]:
        info.path.unlink(missing_ok=True)
        removed.append(info.path)
    if removed:
        log.info("Removed %s old backup(s)", len(removed))
    return removed


def auto_backup_if_due(settings: Settings, now: datetime | None = None) -> Path | None:
    """At start-up: one automatic backup a day (when switched on), then prune old ones."""
    if not settings.auto_backup or not settings.resolved_db_path.is_file():
        return None
    now = now or _now()
    newest = next((b for b in list_backups(settings) if b.label in ("auto", "manual", "cli")), None)
    if newest is not None and now - newest.created_at < AUTO_INTERVAL:
        return None
    path = create_backup(settings, "auto")
    prune_backups(settings)
    return path


# --- checking ------------------------------------------------------------------------------------

def _safe_name(name: str) -> str | None:
    """Problem with an entry name, or None when it is a plain relative path."""
    if not name or "\\" in name or name.startswith("/") or "\x00" in name:
        return "has an unsafe name"
    if len(name) > 1 and name[1] == ":":
        return "names a drive"
    parts = PurePosixPath(name).parts
    if any(part in ("..", ".", "") for part in parts) or name.endswith("/"):
        return "has an unsafe name"
    if name != MANIFEST and not name.startswith((DB_PREFIX, FILES_PREFIX)):
        return "is not part of a backup"
    if name.startswith(FILES_PREFIX):
        top = parts[1] if len(parts) > 1 else ""
        if top in EXCLUDED_TOP or top.startswith(EXCLUDED_PREFIXES):
            return "would overwrite a protected folder"
    return None


def _check_entry_sizes(info: zipfile.ZipInfo) -> str | None:
    if stat.S_ISLNK(info.external_attr >> 16):
        return "is a link"
    if info.file_size > 10 * 1024 ** 2 and info.compress_size and info.file_size / info.compress_size > MAX_RATIO:
        return "expands too much (possible zip bomb)"
    return None


def _hash_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with archive.open(info) as handle:
        while chunk := handle.read(_CHUNK):
            size += len(chunk)
            if size > limit:
                raise BackupError(f"{info.filename} is larger than its recorded size")
            digest.update(chunk)
    return digest.hexdigest(), size


def _check_database(db_file: Path) -> list[str]:
    from kdp_autopilot.db.migrations import LATEST_VERSION

    problems = []
    try:
        con = sqlite3.connect(f"{db_file.resolve().as_uri()}?mode=ro", uri=True)
        try:
            result = con.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                problems.append(f"The database failed SQLite's integrity check: {result}")
            if con.execute("PRAGMA foreign_key_check").fetchone() is not None:
                problems.append("The database has broken links between records (foreign key check failed).")
        finally:
            con.close()
        version = _schema_version_of(db_file)
    except sqlite3.Error as exc:
        return [f"The database in the backup cannot be read: {exc}"]
    if version is None:
        problems.append("The database in the backup was not made by this app (no schema version).")
    elif version > LATEST_VERSION:
        problems.append(f"The backup's database is schema v{version}, newer than this app (v{LATEST_VERSION}). "
                        "Update the app first.")
    return problems


def verify_backup(path: Path, *, max_total_bytes: int = MAX_TOTAL_BYTES) -> VerifyResult:
    """Check a backup zip completely. Never extracts anything outside a temporary folder."""
    result = VerifyResult(path=Path(path))
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as exc:
        result.problems.append(f"This is not a readable zip file: {exc}")
        return result
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ENTRIES:
            result.problems.append("The backup has too many files.")
            return result
        names = [i.filename for i in infos]
        if len(names) != len(set(names)):
            result.problems.append("The backup lists the same file twice.")
        for info in infos:
            problem = _safe_name(info.filename) or _check_entry_sizes(info)
            if problem:
                result.problems.append(f"{info.filename!r} {problem}.")
        if sum(i.file_size for i in infos) > max_total_bytes:
            result.problems.append("The backup is larger than the allowed size.")
        if result.problems:
            return result
        if MANIFEST not in names:
            result.problems.append("The backup has no manifest.json.")
            return result
        try:
            manifest = json.loads(archive.read(MANIFEST).decode("utf-8"))
            if manifest.get("format") != FORMAT or manifest.get("format_version") != FORMAT_VERSION:
                raise ValueError("unknown format")
            database = manifest["database"]
            listed = {database["path"]: database} | {f["path"]: f for f in manifest["files"]}
        except (ValueError, KeyError, TypeError, UnicodeDecodeError, AttributeError):
            result.problems.append("manifest.json is not a KDP Autopilot AI backup manifest.")
            return result
        result.manifest = manifest
        present = set(names) - {MANIFEST}
        if not str(database.get("path", "")).startswith(DB_PREFIX):
            result.problems.append("The manifest does not point to a database.")
        for name in sorted(present - set(listed)):
            result.problems.append(f"{name} is in the zip but not in the manifest.")
        for name in sorted(set(listed) - present):
            result.problems.append(f"{name} is in the manifest but missing from the zip.")
        if result.problems:
            return result
        by_name = {i.filename: i for i in infos}
        for name, entry in listed.items():
            try:
                digest, size = _hash_entry(archive, by_name[name], int(entry["size"]))
            except (BackupError, zipfile.BadZipFile, OSError, ValueError, KeyError) as exc:
                result.problems.append(f"{name} cannot be read: {exc}")
                continue
            if size != int(entry["size"]) or digest != entry.get("sha256"):
                result.problems.append(f"{name} does not match its recorded hash (changed or damaged).")
        if result.problems:
            return result
        with tempfile.TemporaryDirectory(prefix="kdp-verify-") as tmp:
            db_file = Path(tmp) / "check.db"
            with archive.open(by_name[database["path"]]) as src, db_file.open("wb") as dst:
                shutil.copyfileobj(src, dst, _CHUNK)
            result.problems.extend(_check_database(db_file))
    return result


# --- restoring -----------------------------------------------------------------------------------

def _top_level_items(settings: Settings) -> list[Path]:
    root = settings.resolved_data_dir
    names = _db_names(settings) if settings.resolved_db_path.parent == root else set()
    items = []
    if root.is_dir():
        for child in sorted(root.iterdir()):
            rel = PurePosixPath(child.name)
            if not _excluded(rel, names):
                items.append(child)
    return items


def _db_items(settings: Settings) -> list[Path]:
    db = settings.resolved_db_path
    return [db.parent / n for n in sorted(_db_names(settings)) if (db.parent / n).exists()]


def restore_backup(path: Path, settings: Settings, *, force: bool = False) -> RestoreResult:
    """Replace the current database and data files with a backup's. Run only while the app is stopped."""
    path = Path(path).resolve()
    if app_seems_running(settings) and not force:
        raise BackupError("The app looks like it is running (it was used in the last two minutes). Stop it, wait "
                          "two minutes and try again.")
    check = verify_backup(path)
    if not check.ok:
        raise BackupError("The backup failed its checks, nothing was changed: " + " ".join(check.problems))
    manifest = check.manifest or {}
    root = settings.resolved_data_dir
    root.mkdir(parents=True, exist_ok=True)
    safety = create_backup(settings, "pre-restore") if settings.resolved_db_path.is_file() else None

    stamp = _now().strftime("%Y%m%dT%H%M%SZ")
    staging = root / f".restore-staging-{stamp}"
    previous = root / f"restore-previous-{stamp}"
    staging.mkdir()
    moved: list[tuple[Path, Path]] = []
    placed: list[Path] = []
    try:
        with zipfile.ZipFile(path) as archive:
            db_entry = manifest["database"]["path"]
            for info in archive.infolist():
                if info.filename == MANIFEST:
                    continue
                if info.filename == db_entry:
                    target = staging / "__database__"
                else:
                    relative = PurePosixPath(info.filename[len(FILES_PREFIX):])
                    target = staging.joinpath(*relative.parts)
                if staging.resolve() not in target.resolve().parents:  # belt and braces after verify
                    raise BackupError(f"Refusing to write {info.filename!r} outside the restore folder")
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst, _CHUNK)
        # Move the current data aside (never deleted), then put the backup's copies in place.
        previous.mkdir()
        for item in _top_level_items(settings) + _db_items(settings):
            dest = previous / item.name if item.parent == root else previous / "database-elsewhere" / item.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(item), str(dest))
            moved.append((dest, item))
        db_target = settings.resolved_db_path
        db_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(staging / "__database__"), str(db_target))
        placed.append(db_target)
        for child in sorted(staging.iterdir()):
            dest = root / child.name
            shutil.move(str(child), str(dest))
            placed.append(dest)
    except Exception as exc:
        for item in placed:
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)
        for dest, original in reversed(moved):
            shutil.move(str(dest), str(original))
        shutil.rmtree(staging, ignore_errors=True)
        if previous.is_dir() and not any(previous.iterdir()):
            previous.rmdir()
        if isinstance(exc, BackupError):
            raise
        raise BackupError(f"The restore failed and your current data was put back: {exc}") from exc
    shutil.rmtree(staging, ignore_errors=True)
    if not any(previous.iterdir()):
        previous.rmdir()
        previous_dir = None
    else:
        previous_dir = previous
    log.warning("Restored backup %s (current data moved to %s)", path, previous_dir)
    return RestoreResult(restored_from=path, safety_backup=safety, previous_dir=previous_dir,
                         schema_version=manifest.get("schema_version"))
