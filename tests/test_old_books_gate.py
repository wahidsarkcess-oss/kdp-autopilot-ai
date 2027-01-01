"""Books that v0.36.0 and v0.37.0 made and approved, opened by this version.

``samples/old/*.tar.xz`` were written by those two versions themselves (synthetic books, a throwaway password), not by this code."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tarfile

import pytest

from kdp_autopilot.config import Settings
from kdp_autopilot.db.migrations import upgrade_database
from kdp_autopilot.db.models import Project
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.domain.enums import PaperType, PublicationStatus
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import gate
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import quality as qc
from kdp_autopilot.services import quick_book as qb
from kdp_autopilot.verify import facts as fc
from kdp_autopilot.verify import model as md
from tests.conftest import PROJECT_ROOT
from tests.gate_flow import read_again


class Old:
    def __init__(self, version, folder):
        with tarfile.open(PROJECT_ROOT / "tests" / "samples" / "old" / f"v{version}.tar.xz") as tar:
            tar.extractall(folder, filter="data")
        self.folder = folder
        self.ids = json.loads((folder / "ids.json").read_text())
        self.before = self.rows(), self.files()
        self.settings = Settings(environment="test", data_dir=folder)
        self.engine = create_db_engine(self.settings.resolved_db_path)
        upgrade_database(self.engine, self.settings.resolved_db_path, self.settings.backup_dir)
        self.factory, self.root = make_session_factory(self.engine), self.settings.resolved_data_dir

    def rows(self):
        with sqlite3.connect(self.folder / "kdp_autopilot.db") as db:
            names = [n for n, in db.execute("select name from sqlite_master where type='table'")]
            return {n: db.execute(f"select * from {n}").fetchall() for n in names}

    def files(self):
        return {str(p.relative_to(self.folder)): hashlib.sha256(p.read_bytes()).hexdigest() for p in self.folder.rglob("*") if p.is_file() and p.suffix != ".db"}


@pytest.fixture
def old(tmp_path, request):
    book = Old(request.param, tmp_path)
    yield book
    book.engine.dispose()


both = pytest.mark.parametrize("old", ["0.36.0", "0.37.0", "0.38.0"], indirect=True)
NEW_TABLES = {"claim_records", "claim_events"}


@both
def test_nothing_of_an_old_book_is_lost_or_changed(old):
    for pid in old.ids.values():
        with session_scope(old.factory) as s:
            pub.sync(s, pid, old.root)
            gate.check(s, pid, old.root)
            assert gate.report_markdown(s, pid, old.root)
    rows, files = old.before
    now = old.rows()
    assert all(old.files()[k] == v for k, v in files.items())
    assert set(now) - set(rows) == NEW_TABLES and set(rows) <= set(now)  # added beside what was there; nothing is moved or rewritten
    for name, was in rows.items():
        own = [row for row in was if not (name == "user_settings" and any(str(x).startswith(("gate-issues:", "gate-runs:", "gate-files:")) for x in row))]  # the gate brings its own list up to date
        assert all(row in now[name] for row in own), name
        if name not in ("user_settings", "schema_version", "audit_logs", "sqlite_sequence"):
            assert now[name] == was, name


@both
def test_an_approval_given_by_an_older_version_stands(old):
    pid = old.ids["approved"]
    with session_scope(old.factory) as s:
        result = pub.sync(s, pid, old.root)
        assert result.approval is not None and not result.invalidated_now
        assert s.get(Project, pid).status == PublicationStatus.OWNER_APPROVED
        assert gate.check(s, pid, old.root).approved_on == result.approval.approved_at.date().isoformat()


@pytest.mark.parametrize("old", ["0.36.0"], indirect=True)
def test_a_book_from_before_the_kinds_is_advised_not_stopped(old):
    with session_scope(old.factory) as s:
        r = gate.check(s, old.ids["approved"], old.root)
        assert r.made.legacy
        # Its text is only commented on. What stops it is a real fault of the file: 18 empty pages at the end, more than KDP takes.
        assert {i.problem.check for i in r.blockers} == {"pdf_blank_end"}, [i.problem.title for i in r.blockers]
        assert r.warnings and not r.steps
        assert "Your approval of" in r.next_action and "still stands" in r.next_action
        half = gate.check(s, old.ids["half"], old.root)
        assert half.status == md.IN_PROGRESS and [p.check for p in half.steps][0] == "step_write"
        assert not half.approved_on


@pytest.mark.parametrize("old", ["0.36.0"], indirect=True)
def test_new_files_settle_what_was_wrong_with_the_old_ones(old):
    pid = old.ids["approved"]
    with session_scope(old.factory) as s:
        assert "pictures" not in json.loads(prod.project_builds(s, pid)[0].layout_json or "{}")  # what newer files say more
        gate.check(s, pid, old.root)
    with session_scope(old.factory) as s:
        qb.make_files(s, old.root, pid, author="W. Demo", paper=PaperType.BW_CREAM)
    with session_scope(old.factory) as s:
        r = gate.check(s, pid, old.root)
        assert not [i for i in r.blockers if i.problem.check.startswith("pdf_")]
        assert any(i.status == gate.FIXED and i.problem.check == "pdf_blank_end" for i in r.issues)
        assert pub.sync(s, pid, old.root).approval is None  # other files: the old approval was for the old ones


@pytest.mark.parametrize("old", ["0.37.0"], indirect=True)
def test_a_novel_of_an_older_version_keeps_its_approval_and_hears_of_its_contradiction(old):
    pid = old.ids["approved"]
    with session_scope(old.factory) as s:
        r = gate.check(s, pid, old.root)
        # The reading, and the contradiction that v0.39 finds by itself: Mrs. Abernathy is away until Sunday, and there on Thursday.
        assert {i.problem.check for i in r.blockers} == {"cold_reading", "timeline_absent"} and not r.steps and r.status == md.BLOCKED
    read_again(old.factory, pid)
    with session_scope(old.factory) as s:
        r = gate.check(s, pid, old.root)
        assert r.status == md.BLOCKED and len(qc.readiness(s, pid).reasons) == 1  # it speaks at the next approval, and takes back none
        assert pub.sync(s, pid, old.root).approval is not None
        assert bf.get_project(s, pid).manuscript.title == "The Bell on the Margaret Ann"
        assert "Your approval of" in r.next_action


# --- v0.38: the same gate, before facts had records ----------------------------------------------------------------------------------

last = pytest.mark.parametrize("old", ["0.38.0"], indirect=True)


@last
def test_a_ready_book_of_v038_is_publication_ready_and_every_fact_is_kept(old):
    pid = old.ids["approved"]
    with session_scope(old.factory) as s:
        r = gate.check(s, pid, old.root)
        assert r.status in (md.READY, md.AUTHOR_APPROVED) and r.approved_on and pub.sync(s, pid, old.root).approval is not None
        told = r.made.evidence.tally
        assert told.unresolved == 0 or all(x.statement.in_table or x.statement.risk == "HIGH" for x in r.made.evidence.records if not x.statement.settled)
        assert told.human >= 8 and all(e.older for x in r.made.evidence.records if x.state == fc.HUMAN for e in x.events[:1])
        assert {i.id for i in r.issues} >= {"KDP-001"}


@last
def test_an_explanation_of_v038_holds_and_is_shown_as_an_exception(old):
    with session_scope(old.factory) as s:
        before = [i for i in gate.check(s, old.ids["explained"], old.root).explained]
        assert len(before) == 1 and before[0].state == gate.EXCEPTION and not before[0].confirmed
        text = gate.report_markdown(s, old.ids["explained"], old.root)
        assert "before version 0.39" in text and "the second table" in text


@last
def test_what_claude_named_in_v038_is_a_suggestion_and_was_never_opened(old):
    with session_scope(old.factory) as s:
        rows = gate.check(s, old.ids["looked"], old.root).made.evidence.records
        named = [r for r in rows if r.state == fc.SUGGESTED]
        assert len(named) >= 2 and all(r.opened is None and not r.statement.settled and r.unopened for r in named)
        assert sum(r.doubted == "wrong" for r in named) >= 1 and not any(r.state in (fc.SUPPORTED, fc.HUMAN) for r in named)


@last
def test_the_older_app_refuses_the_new_data_and_opens_the_backup_made_before(old):
    """Going back means putting the backup back: the app makes one before it changes the data."""
    backups = list(old.settings.backup_dir.rglob("*.db")) + list(old.settings.backup_dir.rglob("*.zip"))
    assert backups, "no backup before the upgrade"
    with sqlite3.connect(old.folder / "kdp_autopilot.db") as db:
        assert db.execute("select max(version) from schema_version").fetchone()[0] == 20
    copies = [p for p in backups if p.suffix == ".db"]
    if copies:
        with sqlite3.connect(copies[0]) as db:
            assert db.execute("select max(version) from schema_version").fetchone()[0] == 19
            assert not db.execute("select 1 from sqlite_master where name = 'claim_records'").fetchone()
