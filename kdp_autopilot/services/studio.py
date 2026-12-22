"""The Creator Studio dashboard's data (v0.18). Read only, and only from what the app already records: books and
their stages, the 16-stage tracker, quality reports, opportunity scores and the AI settings. Nothing is estimated
or made up; a value that does not exist yet is None and the page says so.
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import Niche, Project
from kdp_autopilot.domain.enums import (PUBLICATION_STATUS_LABELS, AssetKind, CheckStatus, Confidence,
                                        PublicationStatus, Recommendation, ScoreFactor)
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import home
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import quality as qsvc
from kdp_autopilot.services import workflow as wf
from kdp_autopilot.services.opportunities import latest_score, load_result

OK, WARN, BAD, TODO = "ok", "warn", "bad", "todo"
RECOMMENDATION_LABELS = {Recommendation.PURSUE: "Worth pursuing",
                         Recommendation.INVESTIGATE_FURTHER: "Investigate further",
                         Recommendation.NOT_RECOMMENDED: "Not recommended",
                         Recommendation.GATHER_MORE_DATA: "Needs more data"}
CONFIDENCE_LABELS = {Confidence.HIGH: "High", Confidence.MEDIUM: "Medium", Confidence.LOW: "Low"}


# --- performance cards -----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Kpis:
    in_progress: int
    ready: int
    published: int
    books: int
    niches_scored: int
    niches_worth_pursuing: int
    quality_percent: float | None  # checks passed in each book's latest quality report, all books together
    quality_books: int
    quality_checks: int


def quality_score(session: Session) -> tuple[float | None, int, int]:
    """(percent of checks passed, books with a report, checks counted). A check that could not run counts as not
    passed, never as passed."""
    passed = total = books = 0
    for project in bf.list_projects(session):
        manuscript = project.manuscript
        version = ms.latest_version(session, manuscript.id) if manuscript is not None else None
        report = qsvc.latest_report(session, version.id) if version is not None else None
        if report is None:
            continue
        checks = qsvc.report_checks(report)
        if not checks:
            continue
        books += 1
        total += len(checks)
        passed += sum(1 for c in checks if c["status"] == CheckStatus.PASS.value)
    return (100.0 * passed / total if total else None), books, total


def kpis(session: Session, view: home.Overview) -> Kpis:
    scored = pursue = 0
    for niche in session.scalars(select(Niche)):
        row = latest_score(session, niche.id)
        if row is None:
            continue
        scored += 1
        if load_result(row).recommendation == Recommendation.PURSUE:
            pursue += 1
    percent, books, checks = quality_score(session)
    return Kpis(view.in_progress, view.ready, view.published, len(view.books), scored, pursue, percent, books,
                checks)


# --- continue your work ----------------------------------------------------------------------------------------

def active_books(view: home.Overview, limit: int = 4) -> list[home.BookCard]:
    """Books not yet published, most recently changed first (the overview's order)."""
    published = PUBLICATION_STATUS_LABELS[PublicationStatus.PUBLISHED]
    return [c for c in view.books if c.stage != published][:limit]


@lru_cache(maxsize=64)
def _thumb(data: bytes, size: int = 144) -> str:
    from PIL import Image

    image = Image.open(io.BytesIO(data))
    image.thumbnail((size, int(size * 1.4)))
    out = io.BytesIO()
    image.convert("RGB").save(out, format="JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def cover_thumbnail(session: Session, files_root: Path, card: home.BookCard) -> str | None:
    """A small picture of the book's own cover (made files only, checked as the downloads are), or None."""
    try:
        if card.kind == home.TEXT:
            project = session.get(Project, card.book_id)
            version = ms.latest_version(session, project.manuscript.id) if project and project.manuscript else None
            build = prod.latest_build(session, version.id) if version is not None else None
            asset = prod.build_files(build).get(AssetKind.KINDLE_COVER_JPG) if build is not None else None
            return _thumb(prod.read_asset(files_root, asset)) if asset is not None else None
        book = cs.get_book(session, card.book_id)
        return _thumb(cs.read_file(files_root, book, "front")[1])
    except Exception:  # no files yet, a missing or changed file, or an unreadable picture
        return None


def initials(title: str) -> str:
    words = [w for w in "".join(ch if ch.isalnum() else " " for ch in title).split() if w.lower() not in
             ("the", "a", "an", "of", "and", "untitled", "book")]
    return "".join(w[0].upper() for w in words[:2]) or "B"


# --- publishing readiness --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Check:
    name: str
    status: str  # OK, WARN, BAD or TODO
    detail: str
    page_key: str


# (name, the tracker stages it rests on)
READINESS = (("Manuscript complete and approved", ("chapters", "manuscript")),
             ("Claims and references verified", ("references",)),
             ("Originality review", ("originality",)),
             ("Quality checks", ("quality",)),
             ("Interior and cover files", ("files", "validate")),
             ("Listing and metadata", ("listing", "pricing")),
             ("Your final approval", ("approval",)))


def readiness(session: Session, files_root: Path, project_id: str) -> list[Check]:
    """The publishing checks of one written book, from its 16-stage tracker."""
    flow = wf.book_workflow(session, project_id, files_root)
    by = {s.key: s for s in flow.stages}
    out = []
    for name, keys in READINESS:
        stages = [by[k] for k in keys]
        if any(s.status == wf.PROBLEM for s in stages):
            status = BAD
        elif all(s.status == wf.DONE for s in stages):
            status = OK
        elif any(s.status == wf.DONE for s in stages) or any(s.status == wf.CURRENT for s in stages):
            status = WARN
        else:
            status = TODO
        first = next((s for s in stages if s.status != wf.DONE), stages[-1])
        detail = "; ".join(s.detail for s in stages if s.detail) or first.name
        out.append(Check(name, status, detail, first.page_key))
    return out


def written_books(session: Session) -> list[tuple[str, str]]:
    return [(p.id, bf.book_title(p)) for p in bf.list_projects(session)]


# --- research spotlight ----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Spotlight:
    niche_id: int
    name: str
    score: float | None
    recommendation: str
    confidence: str
    demand: float | None  # the reader-demand factor's score, when it could be evaluated
    competition: float | None  # the competition-opportunity factor's score (higher = easier)
    competitors: int


def spotlight(session: Session, limit: int = 3) -> list[Spotlight]:
    """Scored niches, best first. Factors that could not be evaluated stay None."""
    out = []
    for niche in session.scalars(select(Niche)):
        row = latest_score(session, niche.id)
        if row is None:
            continue
        result = load_result(row)
        factors = {f.factor: f.score for f in result.factors}
        out.append(Spotlight(niche.id, niche.name, result.overall_score,
                             RECOMMENDATION_LABELS.get(result.recommendation, result.recommendation.value),
                             CONFIDENCE_LABELS.get(result.confidence, result.confidence.value),
                             factors.get(ScoreFactor.READER_DEMAND), factors.get(ScoreFactor.COMPETITION),
                             result.competitor_count))
    out.sort(key=lambda s: (s.score is None, -(s.score or 0)))
    return out[:limit]


# --- AI assistant panel ----------------------------------------------------------------------------------------

ACTIVE, UNAVAILABLE, NOT_SET_UP, OFF = "Active", "Unavailable", "Not set up", "Off"


@dataclass(frozen=True)
class AiService:
    name: str
    status: str
    detail: str
    page_key: str


@dataclass(frozen=True)
class AiStatus:
    services: list[AiService] = field(default_factory=list)

    @property
    def active(self) -> int:
        return sum(1 for s in self.services if s.status == ACTIVE)


def ai_status(session: Session, settings) -> AiStatus:
    """What AI the app can use right now. Nothing here calls a network service."""
    from kdp_autopilot.services.ai_settings import load_ollama_options

    services = [AiService("Claude (copy and paste)", ACTIVE,
                          "Free: the app writes the prompt, you paste it into claude.ai and paste the answer back. "
                          "Used for plans, chapters, fixes and listings.", "create-book")]
    if settings.cloud_mode:
        services.append(AiService("Ollama (on your computer)", UNAVAILABLE,
                                  "Runs only when the app runs on your own computer.", "book-factory"))
    else:
        model = load_ollama_options(session).model
        services.append(AiService("Ollama (on your computer)", ACTIVE if model else NOT_SET_UP,
                                  f"Model: {model}. Test the connection in the Book Factory." if model else
                                  "Optional. Install Ollama and choose a model in the Book Factory.",
                                  "book-factory"))
    from kdp_autopilot.services import openrouter as orr

    prefs = orr.load_prefs(session)
    if not getattr(settings, "openrouter_api_key", None):
        services.append(AiService("OpenRouter", NOT_SET_UP, "Optional. Add OPENROUTER_API_KEY to the app's secrets "
                                  "to use free AI models from the app.", "settings"))
    elif not prefs.enabled:
        services.append(AiService("OpenRouter", OFF, "Key set, turned off. Turn it on in Settings > AI models.",
                                  "settings"))
    else:
        mode = "free models only" if prefs.free_only else ("paid allowed within your budget" if prefs.paid_enabled
                                                           else "paid requests off")
        services.append(AiService("OpenRouter", ACTIVE, f"On, {mode}. Default model: {prefs.default_model}.",
                                  "settings"))
    if settings.external_ai_enabled:
        services.append(AiService("Paid AI services", ACTIVE,
                                  f"Turned on, spending limit ${settings.max_external_api_spend_usd}.", "settings"))
    else:
        services.append(AiService("Paid AI services", OFF, "Off, spending limit $0 (the safe default).",
                                  "settings"))
    return AiStatus(services)


CAPABILITIES = ("Plan a whole book in one prompt", "Write chapters in batches", "Fix flagged sentences",
                "Draft the KDP description and keywords")


# --- notifications ---------------------------------------------------------------------------------------------

def notifications(view: home.Overview, limit: int = 8) -> list[tuple[str, str, str]]:
    """(book title, problem, page) for each problem the tracker found on a book."""
    out = [(c.title, p, c.page_key) for c in view.books for p in c.problems]
    return out[:limit]


def search(view: home.Overview, query: str, limit: int = 8) -> list[home.BookCard]:
    words = query.lower().split()
    if not words:
        return []
    return [c for c in view.books if all(w in c.title.lower() for w in words)][:limit]
