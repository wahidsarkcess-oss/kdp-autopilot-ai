"""Whole books of four kinds, taken through the app's own steps: plan, outline, chapters, edit, facts, files, report.

The answers in tests/samples are texts Claude wrote to the app's own prompts. They are real books of 450 to 14,000 words,
so a check that cries wolf, a page that breaks or an answer that is misread shows up here."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kdp_autopilot.bookcraft import score as sc
from kdp_autopilot.bookcraft.checks.base import Status
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import AssetKind, PaperType, RevisionSource
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import book_pictures as bp
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import editorial as el
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import quick_book as qb

SAMPLES = Path(__file__).parent / "samples"
BLUE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000"><rect x="0" y="0" width="1000" height="1000" fill="#3f6d8e"/>' \
       '<circle cx="{x}" cy="400" r="150" fill="#fbeec1"/><ellipse cx="500" cy="{x}" rx="220" ry="90" fill="#a9744f"/>' + \
       "".join(f'<circle cx="{90 * i}" cy="900" r="30" fill="#5c7f5a"/>' for i in range(1, 11)) + "</svg>"


def walk(factory, name: str) -> str:
    """Plan, approve the outline and write every chapter of a sample."""
    folder = SAMPLES / name
    config = json.loads((folder / "book.json").read_text())
    options = qb.PlanOptions(**config["options"])
    with session_scope(factory) as session:
        pid = qb.start_book(session, topic=config["topic"], description=config["description"], accept_unscored=True).id
    with session_scope(factory) as session:
        request = qb.plan_request(session, pid, options)
        qb.apply_plan(session, pid, request, (folder / "plan.json").read_text(), options=options)
    with session_scope(factory) as session:
        project = bf.get_project(session, pid)
        assert not [r for r in cr.outline_checks(session, project) if r.status == Status.FAIL]
        cr.approve_outline(session, project)
    for path in sorted(folder.glob("ch*.md")):
        text = path.read_text()
        with session_scope(factory) as session:
            ids = qb.next_chapter_ids(session, pid, len(re.findall(r"^# ", text, re.M)))
            request = qb.chapters_request(session, pid, ids)
            done = qb.apply_chapters(session, pid, ids, request, text)
            assert len(done.saved) == len(ids) and not done.warnings, (path.name, done)
    return pid


def edit(factory, pid: str, name: str) -> None:
    for path in sorted((SAMPLES / name).glob("edit*.md")):
        with session_scope(factory) as session:
            made = el.round_request(session, pid, results=el.report(session, pid).score.results)
            draft = el.read_round(session, pid, made.chapter_ids, path.read_text())
            assert draft.usable and len(draft.usable) == len(draft.planned), path.name
            el.apply_round(session, pid, draft, [p.ok for p in draft.planned])
    with session_scope(factory) as session:
        project = bf.get_project(session, pid)
        for i, _ in enumerate(cr.craft_for(session, project).facts):
            cr.tick_fact(session, project, i, True, "looked up")
        for i, _ in list(el.open_facts(session, pid)):
            el.close_fact(session, pid, i)


def files(factory, root, pid: str, name: str):
    kept = json.loads((SAMPLES / name / "book.json").read_text())["files"]
    kept["paper"] = PaperType(kept["paper"])
    with session_scope(factory) as session:
        qb.approve_text(session, pid, confirmed=True)
    with session_scope(factory) as session:
        build = qb.make_files(session, root, pid, **kept)
        assert not [c for c in prod.build_checks(build) if c["status"] == "FAIL"]
        assert {AssetKind.INTERIOR_PDF, AssetKind.COVER_PDF, AssetKind.EPUB, AssetKind.MANUSCRIPT_DOCX} <= set(prod.build_files(build))
        return build.page_count, {kind: prod.read_asset(root, a) for kind, a in prod.build_files(build).items()}


@pytest.mark.parametrize("name,kind,layout,pages", [("stats", "textbook", "textbook", (24, 40)), ("ferry", "novel", "novel", (50, 80)),
                                                    ("herbs", "guide", "nonfiction", (24, 40))])
def test_a_good_sample_earns_a_good_report(session_factory, settings, name, kind, layout, pages):
    pid = walk(session_factory, name)
    with session_scope(session_factory) as session:
        before = el.report(session, pid)
        assert before.kind.key == kind and not before.score.critical, before.score.critical
        assert before.score.status != sc.READY  # not edited, not approved, no files
        assert before.score.category("content").score <= 70
    edit(session_factory, pid, name)
    count, made = files(session_factory, settings.resolved_data_dir, pid, name)
    assert pages[0] <= count <= pages[1]
    with session_scope(session_factory) as session:
        after = el.report(session, pid)
        # Well made, and still not scored as if everything had been proven: nobody looked up the facts, no person read it a second time.
        # The novella has a real contradiction, which the app finds by itself since v0.39: it can't score well until that is settled.
        torn = [p for p in after.problems if p.check == "timeline_absent"]
        assert bool(torn) is (name == "ferry")
        assert (after.score.overall <= 49 if torn else 78 <= after.score.overall <= 85) and not after.score.critical
        print(name, after.score.overall, [(s.number, s.detail) for s in after.stages if not s.done])
        waiting = {"stats": [6, 8], "ferry": [6, 8], "herbs": [6, 8]}[name]  # sums no computer can check; statements to look up; declarations
        assert [s.number for s in after.stages if not s.done] == waiting
        assert after.score.status == (sc.STOPPED if torn else sc.UNFINISHED)
        assert cr.stored(session, pid).kind == kind and qb.last_choices(session, pid)["layout"] == layout
        text = el.report_markdown(session, pid)
        assert "What this report can't tell" in text and "| Every chapter is written | pass |" in text
    assert made[AssetKind.INTERIOR_PDF].startswith(b"%PDF")


def test_the_textbook_was_really_calculated_and_answered(session_factory):
    pid = walk(session_factory, "stats")
    with session_scope(session_factory) as session:
        results = {r.key: r for r in el.report(session, pid).score.results}
        assert "All 58 sums" in results["arithmetic"].detail
        assert "All 42 questions" in results["answers_match"].detail
        project = bf.get_project(session, pid)
        chapter = project.manuscript.chapters[2]
        from kdp_autopilot.services import manuscripts as ms
        text = ms.latest_revision(session, chapter.id).content
        ms.add_revision(session, chapter.id, text.replace("and 100 ÷ 5 = 20", "and 100 ÷ 5 = 25"), source=RevisionSource.OWNER_EDIT, note="slip")
    with session_scope(session_factory) as session:
        report = el.report(session, pid)
        assert [r.key for r in report.score.critical] == ["arithmetic"] and report.score.status == sc.STOPPED
        assert report.score.overall <= 49


def test_later_chapters_get_the_people_the_story_so_far_and_the_last_words(session_factory):
    pid = walk(session_factory, "ferry")
    with session_scope(session_factory) as session:
        project = bf.get_project(session, pid)
        prompt = qb.chapters_request(session, pid, [project.manuscript.chapters[8].id]).prompt
    assert "tip of his left little finger is missing" in prompt  # the people of the plan
    assert "Mrs. Abernathy saw a light at ten past eleven on Monday" in prompt  # a fact noted in chapter 3
    assert "enough of things being shut" in prompt  # how chapter 8 ended
    assert "Kind of book: Novel" in prompt and "NONFICTION" not in prompt


def test_the_picture_story_needs_its_pictures_and_prints_them(session_factory, settings):
    root = settings.resolved_data_dir
    pid = walk(session_factory, "otter")
    edit(session_factory, pid, "otter")
    with session_scope(session_factory) as session:
        assert [r.key for r in el.report(session, pid).score.critical] == ["pictures_there"]
        project = bf.get_project(session, pid)
        first = bp.waiting(session, project)[:3]
        assert "PICTURE 1" in bp.drawing_request(session, project, first).prompt
        done = bp.apply_drawings(session, root, project, first, (SAMPLES / "otter" / "draw1.txt").read_text())
        assert len(done.saved) == 3 and not done.problems
        for i, cid in enumerate(bp.waiting(session, project)):
            bp.save_drawing(session, root, project, cid, BLUE.format(x=250 + i * 40))
    count, made = files(session_factory, root, pid, "otter")
    assert count == 27
    from pypdf import PdfReader
    import io
    pdf = PdfReader(io.BytesIO(made[AssetKind.INTERIOR_PDF]))
    assert round(float(pdf.pages[0].mediabox.width)) == 621  # 8.5 in and the bleed
    assert len(pdf.pages[3].images) == 1 and not pdf.pages[4].images
    assert "The river rocked the reeds to sleep." in pdf.pages[4].extract_text()
    with session_scope(session_factory) as session:
        report = el.report(session, pid)
        assert not report.score.critical and 78 <= report.score.overall <= 85
        assert qb.last_choices(session, pid)["style"] == qb.FROM_THE_BOOK
