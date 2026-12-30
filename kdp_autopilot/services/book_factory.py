"""Book Factory workflow (spec section 7, stages 1-8, plus 9 and 14 via manuscripts).

1. Start a project from a scored niche (``create_project``).
2-8. Each AI stage runs in three steps so a slow model never holds the
   database open:
   ``prepare_generation`` saves the exact prompt (manual Claude requests wait
   here for the owner to paste the answer); ``run_generation`` calls a local
   provider with no database access; ``complete_generation`` validates the
   answer and stores it, or records why it was refused.
   ``generate`` and ``submit_manual_answer`` wrap those steps.
The owner selects a concept and a title, and accepts the table of contents;
the reader profile and chapter briefs apply when their answer is valid and
can be edited afterwards.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from kdp_autopilot.ai import cost
from kdp_autopilot.ai.base import AIProvider, GenerationRequest, GenerationResult, ProviderError, ProviderKind
from kdp_autopilot.ai.manual import ManualClaudeProvider, format_prompt_for_copy
from kdp_autopilot.config import Settings
from kdp_autopilot.db.models import (
    BookIdea,
    Chapter,
    ChapterRevision,
    Competitor,
    GenerationRecord,
    Manuscript,
    Niche,
    NicheEvidence,
    OpportunityScore,
    Project,
    UserSetting,
)
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    BookType,
    GenerationStage,
    GenerationStatus,
    PublicationStatus,
    Recommendation,
    RevisionSource,
    ScoreFactor,
    ScoreStatus,
)
from kdp_autopilot.factory import prompts
from kdp_autopilot.factory.guards import GuardFinding, check_text, check_titles
from kdp_autopilot.factory.parsing import ParseError, parse_model
from kdp_autopilot.factory.schemas import ChapterBriefSet, ConceptSet, Outline, ReaderProfile, TitleCandidate, TitleSet
from kdp_autopilot.research.verdict import short_result
from kdp_autopilot.services import manuscripts
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.opportunities import load_result

OWNER = "owner"
_NOTE_FACTORS = (ScoreFactor.CONTENT_GAPS, ScoreFactor.READER_DEMAND, ScoreFactor.LONG_TERM_RELEVANCE)
# Where a chapter revision's text came from. The stored values predate OpenRouter, and adding one would mean
# rebuilding an append-only table, so OpenRouter text is stored as OLLAMA, the class for "an AI model the app runs
# itself" (both count as AI-written for the KDP disclosure check). The exact provider and model are on the linked
# generation record, and the screens and the disclosure check name it from there (see checks.revision_tool).
_SOURCE_FOR = {ProviderKind.MANUAL_CLAUDE: RevisionSource.MANUAL_CLAUDE, ProviderKind.OLLAMA: RevisionSource.OLLAMA,
               ProviderKind.OPENROUTER: RevisionSource.OLLAMA}



class FactoryError(ValueError):
    """A Book Factory step was refused (shown to the owner as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


# --- stage 1: projects -----------------------------------------------------------------

def latest_score(session: Session, niche_id: int) -> OpportunityScore | None:
    return session.scalar(
        select(OpportunityScore).where(OpportunityScore.niche_id == niche_id)
        .order_by(OpportunityScore.scored_at.desc(), OpportunityScore.id.desc()).limit(1)
    )


@dataclass(frozen=True)
class NicheChoice:
    niche_id: int
    name: str
    score_id: int | None
    status: ScoreStatus | None
    overall: float | None
    recommendation: Recommendation | None
    verdict: str  # the verdict in a few words

    @property
    def eligible(self) -> bool:
        return self.status == ScoreStatus.SCORED


def niche_choices(session: Session) -> list[NicheChoice]:
    out = []
    for niche in session.scalars(select(Niche).order_by(Niche.name)):
        score = latest_score(session, niche.id)
        result = load_result(score) if score else None
        out.append(NicheChoice(niche.id, niche.name, score.id if score else None, score.status if score else None,
                               score.overall_score if score else None, result.recommendation if result else None,
                               short_result(result)))
    return out


def create_project(session: Session, niche_id: int, *, accept_not_recommended: bool = False,
                   accept_unscored: bool = False, actor: str = OWNER) -> Project:
    """Start a book from a niche.

    Normally the niche's latest opportunity score must be SCORED. The owner may
    start without a usable score (``accept_unscored``): the score only judges
    the market, it is not needed to write the book. That choice is audited.
    """
    niche = session.get(Niche, niche_id)
    if niche is None:
        raise FactoryError(f"Niche {niche_id} does not exist")
    score = latest_score(session, niche_id)
    usable = score is not None and score.status == ScoreStatus.SCORED
    recommendation = load_result(score).recommendation if usable else None
    if not usable and not accept_unscored:
        raise FactoryError(
            f"'{niche.name}' has no usable opportunity score yet. Score it on the Opportunities page first "
            "(a niche with INSUFFICIENT_DATA has no score), or confirm that you want to start without one."
        )
    if recommendation == Recommendation.NOT_RECOMMENDED and not accept_not_recommended:
        raise FactoryError(f"'{niche.name}' is scored NOT RECOMMENDED. Confirm that you want to go ahead anyway.")
    project = Project(working_title=f"Untitled book: {niche.name}"[:500], niche_id=niche_id,
                      opportunity_score_id=score.id if usable else None, status=PublicationStatus.RESEARCH_APPROVED)
    session.add(project)
    session.flush()
    session.add(Manuscript(project_id=project.id))
    session.flush()
    record_audit(session, "project_created", actor=actor, entity_type="project", entity_id=project.id,
                 details={"niche_id": niche_id, "score_id": score.id if usable else None,
                          "recommendation": recommendation.value if recommendation else None,
                          "accepted_not_recommended": recommendation == Recommendation.NOT_RECOMMENDED,
                          "started_without_score": not usable})
    return project


def list_projects(session: Session, *, include_deleted: bool = False) -> list[Project]:
    """The books, newest first. A deleted book is left out unless asked for."""
    rows = list(session.scalars(select(Project).order_by(Project.created_at.desc())))
    if include_deleted:
        return rows
    hidden = deleted_ids(session)
    return [p for p in rows if p.id not in hidden]


# --- deleting a book ---------------------------------------------------------------------------
# A written book's history (chapter revisions, approved versions and their hashes, book files, approvals) can't be
# removed: the database refuses it by design. Deleting a book takes it out of every list and page of the app and
# keeps its records, so it can be restored. No schema change: the mark is a user setting.

DELETED_KEY = "deleted_book:"
# Statuses of a book that is on KDP or on its way there. Such a book can be deleted too (v0.18.1): like any other,
# it is hidden and keeps its records, approval history and status, and its sales stay matched to it.
KEEP_ON_KDP = (PublicationStatus.OWNER_APPROVED, PublicationStatus.SUBMISSION_IN_PROGRESS,
               PublicationStatus.SUBMITTED, PublicationStatus.PUBLISHED)


def deleted_ids(session: Session) -> set[str]:
    keys = session.scalars(select(UserSetting.key).where(UserSetting.key.startswith(DELETED_KEY)))
    return {k[len(DELETED_KEY):] for k in keys}


def list_deleted(session: Session) -> list[tuple[Project, str]]:
    """(book, when it was deleted), most recent first."""
    out = []
    for row in session.scalars(select(UserSetting).where(UserSetting.key.startswith(DELETED_KEY))):
        project = session.get(Project, row.key[len(DELETED_KEY):])
        if project is not None:
            out.append((project, json.loads(row.value).get("deleted_at", "")))
    return sorted(out, key=lambda item: item[1], reverse=True)


def book_title(project: Project) -> str:
    return (project.manuscript.title if project.manuscript else None) or project.working_title


def delete_project(session: Session, project_id: str, *, confirmed: bool, actor: str = OWNER) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise FactoryError("This book project does not exist")
    if project_id in deleted_ids(session):
        raise FactoryError("This book is already deleted.")
    if not confirmed:
        raise FactoryError("Tick the box to confirm that you want to delete this book.")
    when = datetime.now(timezone.utc).isoformat(timespec="seconds")
    session.add(UserSetting(key=DELETED_KEY + project_id,
                            value=json.dumps({"deleted_at": when, "title": book_title(project)[:300]})))
    session.flush()
    record_audit(session, "book_deleted", actor=actor, entity_type="project", entity_id=project_id,
                 details={"title": book_title(project)[:200], "status": project.status.value})
    return project


def restore_project(session: Session, project_id: str, *, actor: str = OWNER) -> Project:
    row = session.scalar(select(UserSetting).where(UserSetting.key == DELETED_KEY + project_id))
    project = session.get(Project, project_id)
    if row is None or project is None:
        raise FactoryError("This book is not in the deleted books.")
    session.delete(row)
    session.flush()
    record_audit(session, "book_restored", actor=actor, entity_type="project", entity_id=project_id,
                 details={"title": book_title(project)[:200]})
    return project


def get_project(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise FactoryError("This book project does not exist")
    if project.manuscript is None:
        session.add(Manuscript(project_id=project.id))
        session.flush()
        session.refresh(project)
    return project


def rename_project(session: Session, project_id: str, working_title: str, *, actor: str = OWNER) -> Project:
    project = get_project(session, project_id)
    working_title = " ".join((working_title or "").split())
    if not 2 <= len(working_title) <= 200:
        raise FactoryError("The working title must be between 2 and 200 characters.")
    project.working_title = working_title
    record_audit(session, "project_renamed", actor=actor, entity_type="project", entity_id=project_id,
                 details={"working_title": working_title})
    return project


# --- context --------------------------------------------------------------------------

def _competitors(session: Session, niche_id: int | None) -> list[Competitor]:
    if niche_id is None:
        return []
    return list(session.scalars(select(Competitor).where(Competitor.niche_id == niche_id)))


def selected_concept(project: Project) -> BookIdea | None:
    return next((i for i in project.ideas if i.selected), None)


def _concept_dict(idea: BookIdea | None) -> dict | None:
    if idea is None:
        return None
    return {"working_title": idea.working_title, "premise": idea.premise, "target_reader": idea.target_reader,
            "angle": idea.angle, "book_type": idea.book_type.value, "estimated_pages": idea.estimated_pages}


def reader_dict(manuscript: Manuscript) -> dict | None:
    if not manuscript.target_reader or not manuscript.learning_outcomes_json:
        return None
    return {"target_reader": manuscript.target_reader,
            "reader_needs": json.loads(manuscript.reader_needs_json or "[]"),
            "learning_outcomes": json.loads(manuscript.learning_outcomes_json),
            "reading_level": manuscript.reading_level or "general adult",
            "age_range": manuscript.age_range, "tone": manuscript.tone or "clear and friendly"}


def chapter_dict(chapter: Chapter) -> dict:
    return {"position": chapter.position, "title": chapter.title, "summary": chapter.summary,
            "purpose": chapter.brief_purpose, "points": manuscripts.chapter_points(chapter),
            "activities": json.loads(chapter.brief_activities_json or "[]"), "target_words": chapter.target_words}


def build_context(session: Session, project: Project) -> prompts.BookContext:
    niche = project.niche
    notes: list[str] = []
    if niche is not None:
        evidence = session.scalars(
            select(NicheEvidence).where(NicheEvidence.niche_id == niche.id, NicheEvidence.factor.in_(_NOTE_FACTORS))
            .order_by(NicheEvidence.observed_at.desc())
        )
        notes = [" ".join(e.note.split())[:400] for e in evidence]
    manuscript = project.manuscript
    return prompts.BookContext(
        niche_name=niche.name if niche else project.working_title,
        niche_description=niche.description if niche else None,
        research_notes=tuple(notes),
        avoid_titles=tuple(sorted({c.title for c in _competitors(session, project.niche_id)})),
        concept=_concept_dict(selected_concept(project)),
        title=manuscript.title, subtitle=manuscript.subtitle,
        reader=reader_dict(manuscript),
        chapters=tuple(chapter_dict(c) for c in manuscript.chapters),
    )


# --- stage gates ----------------------------------------------------------------------

def writing_started(session: Session, manuscript: Manuscript) -> bool:
    ids = [c.id for c in manuscript.chapters]
    if not ids:
        return False
    return session.scalar(select(ChapterRevision.id).where(ChapterRevision.chapter_id.in_(ids)).limit(1)) is not None


def stage_blocker(session: Session, project: Project, stage: GenerationStage, chapter_id: int | None = None) -> str | None:
    """Why a stage cannot run yet, or None when it can."""
    m = project.manuscript
    if stage == GenerationStage.CONCEPTS:
        return "Chapters already exist. Concepts can't change after the table of contents is in use." if m.chapters else None
    if selected_concept(project) is None:
        return "Select a concept first."
    if stage == GenerationStage.TITLES:
        return None
    if not m.title:
        return "Choose a title first."
    if stage == GenerationStage.READER_PROFILE:
        return None
    if reader_dict(m) is None:
        return "Define the target reader and learning outcomes first."
    if stage == GenerationStage.OUTLINE:
        return ("Chapter writing has started. Change chapters in the Manuscript Editor instead."
                if writing_started(session, m) else None)
    if not m.chapters:
        return "Accept a table of contents first."
    if stage == GenerationStage.CHAPTER_BRIEFS:
        return None
    if stage == GenerationStage.CHAPTER:
        chapter = next((c for c in m.chapters if c.id == chapter_id), None)
        if chapter is None:
            return "Choose a chapter of this book."
        if not chapter.target_words:
            return "Create the chapter briefs first."
        return None
    return f"Unknown stage {stage}"


# --- generation steps -----------------------------------------------------------------

def build_request(session: Session, project: Project, stage: GenerationStage,
                  chapter_id: int | None = None) -> GenerationRequest:
    ctx = build_context(session, project)
    if stage == GenerationStage.CONCEPTS:
        return prompts.concepts_prompt(ctx)
    if stage == GenerationStage.TITLES:
        return prompts.titles_prompt(ctx)
    if stage == GenerationStage.READER_PROFILE:
        return prompts.reader_prompt(ctx)
    if stage == GenerationStage.OUTLINE:
        return prompts.outline_prompt(ctx)
    if stage == GenerationStage.CHAPTER_BRIEFS:
        return prompts.briefs_prompt(ctx)
    chapter = manuscripts.get_chapter(session, chapter_id)
    previous = [c.title for c in project.manuscript.chapters if c.position < chapter.position]
    return prompts.chapter_prompt(ctx, chapter_dict(chapter), previous_titles=previous)


def prepare_generation(
    session: Session,
    settings: Settings,
    project_id: str,
    stage: GenerationStage,
    provider: AIProvider,
    *,
    chapter_id: int | None = None,
    acknowledge_locked: bool = False,
    actor: str = OWNER,
) -> GenerationRecord:
    project = get_project(session, project_id)
    blocker = stage_blocker(session, project, stage, chapter_id)
    if blocker:
        raise FactoryError(blocker)
    if stage == GenerationStage.CHAPTER and manuscripts.is_locked(session, project.manuscript.id) \
            and not acknowledge_locked:
        raise manuscripts.LockedManuscriptError(
            "This manuscript has an approved version. Confirm that you want to rewrite a chapter; the approved "
            "version stays unchanged."
        )
    if provider.kind != ProviderKind.OPENROUTER:  # OpenRouter requests are checked by services.openrouter.prepare
        try:
            cost.authorize(session, settings, is_external=provider.is_external)
        except ProviderError as exc:
            raise FactoryError(str(exc)) from None
    request = build_request(session, project, stage, chapter_id)
    record = GenerationRecord(
        project_id=project.id, stage=stage, chapter_id=chapter_id if stage == GenerationStage.CHAPTER else None,
        provider=provider.kind.value,
        model=getattr(getattr(provider, "options", None), "model", None) or None,
        status=GenerationStatus.AWAITING_RESPONSE, system_text=request.system, prompt_text=request.prompt,
    )
    session.add(record)
    session.flush()
    record_audit(session, "generation_started", actor=actor, entity_type="generation", entity_id=str(record.id),
                 details={"project_id": project.id, "stage": stage.value, "provider": provider.kind.value,
                          "chapter_id": chapter_id})
    return record


def request_for(record: GenerationRecord) -> GenerationRequest:
    return GenerationRequest(record.stage.value, record.system_text, record.prompt_text)


def copyable_prompt(record: GenerationRecord) -> str:
    return format_prompt_for_copy(request_for(record))


def run_generation(provider: AIProvider, record_request: GenerationRequest) -> GenerationResult:
    """Call a non-interactive local provider. No database access here."""
    if provider.is_interactive:
        raise ProviderError("This provider needs the owner to paste the answer.")
    if provider.is_external:
        raise ProviderError("External providers are disabled.")
    return provider.generate(record_request)


def _fail(session: Session, record: GenerationRecord, message: str, response: str | None) -> GenerationRecord:
    record.status = GenerationStatus.FAILED
    record.error = message
    if response is not None:
        record.response_text = response
    record.completed_at = _now()
    session.flush()
    record_audit(session, "generation_failed", entity_type="generation", entity_id=str(record.id),
                 details={"stage": record.stage.value, "error": message[:300]})
    return record


def _blocking(findings: list[GuardFinding]) -> str | None:
    blocking = [f.message for f in findings if f.blocking]
    if not blocking:
        return None
    return "The answer was refused because it " + "; it ".join(blocking[:4]) + "."


def _authors(session: Session, project: Project) -> list[str]:
    return sorted({c.author for c in _competitors(session, project.niche_id) if c.author})


def _apply(session: Session, record: GenerationRecord, project: Project, result: GenerationResult,
           acknowledge_locked: bool) -> list[str]:
    """Validate and store one answer. Raises ParseError / FactoryError to refuse it. Returns warnings."""
    text = result.text
    authors = _authors(session, project)
    competitor_titles = [c.title for c in _competitors(session, project.niche_id)]
    m = project.manuscript
    warnings: list[str] = []

    if record.stage == GenerationStage.CHAPTER:
        if problem := _blocking(check_text(text, competitor_authors=authors)):
            raise FactoryError(problem)
        locked_since = manuscripts.locked_version(session, m.id)
        if locked_since is not None and manuscripts.is_locked(session, m.id) and not acknowledge_locked \
                and _aware(locked_since.locked_at) > _aware(record.created_at):
            raise manuscripts.LockedManuscriptError(
                "The manuscript was approved after this chapter was requested. Confirm to add it as a new revision."
            )
        if result.details.get("truncated"):
            warnings.append("The model stopped at its length limit, so the chapter may be cut off.")
        revision = manuscripts.add_revision(
            session, record.chapter_id, text, source=_SOURCE_FOR.get(result.provider, RevisionSource.OWNER_EDIT),
            generation_id=record.id, note=f"Generated ({result.provider.value})", acknowledge_locked=True,
        )
        record.parsed_json = json.dumps({"revision_id": revision.id, "revision_no": revision.revision_no})
        return warnings

    if record.stage == GenerationStage.CONCEPTS:
        parsed = parse_model(text, ConceptSet)
        problem = _blocking(check_titles([c.working_title for c in parsed.concepts], competitor_titles)
                            + check_text(text, competitor_authors=authors))
        if problem:
            raise FactoryError(problem)
        for pos, concept in enumerate(parsed.concepts, 1):
            session.add(BookIdea(project_id=project.id, generation_id=record.id, position=pos,
                                 working_title=concept.working_title, premise=concept.premise,
                                 target_reader=concept.target_reader, angle=concept.angle,
                                 book_type=concept.book_type, estimated_pages=concept.estimated_pages))
    elif record.stage == GenerationStage.TITLES:
        parsed = parse_model(text, TitleSet)
        names = [c.title for c in parsed.candidates] + [f"{c.title} {c.subtitle or ''}" for c in parsed.candidates]
        problem = _blocking(check_titles(names, competitor_titles) + check_text(text, competitor_authors=authors))
        if problem:
            raise FactoryError(problem)
    elif record.stage == GenerationStage.READER_PROFILE:
        parsed = parse_model(text, ReaderProfile)
        if problem := _blocking(check_text(text, competitor_authors=authors)):
            raise FactoryError(problem)
        _store_reader(m, parsed)
    elif record.stage == GenerationStage.OUTLINE:
        parsed = parse_model(text, Outline)
        problem = _blocking(check_titles([c.title for c in parsed.chapters if len(c.title.split()) >= 3],
                                         competitor_titles) + check_text(text, competitor_authors=authors))
        if problem:
            raise FactoryError(problem)
    elif record.stage == GenerationStage.CHAPTER_BRIEFS:
        parsed = parse_model(text, ChapterBriefSet)
        try:
            parsed.check_against(len(m.chapters))
        except ValueError as exc:
            raise ParseError(f"The answer does not match the table of contents: {exc}") from None
        if problem := _blocking(check_text(text, competitor_authors=authors)):
            raise FactoryError(problem)
        by_number = {b.chapter_number: b for b in parsed.briefs}
        for chapter in m.chapters:
            brief = by_number[chapter.position]
            chapter.brief_purpose = brief.purpose
            chapter.brief_points_json = json.dumps(brief.points_to_cover)
            chapter.brief_activities_json = json.dumps(brief.activities)
            chapter.target_words = brief.target_words
    else:  # pragma: no cover
        raise FactoryError(f"Unknown stage {record.stage}")
    record.parsed_json = parsed.model_dump_json()
    return warnings


def complete_generation(session: Session, record_id: int, result: GenerationResult, *,
                        acknowledge_locked: bool = False, actor: str = OWNER) -> GenerationRecord:
    record = session.get(GenerationRecord, record_id)
    if record is None:
        raise FactoryError(f"Request {record_id} does not exist")
    if record.status != GenerationStatus.AWAITING_RESPONSE:
        raise FactoryError(f"Request {record_id} is already {record.status.value.lower()}.")
    project = get_project(session, record.project_id)
    try:
        with session.begin_nested():
            warnings = _apply(session, record, project, result, acknowledge_locked)
    except manuscripts.LockedManuscriptError:
        raise
    except (ParseError, FactoryError, manuscripts.ManuscriptError) as exc:
        return _fail(session, record, str(exc), result.text)
    record.status = GenerationStatus.COMPLETED
    record.response_text = result.text
    record.model = (result.model or record.model or "")[:200] or None
    record.warnings_json = json.dumps(warnings) if warnings else None
    record.completed_at = _now()
    if result.provider != ProviderKind.OPENROUTER:  # OpenRouter requests are recorded, with their cost, when made
        cost.record_usage(session, result, f"book_factory.{record.stage.value.lower()}")
    session.flush()
    record_audit(session, "generation_completed", actor=actor, entity_type="generation", entity_id=str(record.id),
                 details={"stage": record.stage.value, "provider": result.provider.value,
                          "input_tokens": result.input_tokens, "output_tokens": result.output_tokens})
    return record


def submit_manual_answer(session: Session, record_id: int, pasted: str, *, acknowledge_locked: bool = False,
                         actor: str = OWNER) -> GenerationRecord:
    record = session.get(GenerationRecord, record_id)
    if record is None:
        raise FactoryError(f"Request {record_id} does not exist")
    if record.provider != ProviderKind.MANUAL_CLAUDE.value:
        raise FactoryError("Only manual Claude requests take a pasted answer.")
    try:
        result = ManualClaudeProvider.accept_pasted(pasted)
    except ProviderError as exc:
        raise FactoryError(str(exc)) from None
    return complete_generation(session, record_id, result, acknowledge_locked=acknowledge_locked, actor=actor)


def cancel_generation(session: Session, record_id: int, *, actor: str = OWNER) -> GenerationRecord:
    record = session.get(GenerationRecord, record_id)
    if record is None:
        raise FactoryError(f"Request {record_id} does not exist")
    if record.status != GenerationStatus.AWAITING_RESPONSE:
        raise FactoryError("Only a request that is waiting for an answer can be cancelled.")
    record.status = GenerationStatus.CANCELLED
    record.completed_at = _now()
    record_audit(session, "generation_cancelled", actor=actor, entity_type="generation", entity_id=str(record_id))
    return record


def fail_generation(session: Session, record_id: int, message: str) -> GenerationRecord:
    record = session.get(GenerationRecord, record_id)
    if record is None:
        raise FactoryError(f"Request {record_id} does not exist")
    return _fail(session, record, message, None)


def generate(
    factory: sessionmaker[Session],
    settings: Settings,
    project_id: str,
    stage: GenerationStage,
    provider: AIProvider,
    *,
    chapter_id: int | None = None,
    acknowledge_locked: bool = False,
) -> int:
    """Run a whole stage. For manual Claude this only prepares the prompt. Returns the request id.

    Provider failures (Ollama not running, model missing, timeout) are stored
    on the request as FAILED with a plain message; they never crash the app.
    """
    with session_scope(factory) as session:
        record = prepare_generation(session, settings, project_id, stage, provider, chapter_id=chapter_id,
                                    acknowledge_locked=acknowledge_locked)
        record_id, request = record.id, request_for(record)
    if provider.is_interactive:
        return record_id
    try:
        result = run_generation(provider, request)
    except ProviderError as exc:
        with session_scope(factory) as session:
            fail_generation(session, record_id, str(exc))
        return record_id
    with session_scope(factory) as session:
        complete_generation(session, record_id, result, acknowledge_locked=acknowledge_locked)
    return record_id


OPENROUTER_TASK = {GenerationStage.CHAPTER: "writing"}  # every other stage is book planning


def openrouter_task(stage: GenerationStage):
    from kdp_autopilot.services import openrouter as orr

    return orr.Task(OPENROUTER_TASK.get(stage, orr.Task.BOOK_PLANNING.value))


def stage_request(session: Session, project_id: str, stage: GenerationStage,
                  chapter_id: int | None = None) -> GenerationRequest:
    """The request a stage would send (for showing the model and cost estimate before the owner presses)."""
    return build_request(session, get_project(session, project_id), stage, chapter_id)


def generate_openrouter(factory: sessionmaker[Session], settings: Settings, project_id: str, stage: GenerationStage,
                        *, chapter_id: int | None = None, acknowledge_locked: bool = False, confirmed: bool = False,
                        transport=None) -> tuple[int, tuple[str, ...]]:
    """Run one stage with OpenRouter (v0.19.2). Every OpenRouter rule is checked first (free-only, budget, the
    owner's confirmation of a paid request); refused requests raise FactoryError and store nothing. The answer
    goes through the same checks as a pasted one. Returns the request id and any warnings about the reply."""
    from kdp_autopilot.services import openrouter as orr

    task = openrouter_task(stage)
    with session_scope(factory) as session:
        blocker = stage_blocker(session, get_project(session, project_id), stage, chapter_id)
        if blocker:
            raise FactoryError(blocker)
        request = stage_request(session, project_id, stage, chapter_id)
        try:
            prepared = orr.prepare(session, settings, task, request, confirmed=confirmed, transport=transport)
        except ProviderError as exc:
            raise FactoryError(str(exc)) from None
        record = prepare_generation(session, settings, project_id, stage, prepared.provider, chapter_id=chapter_id,
                                    acknowledge_locked=acknowledge_locked)
        record_id, sent = record.id, request_for(record)
    try:
        result = prepared.provider.generate(sent)
    except ProviderError as exc:
        with session_scope(factory) as session:
            orr.record_failure(session, prepared, exc)
            fail_generation(session, record_id, str(exc))
        return record_id, ()
    with session_scope(factory) as session:
        outcome = orr.record_success(session, prepared, result)
        complete_generation(session, record_id, outcome.result, acknowledge_locked=acknowledge_locked)
    return record_id, outcome.warnings


def pending_requests(session: Session, project_id: str) -> list[GenerationRecord]:
    return list(session.scalars(
        select(GenerationRecord).where(GenerationRecord.project_id == project_id,
                                       GenerationRecord.status == GenerationStatus.AWAITING_RESPONSE)
        .order_by(GenerationRecord.id)
    ))


def latest_completed(session: Session, project_id: str, stage: GenerationStage) -> GenerationRecord | None:
    return session.scalar(
        select(GenerationRecord).where(GenerationRecord.project_id == project_id, GenerationRecord.stage == stage,
                                       GenerationRecord.status == GenerationStatus.COMPLETED)
        .order_by(GenerationRecord.id.desc()).limit(1)
    )


# --- owner selections -----------------------------------------------------------------

def select_concept(session: Session, idea_id: int, *, actor: str = OWNER) -> BookIdea:
    idea = session.get(BookIdea, idea_id)
    if idea is None:
        raise FactoryError(f"Concept {idea_id} does not exist")
    project = get_project(session, idea.project_id)
    m = project.manuscript
    if m.chapters:
        raise FactoryError("The table of contents is already in use, so the concept can't change.")
    current = selected_concept(project)
    if current is not None and current.id == idea.id:
        return idea
    for other in project.ideas:
        other.selected = False
    session.flush()
    idea.selected = True
    if current is not None:  # a new concept invalidates the title and reader profile built on the old one
        m.title = m.subtitle = m.target_reader = m.reader_needs_json = m.learning_outcomes_json = None
        m.reading_level = m.age_range = m.tone = None
    m.concept_id = idea.id
    project.book_type = idea.book_type
    project.working_title = idea.working_title
    session.flush()
    record_audit(session, "concept_selected", actor=actor, entity_type="project", entity_id=project.id,
                 details={"idea_id": idea.id, "working_title": idea.working_title,
                          "replaced": current.id if current else None})
    return idea


def choose_title(session: Session, project_id: str, title: str, subtitle: str | None = None, *,
                 actor: str = OWNER) -> Manuscript:
    """Set the title from a generated candidate or the owner's own words (checked against competitors)."""
    project = get_project(session, project_id)
    if selected_concept(project) is None:
        raise FactoryError("Select a concept first.")
    try:
        candidate = TitleCandidate(title=title, subtitle=subtitle or None)
    except Exception as exc:  # pydantic ValidationError
        raise FactoryError(f"Title not valid: {exc}") from None
    competitor_titles = [c.title for c in _competitors(session, project.niche_id)]
    names = [candidate.title, f"{candidate.title} {candidate.subtitle or ''}"]
    if problem := _blocking(check_titles(names, competitor_titles)):
        raise FactoryError(problem.replace("The answer was refused because it", "This title can't be used because it"))
    m = project.manuscript
    m.title, m.subtitle = candidate.title, candidate.subtitle
    project.working_title = candidate.title
    session.flush()
    record_audit(session, "title_chosen", actor=actor, entity_type="project", entity_id=project_id,
                 details={"title": candidate.title, "subtitle": candidate.subtitle})
    return m


def _store_reader(m: Manuscript, profile: ReaderProfile) -> None:
    m.target_reader = profile.target_reader
    m.reader_needs_json = json.dumps(profile.reader_needs)
    m.learning_outcomes_json = json.dumps(profile.learning_outcomes)
    m.reading_level = profile.reading_level
    m.age_range = profile.age_range
    m.tone = profile.tone


def update_reader_profile(session: Session, project_id: str, profile: ReaderProfile, *,
                          actor: str = OWNER) -> Manuscript:
    project = get_project(session, project_id)
    if not project.manuscript.title:
        raise FactoryError("Choose a title first.")
    _store_reader(project.manuscript, ReaderProfile.model_validate(profile.model_dump()))
    session.flush()
    record_audit(session, "reader_profile_saved", actor=actor, entity_type="project", entity_id=project_id)
    return project.manuscript


def accept_outline(session: Session, record_id: int, *, actor: str = OWNER) -> list[Chapter]:
    """Use a generated table of contents. Replaces earlier chapters only while none has any text."""
    record = session.get(GenerationRecord, record_id)
    if record is None or record.stage != GenerationStage.OUTLINE or record.status != GenerationStatus.COMPLETED:
        raise FactoryError("Choose a completed table-of-contents answer.")
    project = get_project(session, record.project_id)
    m = project.manuscript
    if writing_started(session, m):
        raise FactoryError("Chapter writing has started, so the table of contents can't be replaced.")
    old_ids = [c.id for c in m.chapters]
    if old_ids:
        used = session.scalar(select(GenerationRecord.id).where(GenerationRecord.chapter_id.in_(old_ids)).limit(1))
        if used is not None:
            raise FactoryError("Chapters of the current table of contents have generation history; "
                               "it can't be replaced.")
        session.execute(delete(Chapter).where(Chapter.id.in_(old_ids)))
        session.expire(m, ["chapters"])
    outline = Outline.model_validate_json(record.parsed_json)
    chapters = []
    for pos, item in enumerate(outline.chapters, 1):
        chapter = Chapter(manuscript_id=m.id, position=pos, title=item.title, summary=item.summary,
                          key_points_json=json.dumps(item.key_points))
        session.add(chapter)
        chapters.append(chapter)
    if project.status == PublicationStatus.DRAFT:
        project.status = PublicationStatus.RESEARCH_APPROVED
    session.flush()
    session.expire(m, ["chapters"])
    record_audit(session, "outline_accepted", actor=actor, entity_type="project", entity_id=project.id,
                 details={"generation_id": record.id, "chapters": len(chapters), "replaced": len(old_ids)})
    return chapters


def title_candidates(record: GenerationRecord | None) -> list[TitleCandidate]:
    if record is None or not record.parsed_json:
        return []
    return TitleSet.model_validate_json(record.parsed_json).candidates


def book_type_label(book_type: BookType | None) -> str:
    from kdp_autopilot.domain.enums import BOOK_TYPE_LABELS

    return BOOK_TYPE_LABELS.get(book_type, "Not chosen yet") if book_type else "Not chosen yet"
