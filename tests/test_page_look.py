"""The page check and the owner's look at every printed page before approval (v0.24)."""

from __future__ import annotations

import io
import json

import pytest
from PIL import Image
from pypdf import PdfReader
from reportlab.pdfgen import canvas
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.models import AuditLog, ColoringApproval, PublicationApproval
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PaperType, RevisionSource
from kdp_autopilot.domain.enums import PublicationStatus as S
from kdp_autopilot.factory.guards import is_stand_in
from kdp_autopilot.listing import rules as r
from kdp_autopilot.makers.designed.plans import PRESETS
from kdp_autopilot.production.page_images import PageImageError, page_pictures, page_texts
from kdp_autopilot.quality import page_check as pc
from kdp_autopilot.quality.page_check import PageFinding, PageReport
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services import page_look as pl
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import quality as qc
from kdp_autopilot.ui import open_items
from tests import coloring_flow as cf
from tests import kdp_flow as kf
from tests.page_flow import look_on_screen, look_through, printed
from tests.test_kdp_ui import MANAGER, env, submit, texts, widget  # noqa: F401
from tests.test_production_services import DESIGN, build, design_id, locked_version

BAD = PageReport(24, (PageFinding(pc.NOTES, "These are notes to yourself.", (3,), ("[SOURCE NEEDED]",)),))


@pytest.fixture
def root(tmp_path):
    return tmp_path / "files"


def pdf(path, *pages, draw=False):
    """A small PDF: each page is a list of lines."""
    c = canvas.Canvas(str(path), pagesize=(432, 648))
    for lines in pages:
        for n, line in enumerate(lines):
            c.drawString(60, 560 - 20 * n, line)
        if draw:
            for n in range(60):
                c.line(60, 100 + n * 4, 300, 130 + n * 4)
        c.showPage()
    c.save()
    return path


# --- the check itself ----------------------------------------------------------------------------

def keys(report):
    return [f.key for f in report.findings]


def test_plain_pages_pass(tmp_path):
    path = pdf(tmp_path / "a.pdf", ["Title"], ["Chapter 1", "Ponds need shade [1] and clean water."])
    report = pc.check_interior(path, "Backyard Ponds")
    assert report.ok and report.page_count == 2 and report.problems == []


def test_leftover_notes_are_found_with_their_page(tmp_path):
    path = pdf(tmp_path / "a.pdf", ["Title"], ["Water is good.", "[SOURCE NEEDED: check the dose]"])
    report = pc.check_interior(path, "Backyard Ponds")
    assert keys(report) == [pc.NOTES] and report.flagged_pages() == [2]
    assert report.problems[0].startswith(pl.PROBLEM) and "(page 2)" in report.problems[0]


def test_pictures_only_described_are_found(tmp_path):
    path = pdf(tmp_path / "a.pdf", ["Title"], ["A is for Apple", "Illustration: a big red apple on a table"],
               ["B is for Ball", "Illustration: a ball in the grass"])
    assert pc.DESCRIBED in keys(pc.check_interior(path, "Letters"))


def test_an_activity_book_needs_something_to_draw_on(tmp_path):
    words = pdf(tmp_path / "w.pdf", ["Title"], *[["Trace the line", "Follow it with your pencil"]] * 6)
    title = "Tracing Lines for Kids Ages 3 to 5"
    assert pc.NO_DRAWINGS in keys(pc.check_interior(words, title))
    drawn = pdf(tmp_path / "d.pdf", ["Title"], *[["Trace the line"]] * 6, draw=True)
    assert pc.NO_DRAWINGS not in keys(pc.check_interior(drawn, title))
    assert pc.NO_DRAWINGS not in keys(pc.check_interior(words, "A History of Ponds"))


def test_a_broken_pdf_is_a_finding_not_a_crash(tmp_path):
    path = tmp_path / "x.pdf"
    path.write_bytes(b"not a pdf")
    assert keys(pc.check_interior(path, "T")) == [pc.UNREADABLE]
    assert keys(pc.check_interior(tmp_path / "missing.pdf", "T")) == [pc.UNREADABLE]
    with pytest.raises(PageImageError):
        page_pictures(path, [1])


def test_characters_the_font_lacks_are_named():
    font = cs_font()
    assert pc.missing_characters("Plain words", font) == []
    assert pc.missing_characters("你好", font)
    assert pc.check_cover_words("Calm Patterns", font) is None
    assert pc.check_cover_words("Calm 你", font).key == pc.BOXES


def cs_font():
    return pl._family(cs.FONT_KEY).regular


def test_report_survives_being_saved():
    assert PageReport.from_dict(BAD.to_dict()) == BAD


def test_pictures_come_from_the_pdf_itself(tmp_path):
    path = pdf(tmp_path / "a.pdf", ["One"], ["Two"])
    out = page_pictures(path, [2, 1, 9], 300)
    assert sorted(out) == [1, 2]
    assert Image.open(io.BytesIO(out[1])).size[0] == 300 and out[1] != out[2]
    assert [t.strip() for t in page_texts(path)] == ["One", "Two"]


@pytest.mark.parametrize("name", ["Your name", "YOUR NAME", "your name here", "[Author Name]", "Author's name", "Test",
                                  "test author", "N/A", "Pen name", "{{author}}", "xxx"])
def test_stand_in_author_names_are_known(name):
    assert is_stand_in(name)
    finding = pc.check_names("Calm Patterns", None, [name])[0]
    assert finding.key == pc.NO_AUTHOR and open_items.fix_for(finding.problem).page == "cover-studio"


@pytest.mark.parametrize("name", ["Ama Mensah", "A. Name", "Tess Author-Jones", "J. Test", "Wahid", "Dr. Seussfan", "", None])
def test_real_author_names_are_left_alone(name):
    assert not is_stand_in(name) and pc.check_names("Calm Patterns", None, [name]) == []


def test_stand_in_titles_are_known_and_real_ones_left_alone():
    for title in ("Your title here", "Untitled", "Untitled book: ponds", "[Title]", "Book Title", "test"):
        assert pc.check_names(title, None, ["Ama Mensah"])[0].key == pc.NO_TITLE, title
    assert pc.check_names("Calm", "Your subtitle", [])[0].detail.startswith("The subtitle is still")
    for title in ("What's in a Name", "ABC", "My TODO List Planner", "The Name Book", "Test Prep for Nurses",
                  *(p.title for p in PRESETS.values()), *(p.subtitle for p in PRESETS.values())):
        assert pc.check_names(title, title, []) == [], title


# --- looking before approving --------------------------------------------------------------------

@pytest.mark.parametrize("flow, service, key", [(kf, pub, "project"), (cf, cp, "book")])
def test_no_approval_until_every_page_and_the_cover_were_looked_at(session_factory, root, flow, service, key):
    book_id = flow.ready_book(session_factory, root)[key]
    token = kf.owner_token(session_factory)

    def try_to_approve():
        kf.fresh(session_factory, token)
        with session_scope(session_factory) as s:
            return service.approve(s, book_id, token, root).id

    with pytest.raises(ValueError, match="Look at every printed page"):
        try_to_approve()
    with session_scope(session_factory) as s:
        files, report = printed(s, root, book_id)
        n = report.page_count
        assert report.ok and n == len(PdfReader(files.interior).pages)
        pl.mark_looked(s, files, n, token, pages=range(1, n))
    with pytest.raises(ValueError, match=f"1 of {n} printed pages and the cover left"):
        try_to_approve()
    with session_scope(session_factory) as s:
        assert not pl.mark_looked(s, files, n, token, pages=[n]).done
    with pytest.raises(ValueError, match="the cover left"):
        try_to_approve()
    with session_scope(session_factory) as s:
        assert pl.mark_looked(s, files, n, token, cover=True).done
    assert try_to_approve()
    with session_scope(session_factory) as s:
        entry = s.scalar(select(AuditLog).where(AuditLog.details.contains("pages_looked_at")))
        assert json.loads(entry.details)["pages_looked_at"] == n


def test_only_the_owner_can_mark_pages(session_factory, root):
    book_id = cf.ready_book(session_factory, root)["book"]
    with session_scope(session_factory) as s:
        files, report = printed(s, root, book_id)
        for token in (None, "made-up"):
            with pytest.raises(auth.AuthError):
                pl.mark_looked(s, files, report.page_count, token, pages=[1])


def test_new_files_start_the_look_again(session_factory, root):
    book_id = cf.ready_book(session_factory, root)["book"]
    token = kf.owner_token(session_factory)
    look_through(session_factory, root, book_id, token)
    with session_scope(session_factory) as s:
        book = cs.get_book(s, book_id)
        cs.redraw_page(s, book, 0)
        cs.build_files(s, book, root)
        files, report = printed(s, root, book_id)
        look = pl.look_at(s, files, report.page_count)
        assert len(look.left) == report.page_count and not look.done


def test_the_check_runs_once_for_each_file(session_factory, root, monkeypatch):
    book_id = cf.ready_book(session_factory, root)["book"]  # making the files ran it
    monkeypatch.setattr(pc, "check_interior", lambda *a, **k: pytest.fail("checked again"))
    with session_scope(session_factory) as s:
        assert printed(s, root, book_id)[1].ok


def test_a_newer_check_reads_the_file_again(session_factory, root, monkeypatch):
    book_id = cf.ready_book(session_factory, root)["book"]
    monkeypatch.setattr(pc, "VERSION", pc.VERSION + 1)
    monkeypatch.setattr(pc, "check_interior", lambda *a, **k: PageReport(BAD.page_count, BAD.findings, pc.VERSION))
    with session_scope(session_factory) as s:
        assert not printed(s, root, book_id)[1].ok


# --- what the check stops ------------------------------------------------------------------------

def newer_check(monkeypatch, report=BAD):
    """As after an update of the app: a newer check that finds something in every book."""
    monkeypatch.setattr(pc, "VERSION", pc.VERSION + 1)
    monkeypatch.setattr(pc, "check_interior",
                        lambda *a, **k: PageReport(report.page_count, report.findings, pc.VERSION))


def approve(factory, root, service, book_id, token):
    look_through(factory, root, book_id, token)
    kf.fresh(factory, token)
    with session_scope(factory) as s:
        return service.approve(s, book_id, token, root).id


@pytest.mark.parametrize("flow, service, key, table", [
    (kf, pub, "project", PublicationApproval), (cf, cp, "book", ColoringApproval)])
def test_start_up_cancels_an_old_approval_that_fails_the_new_check(session_factory, root, monkeypatch, flow, service,
                                                                   key, table):
    book_id = flow.ready_book(session_factory, root)[key]
    token = kf.owner_token(session_factory)
    number = approve(session_factory, root, service, book_id, token)
    assert pub.recheck_approvals(session_factory, root) == []  # a good book keeps its approval
    with session_scope(session_factory) as s:
        assert service.current_approval(s, book_id).id == number and service.cancelled_approval(s, book_id) is None
    newer_check(monkeypatch)
    assert pub.recheck_approvals(session_factory, root) == [book_id]
    assert pub.recheck_approvals(session_factory, root) == []
    with session_scope(session_factory) as s:
        assert service.current_approval(s, book_id) is None
        approval = service.cancelled_approval(s, book_id)
        assert approval.id == number and approval.invalidation_reason.startswith(pl.PROBLEM)
        problems = service.current_items(s, book_id, root).problems
        assert any(p.startswith(pl.PROBLEM) for p in problems)
        status = s.get(cp.ColoringPublication, book_id).status if flow is cf else None
    if flow is kf:
        status = kf.status(session_factory, book_id)
    assert status not in (S.OWNER_APPROVED, S.READY_FOR_APPROVAL)
    kf.fresh(session_factory, token)
    with session_scope(session_factory) as s, pytest.raises(ValueError):
        service.approve(s, book_id, token, root)


def test_one_unreadable_book_does_not_stop_the_start(session_factory, root, monkeypatch):
    book_id = cf.ready_book(session_factory, root)["book"]
    approve(session_factory, root, cp, book_id, kf.owner_token(session_factory))
    monkeypatch.setattr(cp, "sync", lambda *a, **k: 1 / 0)
    assert pub.recheck_approvals(session_factory, root) == []


def test_notes_in_a_written_book_stop_it_before_approval(session_factory, root):
    pid = kf.new_project(session_factory)
    locked_version(session_factory, pid)
    with session_scope(session_factory) as s:
        project = s.get(kf.Project, pid)
        chapter = project.manuscript.chapters[0]
        ms.add_revision(s, chapter.id, ms.latest_revision(s, chapter.id).content + "\n\n[SOURCE NEEDED: dose]\n",
                        source=RevisionSource.OWNER_EDIT, acknowledge_locked=True)
        version = ms.create_version(s, project.manuscript.id)
        ms.lock_version(s, version.id)
        vid = version.id
    build(session_factory, root, vid, design_id(session_factory, pid), copyright_holder=DESIGN.author)
    with session_scope(session_factory) as s:
        problems = qc.readiness(s, pid).reasons
    assert any(p.startswith("Page check, ") and "note" in p for p in problems)


@pytest.mark.parametrize("author", ["Your name", "[Author Name]"])
def test_a_made_book_with_a_stand_in_author_is_refused_and_stopped(session_factory, root, author):
    with session_scope(session_factory) as s, pytest.raises(cs.ColoringError, match="would be printed on the cover"):
        cs.create_book(s, title="Calm Patterns", author=author, styles=["mandala"], designs=4)
    book_id = cf.ready_book(session_factory, root)["book"]
    with session_scope(session_factory) as s:  # a book from before the rule
        book = cs.get_book(s, book_id)
        book.author = author
        notes = cs.build_files(s, book, root).notes
    assert any(author in n and "author" in n for n in notes)
    cf.save_listing(session_factory, root, book_id)
    with session_scope(session_factory) as s:
        snap = cp.current_items(s, book_id, root)
        assert keys(snap.page_report)[0] == pc.NO_AUTHOR
        assert any(p.startswith("Page check, no real author name") for p in snap.problems)
        assert "approve" not in cp.available_actions(s, book_id)


def test_a_written_book_with_a_stand_in_author_is_refused_and_stopped(session_factory, root, monkeypatch):
    pid = kf.new_project(session_factory)
    vid = locked_version(session_factory, pid)
    bad = DESIGN.model_copy(update={"author": "Your name"})
    with pytest.raises(prod.ProductionError, match="would be printed on the cover"):
        design_id(session_factory, pid, bad)
    monkeypatch.setattr(prod, "is_stand_in", lambda name: False)  # a cover from before the rule
    build(session_factory, root, vid, design_id(session_factory, pid, bad))
    with session_scope(session_factory) as s:
        assert any("no real author name" in p for p in qc.readiness(s, pid).reasons)


def test_a_stand_in_copyright_holder_is_stopped_too(session_factory, root, monkeypatch):
    pid = kf.new_project(session_factory)
    vid = locked_version(session_factory, pid)
    did = design_id(session_factory, pid)
    with pytest.raises(prod.ProductionError, match="copyright holder"):
        build(session_factory, root, vid, did, copyright_holder="Your name")
    monkeypatch.setattr(prod, "is_stand_in", lambda name: False)  # files from before the rule
    build(session_factory, root, vid, did, copyright_holder="Your name")
    with session_scope(session_factory) as s:
        assert any("no real author name" in p for p in qc.readiness(s, pid).reasons)


def test_a_kindle_only_book_is_not_stopped_by_the_print_font(session_factory, root, monkeypatch):
    book = kf.ready_book(session_factory, root)
    boxes = PageReport(24, (PageFinding(pc.BOXES, "An empty box is printed instead."),))
    newer_check(monkeypatch, boxes)
    with session_scope(session_factory) as s:
        assert any("empty box" in p for p in pub.current_items(s, book["project"], root).problems)
    kf.save_listing(session_factory, root, book["project"],
                    kf.good_listing(session_factory, root, book["project"], sell_paperback=False))
    with session_scope(session_factory) as s:
        assert not any("empty box" in p for p in pub.current_items(s, book["project"], root).problems)


def test_each_finding_opens_the_page_that_fixes_it():
    note = BAD.problems[0]
    assert open_items.fix_for(note).page == "manuscript-editor"
    assert open_items.fix_for(note, "coloring").page == "coloring-book"
    cover = pc.check_cover_words("Calm 你", cs_font()).problem
    assert open_items.fix_for(cover).page == "cover-studio"
    inside = PageFinding(pc.BOXES, "The font can't print ✓, so an empty box is printed instead.", (2,)).problem
    assert open_items.fix_for(inside).page == "manuscript-editor"


# --- on screen -----------------------------------------------------------------------------------

def signed_in(env, book_id):  # noqa: F811
    with session_scope(env.session_factory) as s:
        auth.set_password_locally(s, kf.PASSWORD)
    at = AppTest.from_string(MANAGER, default_timeout=120).run()
    widget(at.text_input, "Owner password").set_value(kf.PASSWORD)
    submit(at, "Sign in")
    return at


def test_the_pages_come_first_and_the_approval_after_them(env):  # noqa: F811
    root = env.settings.resolved_data_dir
    book_id = cf.ready_book(env.session_factory, root, designs=12)["book"]
    at = signed_in(env, book_id)
    assert "First the cover." in texts(at)
    assert not any(t.label.startswith("Re-enter your owner") for t in at.text_input)
    presses = look_on_screen(at)
    with session_scope(env.session_factory) as s:
        n = printed(s, root, book_id)[1].page_count
    assert presses == 1 + -(-n // 12)
    assert f"You looked at the cover and all {n} pages" in texts(at)
    widget(at.text_input, "Re-enter your owner password to approve")


def test_a_look_can_be_continued_later_and_a_set_opened_again(env):  # noqa: F811
    root = env.settings.resolved_data_dir
    cf.ready_book(env.session_factory, root, designs=12)
    at = signed_in(env, None)
    for _ in range(2):  # the cover and the first set
        next(b for b in at.button if b.label.startswith("I looked at ")).click().run()
    assert "Pages 13 to" in texts(at)
    again = AppTest.from_string(MANAGER, default_timeout=120).run()  # another visit
    widget(again.text_input, "Owner password").set_value(kf.PASSWORD)
    submit(again, "Sign in")
    assert "Pages 13 to" in texts(again)
    next(b for b in again.button if b.label == "Back to the pages before").click().run()
    assert "Pages 1 to 12" in texts(again) and not again.exception
    again.toggle[0].set_value(True).run()
    assert not again.exception


def test_a_cancelled_approval_says_why_and_shows_the_pages(env, monkeypatch):  # noqa: F811
    root = env.settings.resolved_data_dir
    book_id = cf.ready_book(env.session_factory, root)["book"]
    approve(env.session_factory, root, cp, book_id, kf.owner_token(env.session_factory))
    newer_check(monkeypatch)
    pub.recheck_approvals(env.session_factory, root)
    at = AppTest.from_string(MANAGER, default_timeout=120).run()
    assert not at.exception
    assert any("The app cancelled your approval" in w.value and "the page check found leftover notes." in w.value for w in at.warning)
    assert "as they would print" in texts(at)


# --- printing costs ------------------------------------------------------------------------------

def test_printing_costs_match_kdp_for_regular_and_large_books():
    rules = r.DEFAULT_RULES if hasattr(r, "DEFAULT_RULES") else r.rules_from_json(None)
    bw, premium, standard = (PaperType.BW_WHITE, PaperType.PREMIUM_COLOR_WHITE,
                             PaperType.STANDARD_COLOR_WHITE)
    for paper, pages, trim, cost in [
        (bw, 100, "6x9", 2.30), (bw, 100, "8.5x11", 2.84), (bw, 200, "6x9", 3.40), (bw, 200, "8.5x11", 4.40),
        (premium, 40, "6x9", 3.60), (premium, 40, "8.5x11", 4.20), (premium, 100, "8.5x11", 9.00),
        (standard, 100, "6x9", 3.55), (standard, 100, "8.5x11", 5.02)]:
        assert r.printing_cost(rules, paper, pages, trim=trim) == pytest.approx(cost)
    assert not r.is_large_trim("6x9") and r.is_large_trim("6.14x9.21") and r.is_large_trim(None) is False
