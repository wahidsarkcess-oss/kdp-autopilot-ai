"""The Create a book path, walked end to end as a new owner would (synthetic data only)."""

from __future__ import annotations

import json

import pytest

from kdp_autopilot.ai.base import ProviderKind
from kdp_autopilot.db.models import AuditLog, BookIdea, ChapterRevision, GenerationRecord, Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    AssetKind,
    BookType,
    CheckStatus,
    GenerationStage,
    GenerationStatus,
    PublicationStatus,
)
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import quality as qc
from kdp_autopilot.services import quick_book as qb
from kdp_autopilot.services import research
from tests.book_data import COMPETITOR_TITLES, seed_scored_niche
from tests.test_ai_providers import FakeOllama

OPTIONS = qb.PlanOptions(chapters=4, words_per_chapter=300)
CHAPTER_TITLES = ["Choosing the Right Spot", "Digging and Lining", "Plants That Clean the Water",
                  "Looking After It All Year"]


def plan_json(titles=CHAPTER_TITLES, title="Still Water at Home", **over) -> str:
    plan = {
        "book_type": "NONFICTION_GUIDE",
        "title": title,
        "subtitle": "A Calm, Practical Plan for First-Time Pond Owners",
        "premise": "A clear, step-by-step plan to build and care for a small wildlife pond in one season.",
        "angle": "Low-cost choices, seasonal checklists and no chemicals.",
        "reader": {
            "target_reader": "Homeowners with a small yard who have never built a pond",
            "reader_needs": ["Pick a safe spot", "Keep water clear without chemicals", "Spend little"],
            "learning_outcomes": ["Plan a layout", "Fit a liner", "Keep the pond healthy in winter"],
            "reading_level": "general adult", "age_range": None, "tone": "warm and practical",
        },
        "chapters": [{
            "title": t, "summary": "What the reader decides and does at this stage of the project.",
            "key_points": ["choices", "safety"], "purpose": "Explain this stage with a worked example.",
            "points_to_cover": ["safety checks", "simple choices"], "activities": ["A short checklist"],
            "target_words": 300,
        } for t in titles],
    }
    plan.update(over)
    return "Here is the plan you asked for:\n\n```json\n" + json.dumps(plan) + "\n```\n\nLet me know if you want changes."


def chapter_body(title: str, words: int = 320) -> str:
    sentence = "This part covers simple choices and safety checks for a small garden pond in plain steps."
    paras, count, i = [], 0, 0
    while count < words:
        para = f"Step {i} adds another useful detail. " + sentence
        paras.append(para)
        count += len(para.split())
        i += 1
    return f"# {title}\n\n## What to do\n\n" + "\n\n".join(paras) + "\n"


@pytest.fixture
def started(session_factory):
    with session_scope(session_factory) as s:
        return qb.start_book(s, topic="Small garden ponds", accept_unscored=True).id


def plan(factory, pid, answer=None, options=OPTIONS):
    with session_scope(factory) as s:
        request = qb.plan_request(s, pid, options)
        return qb.apply_plan(s, pid, request, answer or plan_json(), options=options).id


def write_batch(factory, pid, count, answer_for=None):
    with session_scope(factory) as s:
        ids = qb.next_chapter_ids(s, pid, count)
        request = qb.chapters_request(s, pid, ids)
        titles = [bf.get_project(s, pid).manuscript.chapters[i].title
                  for i, c in enumerate(bf.get_project(s, pid).manuscript.chapters) if c.id in ids]
        answer = answer_for(titles) if answer_for else (
            "Sure! Here are the chapters:\n\n" + "\n\n".join(chapter_body(t) for t in titles)
            + "\n\n---\n\nWould you like me to continue with the next chapters?")
        return qb.apply_chapters(s, pid, ids, request, answer)


# --- the bug that stopped new owners: no market score, no book ----------------------------------

def test_a_new_topic_without_a_score_can_start_a_book_when_the_owner_says_so(session_factory):
    with session_scope(session_factory) as s:
        with pytest.raises(qb.QuickBookError, match="no market score"):
            qb.start_book(s, topic="Small garden ponds")
    with session_scope(session_factory) as s:
        project = qb.start_book(s, topic="Small garden ponds", accept_unscored=True)
        assert project.opportunity_score_id is None and project.niche.name == "Small garden ponds"
        audit = s.query(AuditLog).filter_by(action="project_created", entity_id=str(project.id)).one()
        assert json.loads(audit.details)["started_without_score"] is True
        # The same topic typed again reuses the niche instead of failing on a duplicate name.
        again = qb.start_book(s, topic="  small GARDEN ponds ", accept_unscored=True)
        assert again.niche_id == project.niche_id


def test_book_factory_also_accepts_an_unscored_niche_with_confirmation(session_factory):
    with session_scope(session_factory) as s:
        niche_id = research.create_niche(s, "Unscored topic").id
        with pytest.raises(bf.FactoryError, match="no usable opportunity score"):
            bf.create_project(s, niche_id)
        assert bf.create_project(s, niche_id, accept_unscored=True).opportunity_score_id is None


def test_a_scored_niche_keeps_its_score_link(session_factory):
    niche_id = seed_scored_niche(session_factory)
    with session_scope(session_factory) as s:
        status = qb.topic_status(s, niche_id)
        assert status.scored and "Market score" in status.describe()
        project = qb.start_book(s, niche_id=niche_id)
        assert project.opportunity_score_id is not None


def test_start_needs_a_topic(session_factory):
    with session_scope(session_factory) as s:
        with pytest.raises(qb.QuickBookError, match="Type what the book is about"):
            qb.start_book(s, topic=" ", accept_unscored=True)


# --- one prompt for the whole plan -------------------------------------------------------------

def test_one_answer_sets_concept_title_reader_chapters_and_briefs(session_factory, started):
    with session_scope(session_factory) as s:
        request = qb.plan_request(s, started, OPTIONS)
        assert "exactly 4 chapters" in request.prompt and "Small garden ponds" in request.prompt
    rid = plan(session_factory, started)
    with session_scope(session_factory) as s:
        p = bf.get_project(s, started)
        m = p.manuscript
        assert m.title == "Still Water at Home" and m.subtitle.startswith("A Calm")
        assert p.book_type == BookType.NONFICTION_GUIDE and bf.selected_concept(p).generation_id == rid
        assert bf.reader_dict(m)["learning_outcomes"][0] == "Plan a layout"
        assert [c.title for c in m.chapters] == CHAPTER_TITLES
        assert all(c.target_words == 300 and c.brief_purpose for c in m.chapters)
        record = s.get(GenerationRecord, rid)
        assert record.stage == GenerationStage.OUTLINE and record.status == GenerationStatus.COMPLETED
        assert qb.PLAN_NOTE in record.warnings_json
        # Every chapter stage of the Book Factory is now open: the plan is complete.
        assert bf.stage_blocker(s, p, GenerationStage.CHAPTER, m.chapters[0].id) is None
        assert qb.progress(s, started).step == qb.STEP_WRITE


def test_plan_can_be_replaced_until_writing_starts(session_factory, started):
    plan(session_factory, started)
    plan(session_factory, started, plan_json(title="Quiet Water Made Simple"))
    with session_scope(session_factory) as s:
        p = bf.get_project(s, started)
        assert p.manuscript.title == "Quiet Water Made Simple" and len(p.manuscript.chapters) == 4
        assert sum(1 for i in p.ideas if i.selected) == 1
    write_batch(session_factory, started, 1)
    with pytest.raises(qb.QuickBookError, match="already written"):
        plan(session_factory, started)


@pytest.mark.parametrize("answer, message", [
    ("", "box is empty"),
    ("I can't help with that.", "does not contain a JSON object"),
    ('{"title": "Only a title"}', "does not match the plan format"),
])
def test_bad_plan_answers_are_refused_plainly(session_factory, started, answer, message):
    with session_scope(session_factory) as s:
        request = qb.plan_request(s, started, OPTIONS)
        with pytest.raises(qb.QuickBookError, match=message):
            qb.apply_plan(s, started, request, answer)
    with session_scope(session_factory) as s:
        assert not bf.get_project(s, started).manuscript.chapters


def test_plan_with_a_competitor_title_is_refused(session_factory):
    niche_id = seed_scored_niche(session_factory)
    with session_scope(session_factory) as s:
        pid = qb.start_book(s, niche_id=niche_id).id
        request = qb.plan_request(s, pid, OPTIONS)
        assert COMPETITOR_TITLES[0] in request.prompt  # listed so Claude stays clear of it
        with pytest.raises(qb.QuickBookError, match="too close to the competitor title"):
            qb.apply_plan(s, pid, request, plan_json(title=COMPETITOR_TITLES[0]))


def test_plan_options_are_checked():
    with pytest.raises(qb.QuickBookError, match="chapters"):
        qb.PlanOptions(chapters=1).checked()
    with pytest.raises(qb.QuickBookError, match="words"):
        qb.PlanOptions(words_per_chapter=50).checked()
    assert qb.length_preset("standard").chapters == 10
    assert qb.chapters_per_answer(1200) == 4 and qb.chapters_per_answer(2500) == 2 and qb.chapters_per_answer(6000) == 1


# --- several chapters per answer ---------------------------------------------------------------

def test_clean_answer_removes_chat_remarks_and_fences():
    raw = "Here is chapter 1:\n\n```markdown\n# Title\n\nBody text.\n```\n\nWould you like me to write chapter 2?"
    assert qb.clean_answer(raw) == "# Title\n\nBody text."
    fenced = "```markdown\n# Title\n\nBody.\n```"
    assert qb.clean_answer(fenced) == "# Title\n\nBody."
    assert qb.clean_answer("# Title\n\nBody.") == "# Title\n\nBody."


def test_split_finds_chapters_with_numbered_headings():
    text = "# Chapter 1: Choosing the Right Spot\n\nA.\n\n# 2. Digging and Lining\n\nB.\n\n## Not a chapter\n\nC."
    found = qb.split_chapters(text, [(10, "Choosing the Right Spot"), (11, "Digging and Lining")])
    assert found[10] == "# Choosing the Right Spot\n\nA."
    assert found[11].startswith("# Digging and Lining\n\nB.") and "## Not a chapter" in found[11]
    # One chapter asked for and no heading: the whole answer is the chapter.
    assert qb.split_chapters("Plain text.", [(5, "Only One")]) == {5: "# Only One\n\nPlain text."}


def test_chapters_come_in_batches_and_chat_remarks_stay_out_of_the_book(session_factory, started):
    plan(session_factory, started)
    result = write_batch(session_factory, started, 3)
    assert result.saved == CHAPTER_TITLES[:3] and not result.refused and not result.missing
    with session_scope(session_factory) as s:
        progress = qb.progress(s, started)
        assert progress.chapters_written == 3 and progress.step == qb.STEP_WRITE
        for c in bf.get_project(s, started).manuscript.chapters[:3]:
            text = ms.latest_revision(s, c.id).content
            assert text.startswith(f"# {c.title}") and "Would you like" not in text and "Sure!" not in text
            assert ms.latest_revision(s, c.id).validation_status != CheckStatus.FAIL
        records = s.query(GenerationRecord).filter_by(project_id=started, stage=GenerationStage.CHAPTER).all()
        assert len(records) == 3 and all(r.status == GenerationStatus.COMPLETED for r in records)
    result = write_batch(session_factory, started, 3)
    assert result.saved == CHAPTER_TITLES[3:]
    with session_scope(session_factory) as s:
        assert qb.progress(s, started).step == qb.STEP_APPROVE


def test_a_chapter_cut_off_at_the_end_is_asked_for_again(session_factory, started):
    plan(session_factory, started)

    def cut(titles):
        last = chapter_body(titles[1]).rstrip()
        return chapter_body(titles[0]) + "\n" + last[: len(last) // 3].rstrip(" .") + " and then"

    result = write_batch(session_factory, started, 2, cut)
    assert result.saved == [CHAPTER_TITLES[0]] and result.cut_off == [CHAPTER_TITLES[1]]
    with session_scope(session_factory) as s:
        assert qb.next_chapter_ids(s, started, 1) == [bf.get_project(s, started).manuscript.chapters[1].id]


def test_missing_and_refused_chapters_are_reported(session_factory, started):
    plan(session_factory, started)
    result = write_batch(session_factory, started, 2, lambda t: chapter_body(t[0]))
    assert result.saved == [CHAPTER_TITLES[0]] and result.missing == [CHAPTER_TITLES[1]]
    result = write_batch(session_factory, started, 1,
                         lambda t: chapter_body(t[0]).replace("Step 1", "As an AI language model, step 1"))
    assert not result.saved and "AI assistant remarks" in result.refused[0][1]
    with session_scope(session_factory) as s:
        with pytest.raises(qb.QuickBookError, match="No chapter could be found"):
            ids = qb.next_chapter_ids(s, started, 2)
            qb.apply_chapters(s, started, ids, qb.chapters_request(s, started, ids), "Nothing useful here.")


# --- approve, files and the way to KDP ---------------------------------------------------------

def test_full_walk_from_topic_to_book_files(session_factory, settings, started):
    root = settings.resolved_data_dir
    plan(session_factory, started)
    write_batch(session_factory, started, 4)
    with session_scope(session_factory) as s:
        with pytest.raises(qb.QuickBookError, match="approve the book's text|Approve the book's text"):
            qb.make_files(s, root, started, author="Test Author")
        with pytest.raises(qb.QuickBookError, match="Tick the box"):
            qb.approve_text(s, started, confirmed=False)
        version = qb.approve_text(s, started, confirmed=True)
        assert version.locked_at is not None
        assert s.get(Project, started).status == PublicationStatus.CONTENT_COMPLETE
        assert qb.progress(s, started).step == qb.STEP_FILES
        assert "- plan a layout" in qb.default_back_text(s, started)
    with session_scope(session_factory) as s:
        with pytest.raises(qb.QuickBookError, match="author name"):
            qb.make_files(s, root, started, author=" ")
        build = qb.make_files(s, root, started, author="Test Author", style_key="forest",
                              back_text=qb.default_back_text(s, started))
        files = prod.build_files(build)
        for kind in (AssetKind.INTERIOR_PDF, AssetKind.COVER_PDF, AssetKind.EPUB, AssetKind.MANUSCRIPT_DOCX,
                     AssetKind.KINDLE_COVER_JPG):
            assert prod.read_asset(root, files[kind])
        assert qb.progress(s, started).step == qb.STEP_DONE
        # What is left before KDP is listed by the existing approval gate.
        gate = qc.readiness(s, started)
        assert not gate.ready and any("originality" in r for r in gate.reasons)
    # Approving again with nothing changed is harmless.
    with session_scope(session_factory) as s:
        assert qb.approve_text(s, started, confirmed=True).id == version.id


def test_a_failing_chapter_blocks_approval_with_its_name(session_factory, started):
    plan(session_factory, started)
    write_batch(session_factory, started, 4)
    with session_scope(session_factory) as s:
        chapter = bf.get_project(s, started).manuscript.chapters[0]
        ms.add_revision(s, chapter.id, chapter_body(chapter.title) + "\n\n[insert example here].",
                        source=ms.RevisionSource.OWNER_EDIT)
        assert qb.chapter_problems(s, started)[0][1] == chapter.title
        with pytest.raises(qb.QuickBookError, match="Fix these chapters first"):
            qb.approve_text(s, started, confirmed=True)


def test_a_too_short_chapter_says_why_and_can_be_asked_for_again(session_factory, started):
    plan(session_factory, started)
    result = write_batch(session_factory, started, 2,
                         lambda t: chapter_body(t[0]) + "\n" + chapter_body(t[1], words=40))
    assert result.saved == CHAPTER_TITLES[:2]
    assert len(result.warnings) == 1 and "Length:" in result.warnings[0] and "ask Claude for it again" in result.warnings[0]
    write_batch(session_factory, started, 2)
    with session_scope(session_factory) as s:
        problems = qb.chapter_problems(s, started)
        assert [p[1] for p in problems] == [CHAPTER_TITLES[1]]
        ids = [p[0] for p in problems]
        request = qb.chapters_request(s, started, ids, redo={p[0]: p[2] for p in problems})
        assert "An earlier draft of this chapter was not usable (Length:" in request.prompt
        # Without replace, a chapter that already has text is left alone.
        kept = qb.apply_chapters(s, started, ids, request, chapter_body(CHAPTER_TITLES[1]))
        assert kept.saved == [] and qb.chapter_problems(s, started)
        again = qb.apply_chapters(s, started, ids, request, chapter_body(CHAPTER_TITLES[1]), replace=True)
        assert again.saved == [CHAPTER_TITLES[1]] and not again.warnings
        assert qb.chapter_problems(s, started) == []
        qb.approve_text(s, started, confirmed=True)


def test_a_chapter_that_was_not_asked_for_is_not_glued_onto_the_one_before(session_factory, started):
    plan(session_factory, started)
    result = write_batch(session_factory, started, 1,
                         lambda t: chapter_body(t[0]) + "\n" + chapter_body(CHAPTER_TITLES[1]))
    assert result.saved == [CHAPTER_TITLES[0]]
    with session_scope(session_factory) as s:
        first = bf.get_project(s, started).manuscript.chapters[0]
        text = ms.latest_revision(s, first.id).content
        assert CHAPTER_TITLES[1] not in text
        assert ms.latest_revision(s, bf.get_project(s, started).manuscript.chapters[1].id) is None


def test_ollama_writes_the_plan_and_chapters_without_copying(session_factory, settings, started):
    from kdp_autopilot.ai.ollama import OllamaOptions, OllamaProvider

    fake = FakeOllama(response=plan_json())
    provider = OllamaProvider("http://localhost:11434", OllamaOptions(model="llama3.2"), transport=fake)
    with session_scope(session_factory) as s:
        request = qb.plan_request(s, started, OPTIONS)
    result = provider.generate(request)
    with session_scope(session_factory) as s:
        qb.apply_plan(s, started, request, result.text, provider=ProviderKind.OLLAMA, model=result.model)
    for title in CHAPTER_TITLES:
        fake.response = chapter_body(title)
        with session_scope(session_factory) as s:
            ids = qb.next_chapter_ids(s, started, 1)
            request = qb.chapters_request(s, started, ids)
        result = provider.generate(request)
        with session_scope(session_factory) as s:
            assert qb.apply_chapters(s, started, ids, request, result.text, provider=ProviderKind.OLLAMA,
                                     model=result.model).saved
    with session_scope(session_factory) as s:
        assert qb.progress(s, started).step == qb.STEP_APPROVE
        sources = {r.source.value for r in s.query(ChapterRevision).all()}
        assert sources == {"OLLAMA"}


def test_plain_status_reads_like_words():
    from kdp_autopilot.domain.enums import AI_DISCLOSURE_SHORT, AIDisclosure, plain_status

    assert plain_status("CONTENT_COMPLETE") == "Content complete"
    assert plain_status(AIDisclosure.AI_GENERATED) == "Ai generated"
    assert AI_DISCLOSURE_SHORT[AIDisclosure.AI_GENERATED.value] == "AI-generated"


def test_back_cover_outcomes_read_after_you_will_learn_to():
    assert qb._as_skill("By the end, the reader can choose five herbs that suit their window.") == (
        "choose five herbs that suit your window")
    assert qb._as_skill("The reader will be able to Plan a layout") == "plan a layout"
    assert qb._as_skill("NCLEX basics for new nurses") == "NCLEX basics for new nurses"
