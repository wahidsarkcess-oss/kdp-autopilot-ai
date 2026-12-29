"""Looking at the printed pages before approval (v0.24).

Two things stand between finished files and an approval:

* the **page check** (``quality.page_check``) of the interior PDF. Its result is kept with the book and tied to the
  hash of the file it read and to the check's version, so it runs once for each file and again when a rule changes;
* the **owner's own look** at every page and the cover. What was looked at is kept too, page by page, so a long book
  can be looked through in several sittings on a phone. New files start the look again.

Both are rows in the settings table, one of each for a book. They never change what an approval covers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import ColoringBook, ListingVersion, ProductionBuild, UserSetting
from kdp_autopilot.domain.enums import AssetKind
from kdp_autopilot.production.fonts import FIRA, FontFamily, get_family
from kdp_autopilot.quality import page_check as pc
from kdp_autopilot.quality.page_check import PageReport
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
PROBLEM = "Page check, "  # every line this check adds to a book's open items starts so
_REPORT, _LOOK = "page_check:", "page_look:"


@dataclass(frozen=True)
class PrintFiles:
    """The two PDFs that would be uploaded for one book, and what their pages were made from."""

    book_id: str
    interior: Path
    interior_sha: str
    cover: Path
    cover_sha: str
    titles: tuple[str | None, ...]
    source: str = ""  # the text of the book, only to name a character the font lacks
    font: Path | None = None
    cover_words: str = ""
    cover_font: Path | None = None
    authors: tuple[str | None, ...] = ()  # every name printed as the author or copyright holder


@dataclass(frozen=True)
class Look:
    """How far the owner has looked through these files."""

    page_count: int
    pages: frozenset[int] = field(default_factory=frozenset)
    cover: bool = False

    @property
    def left(self) -> list[int]:
        return [n for n in range(1, self.page_count + 1) if n not in self.pages]

    @property
    def done(self) -> bool:
        return self.page_count > 0 and self.cover and not self.left


# --- the files of a book -------------------------------------------------------------------------

def _family(key: str | None) -> FontFamily | None:
    try:
        return get_family(key or "")
    except ValueError:  # a font of another computer: only the names of missing characters are lost
        return None


def written_files(session: Session, files_root: Path, build: ProductionBuild) -> PrintFiles | None:
    """The PDFs of a written book's build (None when the build has no interior or cover PDF)."""
    from kdp_autopilot.db.models import CoverDesign, ManuscriptVersion
    from kdp_autopilot.services import manuscripts as ms
    from kdp_autopilot.services import production as prod

    files = prod.build_files(build)
    interior, cover = files.get(AssetKind.INTERIOR_PDF), files.get(AssetKind.COVER_PDF)
    if interior is None or cover is None:
        return None
    version = session.get(ManuscriptVersion, build.manuscript_version_id)
    design = prod.design_model(session.get(CoverDesign, build.cover_design_id))
    family = _family(prod.build_layout(build).get("font"))
    return PrintFiles(
        build.project_id, prod.asset_path(files_root, interior), interior.sha256, prod.asset_path(files_root, cover),
        cover.sha256, (version.title, version.subtitle),
        source="\n".join([version.title, version.subtitle or "",
                          *(rev.content for _, rev in ms.version_chapters(session, version) if rev is not None)]),
        font=family.regular if family else None, cover_words=_cover_words(design),
        cover_font=FIRA.regular if design.art else family.regular if family else None,
        authors=(design.author, json.loads(build.settings_json).get("copyright_holder")))


def made_files(files_root: Path, book: ColoringBook) -> PrintFiles | None:
    """The PDFs of a coloring book, puzzle book, journal or page book (None before its files are made)."""
    from kdp_autopilot.services import coloring as cs

    build = cs.last_build(book)
    if book.built_at is None or not build:
        return None
    interior, cover = build["files"]["interior"], build["files"]["cover"]
    design = cs.cover_design(book)
    font = _made_font(book)
    return PrintFiles(book.id, Path(files_root) / interior["rel_path"], interior["sha256"],
                      Path(files_root) / cover["rel_path"], cover["sha256"], (book.title, book.subtitle),
                      source=f"{book.title}\n{book.subtitle or ''}\n{book.author}\n{book.pages_json}\n"
                             f"{book.options_json or ''}",
                      font=font, cover_words=_cover_words(design), cover_font=font,
                      authors=(book.author,))


def _made_font(book: ColoringBook) -> Path | None:
    from kdp_autopilot.makers.kinds import TRACING
    from kdp_autopilot.services import coloring as cs

    if cs.is_designed(book):
        from kdp_autopilot.makers.designed.sheet import LORA

        return LORA.regular
    if book.kind == TRACING:
        family = _family(cs.FONT_KEY)
        return family.regular if family else None
    from kdp_autopilot.services import book_covers

    return book_covers.family_of(book).regular


def _cover_words(design) -> str:
    return "\n".join(w for w in (design.title, design.subtitle, design.author, design.back_text) if w)


# --- the kept rows -------------------------------------------------------------------------------

def _row(session: Session, key: str) -> UserSetting | None:
    return session.scalar(select(UserSetting).where(UserSetting.key == key))


def _load(session: Session, key: str) -> dict:
    row = _row(session, key)
    if row is None:
        return {}
    try:
        data = json.loads(row.value)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _save(session: Session, key: str, data: dict) -> None:
    value = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    row = _row(session, key)
    if row is None:
        session.add(UserSetting(key=key, value=value))
    elif row.value != value:
        row.value = value
    session.flush()


# --- the check -----------------------------------------------------------------------------------

def stored_report(session: Session, book_id: str, interior_sha: str | None) -> PageReport | None:
    """The kept result for this exact file and this version of the check (None when it must run)."""
    data = _load(session, _REPORT + book_id)
    if not interior_sha or data.get("interior") != interior_sha:
        return None
    try:
        report = PageReport.from_dict(data["report"])
    except (KeyError, TypeError, ValueError):
        return None
    return report if report.version == pc.VERSION else None


def report_for(session: Session, files: PrintFiles) -> PageReport:
    """The page check of these files: the kept result, or a new one, which is then kept."""
    kept = stored_report(session, files.book_id, files.interior_sha)
    if kept is not None and _load(session, _REPORT + files.book_id).get("cover") == files.cover_sha:
        return kept
    report = pc.check_interior(files.interior, *files.titles, source=files.source, font_path=files.font)
    more = pc.check_names(files.titles[0] or "", files.titles[1], files.authors)
    if files.cover_font is not None and (cover := pc.check_cover_words(files.cover_words, files.cover_font)):
        more.append(cover)
    if more:
        report = PageReport(report.page_count, (*more, *report.findings), report.version)
    _save(session, _REPORT + files.book_id, {"interior": files.interior_sha, "cover": files.cover_sha,
                                             "report": report.to_dict()})
    return report


def check_written(session: Session, files_root: Path, build: ProductionBuild) -> PageReport | None:
    files = written_files(session, files_root, build)
    return report_for(session, files) if files is not None else None


def written_problems(session: Session, build: ProductionBuild | None) -> list[str]:
    """What the kept check of a written book's newest build stops (nothing when it has not run yet)."""
    from kdp_autopilot.services import production as prod

    if build is None:
        return []
    interior = prod.build_files(build).get(AssetKind.INTERIOR_PDF)
    report = stored_report(session, build.project_id, interior.sha256 if interior else None)
    if report is None:
        return []
    if not _sells_paperback(session, build.manuscript_version_id):
        # A Kindle shows the text in its own fonts, so a character the print font lacks doesn't matter there.
        return [f.problem for f in report.findings if f.key != pc.BOXES]
    return report.problems


def _sells_paperback(session: Session, version_id: int) -> bool:
    row = session.scalar(select(ListingVersion).where(ListingVersion.manuscript_version_id == version_id)
                         .order_by(ListingVersion.listing_no.desc()).limit(1))
    return True if row is None else bool(json.loads(row.data_json).get("sell_paperback", True))


# --- the owner's look ----------------------------------------------------------------------------

def look_at(session: Session, files: PrintFiles, page_count: int) -> Look:
    data = _load(session, _LOOK + files.book_id)
    pages = data.get("pages", []) if data.get("interior") == files.interior_sha else []
    return Look(page_count, frozenset(n for n in pages if isinstance(n, int) and 1 <= n <= page_count),
                data.get("cover") == files.cover_sha)


def mark_looked(session: Session, files: PrintFiles, page_count: int, token: str | None, *,
                pages: tuple[int, ...] | list[int] = (), cover: bool = False) -> Look:
    """The owner says they looked at these pages (and the cover)."""
    auth.require_owner(session, token)
    before = look_at(session, files, page_count)
    now = Look(page_count, before.pages | {n for n in pages if 1 <= n <= page_count}, before.cover or cover)
    _save(session, _LOOK + files.book_id, {"interior": files.interior_sha, "pages": sorted(now.pages),
                                           "cover": files.cover_sha if now.cover else None})
    if now.done and not before.done:
        record_audit(session, "printed_pages_looked_through", actor=OWNER, entity_type="book",
                     entity_id=files.book_id, details={"pages": page_count, "interior": files.interior_sha,
                                                       "cover": files.cover_sha})
    return now


def start_again(session: Session, book_id: str, token: str | None) -> None:
    """Look through the same files once more from the first page."""
    auth.require_owner(session, token)
    _save(session, _LOOK + book_id, {})


def not_looked(look: Look) -> str | None:
    """Why the book can't be approved yet, for the owner (None when everything was looked at)."""
    if look.done:
        return None
    left = len(look.left)
    what = [f"{left} of {look.page_count} printed pages"] if left else []
    if not look.cover:
        what.append("the cover")
    return f"Look at every printed page before you approve: {' and '.join(what)} left."
