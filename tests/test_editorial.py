"""The editing stages: rounds, facts, parts written again, tidy, cut-off chapters, and books made before v0.37."""

from __future__ import annotations

import json

import pytest

from kdp_autopilot.bookcraft import score as sc
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import RevisionSource
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import editorial as el
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import quality as qsvc
from kdp_autopilot.services import quick_book as qb
from tests.test_quick_book import CHAPTER_TITLES, chapter_body, plan_json

N = len(CHAPTER_TITLES)
KIND = qb.PlanOptions(chapters=N, words_per_chapter=400, kind="guide")
OLD = qb.PlanOptions(chapters=N, words_per_chapter=400)


def begin(factory, options=KIND) -> str:
    with session_scope(factory) as session:
        pid = qb.start_book(session, topic="A quiet pond at home", accept_unscored=True).id
    with session_scope(factory) as session:
        qb.apply_plan(session, pid, qb.plan_request(session, pid, options), plan_json(), options=options)
    return pid


def text_of(session, pid: str, index: int) -> str:
    return ms.latest_revision(session, bf.get_project(session, pid).manuscript.chapters[index].id).content


def own_line(title: str) -> str:
    return f"For the chapter on {title.lower()} we measured the edge twice with a borrowed level."


def body_of(title: str) -> str:
    return chapter_body(title) + "\n" + own_line(title)


def write(factory, pid: str, count: int = N, body=body_of) -> None:
    with session_scope(factory) as session:
        ids = qb.next_chapter_ids(session, pid, count)
        titles = [c.title for c in bf.get_project(session, pid).manuscript.chapters if c.id in ids]
        answer = "\n\n".join(f"# {t}\n\n{body(t)}" for t in titles)
        done = qb.apply_chapters(session, pid, ids, qb.chapters_request(session, pid, ids), answer)
        assert len(done.saved) == len(ids), done


# --- planning -------------------------------------------------------------------------------------------------------------------

def test_the_outline_is_approved_once_and_again_after_a_change(session_factory):
    pid = begin(session_factory)
    with session_scope(session_factory) as session:
        project = bf.get_project(session, pid)
        assert not cr.outline_approved(session, project)
        cr.approve_outline(session, project)
        assert cr.outline_approved(session, project)
        first = project.manuscript.chapters[0]
        assert cr.edit_outline(session, project, {first.id: ("Where a pond can stand", "sun and shade\nlevel ground\nhow far from trees")}) == 1
        assert not cr.outline_approved(session, project)
        assert ms.chapter_points(first)[0] == "sun and shade"


def test_a_plan_without_a_kind_works_as_before(session_factory):
    pid = begin(session_factory, OLD)
    write(session_factory, pid)
    with session_scope(session_factory) as session:
        assert cr.stored(session, pid) is None
        report = el.report(session, pid)
        assert report.legacy
        assert el.blocking_reasons(session, pid) == []  # advice only: an older book is never stopped by it


def test_a_book_with_a_kind_is_not_ready_while_something_serious_is_open(session_factory):
    pid = begin(session_factory)
    write(session_factory, pid, body=lambda t: chapter_body(t) + "\n\nStudies show that 87% of ponds are guaranteed to fail.")
    with session_scope(session_factory) as session:
        report = el.report(session, pid)
        assert report.score.status == sc.STOPPED and report.score.overall <= 49
        reasons = el.blocking_reasons(session, pid)
        assert reasons and any("studies show" in r.lower() for r in reasons)
        assert qsvc  # the readiness page asks for the same reasons


# --- an editing round --------------------------------------------------------------------------------------------------------------

def _round(factory, pid, answer):
    with session_scope(factory) as session:
        made = el.round_request(session, pid)
        return made, el.read_round(session, pid, made.chapter_ids, answer(made))


def test_only_ticked_fixes_go_in_and_only_quoted_praise_counts(session_factory):
    pid = begin(session_factory)
    write(session_factory, pid)
    sentence, other = own_line(CHAPTER_TITLES[0]), own_line(CHAPTER_TITLES[1])

    def answer(_):
        return (f"=== RATINGS ===\ncontent: 9 | {sentence}\nstructure: 10 | words that are not in this book at all\n"
                f"=== FIX 1 | chapter 1 | language ===\nFIND: {sentence}\nREPLACE: Water finds its own level\nWHY: shorter\n"
                f"=== FIX 2 | chapter 2 | language ===\nFIND: {other}\nREPLACE: Stones hold the edge\nWHY: shorter\n"
                "=== FIX 3 | chapter 1 | language ===\nFIND: a sentence nobody wrote in this pond book\nREPLACE: x\nWHY: y\n"
                f"=== FACT 1 | chapter 2 ===\nFIND: {other}\nCHECK: Is that so?\n")
    made, draft = _round(session_factory, pid, answer)
    assert len(draft.planned) == 3 and [p.ok for p in draft.planned] == [True, True, False]
    assert [r.area for r in draft.ratings] == ["content"] and draft.problems
    with session_scope(session_factory) as session:
        versions = ms.latest_revision(session, bf.get_project(session, pid).manuscript.chapters[0].id).revision_no
        done = el.apply_round(session, pid, draft, [True, False, False])
        assert done.changed == 1
        assert "Water finds its own level" in text_of(session, pid, 0) and "Stones hold the edge" not in text_of(session, pid, 1)
        chapter = bf.get_project(session, pid).manuscript.chapters[0]
        assert ms.latest_revision(session, chapter.id).revision_no == versions + 1  # the text before stays in the history
        assert len(el.open_facts(session, pid)) == 1
        el.close_fact(session, pid, el.open_facts(session, pid)[0][0])
        assert not el.open_facts(session, pid)
        assert el.round_request(session, pid) is None  # every chapter has had its round


def test_an_answer_about_another_book_is_refused(session_factory):
    pid = begin(session_factory)
    write(session_factory, pid)
    with pytest.raises(el.EditorialError, match="quotes these chapters"):
        _round(session_factory, pid, lambda _: "=== RATINGS ===\ncontent: 9 | the dragon folded its wings\n")
    with pytest.raises(el.EditorialError, match="No edits"):
        _round(session_factory, pid, lambda _: "Your book is lovely!")
    with pytest.raises(el.EditorialError, match="empty"):
        _round(session_factory, pid, lambda _: "  ")


def test_a_chapter_claude_writes_again_waits_for_an_editor_again(session_factory):
    pid = begin(session_factory)
    write(session_factory, pid)
    with session_scope(session_factory) as session:
        chapters = bf.get_project(session, pid).manuscript.chapters
        el.mark_edited(session, pid, [c.id for c in chapters], confirmed=True)
        assert el.report(session, pid).read_share == 1.0
        ms.add_revision(session, chapters[0].id, text_of(session, pid, 0).replace("useful", "handy"), source=RevisionSource.OWNER_EDIT, note="by hand")
        assert el.next_round_ids(session, bf.get_project(session, pid)) == ([], 0)  # the owner's own change needs no editor
        ids = [chapters[0].id]
        qb.apply_chapters(session, pid, ids, qb.chapters_request(session, pid, ids), body_of(CHAPTER_TITLES[0]).replace("small", "little"), replace=True)
        waiting, count = el.next_round_ids(session, bf.get_project(session, pid))
        assert waiting == [chapters[0].id] and count == 1


def test_an_approved_text_only_changes_when_the_owner_says_so(session_factory):
    pid = begin(session_factory)
    write(session_factory, pid, body=lambda t: chapter_body(t) + '\n\nThe  water--as ever--finds "its" level ,  and stays there.')
    with session_scope(session_factory) as session:
        qb.approve_text(session, pid, confirmed=True, flags_acknowledged=True)
        assert sum(el.tidy_preview(session, pid).values()) > 0
    with pytest.raises(el.EditorialError, match="already approved"), session_scope(session_factory) as session:
        el.tidy_book(session, pid)
    with session_scope(session_factory) as session:
        changed, _ = el.tidy_book(session, pid, acknowledge_locked=True)
        assert changed == N and not sum(el.tidy_preview(session, pid).values())


# --- one part written again ---------------------------------------------------------------------------------------------------------

def test_one_part_is_replaced_and_the_rest_stays(session_factory):
    from kdp_autopilot.bookcraft import edits as ed
    pid = begin(session_factory)
    write(session_factory, pid, body=lambda t: f"{chapter_body(t)}\n\n## Tools\n\nA spade and a level.\n\n## Afterward\n\nRinse the spade and put it away dry.")
    with session_scope(session_factory) as session:
        chapter = bf.get_project(session, pid).manuscript.chapters[0]
        before = text_of(session, pid, 0)
        parts = ed.sections(before)
        part = next(p for p in parts if p.heading == "Tools")
        index, old = part.index, before[part.start:part.end]
        request = el.section_request(session, pid, chapter.id, index, wish="name the sizes")
        assert "A spade and a level." in request.prompt and "name the sizes" in request.prompt
        el.apply_section(session, pid, chapter.id, index, "## Tools\n\nA round spade, a four foot level and a line of string long enough for both sides.",
                         before=old)
        after = text_of(session, pid, 0)
        assert "four foot level" in after and "A spade and a level." not in after
        assert after.count("## Tools") == 1 and "Rinse the spade" in after and after.startswith(before[:200])
    with pytest.raises(el.EditorialError), session_scope(session_factory) as session:
        el.apply_section(session, pid, chapter.id, index, "## Tools\n\nSomething else that is long enough to be taken for a part.", before=old)


# --- a chapter that stops halfway -----------------------------------------------------------------------------------------------------

def test_what_was_written_of_a_cut_off_chapter_is_kept_and_continued(session_factory):
    pid = begin(session_factory)
    with session_scope(session_factory) as session:
        cr.approve_outline(session, bf.get_project(session, pid))
        ids = qb.next_chapter_ids(session, pid, 1)
        title = bf.get_project(session, pid).manuscript.chapters[0].title
        first = f"{chapter_body(title, 150)}\n\nThen lay the liner over the hole and press it into the corners before you"
        done = qb.apply_chapters(session, pid, ids, qb.chapters_request(session, pid, ids), first)
        assert not done.saved and done.cut_off == [title]
    with session_scope(session_factory) as session:
        assert ids[0] in cr.parts(session, pid)
        request = qb.chapters_request(session, pid, ids)
        assert "press it into the corners before you" in request.prompt
        done = qb.apply_chapters(session, pid, ids, request, "fill it slowly, a hand's width at a time. Trim the edge the next day.")
        assert done.saved == [title]
        text = text_of(session, pid, 0)
        assert "before you fill it slowly" in text and text.count(f"# {title}") == 1
        assert not cr.parts(session, pid)


def test_notes_never_reach_the_book(session_factory):
    pid = begin(session_factory)
    note = {"chapters": {CHAPTER_TITLES[0]: {"summary": "Where to put it.", "facts": ["The pond is six feet wide"], "terms": ["liner"], "examples": [], "open": []}}}
    write(session_factory, pid, 1, body=lambda t: chapter_body(t) + "\n\n<<<APP NOTES>>>\n" + json.dumps(note))
    with session_scope(session_factory) as session:
        text = text_of(session, pid, 0)
        assert "APP NOTES" not in text and "Where to put it." not in text
        ids = qb.next_chapter_ids(session, pid, 1)
        assert "The pond is six feet wide" in qb.chapters_request(session, pid, ids).prompt
