"""Rehearse the quality screens on a COPY of real data, read-only (v0.16).

Usage:
    python -m kdp_autopilot.rehearsal (--backup FILE.zip | --db FILE.db) --version 1 --hash 89fc034523f334e8 \
        [--title "Book title"] [--old-csv findings-v1.csv] [--expect claims_blocking=75 ...] [--out report.md]

What it does:

1. Hashes the file you give it, copies it into a new temporary folder, and works only on the copy. A backup is
   checked first and unpacked into the temporary folder; your data folder is never used.
2. Upgrades the copy to the current schema (with its own backup, inside the temporary folder).
3. Finds the manuscript version by number and content-hash prefix (and title, if given), and refuses if it does not
   match exactly one version.
4. Runs every screen on that version and counts findings the way the Exports CSV does: blocking claims (clinical,
   health, research, science, and figures in clinical material), other claims, citation findings, quotation
   findings, possible missed claims.
5. Compares them with the counts you expect (for example, the ones an earlier report gave) and, when you give the
   Exports CSV from the earlier version of the app, lists every finding only in the old report and only in the new
   one, by kind. The tool never decides which of those are false positives or misses: you read them.
6. Hashes your file again and confirms it is unchanged, then deletes the temporary folder.

Nothing is uploaded, nothing is sent anywhere, and no AI is used.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import shutil
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select

COUNT_KEYS = ("claims_blocking", "claims_other", "citations", "quotations", "missed_claims")
COUNT_LABELS = {"claims_blocking": "Claims that must be verified (blocking)", "claims_other": "Other claims",
                "citations": "Citation findings", "quotations": "Quotation findings",
                "missed_claims": "Possible missed claims (hints)"}
_KIND_OF_COUNT = {"CITATION": "citations", "QUOTATION": "quotations", "MISSED_CLAIM": "missed_claims"}


class RehearsalError(RuntimeError):
    """Shown as is."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


@dataclass
class Rehearsal:
    source: Path
    source_hash: str
    version_label: str
    clinical: bool
    counts: dict[str, int]
    by_chapter: dict[str, Counter]
    checks: list[tuple[str, str, str]]  # (name, status, detail) of the quality checks for these screens
    expected: dict[str, int] = field(default_factory=dict)
    only_old: list[tuple[str, str, str]] = field(default_factory=list)  # (kind, chapter, passage)
    only_new: list[tuple[str, str, str, str]] = field(default_factory=list)  # (kind, chapter, passage, reason)
    old_counts: dict[str, int] = field(default_factory=dict)
    unchanged: bool = False


def count_of(kind: str, severity: str) -> str | None:
    if kind == "CLAIM":
        return "claims_blocking" if severity == "BLOCKING" else "claims_other"
    return _KIND_OF_COUNT.get(kind)


def _prepare_copy(source: Path, work: Path):
    """The copy's Settings: a backup is verified and unpacked, a database file is copied."""
    from kdp_autopilot import backup
    from kdp_autopilot.config import Settings

    settings = Settings(environment="development", data_dir=work / "data")
    if source.suffix.lower() == ".zip":
        check = backup.verify_backup(source)
        if not check.ok:
            raise RehearsalError("The backup failed its checks: " + " ".join(check.problems))
        backup.restore_backup(source, settings, force=True)
    else:
        settings.resolved_data_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, settings.resolved_db_path)
    return settings


def _old_findings(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def rehearse(source: Path, *, version_no: int, hash_prefix: str, title: str | None = None,
             old_csv: Path | None = None, expected: dict[str, int] | None = None) -> Rehearsal:
    from kdp_autopilot.db.migrations import upgrade_database
    from kdp_autopilot.db.models import ManuscriptVersion
    from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
    from kdp_autopilot.quality.checks import check_citation_integrity, check_claims_verified, \
        check_quotations_reviewed
    from kdp_autopilot.services import claims as claims_svc
    from kdp_autopilot.services import qc_reports as rep
    from kdp_autopilot.services import quality as qsvc

    source = Path(source).resolve()
    if not source.is_file():
        raise RehearsalError(f"No such file: {source}")
    if len(hash_prefix) < 8:
        raise RehearsalError("Give at least the first 8 characters of the content hash.")
    before = sha256_file(source)
    work = Path(tempfile.mkdtemp(prefix="kdp-rehearsal-"))
    engine = None
    try:
        settings = _prepare_copy(source, work)
        engine = create_db_engine(settings.resolved_db_path)
        upgrade_database(engine, settings.resolved_db_path, work / "copy-backups")
        with session_scope(make_session_factory(engine)) as session:
            query = select(ManuscriptVersion).where(ManuscriptVersion.version_no == version_no,
                                                    ManuscriptVersion.content_hash.startswith(hash_prefix.lower()))
            versions = [v for v in session.scalars(query) if title is None or v.title.strip().lower()
                        == title.strip().lower()]
            if len(versions) != 1:
                raise RehearsalError(f"Expected exactly one manuscript version {version_no} with hash "
                                     f"{hash_prefix}…{' titled ' + repr(title) if title else ''}; found "
                                     f"{len(versions)}.")
            version = versions[0]
            items = rep.findings(session, version)
            data, _, _ = qsvc.build_input(session, version, settings.resolved_data_dir)
            checks = [(c.name, c.status.value, c.detail) for c in (check_claims_verified(data),
                                                                    check_citation_integrity(data),
                                                                    check_quotations_reviewed(data))]
            label = rep.version_label(version)
            clinical = claims_svc.is_clinical(session, version.manuscript.project_id)
    finally:
        if engine is not None:
            engine.dispose()
        shutil.rmtree(work, ignore_errors=True)

    counts = dict.fromkeys(COUNT_KEYS, 0)
    by_chapter: dict[str, Counter] = {}
    for item in items:
        key = count_of(item.kind, item.severity)
        if key:
            counts[key] += 1
            by_chapter.setdefault(item.chapter, Counter())[key] += 1
    result = Rehearsal(source, before, label, clinical, counts, by_chapter, checks, dict(expected or {}))
    if old_csv is not None:
        old = _old_findings(Path(old_csv))
        old_counts = dict.fromkeys(COUNT_KEYS, 0)
        for row in old:
            key = count_of(row.get("kind", ""), row.get("severity", ""))
            if key:
                old_counts[key] += 1
        result.old_counts = old_counts
        new_keys = {(i.kind, i.key) for i in items}
        old_keys = {(r.get("kind", ""), r.get("key", "")) for r in old}
        result.only_old = [(r["kind"], r.get("chapter", ""), r.get("passage", "")) for r in old
                           if (r.get("kind", ""), r.get("key", "")) not in new_keys
                           and count_of(r.get("kind", ""), r.get("severity", ""))]
        result.only_new = [(i.kind, i.chapter, i.passage, i.reason) for i in items
                           if (i.kind, i.key) not in old_keys and count_of(i.kind, i.severity)]
    result.unchanged = sha256_file(source) == before
    if not result.unchanged:
        raise RehearsalError("The source file changed during the rehearsal. This should never happen: stop and "
                             "check it.")
    return result


def _cell(text: str, limit: int = 160) -> str:
    return " ".join(str(text).split())[:limit].replace("|", "\\|")


def to_markdown(r: Rehearsal) -> str:
    lines = ["# Quality screen rehearsal (read-only copy)", "",
             f"- Source file: `{r.source.name}`, SHA-256 `{r.source_hash}`; "
             f"{'unchanged after the rehearsal' if r.unchanged else 'CHANGED'}",
             f"- {r.version_label}", f"- Clinical or health material: {'yes' if r.clinical else 'no'}", "",
             "The screens are rule-based. A count is what they found, not what is true; every difference below "
             "needs a person to read it.", "", "## Counts", "",
             "| Finding | Expected | Old report (CSV) | New screens |", "|---|---|---|---|"]
    for key in COUNT_KEYS:
        exp = r.expected.get(key)
        old = r.old_counts.get(key)
        lines.append(f"| {COUNT_LABELS[key]} | {'' if exp is None else exp} | {'' if old is None else old} | "
                     f"{r.counts[key]} |")
    mismatched = [k for k, v in r.expected.items() if r.counts.get(k) != v]
    lines += ["", "Every expected count is reproduced." if r.expected and not mismatched else
              ("Not reproduced: " + ", ".join(f"{COUNT_LABELS.get(k, k)} (expected {r.expected[k]}, now "
                                             f"{r.counts.get(k)})" for k in mismatched) if mismatched else
               "No expected counts were given.")]
    lines += ["", "## Quality checks on these screens", ""]
    lines += [f"- **{name}**: {status}. {_cell(detail, 300)}" for name, status, detail in r.checks]
    lines += ["", "## By chapter", "", "| Chapter | " + " | ".join(COUNT_LABELS[k] for k in COUNT_KEYS) + " |",
              "|---" * (len(COUNT_KEYS) + 1) + "|"]
    for chapter, counter in r.by_chapter.items():
        lines.append(f"| {_cell(chapter, 60)} | " + " | ".join(str(counter.get(k, 0)) for k in COUNT_KEYS) + " |")
    if r.old_counts:
        lines += ["", f"## Only in the old report ({len(r.only_old)})", "",
                  "Possible false positives the new screens no longer raise, or findings they now miss: read each.",
                  ""]
        lines += [f"- {kind} · {_cell(chapter, 60)} · {_cell(passage)}" for kind, chapter, passage in r.only_old]
        lines += ["", f"## Only in the new screens ({len(r.only_new)})", "",
                  "Possible misses of the old screens, or new false positives: read each.", ""]
        lines += [f"- {kind} · {_cell(chapter, 60)} · {_cell(passage)} — {_cell(reason, 120)}"
                  for kind, chapter, passage, reason in r.only_new]
    return "\n".join(lines) + "\n"


def _expected(pairs: list[str]) -> dict[str, int]:
    out = {}
    for pair in pairs:
        key, _, value = pair.partition("=")
        if key not in COUNT_KEYS or not value.isdigit():
            raise RehearsalError(f"--expect takes NAME=NUMBER with NAME one of {', '.join(COUNT_KEYS)}.")
        out[key] = int(value)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kdp_autopilot.rehearsal", description=__doc__.split("\n")[0])
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--backup", type=Path, help="a full backup (.zip) made by the app")
    src.add_argument("--db", type=Path, help="a COPY of the database file")
    parser.add_argument("--version", type=int, required=True, help="manuscript version number")
    parser.add_argument("--hash", required=True, help="content hash or its first characters")
    parser.add_argument("--title", help="the book's title, to be sure it is the right one")
    parser.add_argument("--old-csv", type=Path, help="the Exports 'All findings (CSV)' from the earlier report")
    parser.add_argument("--expect", nargs="*", default=[], metavar="NAME=N",
                        help="expected counts, e.g. claims_blocking=75 claims_other=12 citations=56 quotations=21")
    parser.add_argument("--out", type=Path, help="write the Markdown report here (default: print it)")
    args = parser.parse_args(argv)
    try:
        result = rehearse(args.backup or args.db, version_no=args.version, hash_prefix=args.hash, title=args.title,
                          old_csv=args.old_csv, expected=_expected(args.expect))
    except RehearsalError as exc:
        print(f"Rehearsal stopped: {exc}", file=sys.stderr)
        return 2
    report = to_markdown(result)
    if args.out:
        args.out.write_text(report, encoding="utf-8")
        print(f"Report written to {args.out}")
    else:
        print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
