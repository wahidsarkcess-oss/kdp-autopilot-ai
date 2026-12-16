"""Coloring book maker: pattern coloring books drawn by the app itself.

The owner picks pattern styles, a detail level, how many designs, the trim size
and the paper, and types the title and author. Each design page is stored as a
(style, seed) pair; the pattern engine redraws it identically from those two
values, so "New design" on one page just picks a new seed.

"Make the book files" writes, into ``<data_dir>/coloring/<book id>/``:

* the print interior PDF (one design per right-hand page, blank backs),
* the full paperback cover PDF (back, spine and front, with bleed),
* the front cover PNG (for the listing and the owner's own use).

Each file's SHA-256 is recorded so a later download can tell when a file on
disk was changed or lost. The app never uploads anything to KDP; the owner
publishes the files themselves.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import random
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.coloring.book import (
    BAND_COLORS,
    MAX_DESIGNS,
    PALETTES,
    ColoringContent,
    FileCheck,
    PageDesign,
    check_files,
    colored_art,
    design_size,
    page_count_for,
    render_interior,
)
from kdp_autopilot.coloring.patterns import ENGINE_VERSION, LEVELS, STYLE_KEYS, STYLES, draw_design, new_seed
from kdp_autopilot.coloring.scene import render_image
from kdp_autopilot.db.models import ColoringBook
from kdp_autopilot.domain.enums import CheckStatus, CoverTemplate, PaperType
from kdp_autopilot.production.cover import CoverDesign, front_cover_files, preview_png, render_full_cover
from kdp_autopilot.production.fonts import get_family
from kdp_autopilot.production.kdp_specs import KdpSpec, TrimSize, cover_geometry
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.production import load_spec

OWNER = "owner"
FILES_DIR = "coloring"
DEFAULT_DESIGNS = 30
DEFAULT_LEVEL = "medium"
FONT_KEY = "vera"
# Trim sizes that suit coloring books, largest first. Only those in the KDP size data are offered.
COLORING_TRIMS = ("8.5x11", "8x10", "8.5x8.5", "8.25x8.25", "6x9")
# Coloring books are black ink on white paper. Cream paper is offered too; color paper would only cost more.
COLORING_PAPERS = (PaperType.BW_WHITE, PaperType.BW_CREAM)
FILE_KINDS = {
    "interior": ("interior.pdf", "application/pdf", "Print interior (PDF)"),
    "cover": ("cover.pdf", "application/pdf", "Full paperback cover (PDF)"),
    "front": ("front-cover.png", "image/png", "Front cover picture (PNG)"),
}
STYLE_LABELS = {s.key: s.label for s in STYLES}
LEVEL_LABELS = {lv.key: lv.label for lv in LEVELS}


class ColoringError(ValueError):
    """A request was refused (shown to the owner as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------------- choices

def offered_trims(spec: KdpSpec) -> list[TrimSize]:
    keys = {t.key: t for t in spec.trim_sizes}
    return [keys[k] for k in COLORING_TRIMS if k in keys]


def _check_choices(spec: KdpSpec, *, styles, level, trim_key, paper) -> tuple[str, ...]:
    styles = tuple(dict.fromkeys(s for s in styles if s))
    if not styles:
        raise ColoringError("Pick at least one pattern style.")
    unknown = [s for s in styles if s not in STYLE_KEYS]
    if unknown:
        raise ColoringError("Unknown pattern style: " + ", ".join(unknown))
    if level not in LEVEL_LABELS:
        raise ColoringError(f"Unknown detail level '{level}'.")
    if trim_key not in {t.key for t in offered_trims(spec)}:
        raise ColoringError(f"Trim size '{trim_key}' is not offered for coloring books.")
    if paper not in COLORING_PAPERS:
        raise ColoringError("Coloring books use black-and-white paper (white or cream).")
    return styles


def _clean(text: str | None, limit: int, what: str, required: bool) -> str | None:
    value = " ".join((text or "").split())
    if required and not value:
        raise ColoringError(f"The {what} is required.")
    if len(value) > limit:
        raise ColoringError(f"The {what} can be up to {limit} characters.")
    return value or None


def _check_count(count: int) -> int:
    try:
        count = int(count)
    except (TypeError, ValueError):
        raise ColoringError("The number of designs must be a whole number.") from None
    if not 1 <= count <= MAX_DESIGNS:
        raise ColoringError(f"A book can have 1 to {MAX_DESIGNS} designs.")
    return count


# --------------------------------------------------------------------------------- pages

def styles_of(book: ColoringBook) -> tuple[str, ...]:
    return tuple(json.loads(book.styles_json))


def pages_of(book: ColoringBook) -> list[PageDesign]:
    return [PageDesign(p["style"], int(p["seed"])) for p in json.loads(book.pages_json)]


def _set_pages(book: ColoringBook, pages: list[PageDesign]) -> None:
    book.pages_json = json.dumps([{"style": p.style, "seed": p.seed} for p in pages])


def _style_cycle(styles: tuple[str, ...], count: int, rng: random.Random, start: int = 0) -> list[str]:
    # Styles take turns so a mixed book never runs several pages of one style in a row.
    order = list(styles)
    rng.shuffle(order)
    return [order[(start + i) % len(order)] for i in range(count)]


def _fresh_pages(styles: tuple[str, ...], count: int, rng: random.Random, start: int = 0) -> list[PageDesign]:
    return [PageDesign(style, new_seed(rng)) for style in _style_cycle(styles, count, rng, start)]


# --------------------------------------------------------------------------------- books

def create_book(session: Session, *, title: str, author: str, subtitle: str | None = None,
                styles=("mandala",), level: str = DEFAULT_LEVEL, designs: int = DEFAULT_DESIGNS,
                trim_key: str = "8.5x11", paper: PaperType = PaperType.BW_WHITE, actor: str = OWNER,
                rng: random.Random | None = None) -> ColoringBook:
    spec = load_spec(session)
    styles = _check_choices(spec, styles=styles, level=level, trim_key=trim_key, paper=paper)
    count = _check_count(designs)
    rng = rng or random.SystemRandom()
    book = ColoringBook(
        title=_clean(title, 200, "title", True), subtitle=_clean(subtitle, 250, "subtitle", False),
        author=_clean(author, 120, "author name", True), level=level, trim_key=trim_key, paper=paper,
        styles_json=json.dumps(list(styles)), pages_json="[]", engine_version=ENGINE_VERSION,
        cover_style=styles[0] if styles[0] != "quilt" else "mandala", cover_seed=new_seed(rng),
        cover_palette="bright",
    )
    _set_pages(book, _fresh_pages(styles, count, rng))
    session.add(book)
    session.flush()
    record_audit(session, "coloring.book_created", actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"designs": count, "styles": list(styles), "level": level, "trim": trim_key})
    return book


def list_books(session: Session) -> list[ColoringBook]:
    return list(session.scalars(select(ColoringBook).order_by(ColoringBook.updated_at.desc())))


def get_book(session: Session, book_id: str) -> ColoringBook:
    book = session.get(ColoringBook, book_id)
    if book is None:
        raise ColoringError("That coloring book was not found.")
    return book


def _changed(book: ColoringBook) -> None:
    # Any change to what the files would show means the last files no longer match.
    book.built_at = None


def update_details(session: Session, book: ColoringBook, *, title: str, author: str, subtitle: str | None,
                   level: str, trim_key: str, paper: PaperType, back_text: str | None = None,
                   actor: str = OWNER) -> ColoringBook:
    spec = load_spec(session)
    _check_choices(spec, styles=styles_of(book), level=level, trim_key=trim_key, paper=paper)
    values = dict(title=_clean(title, 200, "title", True), subtitle=_clean(subtitle, 250, "subtitle", False),
                  author=_clean(author, 120, "author name", True), level=level, trim_key=trim_key, paper=paper,
                  back_text=_clean(back_text, 1500, "back cover text", False))
    if any(getattr(book, k) != v for k, v in values.items()):
        for key, value in values.items():
            setattr(book, key, value)
        _changed(book)
        record_audit(session, "coloring.details_changed", actor=actor, entity_type="coloring_book",
                     entity_id=book.id, details={"level": level, "trim": trim_key, "paper": paper.value})
    return book


def set_styles(session: Session, book: ColoringBook, styles, *, actor: str = OWNER,
               rng: random.Random | None = None) -> ColoringBook:
    """Change the pattern styles. Every page gets a new design in the new mix of styles."""
    spec = load_spec(session)
    styles = _check_choices(spec, styles=styles, level=book.level, trim_key=book.trim_key, paper=book.paper)
    if styles == styles_of(book):
        return book
    rng = rng or random.SystemRandom()
    book.styles_json = json.dumps(list(styles))
    _set_pages(book, _fresh_pages(styles, len(pages_of(book)), rng))
    _changed(book)
    record_audit(session, "coloring.styles_changed", actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"styles": list(styles)})
    return book


def set_design_count(session: Session, book: ColoringBook, designs: int, *, actor: str = OWNER,
                     rng: random.Random | None = None) -> ColoringBook:
    """Add new designs at the end, or drop designs from the end."""
    count = _check_count(designs)
    pages = pages_of(book)
    if count == len(pages):
        return book
    rng = rng or random.SystemRandom()
    if count < len(pages):
        pages = pages[:count]
    else:
        pages += _fresh_pages(styles_of(book), count - len(pages), rng, start=len(pages))
    _set_pages(book, pages)
    _changed(book)
    record_audit(session, "coloring.design_count_changed", actor=actor, entity_type="coloring_book",
                 entity_id=book.id, details={"designs": count})
    return book


def redraw_page(session: Session, book: ColoringBook, index: int, *, style: str | None = None,
                actor: str = OWNER, rng: random.Random | None = None) -> PageDesign:
    """Give one page a new design (optionally in another style)."""
    pages = pages_of(book)
    if not 0 <= index < len(pages):
        raise ColoringError("That design number does not exist.")
    style = style or pages[index].style
    if style not in STYLE_KEYS:
        raise ColoringError(f"Unknown pattern style '{style}'.")
    rng = rng or random.SystemRandom()
    seed = new_seed(rng)
    while seed == pages[index].seed:
        seed = new_seed(rng)
    pages[index] = PageDesign(style, seed)
    _set_pages(book, pages)
    _changed(book)
    record_audit(session, "coloring.design_redrawn", actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"design": index + 1, "style": style})
    return pages[index]


def redraw_all(session: Session, book: ColoringBook, *, actor: str = OWNER,
               rng: random.Random | None = None) -> ColoringBook:
    rng = rng or random.SystemRandom()
    _set_pages(book, _fresh_pages(styles_of(book), len(pages_of(book)), rng))
    _changed(book)
    record_audit(session, "coloring.all_redrawn", actor=actor, entity_type="coloring_book", entity_id=book.id)
    return book


def set_cover(session: Session, book: ColoringBook, *, style: str | None = None, palette: str | None = None,
              new_design: bool = False, actor: str = OWNER, rng: random.Random | None = None) -> ColoringBook:
    style = style or book.cover_style
    palette = palette or book.cover_palette
    if style not in STYLE_KEYS:
        raise ColoringError(f"Unknown pattern style '{style}'.")
    if palette not in PALETTES:
        raise ColoringError(f"Unknown color set '{palette}'.")
    seed = book.cover_seed
    if new_design:
        rng = rng or random.SystemRandom()
        seed = new_seed(rng)
    if (style, palette, seed) != (book.cover_style, book.cover_palette, book.cover_seed):
        book.cover_style, book.cover_palette, book.cover_seed = style, palette, seed
        _changed(book)
        record_audit(session, "coloring.cover_changed", actor=actor, entity_type="coloring_book",
                     entity_id=book.id, details={"style": style, "palette": palette})
    return book


def delete_book(session: Session, book: ColoringBook, files_root: Path, *, actor: str = OWNER) -> None:
    """Delete a book with its files and its unapproved KDP listings. A book approved for KDP is kept."""
    from kdp_autopilot.services import coloring_publishing as cp  # imported here: it builds on this module

    problem = cp.deletion_problem(session, book.id)
    if problem:
        raise ColoringError(problem)
    cp.delete_records(session, book.id, files_root)
    folder = _book_dir(files_root, book.id)
    record_audit(session, "coloring.book_deleted", actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"title": book.title})
    session.delete(book)
    session.flush()
    if folder.exists():
        shutil.rmtree(folder)


# --------------------------------------------------------------------------------- previews

def design_preview_png(style: str, seed: int, level: str, width_pt: float, height_pt: float,
                       width_px: int = 300) -> bytes:
    """A small picture of one design, for the screen."""
    from kdp_autopilot.coloring.patterns import get_level

    scene = draw_design(style, seed, level, width_pt, height_pt)
    # At least about one screen pixel wide, so fine lines stay visible in a small preview.
    line = max(get_level(level).line_width, width_pt / width_px)
    image = render_image(scene, width_px, line)
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def page_size_pt(spec: KdpSpec, book: ColoringBook) -> tuple[float, float]:
    return design_size(spec, spec.trim(book.trim_key))


def default_back_text(book: ColoringBook) -> str:
    count = len(pages_of(book))
    styles = [STYLE_LABELS[s].split(" - ")[0].lower() for s in styles_of(book)]
    kinds = styles[0] if len(styles) == 1 else ", ".join(styles[:-1]) + " and " + styles[-1]
    level = {"easy": "Big shapes and bold lines make it a good first coloring book.",
             "medium": "A relaxing amount of detail for teens and adults.",
             "detailed": "Fine lines and small shapes for patient, relaxing coloring."}[book.level]
    return (f"{count} original designs to color: {kinds}. Every design is printed on its own page with a blank "
            f"back, so markers and pens won't spoil the next picture. {level}")


def cover_design(book: ColoringBook) -> CoverDesign:
    band = BAND_COLORS[book.cover_palette]
    return CoverDesign(title=book.title, subtitle=book.subtitle, author=book.author,
                       back_text=book.back_text or default_back_text(book), template=CoverTemplate.TOP_BAND,
                       background_color=band, text_color="#ffffff", accent_color=band, font_key=FONT_KEY)


def cover_preview_png(spec: KdpSpec, book: ColoringBook, width_px: int = 360) -> bytes:
    trim = spec.trim(book.trim_key)
    art = colored_art(book.cover_style, book.cover_seed, book.level, trim.width_in, trim.height_in,
                      150, book.cover_palette, max_pixels=width_px * 2)
    return preview_png(cover_design(book), get_family(FONT_KEY), spec, trim.width_in, trim.height_in,
                       background=art, width_px=width_px)


# --------------------------------------------------------------------------------- build

@dataclass
class BuildSummary:
    page_count: int
    padded_pages: int
    checks: list[FileCheck]
    notes: list[str]
    files: dict[str, dict]

    @property
    def passed(self) -> bool:
        return all(c.status != CheckStatus.FAIL for c in self.checks)


def _book_dir(files_root: Path, book_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f-]{36}", book_id or ""):
        raise ColoringError("Bad book id.")
    return Path(files_root) / FILES_DIR / book_id


def file_slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50].strip("-")
    return slug or "coloring-book"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_files(session: Session, book: ColoringBook, files_root: Path, *, actor: str = OWNER) -> BuildSummary:
    """Write the interior PDF, full cover PDF and front cover PNG, check them and record them."""
    spec = load_spec(session)
    _check_choices(spec, styles=styles_of(book), level=book.level, trim_key=book.trim_key, paper=book.paper)
    trim = spec.trim(book.trim_key)
    family = get_family(FONT_KEY)
    pages = pages_of(book)
    content = ColoringContent(title=book.title, subtitle=book.subtitle, author=book.author, level=book.level,
                              pages=tuple(pages), copyright_holder=book.author, year=_now().year)
    folder = _book_dir(files_root, book.id)
    folder.parent.mkdir(parents=True, exist_ok=True)
    slug = file_slug(book.title)
    names = {kind: f"{slug}-{suffix}" for kind, (suffix, _, _) in FILE_KINDS.items()}

    work = Path(tempfile.mkdtemp(dir=folder.parent, prefix=".build-"))
    try:
        interior = render_interior(work / names["interior"], content, spec, trim=trim, paper=book.paper,
                                   family=family)
        geometry = cover_geometry(spec, trim, interior.page_count, book.paper)
        art = colored_art(book.cover_style, book.cover_seed, book.level, trim.width_in + spec.bleed_in,
                          trim.height_in + 2 * spec.bleed_in, spec.min_image_dpi, book.cover_palette)
        design = cover_design(book)
        cover = render_full_cover(work / names["cover"], design, family, spec, geometry, art)
        front = front_cover_files(design, family, spec, trim.width_in, trim.height_in, art)
        (work / names["front"]).write_bytes(front.png)
        checks = check_files(spec, trim, book.paper, interior, work / names["cover"], work / names["front"])

        # Swap the new files in only once they are all written.
        old = folder.with_name(f".old-{book.id}")
        if old.exists():
            shutil.rmtree(old)
        if folder.exists():
            os.replace(folder, old)
        os.replace(work, folder)
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
    finally:
        if work.exists():
            shutil.rmtree(work, ignore_errors=True)

    files = {}
    for kind, name in names.items():
        path = folder / name
        files[kind] = {"name": name, "rel_path": f"{FILES_DIR}/{book.id}/{name}", "sha256": _sha256(path),
                       "size": path.stat().st_size}
    notes = list(interior.notes) + list(cover.notes)
    if interior.padded_pages:
        notes.append(f"{interior.padded_pages} blank page(s) were added at the end to reach the paper's minimum "
                     f"of {spec.paper[book.paper].min_pages} pages.")
    summary = BuildSummary(page_count=interior.page_count, padded_pages=interior.padded_pages, checks=checks,
                           notes=notes, files=files)
    book.build_json = json.dumps({
        "page_count": summary.page_count, "padded_pages": summary.padded_pages, "designs": len(pages),
        "engine_version": ENGINE_VERSION, "trim": book.trim_key, "paper": book.paper.value,
        "spine_in": round(geometry.spine, 4), "checks": [c.to_dict() for c in checks], "notes": notes,
        "files": files,
    })
    book.engine_version = ENGINE_VERSION
    book.built_at = _now()
    record_audit(session, "coloring.files_made", actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"pages": summary.page_count, "designs": len(pages), "passed": summary.passed,
                          "files": {k: v["sha256"] for k, v in files.items()}})
    return summary


def last_build(book: ColoringBook) -> dict | None:
    return json.loads(book.build_json) if book.build_json else None


def read_file(files_root: Path, book: ColoringBook, kind: str) -> tuple[str, bytes, str]:
    """(file name, bytes, media type) of a made file, after checking it is the file that was made."""
    build = last_build(book)
    if kind not in FILE_KINDS or not build or kind not in build["files"]:
        raise ColoringError("That file has not been made yet.")
    entry = build["files"][kind]
    folder = _book_dir(files_root, book.id).resolve()
    path = (Path(files_root) / entry["rel_path"]).resolve()
    if folder not in path.parents:
        raise ColoringError("That file is outside the book's folder.")
    if not path.is_file():
        raise ColoringError(f"{entry['name']} is missing from the data folder. Make the files again.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ColoringError(f"{entry['name']} was changed after it was made. Make the files again.")
    return entry["name"], data, FILE_KINDS[kind][1]


def page_count_preview(session: Session, book: ColoringBook) -> tuple[int, int]:
    """(total pages, blank pages added) the interior will have."""
    return page_count_for(load_spec(session), len(pages_of(book)), book.paper)
