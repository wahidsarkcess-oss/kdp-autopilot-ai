"""Whole sample books taken all the way to "Publication-ready", once for each test process, and copied for every test.

The declarations, looked-up facts and reviews made here are test data for made-up books. The app never makes them."""

from __future__ import annotations

import json
import shutil
from contextlib import contextmanager
from pathlib import Path

from kdp_autopilot.config import Settings
from kdp_autopilot.db.migrations import upgrade_database
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.domain.enums import RevisionSource
from kdp_autopilot.listing.model import RIGHTS_CHECKLIST, ai_checklist
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import book_pictures as bp
from kdp_autopilot.services import claim_records as rec
from kdp_autopilot.services import gate
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import quality as qc
from kdp_autopilot.services import second_opinion as so
from tests import kdp_flow as kf
from tests.test_sample_books import BLUE, SAMPLES, edit, files, walk

SOURCE = "Test data: Royal Horticultural Society website"
URL = "https://www.rhs.org.uk/herbs"  # never opened by a test


def confirm(session, pid: str, key: str, verdict: str = rec.SUPPORTS, **source) -> None:
    """A person read a source against one statement (test data: nobody did)."""
    rec.read_by_person(session, pid, key, verdict, rec.make_source(**{"organisation": SOURCE, "title": "Growing herbs", "url": URL, "section": "Indoors"} | source), confirmed=True,
                       explanation="Test data: the page says the same about it.", reader="Test data: a made-up qualified reader")


def settle(factory, pid: str) -> None:
    """Every statement looked up and every answer worked out, as the owner would say it (test data)."""
    with session_scope(factory) as s:
        report = gate.look(s, pid)
        for key in [x.key for x in report.made.evidence.statements]:
            confirm(s, pid, key)
        if hand := [e.key for e in report.made.evidence.sums_by_hand]:
            gate.confirm_answers(s, pid, hand, confirmed=True)


def read_again(factory, pid: str) -> None:
    """The second reading of the finished text, which found nothing (test data)."""
    with session_scope(factory) as s:
        while (job := so.reading_request(s, pid)) is not None:
            so.apply_reading(s, pid, job.chapter_ids, "=== NOTHING FOUND ===")


def list_and_review(factory, root: Path, pid: str) -> None:
    with session_scope(factory) as s:
        version = lst.approved_version(s, pid)
        data = lst.draft_for(s, pid, root).listing
        ctx = lst.context_for(s, version, root)
        ticks = {k: True for k, _ in ai_checklist(ctx.ai_text, ctx.ai_images, ctx.ai_translation)}
        vid = version.id
    kf.save_listing(factory, root, pid, data.model_copy(update={
        "rights_checklist": {k: True for k, _ in RIGHTS_CHECKLIST}, "ai_checklist": ticks, "description_confirmed": True, "kindle_price": 4.99, "paperback_price": 12.99,
        "sell_kindle": True, "sell_paperback": True, "categories": ["Nonfiction > Home > Plants"], "keywords": ["grow your own herbs", "small space growing"]}))
    kf.review(factory, root, vid)


def finish(factory, root: Path, name: str, *, declared: bool = True) -> str:
    pid = walk(factory, name)
    edit(factory, pid, name)
    settle(factory, pid)
    read_again(factory, pid)
    if name == "otter":
        draw(factory, root, pid)
    files(factory, root, pid, name)
    if declared:
        kf.declare(factory, pid)
        list_and_review(factory, root, pid)
    return pid


def draw(factory, root: Path, pid: str) -> None:
    """A picture for every page: the three drawings kept with the sample, and plain ones for the rest."""
    with session_scope(factory) as s:
        project = bf.get_project(s, pid)
        bp.apply_drawings(s, root, project, bp.waiting(s, project)[:3], (SAMPLES / "otter" / "draw1.txt").read_text())
        for i, cid in enumerate(bp.waiting(s, project)):
            bp.save_drawing(s, root, project, cid, BLUE.format(x=250 + i * 40))


class Shelf:
    """One data folder with finished books, and copies of it to break."""

    def __init__(self, folder: Path, names: tuple[str, ...]):
        self.folder, self.ids = folder / "shelf", {}
        settings = Settings(environment="test", data_dir=self.folder)
        engine = create_db_engine(settings.resolved_db_path)
        upgrade_database(engine, settings.resolved_db_path, settings.backup_dir)
        factory = make_session_factory(engine)
        for name in names:
            self.ids[name] = finish(factory, settings.resolved_data_dir, name)
        engine.dispose()
        self.count = 0

    @contextmanager
    def copy(self, name: str):
        self.count += 1
        folder = self.folder.parent / f"copy{self.count}"
        shutil.copytree(self.folder, folder)
        settings = Settings(environment="test", data_dir=folder)
        engine = create_db_engine(settings.resolved_db_path)
        try:
            yield World(make_session_factory(engine), settings.resolved_data_dir, self.ids[name])
        finally:
            engine.dispose()
            shutil.rmtree(folder)


class World:
    def __init__(self, factory, root: Path, pid: str):
        self.factory, self.root, self.pid = factory, root, pid

    def scope(self):
        return session_scope(self.factory)

    def check(self) -> gate.GateReport:
        with self.scope() as s:
            return gate.check(s, self.pid, self.root)

    def reasons(self) -> list[str]:
        with self.scope() as s:
            return qc.readiness(s, self.pid).reasons

    def text(self, chapter: int) -> str:
        with self.scope() as s:
            return ms.latest_revision(s, bf.get_project(s, self.pid).manuscript.chapters[chapter].id).content

    def change(self, chapter: int, old: str, new: str) -> None:
        """The owner changes a chapter by hand."""
        with self.scope() as s:
            row = bf.get_project(s, self.pid).manuscript.chapters[chapter]
            text = ms.latest_revision(s, row.id).content
            assert old in text, old
            ms.add_revision(s, row.id, text.replace(old, new, 1), source=RevisionSource.OWNER_EDIT, note="by hand", acknowledge_locked=True)

    def again(self, name: str) -> None:
        """Approve the changed text, make its files, list and review it."""
        from kdp_autopilot.domain.enums import PaperType
        from kdp_autopilot.services import quick_book as qb
        kept = json.loads((SAMPLES / name / "book.json").read_text())["files"]
        kept["paper"] = PaperType(kept["paper"])
        with self.scope() as s:
            qb.approve_text(s, self.pid, confirmed=True, flags_acknowledged=True)
        with self.scope() as s:
            qb.make_files(s, self.root, self.pid, **kept)
        list_and_review(self.factory, self.root, self.pid)
