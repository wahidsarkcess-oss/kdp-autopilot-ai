"""Page books: Why questions, life lessons, fun facts and Would you rather (plan, pages, pictures, checks).

A page book is stored like the app's other made books (a ``ColoringBook`` row whose kind is one of
``PAGE_KINDS``), so the KDP Listing Builder, Publishing Manager, My books and Home handle it like a coloring book.
Its pages carry their words, the picture idea, the facts the owner checks and the uploaded picture; the format
(``kdp_autopilot.makers.why_book.FORMATS``) says what each page holds and whether a picture is required.

Pictures are kept as JPEGs named after their SHA-256 in ``<data>/pictures/<book id>/``: outside the folder the
book files are made in, which each build replaces. The app never makes, fetches or uploads pictures itself; the
owner makes them with a picture tool they may use and uploads them here. A book can also have a cover picture of
its own, shown big on the front cover (and on the title page when no page has a picture).
"""

from __future__ import annotations

import hashlib
import io
import json
import random
import shutil
from dataclasses import replace
from pathlib import Path

from PIL import Image
from sqlalchemy.orm import Session

from kdp_autopilot.coloring.book import PALETTES, FileCheck, colored_art, margins_for
from kdp_autopilot.coloring.patterns import new_seed
from kdp_autopilot.db.models import ColoringBook, Competitor
from kdp_autopilot.domain.enums import CheckStatus, PaperType
from kdp_autopilot.factory.guards import check_text, check_titles, find_boilerplate, find_placeholders
from kdp_autopilot.factory.parsing import ParseError
from kdp_autopilot.files import UploadError
from kdp_autopilot.makers import why_book as wb
from kdp_autopilot.makers.kinds import PAGE_KINDS, WHY, get_kind
from kdp_autopilot.production.cover import preview_png
from kdp_autopilot.production.images import check_image_upload
from kdp_autopilot.production.kdp_specs import KdpSpec
from kdp_autopilot.quality.text import normalize
from kdp_autopilot.makers.covers.fronts import BIG_PRINT
from kdp_autopilot.services import book_covers as bc
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.production import load_spec

OWNER = "owner"
PICTURES_DIR = "pictures"
DEFAULT_PALETTE = "bright"
JPEG_QUALITY = 92


class WhyError(cs.ColoringError):
    """A request was refused (shown to the owner as is)."""


# --------------------------------------------------------------------------------- pages and options

def fmt_of(book: ColoringBook) -> wb.Format:
    return wb.get_format(book.kind)


def get(session: Session, book_id: str) -> ColoringBook:
    """A page book of any format."""
    book = session.get(ColoringBook, book_id)
    if book is None or book.kind not in PAGE_KINDS:
        raise WhyError("That book was not found.")
    return book


def list_books(session: Session) -> list[ColoringBook]:
    return [b for b in cs.list_books(session) if b.kind in PAGE_KINDS]


def pages(book: ColoringBook) -> list[wb.WhyPage]:
    return [wb.page_from_dict(p) for p in json.loads(book.pages_json or "[]")]


def _save(book: ColoringBook, new_pages: list[wb.WhyPage]) -> None:
    style = get_kind(book.kind).default_styles[0]
    book.pages_json = json.dumps([wb.page_to_dict(p, style) for p in new_pages])
    cs._changed(book)


def options(book: ColoringBook) -> dict:
    data = json.loads(book.options_json) if book.options_json else {}
    return {"subject": str(data.get("subject") or ""), "picture_style": str(data.get("picture_style") or "")
            or wb.DEFAULT_STYLE, "cover_picture": data.get("cover_picture") or None}


def _set_options(book: ColoringBook, **values) -> None:
    data = options(book)
    data.update(values)
    book.options_json = json.dumps(data)


def ages(book: ColoringBook) -> wb.Ages:
    return wb.get_ages(book.level)


def grey(book: ColoringBook) -> bool:
    """Black-and-white paper: the pages print in shades of grey."""
    return book.paper in wb.GRAY_PAPERS


def palette_for(book: ColoringBook) -> str:
    return wb.MONO if grey(book) else book.cover_palette


def cover_picture(book: ColoringBook) -> wb.Picture | None:
    return wb.picture_from_dict(options(book)["cover_picture"])


def _audit(book: ColoringBook, what: str) -> str:
    return cs._act(book, what)  # "why.book_created", "lessons.picture_added"...


def _index(book: ColoringBook, book_pages: list[wb.WhyPage], index: int) -> None:
    if not 0 <= index < len(book_pages):
        raise WhyError(f"That {fmt_of(book).one} number does not exist.")


def fact_summary(book: ColoringBook) -> tuple[int, int]:
    """(pages the owner checked, pages)."""
    book_pages = pages(book)
    return sum(1 for p in book_pages if p.checked), len(book_pages)


def picture_summary(book: ColoringBook) -> tuple[int, int]:
    book_pages = pages(book)
    return sum(1 for p in book_pages if p.picture is not None), len(book_pages)


def picture_count(book: ColoringBook) -> int:
    """How many AI pictures the book uses (its pages' and its cover picture)."""
    return picture_summary(book)[0] + (1 if cover_picture(book) else 0)


# --------------------------------------------------------------------------------- plans

def _competitors(session: Session) -> tuple[list[str], list[str]]:
    rows = list(session.query(Competitor.title, Competitor.author))
    return [t for t, _ in rows if t], sorted({a for _, a in rows if a})


def _refuse_unsafe(session: Session, text: str, titles: list[str] | None = None) -> None:
    competitor_titles, authors = _competitors(session)
    findings = check_text(text, competitor_authors=authors)
    if titles:
        findings += check_titles([t for t in titles if t], competitor_titles)
    blocking = [f.message for f in findings if f.blocking]
    if blocking:
        raise WhyError("The answer was refused because it " + "; it ".join(blocking[:4]) + ".")


def plan_request(session: Session, subject: str, ages_key: str, count: int, title_idea: str = "", *,
                 fmt: str = WHY):
    count = max(1, min(int(count), wb.PLAN_BATCH * 2))
    titles, _ = _competitors(session)
    return wb.plan_request(subject, wb.get_ages(ages_key), count, title_idea=title_idea, avoid_titles=titles,
                           fmt=fmt)


def more_request(book: ColoringBook, count: int):
    spec = fmt_of(book)
    return wb.more_request(book.title, options(book)["subject"], ages(book), max(1, min(int(count), wb.PLAN_BATCH)),
                           [spec.title_of(p) for p in pages(book)], fmt=book.kind)


def _parse(answer: str, *, need_title: bool, fmt: str) -> wb.Plan:
    try:
        return wb.parse_plan(answer, need_title=need_title, fmt=fmt)
    except ParseError as exc:
        raise WhyError(str(exc)) from None


def _plan_text(plan: wb.Plan) -> str:
    return "\n".join([plan.title, plan.subtitle, plan.back_text] + [p.text() for p in plan.pages])


def _too_many(spec: wb.Format, count: int) -> str:
    return f"A {get_kind(spec.key).name} can have up to {spec.max_pages} {spec.many}; this would make {count}."


def create_from_plan(session: Session, answer: str, *, author: str, subject: str = "", ages_key: str = "older",
                     trim_key: str = "8.5x11", paper: PaperType = PaperType.STANDARD_COLOR_WHITE,
                     palette: str = DEFAULT_PALETTE, actor: str = OWNER, rng: random.Random | None = None,
                     fmt: str = WHY) -> ColoringBook:
    """A new page book from Claude's (or OpenRouter's) answer to the plan prompt. Nothing is stored if refused."""
    spec = wb.get_format(fmt)
    info = get_kind(spec.key)
    plan = _parse(answer, need_title=True, fmt=spec.key)
    _refuse_unsafe(session, _plan_text(plan), [plan.title, f"{plan.title} {plan.subtitle}"])
    kdp = load_spec(session)
    cs._check_choices(kdp, styles=info.default_styles, level=ages_key, trim_key=trim_key, paper=paper,
                      kind=spec.key)
    if palette not in PALETTES:
        raise WhyError(f"Unknown color set '{palette}'.")
    rng = rng or random.SystemRandom()
    new_pages = _unique(spec, plan.pages, [])
    if len(new_pages) > spec.max_pages:
        raise WhyError(_too_many(spec, len(new_pages)))
    new_pages = [replace(p, seed=new_seed(rng)) for p in new_pages]
    book = ColoringBook(
        title=cs._clean(plan.title, 200, "title", True), subtitle=cs._clean(plan.subtitle, 250, "subtitle", False),
        author=cs._clean(author, 120, "author name", True), level=ages_key, trim_key=trim_key, paper=paper,
        styles_json=json.dumps(list(info.default_styles)), pages_json="[]", engine_version=wb.ENGINE_VERSION,
        cover_style=bc.DEFAULT_LAYOUT[spec.key], cover_seed=new_seed(rng), cover_palette=palette, kind=spec.key,
        back_text=cs._clean(plan.back_text, 1500, "back cover text", False),
        options_json=json.dumps({"subject": cs._clean(subject, 200, "subject", False) or "",
                                 "picture_style": plan.picture_style or wb.DEFAULT_STYLE}))
    _save(book, new_pages)
    session.add(book)
    session.flush()
    record_audit(session, _audit(book, "book_created"), actor=actor, entity_type="coloring_book",
                 entity_id=book.id, details={spec.many: len(new_pages), "ages": ages_key, "trim": trim_key,
                                             "paper": paper.value})
    return book


def _key(text: str) -> str:
    return normalize(text).rstrip("?")


def _unique(spec: wb.Format, new, existing: list[wb.WhyPage]) -> list[wb.WhyPage]:
    seen = {_key(spec.title_of(p)) for p in existing}
    out = []
    for page in new:
        key = _key(spec.title_of(page))
        if key not in seen:
            seen.add(key)
            out.append(page)
    return out


def add_from_plan(session: Session, book: ColoringBook, answer: str, *, actor: str = OWNER,
                  rng: random.Random | None = None) -> tuple[int, int]:
    """Add the pages of another answer (pages already in the book are skipped). Returns (added, skipped)."""
    spec = fmt_of(book)
    plan = _parse(answer, need_title=False, fmt=spec.key)
    _refuse_unsafe(session, _plan_text(plan))
    current = pages(book)
    fresh = _unique(spec, plan.pages, current)
    if len(current) + len(fresh) > spec.max_pages:
        raise WhyError(_too_many(spec, len(current) + len(fresh)))
    rng = rng or random.SystemRandom()
    fresh = [replace(p, seed=new_seed(rng)) for p in fresh]
    if fresh:
        _save(book, current + fresh)
        record_audit(session, _audit(book, "pages_added"), actor=actor, entity_type="coloring_book",
                     entity_id=book.id, details={"added": len(fresh), spec.many: len(current) + len(fresh)})
    return len(fresh), len(plan.pages) - len(fresh)


# --------------------------------------------------------------------------------- editing pages

def update_page(session: Session, book: ColoringBook, index: int, *, topic: str, question: str, answer: str,
                fact: str, myth: str, truth: str, picture_idea: str, facts: list[str] | str,
                actor: str = OWNER) -> wb.WhyPage:
    """Save the owner's changes to one page. Changed words need the page checked again."""
    spec = fmt_of(book)
    book_pages = pages(book)
    _index(book, book_pages, index)
    if isinstance(facts, str):
        facts = [line.strip(" -•") for line in facts.splitlines()]
    try:
        new = wb.page_from_fields(spec, topic=topic, question=question, answer=answer, fact=fact, myth=myth,
                                  truth=truth, picture_idea=picture_idea, facts=[f for f in facts if f.strip()])
    except ParseError as exc:
        reason = str(exc).replace("The answer does not match the format asked for: ", "")
        raise WhyError(f"That page can't be saved: {reason}") from None
    if problems := find_placeholders(new.text()) + find_boilerplate(new.text()):
        raise WhyError("That page can't be saved: it still has " + ", ".join(problems[:3]) + ".")
    old = book_pages[index]
    others = [p for i, p in enumerate(book_pages) if i != index]
    if _key(spec.title_of(new)) in {_key(spec.title_of(p)) for p in others}:
        raise WhyError("Another page already asks that question." if spec.one == "question" else
                       f"Another page already has that {spec.one}.")
    same_words = (new.topic, new.question, new.answer, new.fact, new.myth, new.truth) == \
        (old.topic, old.question, old.answer, old.fact, old.myth, old.truth)
    page = wb.WhyPage(topic=new.topic, question=new.question, answer=new.answer, fact=new.fact, myth=new.myth,
                      truth=new.truth, picture_idea=new.picture_idea, facts=new.facts,
                      checked=old.checked and same_words and new.facts == old.facts, picture=old.picture,
                      seed=old.seed)
    if page != old:
        book_pages[index] = page
        _save(book, book_pages)
        record_audit(session, _audit(book, "page_changed"), actor=actor, entity_type="coloring_book",
                     entity_id=book.id, details={spec.one: index + 1, "needs_checking": not page.checked})
    return page


def remove_page(session: Session, book: ColoringBook, index: int, files_root: Path, *,
                actor: str = OWNER) -> None:
    spec = fmt_of(book)
    book_pages = pages(book)
    _index(book, book_pages, index)
    if len(book_pages) == 1:
        raise WhyError(f"A {get_kind(spec.key).name} needs at least one {spec.one}. Delete the whole book instead.")
    removed = book_pages.pop(index)
    _save(book, book_pages)
    _forget_picture(files_root, book, removed.picture, book_pages)
    record_audit(session, _audit(book, "page_removed"), actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={spec.one: index + 1, "text": spec.title_of(removed)[:120]})


def move_page(session: Session, book: ColoringBook, index: int, delta: int, *, actor: str = OWNER) -> int:
    book_pages = pages(book)
    _index(book, book_pages, index)
    target = max(0, min(len(book_pages) - 1, index + delta))
    if target != index:
        page = book_pages.pop(index)
        book_pages.insert(target, page)
        _save(book, book_pages)
        record_audit(session, _audit(book, "page_moved"), actor=actor, entity_type="coloring_book",
                     entity_id=book.id, details={"from": index + 1, "to": target + 1})
    return target


def set_checked(session: Session, book: ColoringBook, index: int, checked: bool, *, actor: str = OWNER) -> None:
    """The owner says they checked (or no longer vouch for) one page: its facts, or the whole page."""
    book_pages = pages(book)
    _index(book, book_pages, index)
    if book_pages[index].checked != checked:
        book_pages[index] = replace(book_pages[index], checked=bool(checked))
        _save(book, book_pages)
        record_audit(session, _audit(book, "facts_checked" if checked else "facts_unchecked"), actor=actor,
                     entity_type="coloring_book", entity_id=book.id, details={fmt_of(book).one: index + 1})


def set_style(session: Session, book: ColoringBook, *, picture_style: str | None = None, palette: str | None = None,
              actor: str = OWNER) -> None:
    changed = {}
    if picture_style is not None:
        style = cs._clean(picture_style, 300, "picture style", False) or wb.DEFAULT_STYLE
        if style != options(book)["picture_style"]:
            _set_options(book, picture_style=style)
            changed["picture_style"] = style
    if palette is not None and palette != book.cover_palette:
        if palette not in PALETTES:
            raise WhyError(f"Unknown color set '{palette}'.")
        book.cover_palette = palette
        cs._changed(book)
        changed["palette"] = palette
    if changed:
        record_audit(session, _audit(book, "style_changed"), actor=actor, entity_type="coloring_book",
                     entity_id=book.id, details=changed)


# --------------------------------------------------------------------------------- pictures

def pictures_dir(files_root: Path, book_id: str) -> Path:
    cs._book_dir(files_root, book_id)  # checks the id
    return Path(files_root) / PICTURES_DIR / book_id


def _store(files_root: Path, book: ColoringBook, filename: str, data: bytes) -> wb.Picture:
    """Check an upload and keep it, re-encoded, so nothing but the picture is stored."""
    try:
        checked = check_image_upload(filename, data)
    except UploadError as exc:
        raise WhyError(str(exc)) from None
    with Image.open(io.BytesIO(checked.png)) as image:
        image.load()
        out = io.BytesIO()
        image.convert("RGB").save(out, format="JPEG", quality=JPEG_QUALITY, subsampling=0, optimize=True)
    jpeg = out.getvalue()
    sha = hashlib.sha256(jpeg).hexdigest()
    folder = pictures_dir(files_root, book.id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{sha}.jpg"
    if not path.exists():
        tmp = path.with_suffix(".part")
        tmp.write_bytes(jpeg)
        tmp.replace(path)
    return wb.Picture(path.name, sha, checked.width, checked.height)


def set_picture(session: Session, book: ColoringBook, index: int, filename: str, data: bytes, files_root: Path, *,
                actor: str = OWNER) -> wb.Picture:
    """Keep an uploaded picture for one page."""
    book_pages = pages(book)
    _index(book, book_pages, index)
    picture = _store(files_root, book, filename, data)
    old = book_pages[index].picture
    book_pages[index] = replace(book_pages[index], picture=picture)
    _save(book, book_pages)
    if old is not None and old.name != picture.name:
        _forget_picture(files_root, book, old, book_pages)
    record_audit(session, _audit(book, "picture_added"), actor=actor, entity_type="coloring_book",
                 entity_id=book.id, details={fmt_of(book).one: index + 1, "sha256": picture.sha256,
                                             "pixels": [picture.width, picture.height]})
    return picture


def remove_picture(session: Session, book: ColoringBook, index: int, files_root: Path, *,
                   actor: str = OWNER) -> None:
    book_pages = pages(book)
    _index(book, book_pages, index)
    old = book_pages[index].picture
    if old is None:
        return
    book_pages[index] = replace(book_pages[index], picture=None)
    _save(book, book_pages)
    _forget_picture(files_root, book, old, book_pages)
    record_audit(session, _audit(book, "picture_removed"), actor=actor, entity_type="coloring_book",
                 entity_id=book.id, details={fmt_of(book).one: index + 1})


def set_cover_picture(session: Session, book: ColoringBook, filename: str, data: bytes, files_root: Path, *,
                      actor: str = OWNER) -> wb.Picture:
    """Keep a picture for the front cover, shown big under the title."""
    picture = _store(files_root, book, filename, data)
    old = cover_picture(book)
    _set_options(book, cover_picture=wb.picture_to_dict(picture))
    cs._changed(book)
    if old is not None and old.name != picture.name:
        _forget_picture(files_root, book, old, pages(book))
    record_audit(session, _audit(book, "cover_picture_added"), actor=actor, entity_type="coloring_book",
                 entity_id=book.id, details={"sha256": picture.sha256, "pixels": [picture.width, picture.height]})
    return picture


def remove_cover_picture(session: Session, book: ColoringBook, files_root: Path, *, actor: str = OWNER) -> None:
    old = cover_picture(book)
    if old is None:
        return
    _set_options(book, cover_picture=None)
    cs._changed(book)
    _forget_picture(files_root, book, old, pages(book))
    record_audit(session, _audit(book, "cover_picture_removed"), actor=actor, entity_type="coloring_book",
                 entity_id=book.id)


def _forget_picture(files_root: Path, book: ColoringBook, picture: wb.Picture | None,
                    remaining: list[wb.WhyPage]) -> None:
    """Delete a picture file that no page and not the cover use any more."""
    if picture is None or any(p.picture and p.picture.name == picture.name for p in remaining):
        return
    cover = cover_picture(book)
    if cover is not None and cover.name == picture.name:
        return
    path = pictures_dir(files_root, book.id) / picture.name
    if path.parent.resolve() in path.resolve().parents and path.is_file():
        path.unlink()


def picture_data(files_root: Path, book: ColoringBook, picture: wb.Picture | None) -> bytes | None:
    """The picture's bytes, or None if it is missing or changed on disk."""
    if picture is None:
        return None
    folder = pictures_dir(files_root, book.id).resolve()
    path = (folder / picture.name).resolve()
    if folder not in path.parents or not path.is_file():
        return None
    data = path.read_bytes()
    return data if hashlib.sha256(data).hexdigest() == picture.sha256 else None


def pictures_for(files_root: Path, book: ColoringBook) -> tuple[dict[str, bytes], list[int]]:
    """({file name: bytes} of every page's picture, page numbers whose picture is missing or changed)."""
    found: dict[str, bytes] = {}
    broken = []
    for i, page in enumerate(pages(book), start=1):
        if page.picture is None:
            continue
        data = found.get(page.picture.name) or picture_data(files_root, book, page.picture)
        if data is None:
            broken.append(i)
        else:
            found[page.picture.name] = data
    return found, broken


def delete_pictures(files_root: Path, book_id: str) -> None:
    folder = pictures_dir(files_root, book_id)
    if folder.exists():
        shutil.rmtree(folder)


# --------------------------------------------------------------------------------- previews and cover

def content(book: ColoringBook, *, year: int) -> wb.WhyContent:
    from kdp_autopilot.production.book import copyright_lines

    return wb.WhyContent(book.title, book.subtitle, book.author, book.level, palette_for(book),
                         tuple(pages(book)), copyright_lines(book.author, year), fmt=book.kind, grey=grey(book),
                         cover_picture=cover_picture(book))


def live_size(spec: KdpSpec, book: ColoringBook) -> tuple[float, float]:
    trim = spec.trim(book.trim_key)
    total = wb.page_count_for(spec, trim, tuple(pages(book)), book.paper, book.kind)[0]
    m = margins_for(spec, total)
    return (trim.width_in - m.inside - m.outside) * wb.PT, (trim.height_in - m.top - m.bottom) * wb.PT


def _layout(spec: KdpSpec, book: ColoringBook, index: int) -> tuple[wb.PageLayout, float, float]:
    book_pages = pages(book)
    w, h = live_size(spec, book)
    colors = wb.topic_colors(book_pages, palette_for(book))
    layout = wb.layout_page(book_pages[index], w, h, ages=ages(book), color=colors[index],
                            family=bc.family_of(book), fmt=book.kind)
    return layout, w, h


def page_preview_png(files_root: Path, spec: KdpSpec, book: ColoringBook, index: int, width_px: int = 420) -> bytes:
    book_pages = pages(book)
    _index(book, book_pages, index)
    layout, w, h = _layout(spec, book, index)
    image = wb.render_png(layout.ops, w, h, bc.family_of(book),
                          picture_data(files_root, book, book_pages[index].picture), width_px, grey=grey(book))
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def page_problems(spec: KdpSpec, book: ColoringBook, index: int, files_root: Path | None = None) -> list[str]:
    """What still needs doing on one page, in plain words (for its screen)."""
    book_format = fmt_of(book)
    book_pages = pages(book)
    _index(book, book_pages, index)
    page = book_pages[index]
    layout, _, _ = _layout(spec, book, index)
    out = [f"Shorten it: {o}." for o in layout.overflow]
    if out and page.picture is not None and not book_format.picture_required:
        out.append("Or remove its picture: the words then get more room.")
    if page.picture is None:
        if book_format.picture_required:
            out.append("Add its picture.")
    elif files_root is not None and picture_data(files_root, book, page.picture) is None:
        out.append("Its picture is missing from the data folder: upload it again.")
    elif layout.picture_dpi is not None and layout.picture_dpi < wb.SOFT_DPI:
        out.append(f"The picture is small ({page.picture.width} x {page.picture.height} pixels) and will print "
                   "blurry: make it bigger.")
    if not page.checked:
        out.append("Check its facts, then tick the box." if book_format.facts and book_format.key in ("why", "facts")
                   else "Read and check it, then tick the box.")
    return out


def cover_pictures(files_root: Path, book: ColoringBook) -> list[bytes]:
    """What the front cover shows: the cover picture, or else up to six of the pages' pictures."""
    own = picture_data(files_root, book, cover_picture(book))
    if own is not None:
        return [own]
    found, _ = pictures_for(files_root, book)
    return list(dict.fromkeys(found[p.picture.name] for p in pages(book) if p.picture and p.picture.name in found))


def cover_art(files_root: Path, spec: KdpSpec, book: ColoringBook, width_in: float, height_in: float,
              dpi: int) -> bytes:
    """The front cover's art: the book's pictures in tiles, or a colored pattern until there are pictures."""
    chosen = cover_pictures(files_root, book)
    if not chosen:
        return colored_art("mandala", book.cover_seed, "medium", width_in, height_in, dpi, book.cover_palette)
    width_px, height_px = int(round(width_in * dpi)), int(round(height_in * dpi))
    return wb.collage_png(chosen, width_px, height_px, wb.cover_background(book.cover_palette))


def cover_preview_png(files_root: Path, spec: KdpSpec, book: ColoringBook, width_px: int = 360) -> bytes:
    if bc.is_new(book):
        return bc.preview_png(spec, book, files_root=files_root, width_px=width_px)
    trim = spec.trim(book.trim_key)
    art = cover_art(files_root, spec, book, trim.width_in, trim.height_in, 72)
    return preview_png(cs.cover_design(book), bc.family_of(book), spec, trim.width_in, trim.height_in,
                       background=art, width_px=width_px)


def default_back_text(book: ColoringBook) -> str:
    spec = fmt_of(book)
    book_pages = pages(book)
    topics = list(dict.fromkeys(p.topic.lower() for p in book_pages if p.topic))[:4]
    about = (" about " + cs._join(topics)) if topics else ""
    color = "" if grey(book) else "full-color "
    readers = ages(book).label.lower()
    count = len(book_pages)
    if spec.key == "lessons":
        examples = " ".join(p.question for p in book_pages[:2])
        fix = "a cheat code" if book.level == "teens" else "a fix"
        return (f"{examples} {count} funny life lessons{about}, each with a short story, why it happens, {fix} "
                f"and something to try, so things going wrong feel a lot less scary. Written for {readers}.").strip()
    if spec.key == "facts":
        examples = " ".join(p.question for p in book_pages[:2])
        return (f"{examples} {count} amazing facts{about}, each explained on its own bright {color}page with a "
                f"picture and a 'did you know'. Written for {readers}.").strip()
    if spec.key == "wyr":
        first = book_pages[0] if book_pages else None
        lead = f"Would you rather {spec.title_of(first)[0].lower()}{spec.title_of(first)[1:]} " if first else ""
        return (f"{lead}{count} funny questions{about} to laugh about, talk about and answer, one on every page. "
                f"Written for {readers}.").strip()
    examples = " ".join(p.question for p in book_pages[:3])
    return (f"{examples} {count} big questions curious kids ask{about}, each answered on its own bright, "
            f"full-color page with a picture, a quick fact and a myth to bust. Written for {readers}.").strip()


# --------------------------------------------------------------------------------- the files

def _pages_list(numbers: list[int]) -> str:
    shown = ", ".join(map(str, numbers[:12]))
    return shown + (f" and {len(numbers) - 12} more" if len(numbers) > 12 else "")


def render_interior(path: Path, book: ColoringBook, spec: KdpSpec, files_root: Path, *, year: int
                    ) -> tuple[wb.WhyInterior, list[FileCheck]]:
    """Write the interior PDF and return it with the page book's own checks (pictures, text, checks)."""
    trim = spec.trim(book.trim_key)
    found, broken = pictures_for(files_root, book)
    cover = cover_picture(book)
    cover_bytes = picture_data(files_root, book, cover)
    if cover is not None and cover_bytes is not None:
        found = {**found, cover.name: cover_bytes}
    try:
        interior = wb.render_interior(path, content(book, year=year), spec, trim=trim, paper=book.paper,
                                      family=bc.family_of(book), pictures=found)
    except ValueError as exc:
        raise WhyError(str(exc)) from None
    return interior, checks(book, interior, broken, spec, files_root)


def _tick_name(spec: wb.Format) -> str:
    """The start of the page tick's label: "I checked the facts", "I read this page"."""
    return spec.check_label.split(" on this page")[0].split(":")[0].split(" and it")[0]


def checks(book: ColoringBook, interior: wb.WhyInterior, broken: list[int], spec: KdpSpec,
           files_root: Path | None = None) -> list[FileCheck]:
    book_format = fmt_of(book)
    one, many = book_format.one, book_format.many
    book_pages = pages(book)
    out: list[FileCheck] = []
    padded = interior.result.padded_pages
    if padded > 4:
        minimum = spec.paper[book.paper].min_pages
        other = ""
        if book.paper == PaperType.STANDARD_COLOR_WHITE:
            other = (" or choose premium color paper, which allows books from 24 pages"
                     if PaperType.BW_WHITE not in get_kind(book.kind).papers else
                     " or choose premium color or black-and-white paper, which allow books from 24 pages")
        out.append(FileCheck(f"Pages of {many}", CheckStatus.WARNING,
                             f"{padded} 'Your turn' pages fill the book up to KDP's {minimum}-page minimum for this "
                             f"paper. Add more {many}{other}."))
    missing = [i for i, p in enumerate(book_pages, 1) if p.picture is None]
    if book_format.picture_required and (missing or broken):
        detail = []
        if missing:
            detail.append(f"{one}(s) {_pages_list(missing)} have no picture yet")
        if broken:
            detail.append(f"the picture of {one}(s) {_pages_list(broken)} is missing or changed on disk; upload "
                          "it again")
        out.append(FileCheck(f"Every {one} has its picture", CheckStatus.FAIL, "; ".join(detail).capitalize() + "."))
    elif book_format.picture_required:
        out.append(FileCheck(f"Every {one} has its picture", CheckStatus.PASS,
                             f"All {len(book_pages)} {many} have a picture."))
    elif broken:
        out.append(FileCheck("Pictures", CheckStatus.FAIL,
                             f"The picture of {one}(s) {_pages_list(broken)} is missing or changed on disk: upload it "
                             "again, or remove it."))
    else:
        with_picture = len(book_pages) - len(missing)
        out.append(FileCheck("Pictures", CheckStatus.PASS,
                             f"{with_picture} of {len(book_pages)} {many} have a picture (pictures are optional in "
                             f"this kind of book; a page without one gets a bigger colored layout)."))
    dpis = [(i, layout.picture_dpi) for i, layout in enumerate(interior.layouts, 1) if layout.picture_dpi]
    blurry = [i for i, d in dpis if d < wb.SOFT_DPI]
    soft = [i for i, d in dpis if wb.SOFT_DPI <= d < wb.SHARP_DPI]
    if blurry:
        out.append(FileCheck("Pictures print sharp", CheckStatus.FAIL,
                             f"The pictures of {one}(s) {_pages_list(blurry)} are too small and will print "
                             f"blurry (under {wb.SOFT_DPI} pixels per inch). Make them bigger, 1536 x 1024 pixels "
                             "or more."))
    elif soft:
        out.append(FileCheck("Pictures print sharp", CheckStatus.WARNING,
                             f"The pictures of {one}(s) {_pages_list(soft)} may print a little soft (under "
                             f"{wb.SHARP_DPI} pixels per inch). KDP's previewer may call them low resolution; you can "
                             "still publish, or upload bigger pictures."))
    elif dpis:
        low = min(d for _, d in dpis)
        out.append(FileCheck("Pictures print sharp", CheckStatus.PASS,
                             f"Every picture has at least {low:.0f} pixels per inch at its printed size."))
    cut = [i for i, layout in enumerate(interior.layouts, 1) if layout.picture_cut > wb.MAX_CROP]
    if cut:
        out.append(FileCheck("Pictures fit their frame", CheckStatus.WARNING,
                             f"The pictures of {one}(s) {_pages_list(cut)} are a different shape, so their edges "
                             "are cut off. Make them landscape, 3:2 (1536 x 1024)."))
    out.append(_cover_check(book, spec, files_root))
    long = [f"{i} ({layout.overflow[0]})" for i, layout in enumerate(interior.layouts, 1) if layout.overflow]
    out.append(FileCheck("All text fits", CheckStatus.FAIL if long else CheckStatus.PASS,
                         f"Too long on {one} " + "; ".join(long[:8]) + f". Shorten it on the {one}'s page."
                         if long else "All the text fits at a readable size."))
    unchecked = [i for i, p in enumerate(book_pages, 1) if not p.checked]
    facts_word = "the facts on " if book_format.key in ("why", "facts") else ""
    out.append(FileCheck(book_format.check_name, CheckStatus.FAIL if unchecked else CheckStatus.PASS,
                         f"You haven't ticked '{_tick_name(book_format)}' on {one}(s) {_pages_list(unchecked)}."
                         if unchecked else f"You checked {facts_word}all {len(book_pages)} {many}."))
    leftovers = [(i, found) for i, p in enumerate(book_pages, 1)
                 if (found := find_placeholders(p.text()) + find_boilerplate(p.text()))]
    out.append(FileCheck("No placeholders or AI remarks", CheckStatus.FAIL if leftovers else CheckStatus.PASS,
                         one.capitalize() + f"; {one}".join(f" {i}: {', '.join(f[:2])}" for i, f in leftovers[:6])
                         if leftovers else "None found."))
    return out


def _cover_check(book: ColoringBook, spec: KdpSpec, files_root: Path | None) -> FileCheck:
    """Whether the front cover's picture prints sharp (or whether there is one)."""
    name = "Cover picture"
    own = cover_picture(book)
    if own is not None:
        if files_root is not None and picture_data(files_root, book, own) is None:
            return FileCheck(name, CheckStatus.FAIL, "The cover picture is missing from the data folder or was "
                                                     "changed: upload it again.")
        trim = spec.trim(book.trim_key)
        dpi = own.width / (trim.width_in * BIG_PRINT if bc.is_new(book) else
                           wb.collage_tile_width(trim.width_in + spec.bleed_in, 1))
        if dpi < wb.SOFT_DPI:
            return FileCheck(name, CheckStatus.FAIL, f"The cover picture ({own.width} x {own.height} pixels) is "
                                                     f"{dpi:.0f} pixels per inch on the cover and will print blurry. "
                                                     "Upload a bigger one, 1536 x 1024 pixels or more.")
        if dpi < wb.SHARP_DPI:
            return FileCheck(name, CheckStatus.WARNING, f"The cover picture is {dpi:.0f} pixels per inch on the "
                                                        "cover and may print a little soft.")
        return FileCheck(name, CheckStatus.PASS, f"The cover picture is {dpi:.0f} pixels per inch on the cover.")
    if picture_summary(book)[0]:
        return FileCheck(name, CheckStatus.PASS, "The front cover shows the book's own pictures.")
    return FileCheck(name, CheckStatus.WARNING, "The book has no pictures, so the front cover shows "
                                                + ("the app's own small drawings" if bc.is_new(book) else
                                                   "a colored pattern") + ". Add a cover picture (step 4, Cover) for a cover that "
                                                "shows what the book is about.")
