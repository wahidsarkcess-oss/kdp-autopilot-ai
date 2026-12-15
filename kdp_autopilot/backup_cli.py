"""Back up, check and restore from the command line (Phase 8).

Usage:
    python -m kdp_autopilot.backup_cli create            make a full backup now
    python -m kdp_autopilot.backup_cli list              list full backups, newest first
    python -m kdp_autopilot.backup_cli verify FILE       check a backup without changing anything
    python -m kdp_autopilot.backup_cli restore FILE      restore (stop the app first)

Restore asks you to type RESTORE unless ``--yes`` is given. It refuses while
the app looks like it is running unless ``--force`` is given. Your current
data is backed up and moved aside first, never deleted.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from kdp_autopilot import backup
from kdp_autopilot.config import ConfigError, Settings, get_settings
from kdp_autopilot.logging_setup import configure_logging


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


def _record_restore(settings: Settings, result: backup.RestoreResult) -> None:
    """Write the restore into the restored database's audit log (upgrading it first if it is older)."""
    from kdp_autopilot.db.migrations import upgrade_database
    from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
    from kdp_autopilot.services.audit import record_audit

    engine = create_db_engine(settings.resolved_db_path)
    try:
        upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)
        with session_scope(make_session_factory(engine)) as session:
            record_audit(session, "backup_restored", actor="owner", entity_type="database",
                         details={"backup": result.restored_from.name,
                                  "safety_backup": result.safety_backup.name if result.safety_backup else None,
                                  "previous_data": str(result.previous_dir) if result.previous_dir else None})
    finally:
        engine.dispose()


def main(argv: list[str] | None = None, settings: Settings | None = None, stdin=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kdp_autopilot.backup_cli", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create", help="make a full backup now")
    sub.add_parser("list", help="list full backups")
    verify = sub.add_parser("verify", help="check a backup file")
    verify.add_argument("file", type=Path)
    restore = sub.add_parser("restore", help="restore a backup file (stop the app first)")
    restore.add_argument("file", type=Path)
    restore.add_argument("--yes", action="store_true", help="do not ask to type RESTORE")
    restore.add_argument("--force", action="store_true", help="restore even if the app was used in the last 2 minutes")
    args = parser.parse_args(argv)
    try:
        settings = settings or get_settings()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    configure_logging(settings.log_level, settings.log_dir)
    stdin = stdin or sys.stdin

    try:
        if args.command == "create":
            path = backup.create_backup(settings, "cli")
            backup.prune_backups(settings)
            print(f"Backup written: {path}")
            print("It holds your manuscripts and records. Keep copies somewhere private.")
            return 0
        if args.command == "list":
            items = backup.list_backups(settings)
            if not items:
                print(f"No full backups in {settings.full_backup_dir}")
            for info in items:
                print(f"{info.created_at:%Y-%m-%d %H:%M} UTC  {info.label:<11} {_size(info.size):>9}  {info.path}")
            return 0
        if args.command == "verify":
            result = backup.verify_backup(args.file)
            if result.ok:
                print(f"OK: {args.file} passed every check (schema v{result.schema_version}, "
                      f"made by app {result.manifest.get('app_version')}).")
                return 0
            print(f"FAILED: {args.file}", file=sys.stderr)
            for problem in result.problems:
                print(f"  - {problem}", file=sys.stderr)
            return 1
        # restore
        if not args.yes:
            print(f"This replaces the database and files in {settings.resolved_data_dir} with the backup "
                  f"{args.file}.\nYour current data is backed up and moved aside first.\nType RESTORE to go on: ",
                  end="", flush=True)
            if stdin.readline().strip() != "RESTORE":
                print("Nothing changed.")
                return 1
        result = backup.restore_backup(args.file, settings, force=args.force)
        _record_restore(settings, result)
        print(f"Restored from {result.restored_from}.")
        if result.safety_backup:
            print(f"Your data from before the restore is backed up in {result.safety_backup}")
        if result.previous_dir:
            print(f"and the files it replaced were moved to {result.previous_dir}")
        print("Start the app again. The owner password is the one saved in the backup.")
        return 0
    except backup.BackupError as exc:
        print(f"{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
