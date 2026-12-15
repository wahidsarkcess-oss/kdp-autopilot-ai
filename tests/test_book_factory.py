"""Book Factory and manuscript services against a real temporary SQLite database."""

from __future__ import annotations

import json

import pytest
import sqlalchemy.exc
from sqlalchemy import text

from kdp_autopilot.ai.base import GenerationResult, ProviderKind
from kdp_autopilot.ai.manual import ManualClaudeProvider
from kdp_autopilot.ai.ollama import OllamaOptions, OllamaProvider
from kdp_autopilot.ai.external import DisabledExternalProvider
from kdp_autopilot.config import Settings
from kdp_autopilot.db.models import (
    AIUsage,
    AuditLog,
    BookIdea,
    Chapter,
    ChapterRevision,
    GenerationRecord,
    ManuscriptVersion,
    Project,
)
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    CheckStatus,
    GenerationStage,
    GenerationStatus,
    PublicationStatus,
    RevisionSource,
)
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import manuscripts as ms
from tests.book_data import (
    briefs_json,
    chapter_text,
    concepts_json,
    outline_json,
    reader_json,
    seed_scored_niche,
    titles_json,
)
from tests.test_ai_providers import FakeOllama

SETTINGS = Settings(environment="test")
MANUAL = ManualClaudeProvider()


def manual_step(factory, project_id, stage, answer, *, chapter_id=None, acknowledge_locked=False):
    rid = bf.generate(factory, SETTINGS, project_id, stage, MANUAL, chapter_id=chapter_id,
                      acknowledge_locked=acknowledge_locked)
    with session_scope(factory) as s:
        assert s.get(GenerationRecord, rid).status == GenerationStatus.AWAITING_RESPONSE
        record = bf.submit_manual_answer(s, rid, answer, acknowledge_locked=acknowledge_locked)
        return rid, record.status, record.error


@pytest.fixture
def project_id(session_factory):
    niche_id = seed_scored_niche(session_factory)
    with session_scope(session_factory) as s:
        return bf.create_project(s, niche_id).id


def build_to_briefs(factory, pid, chapters=3, target=200):
    assert manual_step(factory, pid, GenerationStage.CONCEPTS, concepts_json())[1] == GenerationStatus.COMPLETED
    with session_scope(factory) as s:
        idea = s.query(BookIdea).filter_by(project_id=pid, position=2).one()
        bf.select_concept(s, idea.id)
    rid, status, _ = manual_step(factory, pid, GenerationStage.TITLES, titles_json())
    assert status == GenerationStatus.COMPLETED
    with session_scope(factory) as s:
        cand = bf.title_candidates(s.get(GenerationRecord, rid))[0]
        bf.choose_title(s, pid, cand.title, cand.subtitle)
    assert manual_step(factory, pid, GenerationStage.READER_PROFILE, reader_json())[1] == GenerationStatus.COMPLETED
    rid, status, _ = manual_step(factory, pid, GenerationStage.OUTLINE, outline_json(chapters))
    assert status == GenerationStatus.COMPLETED
    with session_scope(factory) as s:
        bf.accept_outline(s, rid)
    assert manual_step(factory, pid, GenerationStage.CHAPTER_BRIEFS,
                       briefs_json(chapters, target))[1] == GenerationStatus.COMPLETED


def chapter_ids(factory, pid):
    with session_scope(factory) as s:
        return [c.id for c in bf.get_project(s, pid).manuscript.chapters]


def write_all(factory, pid):
    kw = "planning layout liner".split()
    for i, cid in enumerate(chapter_ids(factory, pid)):
        with session_scope(factory) as s:
            title = s.get(Chapter, cid).title
        _, status, err = manual_step(factory, pid, GenerationStage.CHAPTER, chapter_text(title, 200, kw[i]),
                                     chapter_id=cid)
        assert status == GenerationStatus.COMPLETED, err


# --- stage 1 --------------------------------------------------------------------------

def test_project_needs_a_scored_niche(session_factory):
    from kdp_autopilot.services import opportunities, research

    with session_scope(session_factory) as s:
        bare = research.create_niche(s, "Unscored niche").id
        with pytest.raises(bf.FactoryError, match="no usable opportunity score"):
            bf.create_project(s, bare)
        opportunities.run_scoring(s, bare)  # no data -> INSUFFICIENT_DATA
        with pytest.raises(bf.FactoryError, match="INSUFFICIENT_DATA"):
            bf.create_project(s, bare)


def test_project_gets_unique_id_status_and_manuscript(session_factory, project_id):
    with session_scope(session_factory) as s:
        p = s.get(Project, project_id)
        assert len(p.id) == 36 and p.status == PublicationStatus.RESEARCH_APPROVED
        assert p.opportunity_score_id is not None and p.manuscript is not None
        other = bf.create_project(s, p.niche_id)
        assert other.id != p.id
        assert {c.name for c in bf.niche_choices(s) if c.eligible} == {"Synthetic pond keeping"}


# --- stages in order ------------------------------------------------------------------

def test_stages_are_gated_in_order(session_factory, project_id):
    with session_scope(session_factory) as s:
        p = bf.get_project(s, project_id)
        assert bf.stage_blocker(s, p, GenerationStage.CONCEPTS) is None
        assert "Select a concept" in bf.stage_blocker(s, p, GenerationStage.TITLES)
        with pytest.raises(bf.FactoryError, match="Select a concept"):
            bf.prepare_generation(s, SETTINGS, project_id, GenerationStage.OUTLINE, MANUAL)


def test_full_manual_claude_workflow(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    write_all(session_factory, project_id)
    with session_scope(session_factory) as s:
        p = bf.get_project(s, project_id)
        m = p.manuscript
        assert p.working_title == "Pond in a Season" and m.subtitle.startswith("A Practical Guide")
        assert json.loads(m.learning_outcomes_json)[0] == "Plan a pond layout"
        assert [c.target_words for c in m.chapters] == [200, 200, 200]
        assert p.status == PublicationStatus.CONTENT_IN_PROGRESS
        revs = s.query(ChapterRevision).all()
        assert len(revs) == 3 and all(r.source == RevisionSource.MANUAL_CLAUDE for r in revs)
        assert all(r.validation_status == CheckStatus.PASS for r in revs), [r.validation_json for r in revs]
        usage = s.query(AIUsage).all()
        assert usage and all(u.provider == "manual_claude" and u.cost_microusd == 0 for u in usage)
        version = ms.create_version(s, m.id, note="first full draft")
        md = ms.assemble_markdown(s, version.id)
        assert md.startswith("# Pond in a Season") and md.count("# Stage") == 3
        ms.lock_version(s, version.id)
        assert p.status == PublicationStatus.CONTENT_COMPLETE


def test_concept_answer_reusing_a_competitor_title_is_refused(session_factory, project_id):
    answer = concepts_json(titles=["Garden Pond Basics for Beginners", "B two", "C three", "D four", "E five"])
    rid, status, error = manual_step(session_factory, project_id, GenerationStage.CONCEPTS, answer)
    assert status == GenerationStatus.FAILED and "too close to the competitor title" in error
    with session_scope(session_factory) as s:
        assert s.query(BookIdea).count() == 0
        assert s.get(GenerationRecord, rid).response_text  # kept so the owner can see what came back


def test_bad_or_partial_answers_are_refused_and_retryable(session_factory, project_id):
    _, status, error = manual_step(session_factory, project_id, GenerationStage.CONCEPTS, '{"concepts": [')
    assert status == GenerationStatus.FAILED and "not valid" in error
    _, status, error = manual_step(session_factory, project_id, GenerationStage.CONCEPTS,
                                   concepts_json(premise="Write like [insert author] would, please do this"))
    assert status == GenerationStatus.FAILED and "placeholder" in error
    assert manual_step(session_factory, project_id, GenerationStage.CONCEPTS, concepts_json())[1] == \
        GenerationStatus.COMPLETED


def test_answer_naming_a_competitor_author_is_refused(session_factory, project_id):
    answer = concepts_json(angle="Builds on what Imaginary Writer does, but cheaper and more modern.")
    _, status, error = manual_step(session_factory, project_id, GenerationStage.CONCEPTS, answer)
    assert status == GenerationStatus.FAILED and "competitor author" in error


def test_owner_title_is_checked_against_competitors(session_factory, project_id):
    manual_step(session_factory, project_id, GenerationStage.CONCEPTS, concepts_json())
    with session_scope(session_factory) as s:
        bf.select_concept(s, s.query(BookIdea).first().id)
        with pytest.raises(bf.FactoryError, match="too close"):
            bf.choose_title(s, project_id, "The Complete Backyard Pond Handbook")
        bf.choose_title(s, project_id, "My Own Pond Year", None)


def test_answered_request_cannot_be_answered_twice(session_factory, project_id):
    rid, *_ = manual_step(session_factory, project_id, GenerationStage.CONCEPTS, concepts_json())
    with session_scope(session_factory) as s, pytest.raises(bf.FactoryError, match="already completed"):
        bf.submit_manual_answer(s, rid, concepts_json())


def test_cancel_a_waiting_request(session_factory, project_id):
    rid = bf.generate(session_factory, SETTINGS, project_id, GenerationStage.CONCEPTS, MANUAL)
    with session_scope(session_factory) as s:
        assert [r.id for r in bf.pending_requests(s, project_id)] == [rid]
        bf.cancel_generation(s, rid)
        assert bf.pending_requests(s, project_id) == []


def test_briefs_must_match_the_table_of_contents(session_factory, project_id):
    build_to_briefs(session_factory, project_id, chapters=3)
    _, status, error = manual_step(session_factory, project_id, GenerationStage.CHAPTER_BRIEFS, briefs_json(2))
    assert status == GenerationStatus.FAILED and "chapters 1-3" in error


def test_outline_cannot_be_replaced_once_writing_starts(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    cid = chapter_ids(session_factory, project_id)[0]
    manual_step(session_factory, project_id, GenerationStage.CHAPTER, chapter_text("Stage 1"), chapter_id=cid)
    with session_scope(session_factory) as s:
        p = bf.get_project(s, project_id)
        assert "writing has started" in bf.stage_blocker(s, p, GenerationStage.OUTLINE)
        assert "can't change" in bf.stage_blocker(s, p, GenerationStage.CONCEPTS)
        with pytest.raises(bf.FactoryError):
            bf.select_concept(s, s.query(BookIdea).filter_by(project_id=project_id, position=1).one().id)


def test_outline_can_be_replaced_before_writing(session_factory, project_id):
    build_to_briefs(session_factory, project_id, chapters=3)
    rid, *_ = manual_step(session_factory, project_id, GenerationStage.OUTLINE, outline_json(5))
    with session_scope(session_factory) as s:
        bf.accept_outline(s, rid)
    assert len(chapter_ids(session_factory, project_id)) == 5


def test_chapter_with_assistant_remarks_is_refused(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    cid = chapter_ids(session_factory, project_id)[0]
    bad = chapter_text("Stage 1") + "\n\nAs an AI language model, I hope this helps."
    _, status, error = manual_step(session_factory, project_id, GenerationStage.CHAPTER, bad, chapter_id=cid)
    assert status == GenerationStatus.FAILED and "AI assistant remarks" in error
    with session_scope(session_factory) as s:
        assert s.query(ChapterRevision).count() == 0


def test_short_chapter_is_kept_but_marked_fail(session_factory, project_id):
    build_to_briefs(session_factory, project_id, target=2000)
    cid = chapter_ids(session_factory, project_id)[0]
    _, status, _ = manual_step(session_factory, project_id, GenerationStage.CHAPTER, "# Stage 1\n\nShort text.",
                               chapter_id=cid)
    assert status == GenerationStatus.COMPLETED
    with session_scope(session_factory) as s:
        assert ms.latest_revision(s, cid).validation_status == CheckStatus.FAIL


# --- Ollama path (mocked) -------------------------------------------------------------

def ollama(fake):
    return OllamaProvider("http://localhost:11434", OllamaOptions(model="llama3.2"), transport=fake)


def test_ollama_generates_concepts(session_factory, project_id):
    fake = FakeOllama(response=concepts_json())
    rid = bf.generate(session_factory, SETTINGS, project_id, GenerationStage.CONCEPTS, ollama(fake))
    with session_scope(session_factory) as s:
        record = s.get(GenerationRecord, rid)
        assert record.status == GenerationStatus.COMPLETED and record.provider == "ollama"
        assert s.query(BookIdea).count() == 5
        usage = s.query(AIUsage).one()
        assert (usage.provider, usage.is_external, usage.cost_microusd, usage.output_tokens) == ("ollama", False, 0, 40)
    assert "Synthetic pond keeping" in fake.calls[-1][2]["prompt"]


def test_ollama_down_is_recorded_not_raised(session_factory, project_id):
    rid = bf.generate(session_factory, SETTINGS, project_id, GenerationStage.CONCEPTS,
                      ollama(FakeOllama(fail=ConnectionRefusedError())))
    with session_scope(session_factory) as s:
        record = s.get(GenerationRecord, rid)
        assert record.status == GenerationStatus.FAILED and "not reachable" in record.error
        assert s.query(AIUsage).count() == 0


def test_ollama_chapter_is_stored_as_ollama_revision(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    cid = chapter_ids(session_factory, project_id)[0]
    bf.generate(session_factory, SETTINGS, project_id, GenerationStage.CHAPTER,
                ollama(FakeOllama(response=chapter_text("Stage 1"))), chapter_id=cid)
    with session_scope(session_factory) as s:
        assert ms.latest_revision(s, cid).source == RevisionSource.OLLAMA


def test_external_provider_is_refused_by_cost_guard(session_factory, project_id):
    with pytest.raises(bf.FactoryError, match="disabled"):
        bf.generate(session_factory, SETTINGS, project_id, GenerationStage.CONCEPTS, DisabledExternalProvider())
    with session_scope(session_factory) as s:
        assert s.query(GenerationRecord).count() == 0


# --- versions and the approved-manuscript rule ----------------------------------------

def test_revisions_are_never_overwritten(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    cid = chapter_ids(session_factory, project_id)[0]
    with session_scope(session_factory) as s:
        first = ms.add_revision(s, cid, chapter_text("Stage 1"), source=RevisionSource.OWNER_EDIT)
        with pytest.raises(ms.ManuscriptError, match="same as the current"):
            ms.add_revision(s, cid, chapter_text("Stage 1"), source=RevisionSource.OWNER_EDIT)
        second = ms.add_revision(s, cid, chapter_text("Stage 1") + "\nOne more line.", source=RevisionSource.OWNER_EDIT)
        assert (first.revision_no, second.revision_no) == (1, 2)
        assert "+One more line." in ms.revision_diff(first, second)
    with session_factory() as s, pytest.raises(sqlalchemy.exc.IntegrityError):
        with s.begin():
            s.execute(text("UPDATE chapter_revisions SET content = 'changed'"))
    with session_factory() as s, pytest.raises(sqlalchemy.exc.IntegrityError):
        with s.begin():
            s.execute(text("DELETE FROM chapter_revisions"))


def test_approved_manuscript_is_never_overwritten_silently(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    write_all(session_factory, project_id)
    cid = chapter_ids(session_factory, project_id)[0]
    with session_scope(session_factory) as s:
        m = bf.get_project(s, project_id).manuscript
        v1 = ms.lock_version(s, ms.create_version(s, m.id).id)
        v1_id, v1_hash = v1.id, v1.content_hash
        # an edit needs explicit acknowledgement
        with pytest.raises(ms.LockedManuscriptError):
            ms.add_revision(s, cid, chapter_text("Stage 1") + "\nEdited.", source=RevisionSource.OWNER_EDIT)
        with pytest.raises(ms.LockedManuscriptError):
            bf.prepare_generation(s, SETTINGS, project_id, GenerationStage.CHAPTER, MANUAL, chapter_id=cid)
        ms.add_revision(s, cid, chapter_text("Stage 1") + "\nEdited.", source=RevisionSource.OWNER_EDIT,
                        acknowledge_locked=True)
        assert bf.get_project(s, project_id).status == PublicationStatus.CONTENT_IN_PROGRESS
        assert s.query(AuditLog).filter_by(action="edited_after_content_approval").count() == 1
        v2 = ms.create_version(s, m.id)
        assert v2.version_no == 2 and v2.locked_at is None
    with session_scope(session_factory) as s:
        v1 = s.get(ManuscriptVersion, v1_id)
        assert v1.content_hash == v1_hash and v1.locked_at is not None
        assert "Edited." not in ms.assemble_markdown(s, v1_id)
    with session_factory() as s, pytest.raises(sqlalchemy.exc.IntegrityError):
        with s.begin():
            s.execute(text("UPDATE manuscript_versions SET note = 'x' WHERE id = :i"), {"i": v1_id})
    with session_factory() as s, pytest.raises(sqlalchemy.exc.IntegrityError):
        with s.begin():
            s.execute(text("DELETE FROM manuscript_versions"))


def test_version_rules(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    cid = chapter_ids(session_factory, project_id)[0]
    with session_scope(session_factory) as s:
        m = bf.get_project(s, project_id).manuscript
        with pytest.raises(ms.ManuscriptError, match="No chapter has any text"):
            ms.create_version(s, m.id)
        ms.add_revision(s, cid, chapter_text("Stage 1"), source=RevisionSource.OWNER_EDIT)
        partial = ms.create_version(s, m.id)
        with pytest.raises(ms.ManuscriptError, match="Nothing has changed"):
            ms.create_version(s, m.id)
        with pytest.raises(ms.ManuscriptError, match="Every chapter needs text"):
            ms.lock_version(s, partial.id)
        assert "*(No text yet.)*" in ms.assemble_markdown(s, partial.id)


def test_lock_refuses_failing_chapters(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    with session_scope(session_factory) as s:
        m = bf.get_project(s, project_id).manuscript
        for c in m.chapters:
            ms.add_revision(s, c.id, f"# {c.title}\n\nToo short.", source=RevisionSource.OWNER_EDIT)
        v = ms.create_version(s, m.id)
        with pytest.raises(ms.ManuscriptError, match="fail their structure checks"):
            ms.lock_version(s, v.id)


def test_lock_only_the_newest_unchanged_version(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    write_all(session_factory, project_id)
    cid = chapter_ids(session_factory, project_id)[0]
    with session_scope(session_factory) as s:
        m = bf.get_project(s, project_id).manuscript
        v1 = ms.create_version(s, m.id)
        ms.add_revision(s, cid, chapter_text("Stage 1") + "\nMore.", source=RevisionSource.OWNER_EDIT)
        with pytest.raises(ms.ManuscriptError, match="changed since"):
            ms.lock_version(s, v1.id)
        v2 = ms.create_version(s, m.id)
        with pytest.raises(ms.ManuscriptError, match="newest"):
            ms.lock_version(s, v1.id)
        ms.lock_version(s, v2.id)
        with pytest.raises(ms.ManuscriptError, match="already approved"):
            ms.lock_version(s, v2.id)


def test_every_step_is_audited(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    with session_scope(session_factory) as s:
        actions = {a.action for a in s.query(AuditLog).all()}
    for action in ("project_created", "generation_started", "generation_completed", "concept_selected",
                   "title_chosen", "outline_accepted"):
        assert action in actions, action
