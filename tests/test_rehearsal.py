"""The read-only rehearsal tool: it works on a temporary copy, never changes the file it is given, finds the version
by number and hash, counts findings like the Exports CSV, and compares them with an older CSV. Synthetic data."""

from __future__ import annotations

import pytest

from kdp_autopilot import rehearsal
from kdp_autopilot.backup import create_backup
from kdp_autopilot.db.models import ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import claims as svc
from kdp_autopilot.services import qc_reports as rep
from tests.test_claims import MEDICAL, SCIENCE, STAT, _version_with
from tests.test_qc_workspace import LONG_QUOTE

UNCITED = "Hand hygiene cuts ward infections by half [3]."


@pytest.fixture
def book(session_factory, engine, settings, tmp_path):
    pid, vid = _version_with(session_factory, MEDICAL, SCIENCE, STAT, LONG_QUOTE, UNCITED)
    with session_scope(session_factory) as s:
        svc.set_clinical(s, pid, True)
        version = s.get(ManuscriptVersion, vid)
        old_csv = tmp_path / "old.csv"
        items = rep.findings(s, version)
        # Pretend the old report also had a finding the new screens drop, and lacked one they raise.
        dropped = rep.Finding("QUOTATION", "One", "a passage the old screen flagged", "Direct quotation", "MEDIUM",
                              "No decision", "f" * 32, False)
        kept = [i for i in items if i.passage != UNCITED] + [dropped]
        old_csv.write_bytes(rep.findings_csv(version, kept))
        info = (version.version_no, version.content_hash, version.title)
    engine.dispose()
    return settings, info, old_csv, items


def test_rehearsal_on_a_database_copy_is_read_only_and_reproduces_counts(book):
    settings, (number, content_hash, title), old_csv, items = book
    db = settings.resolved_db_path
    before = rehearsal.sha256_file(db)
    blocking = sum(1 for i in items if i.kind == "CLAIM" and i.severity == "BLOCKING")
    result = rehearsal.rehearse(db, version_no=number, hash_prefix=content_hash[:16], title=title, old_csv=old_csv,
                                expected={"claims_blocking": blocking, "quotations": 999})
    assert rehearsal.sha256_file(db) == before and result.unchanged
    assert result.counts["claims_blocking"] == blocking >= 3  # medical, science and the clinical figure
    assert result.counts["citations"] >= 1 and result.counts["quotations"] >= 1
    assert any(p == "a passage the old screen flagged" for _, _, p in result.only_old)
    assert any(UNCITED in p for _, _, p, _ in result.only_new)
    report = rehearsal.to_markdown(result)
    assert "unchanged after the rehearsal" in report and content_hash in report
    assert "Not reproduced: Quotation findings (expected 999" in report
    assert "## Only in the old report (1)" in report


def test_rehearsal_on_a_backup_unpacks_into_a_temporary_folder(book, tmp_path):
    settings, (number, content_hash, _), _, items = book
    archive = create_backup(settings, "manual")
    data_files = sorted(p.name for p in settings.resolved_data_dir.rglob("*") if p.is_file())
    before = rehearsal.sha256_file(archive)
    result = rehearsal.rehearse(archive, version_no=number, hash_prefix=content_hash[:16])
    assert rehearsal.sha256_file(archive) == before
    assert sorted(p.name for p in settings.resolved_data_dir.rglob("*") if p.is_file()) == data_files
    assert sum(result.counts.values()) > 0


def test_rehearsal_refuses_the_wrong_version_or_hash(book):
    settings, (number, content_hash, _), _, _ = book
    db = settings.resolved_db_path
    with pytest.raises(rehearsal.RehearsalError, match="found 0"):
        rehearsal.rehearse(db, version_no=number, hash_prefix="00000000deadbeef")
    with pytest.raises(rehearsal.RehearsalError, match="found 0"):
        rehearsal.rehearse(db, version_no=number + 5, hash_prefix=content_hash[:16])
    with pytest.raises(rehearsal.RehearsalError, match="first 8"):
        rehearsal.rehearse(db, version_no=number, hash_prefix="89fc")
    with pytest.raises(rehearsal.RehearsalError, match="No such file"):
        rehearsal.rehearse(db.with_name("missing.db"), version_no=1, hash_prefix=content_hash[:16])


def test_command_line(book, tmp_path, capsys):
    settings, (number, content_hash, _), _, _ = book
    out = tmp_path / "report.md"
    code = rehearsal.main(["--db", str(settings.resolved_db_path), "--version", str(number), "--hash",
                           content_hash[:16], "--expect", "claims_other=0", "--out", str(out)])
    assert code == 0 and out.read_text().startswith("# Quality screen rehearsal")
    assert rehearsal.main(["--db", str(settings.resolved_db_path), "--version", "1", "--hash", "x" * 16,
                           "--expect", "bogus=1"]) == 2
    assert "Rehearsal stopped" in capsys.readouterr().err
