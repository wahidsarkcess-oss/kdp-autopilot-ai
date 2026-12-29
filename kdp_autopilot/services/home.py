"""Read-only data for the Home page: every book with its stage and next step, recent activity, sales.

Nothing here writes to the database. Each book card says where the book
stands and names one next step and the page where it is done, so the owner
always knows what to do next without reading every page.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.analytics import aggregate as agg
from kdp_autopilot.analytics import values as v
from kdp_autopilot.db.models import AuditLog, ColoringBook, ColoringListing, Project
from kdp_autopilot.domain.enums import PUBLICATION_STATUS_LABELS, PublicationStatus
from kdp_autopilot.makers.kinds import FACTS, LESSONS, PAGE_KINDS, TRACING, WYR, get_kind
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import page_look
from kdp_autopilot.services import quick_book as qb
from kdp_autopilot.services import sales as sales_service
from kdp_autopilot.services import workflow as wf

S = PublicationStatus
TEXT, COLORING, PUZZLE, JOURNAL, WHY = "text", "coloring", "puzzle", "journal", "why"
MADE = (COLORING, PUZZLE, JOURNAL, TRACING, *PAGE_KINDS)
DONE, WAIT, ACTIVE = "done", "wait", "active"

# After approval the publishing status, not the writing step, says where a book stands.
_AFTER_APPROVAL = {
    S.OWNER_APPROVED: ("Submit it on KDP yourself, then record that in Publishing Manager.", "publishing-manager",
                       ACTIVE),
    S.SUBMISSION_IN_PROGRESS: ("Finish submitting on KDP, then mark it submitted in Publishing Manager.",
                               "publishing-manager", ACTIVE),
    S.SUBMITTED: ("Wait for KDP's review, then add the ASIN in Publishing Manager.", "publishing-manager", WAIT),
    S.PUBLISHED: ("Live on Amazon. Import KDP reports to follow its sales.", "sales-analytics", DONE),
    S.REJECTED: ("Read KDP's reason and fix the book, then approve it again.", "publishing-manager", WAIT),
    S.ON_HOLD: ("On hold. Resume it in Publishing Manager when you are ready.", "publishing-manager", WAIT),
}

_TEXT_STEPS = {
    qb.STEP_PLAN: ("Planning", "Plan the book: title, reader and chapters.", "create-book"),
    qb.STEP_WRITE: ("Writing", "Write the next chapters.", "create-book"),
    qb.STEP_APPROVE: ("Reviewing", "Read the chapters and approve the text.", "create-book"),
    qb.STEP_FILES: ("Making files", "Make the book files: interior PDF, cover and Kindle file.", "create-book"),
    qb.STEP_DONE: ("Files ready", "Run the final checks and the listing, then approve it.", "create-book"),
}


@dataclass(frozen=True)
class BookCard:
    kind: str  # TEXT or one of MADE
    book_id: str
    title: str
    stage: str  # a few words: "Writing", "Files ready", "Published"…
    detail: str  # one line under the title, e.g. "4 of 10 chapters written"
    next_step: str  # what to do next, as a sentence
    page_key: str  # the page where the next step is done
    progress: float  # 0 to 1
    tone: str  # ACTIVE, WAIT or DONE (the colour of the stage label)
    updated_at: datetime | None
    problems: tuple[str, ...] = ()  # what went wrong or out of date on the way to Amazon (written books)


@dataclass(frozen=True)
class Overview:
    books: list[BookCard]
    in_progress: int
    ready: int  # every check passed, waiting for the owner's approval
    published: int
    coloring: int
    puzzle: int = 0
    journal: int = 0


def _text_card(session: Session, project: Project, files_root: Path | None = None) -> BookCard:
    title = (project.manuscript.title if project.manuscript else None) or project.working_title
    after = _AFTER_APPROVAL.get(project.status)
    if after is not None:
        step, page, tone = after
        return BookCard(TEXT, project.id, title, PUBLICATION_STATUS_LABELS[project.status], "Book", step, page,
                        1.0, tone, project.updated_at)
    try:
        progress = qb.progress(session, project.id)
    except Exception:  # a project made in the Book Factory without a manuscript yet
        return BookCard(TEXT, project.id, title, "Planning", "Book", "Plan the book: title, reader and chapters.",
                        "create-book", 0.0, ACTIVE, project.updated_at)
    stage, step, page = _TEXT_STEPS.get(progress.step, _TEXT_STEPS[qb.STEP_PLAN])
    if progress.step == qb.STEP_WRITE and progress.chapters_total:
        detail = f"{progress.chapters_written} of {progress.chapters_total} chapters written"
    elif progress.words:
        detail = f"{progress.chapters_total} chapters · {progress.words:,} words"
    else:
        detail = "Book"
    if progress.step == qb.STEP_DONE and project.status == S.READY_FOR_APPROVAL:
        stage, step, page = ("Ready for your approval", "Look at the pages in Publishing Manager, then approve it.",
                             "publishing-manager")
    ready = progress.step == qb.STEP_DONE and project.status == S.READY_FOR_APPROVAL
    # The writing steps end at the files; the checks, the listing and the approval are still ahead.
    percent = 0.95 if ready else min(progress.percent, 0.8)
    problems: tuple[str, ...] = ()
    if progress.approved_version_id is not None and files_root is not None:
        flow = wf.book_workflow(session, project.id, files_root)
        problems = tuple(flow.problems)
        nxt = flow.next_stage
        if progress.step == qb.STEP_DONE and nxt is not None and project.status != S.READY_FOR_APPROVAL:
            step = f"Stage {nxt.number} of 16: {nxt.name}." + (f" {nxt.detail.rstrip('.')}." if nxt.detail else "")
            page = nxt.page_key
    return BookCard(TEXT, project.id, title, stage, detail, step, page, percent,
                    DONE if ready else ACTIVE, project.updated_at, problems)


_MADE_WORDS = {
    # kind: (label, one item, many items, stage while making, what to look over)
    COLORING: ("Coloring book", "design", "designs", "Designing", "the designs"),
    PUZZLE: ("Puzzle book", "puzzle", "puzzles", "Making puzzles", "the puzzles"),
    JOURNAL: ("Journal", "page", "pages", "Laying out", "the pages"),
    TRACING: ("Tracing book", "practice page", "practice pages", "Choosing pages", "the pages"),
    WHY: ("Why book", "question", "questions", "Adding pictures", "the pages, their pictures and facts"),
    LESSONS: ("Life lessons book", "lesson", "lessons", "Checking pages", "the pages"),
    FACTS: ("Fun facts book", "fact", "facts", "Adding pictures", "the pages, their pictures and facts"),
    WYR: ("Would you rather book", "question", "questions", "Checking pages", "the pages"),
}


def _coloring_card(session: Session, book: ColoringBook) -> BookCard:
    info = cs.kind_of(book)
    kind = info.key
    label, one, many, making, look = _MADE_WORDS[kind]
    count = len(cs.pages_of(book))
    detail = f"{label} · {count} {one if count == 1 else many}"
    status = cp.status_of(session, book.id)
    after = _AFTER_APPROVAL.get(status)
    if after is not None:
        step, page, tone = after
        return BookCard(kind, book.id, book.title, PUBLICATION_STATUS_LABELS[status], detail, step, page, 1.0,
                        tone, book.updated_at)
    listing = cp.latest_listing(session, book.id)
    if book.built_at is None:
        card = (making, f"Look over {look}, then make the book files.", info.page_key, 0.35, ACTIVE)
    elif listing is None:
        choose = "Journal or planner" if kind == JOURNAL else label
        card = ("Files ready", f"Write its KDP listing: choose {choose} in the Listing Builder.",
                "kdp-listing-builder", 0.65, ACTIVE)
    elif listing_unfinished(session, listing):
        card = ("Finish the listing", "Correct what is still open in the KDP Listing Builder and save it again.",
                "kdp-listing-builder", 0.75, ACTIVE)
    elif page_problems(session, book):
        card = ("Needs fixing", "The page check stopped this book: see what it found in Publishing Manager.",
                "publishing-manager", 0.75, ACTIVE)
    else:
        card = ("Listing ready", "Look at the pages in Publishing Manager, then approve it.", "publishing-manager",
                0.85, DONE)
    stage, step, page, progress, tone = card
    return BookCard(kind, book.id, book.title, stage, detail, step, page, progress, tone, book.updated_at)


def listing_unfinished(session: Session, listing: ColoringListing) -> bool:
    """True when the newest saved listing can't be approved: a check is open, or the book changed after it."""
    return (any(c.blocks_approval for c in cp.listing_checks(listing))
            or bool(cp.outdated_reasons(session, listing)))


def page_problems(session: Session, book: ColoringBook) -> list[str]:
    """What the kept page check of the book's files found (nothing before it has run; Home never runs it)."""
    files = page_look.made_files(Path(), book)
    report = page_look.stored_report(session, book.id, files.interior_sha) if files is not None else None
    return report.problems if report is not None else []


def made_book_card(session: Session, book: ColoringBook) -> BookCard:
    """The Home card of one coloring, puzzle or journal book (its stage, next step and page)."""
    return _coloring_card(session, book)


JOURNEY = ("Pages", "Files", "Listing", "Approve", "Submit on KDP", "Published")


@dataclass(frozen=True)
class Journey:
    steps: tuple[str, ...]
    current: int  # index into steps; len(steps) when every step is done
    done: frozenset[int]


def made_book_journey(session: Session, book: ColoringBook) -> Journey:
    """Where a made book is on its way to Amazon, for the bar at the top of its page.

    Uses the same facts as the Home card: the files, a saved listing, then the publishing status.
    """
    status = cp.status_of(session, book.id)
    after = {S.OWNER_APPROVED: 4, S.SUBMISSION_IN_PROGRESS: 4, S.SUBMITTED: 5, S.PUBLISHED: len(JOURNEY),
             S.REJECTED: 3, S.ON_HOLD: 4}
    if status in after:
        current = after[status]
    elif book.built_at is None:
        current = 1
    elif (listing := cp.latest_listing(session, book.id)) is None or listing_unfinished(session, listing):
        current = 2
    else:
        current = 3
    return Journey(JOURNEY, current, frozenset(range(current)))


def overview(session: Session, files_root: Path | None = None) -> Overview:
    """Every book (written, coloring, puzzle, journal), most recently changed first.

    With ``files_root`` (the data folder), a written book whose files are made also shows its next stage of the
    sixteen on its way to Amazon, and anything that went wrong or out of date.
    """
    cards = [_text_card(session, p, files_root) for p in bf.list_projects(session)]
    cards += [_coloring_card(session, b) for b in cs.list_books(session)]
    oldest = datetime.min
    cards.sort(key=lambda c: (c.updated_at.replace(tzinfo=None) if c.updated_at else oldest), reverse=True)
    published = sum(1 for c in cards if c.stage == PUBLICATION_STATUS_LABELS[S.PUBLISHED])
    ready = sum(1 for c in cards if c.tone == DONE and c.stage != PUBLICATION_STATUS_LABELS[S.PUBLISHED])
    return Overview(cards, in_progress=len(cards) - published - ready, ready=ready, published=published,
                    coloring=sum(1 for c in cards if c.kind == COLORING),
                    puzzle=sum(1 for c in cards if c.kind == PUZZLE),
                    journal=sum(1 for c in cards if c.kind == JOURNAL))


# --- recent activity --------------------------------------------------------------------------

# Sign-ins, settings and background steps are left out: the feed shows work on books.
_HIDDEN_PREFIXES = ("owner_", "generation_started", "generation_cancelled", "backup_", "kdp_spec_", "listing_rules_",
                    "ollama_", "embedding_", "spelling_", "trademark_watchlist", "scoring_weights")

_LABELS = {
    "project_created": "Started a book",
    "book_plan_accepted": "Saved a book plan",
    "outline_accepted": "Accepted an outline",
    "chapter_revision_added": "Wrote or edited a chapter",
    "generation_completed": "Got text from the AI",
    "generation_failed": "An AI request did not work",
    "manuscript_version_saved": "Saved a manuscript version",
    "manuscript_content_approved": "Approved a book's text",
    "production_build_created": "Made book files",
    "cover_design_saved": "Saved a cover design",
    "cover_image_uploaded": "Uploaded a cover picture",
    "originality_review_run": "Ran the originality check",
    "quality_review_run": "Ran the quality checks",
    "listing_saved": "Saved a KDP listing",
    "publication_approved": "Approved a book for KDP",
    "publication_status_changed": "Changed a book's publishing status",
    "publication_asin_recorded": "Recorded a book's ASIN",
    "niche_created": "Added a niche",
    "opportunity_scored": "Scored a niche",
    "bestseller_list_pasted": "Pasted a best-seller list",
    "competitors_imported": "Imported competitors",
    "competitor_added": "Added a competitor",
    "sales_report_imported": "Imported a KDP sales report",
    "expense_added": "Added an expense",
    "royalty_payment_added": "Recorded a royalty payment",
    "coloring.book_created": "Started a coloring book",
    "coloring.files_made": "Made coloring book files",
    "coloring.listing_saved": "Saved a coloring book listing",
    "coloring.cover_changed": "Changed a coloring book cover",
    "coloring.all_redrawn": "Redrew a coloring book",
    "coloring.design_redrawn": "Redrew a coloring page",
    "coloring.book_deleted": "Deleted a coloring book",
    "puzzle.book_created": "Started a puzzle book",
    "puzzle.files_made": "Made puzzle book files",
    "puzzle.listing_saved": "Saved a puzzle book listing",
    "puzzle.cover_changed": "Changed a puzzle book cover",
    "puzzle.all_redrawn": "Made new puzzles for a book",
    "puzzle.design_redrawn": "Made a new puzzle",
    "puzzle.print_size_changed": "Changed a puzzle book's print size",
    "puzzle.word_lists_changed": "Changed a puzzle book's word lists",
    "puzzle.book_deleted": "Deleted a puzzle book",
    "journal.book_created": "Started a journal",
    "journal.files_made": "Made journal files",
    "journal.listing_saved": "Saved a journal listing",
    "journal.cover_changed": "Changed a journal cover",
    "journal.book_deleted": "Deleted a journal",
    "tracing.book_created": "Started a tracing book",
    "tracing.files_made": "Made tracing book files",
    "tracing.listing_saved": "Saved a tracing book listing",
    "tracing.cover_changed": "Changed a tracing book cover",
    "tracing.parts_changed": "Changed what is in a tracing book",
    "tracing.book_deleted": "Deleted a tracing book",
}
_KIND_WORDS = {"coloring.": "coloring book ", "puzzle.": "puzzle book ", "journal.": "journal ",
               "tracing.": "tracing book "}
for _kind in PAGE_KINDS:
    _name = get_kind(_kind).name
    _LABELS |= {f"{_kind}.book_created": f"Started a {_name}", f"{_kind}.files_made": f"Made {_name} files",
                f"{_kind}.listing_saved": f"Saved a {_name} listing", f"{_kind}.book_deleted": f"Deleted a {_name}",
                f"{_kind}.pages_added": f"Added pages to a {_name}",
                f"{_kind}.page_changed": f"Changed a page of a {_name}",
                f"{_kind}.picture_added": f"Added a picture to a {_name}",
                f"{_kind}.facts_checked": f"Checked a page of a {_name}"}
    _KIND_WORDS[f"{_kind}."] = f"{_name} "


@dataclass(frozen=True)
class Activity:
    when: datetime
    text: str


def activity_label(action: str) -> str:
    if action in _LABELS:
        return _LABELS[action]
    words = action
    for prefix, said in _KIND_WORDS.items():
        if words.startswith(prefix):
            words = said + words[len(prefix):]
    words = words.replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def recent_activity(session: Session, limit: int = 6) -> list[Activity]:
    rows = session.scalars(select(AuditLog).order_by(AuditLog.occurred_at.desc(), AuditLog.id.desc()).limit(200))
    out: list[Activity] = []
    for row in rows:
        if row.action.startswith(_HIDDEN_PREFIXES):
            continue
        out.append(Activity(row.occurred_at, activity_label(row.action)))
        if len(out) >= limit:
            break
    return out


# --- sales -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class SalesSummary:
    currency: str
    royalty_micros: int | None  # estimated royalties, all time, in ``currency``; None when unknown
    units: int | None  # net units sold, all currencies
    latest_month: str | None  # e.g. "Nov 2026"
    latest_royalty_micros: int | None

    def money(self, micros: int | None) -> str:
        return "unknown" if micros is None else v.format_money(int(micros), self.currency)


def sales_summary(session: Session) -> SalesSummary | None:
    """All-time estimated royalties and units from imported KDP reports, or None before the first import."""
    frame = sales_service.sales_frame(session)
    if frame.empty:
        return None
    rates = sales_service.rates_lookup(session)
    months, _ = agg.monthly(frame, rates)
    currency = v.PRIMARY_CURRENCY
    mine = months[months["currency"] == currency] if not months.empty else months
    known = [int(x) for x in mine["estimated_royalty_micros"] if not agg.is_missing(x)] if not mine.empty else []
    units_known = [int(x) for x in months["net_units"] if not agg.is_missing(x)] if not months.empty else []
    latest_label, latest_money = None, None
    if not mine.empty:
        last = mine.sort_values("month").iloc[-1]
        latest_label = last["month"].strftime("%b %Y")
        latest_money = None if agg.is_missing(last["estimated_royalty_micros"]) else int(last["estimated_royalty_micros"])
    return SalesSummary(currency, sum(known) if known else None, sum(units_known) if units_known else None,
                        latest_label, latest_money)
