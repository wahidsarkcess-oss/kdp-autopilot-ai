"""Why books: full-color question-and-answer books for children (plan, pages, the owner's pictures, fact checks).

A Why book is stored like the app's other made books (a ``ColoringBook`` row with kind "why"), so the KDP
Listing Builder, Publishing Manager, My books and Home handle it like a coloring book. Its pages carry their
words, the picture idea, the facts the owner checks and the uploaded picture.

Pictures are kept as JPEGs named after their SHA-256 in ``<data>/pictures/<book id>/``: outside the folder the
book files are made in, which each build replaces. The app never makes, fetches or uploads pictures itself; the
owner makes them with a picture tool they may use and uploads them here.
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
from pydantic import ValidationError
from sqlalchemy.orm import Session

from kdp_autopilot.coloring.book import PALETTES, FileCheck, colored_art, margins_for
from kdp_autopilot.coloring.patterns import new_seed
from kdp_autopilot.db.models import ColoringBook, Competitor
from kdp_autopilot.domain.enums import CheckStatus, PaperType
from kdp_autopilot.factory.guards import check_text, check_titles, find_boilerplate, find_placeholders
from kdp_autopilot.factory.parsing import ParseError, describe_validation_error
from kdp_autopilot.files import UploadError
from kdp_autopilot.makers import why_book as wb
from kdp_autopilot.makers.kinds import WHY, get_kind
from kdp_autopilot.production.cover import preview_png
from kdp_autopilot.production.fonts import get_family
from kdp_autopilot.production.images import check_image_upload
from kdp_autopilot.production.kdp_specs import KdpSpec
from kdp_autopilot.quality.text import normalize
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.production import load_spec

OWNER = "owner"
PICTURES_DIR = "pictures"
DEFAULT_PALETTE = "bright"
JPEG_QUALITY = 92
INFO = get_kind(WHY)


class WhyError(cs.ColoringError):
    """A request was refused (shown to the owner as is)."""


# --------------------------------------------------------------------------------- pages and options

def pages(book: ColoringBook) -> list[wb.WhyPage]:
    return [wb.page_from_dict(p) for p in json.loads(book.pages_json or "[]")]


def _save(book: ColoringBook, new_pages: list[wb.WhyPage]) -> None:
    book.pages_json = json.dumps([wb.page_to_dict(p) for p in new_pages])
    cs._changed(book)


def options(book: ColoringBook) -> dict:
    data = json.loads(book.options_json) if book.options_json else {}
    return {"subject": str(data.get("subject") or ""), "picture_style": str(data.get("picture_style") or "")
            or wb.DEFAULT_STYLE}


def _set_options(book: ColoringBook, **values) -> None:
    data = options(book)
    data.update(values)
    book.options_json = json.dumps(data)


def ages(book: ColoringBook) -> wb.Ages:
    return wb.get_ages(book.level)


def _book(session: Session, book_id: str) -> ColoringBook:
    return cs.get_book(session, book_id, WHY)


def _index(book_pages: list[wb.WhyPage], index: int) -> None:
    if not 0 <= index < len(book_pages):
        raise WhyError("That question number does not exist.")


def fact_summary(book: ColoringBook) -> tuple[int, int]:
    """(pages whose facts the owner checked, pages)."""
    book_pages = pages(book)
    return sum(1 for p in book_pages if p.checked), len(book_pages)


def picture_summary(book: ColoringBook) -> tuple[int, int]:
    book_pages = pages(book)
    return sum(1 for p in book_pages if p.picture is not None), len(book_pages)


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


def plan_request(session: Session, subject: str, ages_key: str, count: int, title_idea: str = ""):
    count = max(1, min(int(count), wb.PLAN_BATCH * 2))
    titles, _ = _competitors(session)
    return wb.plan_request(subject, wb.get_ages(ages_key), count, title_idea=title_idea, avoid_titles=titles)


def more_request(book: ColoringBook, count: int):
    return wb.more_request(book.title, options(book)["subject"], ages(book), max(1, min(int(count), wb.PLAN_BATCH)),
                           [p.question for p in pages(book)])


def _parse(answer: str, *, need_title: bool) -> wb.Plan:
    try:
        return wb.parse_plan(answer, need_title=need_title)
    except ParseError as exc:
        raise WhyError(str(exc)) from None


def _plan_text(plan: wb.Plan) -> str:
    return "\n".join([plan.title, plan.subtitle, plan.back_text] + [p.question + "\n" + p.answer + "\n"
                                                                    + p.quick_fact + "\n" + p.myth + "\n" + p.truth
                                                                    for p in plan.pages])


def create_from_plan(session: Session, answer: str, *, author: str, subject: str = "", ages_key: str = "older",
                     trim_key: str = "8.5x11", paper: PaperType = PaperType.STANDARD_COLOR_WHITE,
                     palette: str = DEFAULT_PALETTE, actor: str = OWNER,
                     rng: random.Random | None = None) -> ColoringBook:
    """A new Why book from Claude's (or OpenRouter's) answer to the plan prompt. Nothing is stored if refused."""
    plan = _parse(answer, need_title=True)
    _refuse_unsafe(session, _plan_text(plan), [plan.title, f"{plan.title} {plan.subtitle}"])
    spec = load_spec(session)
    cs._check_choices(spec, styles=INFO.default_styles, level=ages_key, trim_key=trim_key, paper=paper, kind=WHY)
    if palette not in PALETTES:
        raise WhyError(f"Unknown color set '{palette}'.")
    rng = rng or random.SystemRandom()
    new_pages = _unique(wb.plan_pages(plan), [])
    if len(new_pages) > wb.MAX_PAGES:
        raise WhyError(f"A Why book can have up to {wb.MAX_PAGES} questions.")
    new_pages = [replace(p, seed=new_seed(rng)) for p in new_pages]
    book = ColoringBook(
        title=cs._clean(plan.title, 200, "title", True), subtitle=cs._clean(plan.subtitle, 250, "subtitle", False),
        author=cs._clean(author, 120, "author name", True), level=ages_key, trim_key=trim_key, paper=paper,
        styles_json=json.dumps(list(INFO.default_styles)), pages_json="[]", engine_version=wb.ENGINE_VERSION,
        cover_style=INFO.default_cover_style, cover_seed=new_seed(rng), cover_palette=palette, kind=WHY,
        back_text=cs._clean(plan.back_text, 1500, "back cover text", False),
        options_json=json.dumps({"subject": cs._clean(subject, 200, "subject", False) or "",
                                 "picture_style": plan.picture_style or wb.DEFAULT_STYLE}))
    _save(book, new_pages)
    session.add(book)
    session.flush()
    record_audit(session, "why.book_created", actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"questions": len(new_pages), "ages": ages_key, "trim": trim_key, "paper": paper.value})
    return book


def _key(question: str) -> str:
    return normalize(question).rstrip("?")


def _unique(new: list[wb.WhyPage], existing: list[wb.WhyPage]) -> list[wb.WhyPage]:
    seen = {_key(p.question) for p in existing}
    out = []
    for page in new:
        if _key(page.question) not in seen:
            seen.add(_key(page.question))
            out.append(page)
    return out


def add_from_plan(session: Session, book: ColoringBook, answer: str, *, actor: str = OWNER,
                  rng: random.Random | None = None) -> tuple[int, int]:
    """Add the pages of another answer (questions already in the book are skipped). Returns (added, skipped)."""
    plan = _parse(answer, need_title=False)
    _refuse_unsafe(session, _plan_text(plan))
    current = pages(book)
    fresh = _unique(wb.plan_pages(plan), current)
    if len(current) + len(fresh) > wb.MAX_PAGES:
        raise WhyError(f"A Why book can have up to {wb.MAX_PAGES} questions; this would make "
                       f"{len(current) + len(fresh)}.")
    rng = rng or random.SystemRandom()
    fresh = [replace(p, seed=new_seed(rng)) for p in fresh]
    if fresh:
        _save(book, current + fresh)
        record_audit(session, "why.pages_added", actor=actor, entity_type="coloring_book", entity_id=book.id,
                     details={"added": len(fresh), "questions": len(current) + len(fresh)})
    return len(fresh), len(plan.pages) - len(fresh)


# --------------------------------------------------------------------------------- editing pages

def update_page(session: Session, book: ColoringBook, index: int, *, topic: str, question: str, answer: str,
                fact: str, myth: str, truth: str, picture_idea: str, facts: list[str] | str,
                actor: str = OWNER) -> wb.WhyPage:
    """Save the owner's changes to one page. Changed words need the facts checked again."""
    book_pages = pages(book)
    _index(book_pages, index)
    if isinstance(facts, str):
        facts = [line.strip(" -•") for line in facts.splitlines()]
    try:
        planned = wb.PlanPage(topic=topic, question=question, answer=answer, quick_fact=fact, myth=myth,
                              truth=truth, picture=picture_idea, facts_to_check=[f for f in facts if f.strip()])
    except ValidationError as exc:
        raise WhyError(f"That page can't be saved: {describe_validation_error(exc)}") from None
    new = wb.plan_pages(wb.Plan(title="x", pages=[planned]))[0]
    if problems := find_placeholders(new.text()) + find_boilerplate(new.text()):
        raise WhyError("That page can't be saved: it still has " + ", ".join(problems[:3]) + ".")
    old = book_pages[index]
    others = [p for i, p in enumerate(book_pages) if i != index]
    if _key(new.question) in {_key(p.question) for p in others}:
        raise WhyError("Another page already asks that question.")
    same_words = (new.topic, new.question, new.answer, new.fact, new.myth, new.truth) == \
        (old.topic, old.question, old.answer, old.fact, old.myth, old.truth)
    page = wb.WhyPage(topic=new.topic, question=new.question, answer=new.answer, fact=new.fact, myth=new.myth,
                      truth=new.truth, picture_idea=new.picture_idea, facts=new.facts,
                      checked=old.checked and same_words and new.facts == old.facts, picture=old.picture,
                      seed=old.seed)
    if page != old:
        book_pages[index] = page
        _save(book, book_pages)
        record_audit(session, "why.page_changed", actor=actor, entity_type="coloring_book", entity_id=book.id,
                     details={"question": index + 1, "facts_need_checking": not page.checked})
    return page


def remove_page(session: Session, book: ColoringBook, index: int, files_root: Path, *,
                actor: str = OWNER) -> None:
    book_pages = pages(book)
    _index(book_pages, index)
    if len(book_pages) == 1:
        raise WhyError("A Why book needs at least one question. Delete the whole book instead.")
    removed = book_pages.pop(index)
    _save(book, book_pages)
    _forget_picture(files_root, book, removed.picture, book_pages)
    record_audit(session, "why.page_removed", actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"question": index + 1, "text": removed.question[:120]})


def move_page(session: Session, book: ColoringBook, index: int, delta: int, *, actor: str = OWNER) -> int:
    book_pages = pages(book)
    _index(book_pages, index)
    target = max(0, min(len(book_pages) - 1, index + delta))
    if target != index:
        page = book_pages.pop(index)
        book_pages.insert(target, page)
        _save(book, book_pages)
        record_audit(session, "why.page_moved", actor=actor, entity_type="coloring_book", entity_id=book.id,
                     details={"from": index + 1, "to": target + 1})
    return target


def set_checked(session: Session, book: ColoringBook, index: int, checked: bool, *, actor: str = OWNER) -> None:
    """The owner says they checked (or no longer vouch for) the facts on one page."""
    book_pages = pages(book)
    _index(book_pages, index)
    if book_pages[index].checked != checked:
        book_pages[index] = replace(book_pages[index], checked=bool(checked))
        _save(book, book_pages)
        record_audit(session, "why.facts_checked" if checked else "why.facts_unchecked", actor=actor,
                     entity_type="coloring_book", entity_id=book.id, details={"question": index + 1})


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
        record_audit(session, "why.style_changed", actor=actor, entity_type="coloring_book", entity_id=book.id,
                     details=changed)


# --------------------------------------------------------------------------------- pictures

def pictures_dir(files_root: Path, book_id: str) -> Path:
    cs._book_dir(files_root, book_id)  # checks the id
    return Path(files_root) / PICTURES_DIR / book_id


def set_picture(session: Session, book: ColoringBook, index: int, filename: str, data: bytes, files_root: Path, *,
                actor: str = OWNER) -> wb.Picture:
    """Check and keep an uploaded picture for one page (re-encoded, so nothing but the picture is stored)."""
    book_pages = pages(book)
    _index(book_pages, index)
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
    picture = wb.Picture(path.name, sha, checked.width, checked.height)
    old = book_pages[index].picture
    book_pages[index] = replace(book_pages[index], picture=picture)
    _save(book, book_pages)
    if old is not None and old.name != picture.name:
        _forget_picture(files_root, book, old, book_pages)
    record_audit(session, "why.picture_added", actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"question": index + 1, "sha256": sha, "pixels": [checked.width, checked.height]})
    return picture


def remove_picture(session: Session, book: ColoringBook, index: int, files_root: Path, *,
                   actor: str = OWNER) -> None:
    book_pages = pages(book)
    _index(book_pages, index)
    old = book_pages[index].picture
    if old is None:
        return
    book_pages[index] = replace(book_pages[index], picture=None)
    _save(book, book_pages)
    _forget_picture(files_root, book, old, book_pages)
    record_audit(session, "why.picture_removed", actor=actor, entity_type="coloring_book", entity_id=book.id,
                 details={"question": index + 1})


def _forget_picture(files_root: Path, book: ColoringBook, picture: wb.Picture | None,
                    remaining: list[wb.WhyPage]) -> None:
    """Delete a picture file no page uses any more."""
    if picture is None or any(p.picture and p.picture.name == picture.name for p in remaining):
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
    """({file name: bytes} of every page's picture, question numbers whose picture is missing or changed)."""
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

    return wb.WhyContent(book.title, book.subtitle, book.author, book.level, book.cover_palette,
                         tuple(pages(book)), copyright_lines(book.author, year))


def live_size(spec: KdpSpec, book: ColoringBook) -> tuple[float, float]:
    trim = spec.trim(book.trim_key)
    total = wb.page_count_for(spec, trim, tuple(pages(book)), book.paper)[0]
    m = margins_for(spec, total)
    return (trim.width_in - m.inside - m.outside) * wb.PT, (trim.height_in - m.top - m.bottom) * wb.PT


def page_preview_png(files_root: Path, spec: KdpSpec, book: ColoringBook, index: int, width_px: int = 420) -> bytes:
    book_pages = pages(book)
    _index(book_pages, index)
    w, h = live_size(spec, book)
    colors = wb.topic_colors(book_pages, book.cover_palette)
    family = get_family(cs.FONT_KEY)
    layout = wb.layout_page(book_pages[index], w, h, ages=ages(book), color=colors[index], family=family)
    image = wb.render_png(layout.ops, w, h, family, picture_data(files_root, book, book_pages[index].picture),
                          width_px)
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def page_problems(spec: KdpSpec, book: ColoringBook, index: int, files_root: Path | None = None) -> list[str]:
    """What still needs doing on one page, in plain words (for its screen)."""
    book_pages = pages(book)
    _index(book_pages, index)
    page = book_pages[index]
    w, h = live_size(spec, book)
    layout = wb.layout_page(page, w, h, ages=ages(book), color="#e63946", family=get_family(cs.FONT_KEY))
    out = [f"Shorten it: {o}." for o in layout.overflow]
    if page.picture is None:
        out.append("Add its picture.")
    elif files_root is not None and picture_data(files_root, book, page.picture) is None:
        out.append("Its picture is missing from the data folder: upload it again.")
    elif layout.picture_dpi is not None and layout.picture_dpi < wb.SOFT_DPI:
        out.append(f"The picture is small ({page.picture.width} x {page.picture.height} pixels) and will print "
                   "blurry: make it bigger.")
    if not page.checked:
        out.append("Check its facts, then tick the box.")
    return out


def cover_art(files_root: Path, spec: KdpSpec, book: ColoringBook, width_in: float, height_in: float,
              dpi: int) -> bytes:
    """The front cover's art: the book's pictures in tiles, or a colored pattern until there are pictures."""
    found, _ = pictures_for(files_root, book)
    chosen = [found[p.picture.name] for p in pages(book) if p.picture and p.picture.name in found]
    if not chosen:
        return colored_art("mandala", book.cover_seed, "medium", width_in, height_in, dpi, book.cover_palette)
    width_px, height_px = int(round(width_in * dpi)), int(round(height_in * dpi))
    return wb.collage_png(list(dict.fromkeys(chosen)), width_px, height_px, wb.cover_background(book.cover_palette))


def cover_preview_png(files_root: Path, spec: KdpSpec, book: ColoringBook, width_px: int = 360) -> bytes:
    trim = spec.trim(book.trim_key)
    art = cover_art(files_root, spec, book, trim.width_in, trim.height_in, 72)
    return preview_png(cs.cover_design(book), get_family(cs.FONT_KEY), spec, trim.width_in, trim.height_in,
                       background=art, width_px=width_px)


def default_back_text(book: ColoringBook) -> str:
    book_pages = pages(book)
    topics = list(dict.fromkeys(p.topic.lower() for p in book_pages if p.topic))[:4]
    about = (" about " + cs._join(topics)) if topics else ""
    examples = " ".join(p.question for p in book_pages[:3])
    return (f"{examples} {len(book_pages)} big questions curious kids ask{about}, each answered on its own bright, "
            f"full-color page with a picture, a quick fact and a myth to bust. Written for "
            f"{ages(book).label.lower()}.").strip()


# --------------------------------------------------------------------------------- the files

def _pages_list(numbers: list[int]) -> str:
    shown = ", ".join(map(str, numbers[:12]))
    return shown + (f" and {len(numbers) - 12} more" if len(numbers) > 12 else "")


def render_interior(path: Path, book: ColoringBook, spec: KdpSpec, files_root: Path, *, year: int
                    ) -> tuple[wb.WhyInterior, list[FileCheck]]:
    """Write the interior PDF and return it with the Why book's own checks (pictures, text, facts)."""
    trim = spec.trim(book.trim_key)
    found, broken = pictures_for(files_root, book)
    try:
        interior = wb.render_interior(path, content(book, year=year), spec, trim=trim, paper=book.paper,
                                      family=get_family(cs.FONT_KEY), pictures=found)
    except ValueError as exc:
        raise WhyError(str(exc)) from None
    return interior, checks(book, interior, broken, spec)


def checks(book: ColoringBook, interior: wb.WhyInterior, broken: list[int], spec: KdpSpec) -> list[FileCheck]:
    book_pages = pages(book)
    out: list[FileCheck] = []
    padded = interior.result.padded_pages
    if padded > 4:
        minimum = spec.paper[book.paper].min_pages
        other = (" or choose premium color paper, which allows books from 24 pages"
                 if book.paper == PaperType.STANDARD_COLOR_WHITE else "")
        out.append(FileCheck("Pages of questions", CheckStatus.WARNING,
                             f"{padded} 'Your turn' pages fill the book up to KDP's {minimum}-page minimum for this "
                             f"paper. Add more questions{other}."))
    missing = [i for i, p in enumerate(book_pages, 1) if p.picture is None]
    if missing or broken:
        detail = []
        if missing:
            detail.append(f"question(s) {_pages_list(missing)} have no picture yet")
        if broken:
            detail.append(f"the picture of question(s) {_pages_list(broken)} is missing or changed on disk; upload "
                          "it again")
        out.append(FileCheck("Every question has its picture", CheckStatus.FAIL, "; ".join(detail).capitalize() + "."))
    else:
        out.append(FileCheck("Every question has its picture", CheckStatus.PASS,
                             f"All {len(book_pages)} questions have a picture."))
    dpis = [(i, layout.picture_dpi) for i, layout in enumerate(interior.layouts, 1) if layout.picture_dpi]
    blurry = [i for i, d in dpis if d < wb.SOFT_DPI]
    soft = [i for i, d in dpis if wb.SOFT_DPI <= d < wb.SHARP_DPI]
    if blurry:
        out.append(FileCheck("Pictures print sharp", CheckStatus.FAIL,
                             f"The pictures of question(s) {_pages_list(blurry)} are too small and will print "
                             f"blurry (under {wb.SOFT_DPI} pixels per inch). Make them bigger, 1536 x 1024 pixels "
                             "or more."))
    elif soft:
        out.append(FileCheck("Pictures print sharp", CheckStatus.WARNING,
                             f"The pictures of question(s) {_pages_list(soft)} may print a little soft (under "
                             f"{wb.SHARP_DPI} pixels per inch). KDP's previewer may call them low resolution; you can "
                             "still publish, or upload bigger pictures."))
    elif dpis:
        low = min(d for _, d in dpis)
        out.append(FileCheck("Pictures print sharp", CheckStatus.PASS,
                             f"Every picture has at least {low:.0f} pixels per inch at its printed size."))
    cut = [i for i, layout in enumerate(interior.layouts, 1) if layout.picture_cut > wb.MAX_CROP]
    if cut:
        out.append(FileCheck("Pictures fit their frame", CheckStatus.WARNING,
                             f"The pictures of question(s) {_pages_list(cut)} are a different shape, so their edges "
                             "are cut off. Make them landscape, 3:2 (1536 x 1024)."))
    long = [f"{i} ({layout.overflow[0]})" for i, layout in enumerate(interior.layouts, 1) if layout.overflow]
    out.append(FileCheck("All text fits", CheckStatus.FAIL if long else CheckStatus.PASS,
                         "Too long on question " + "; ".join(long[:8]) + ". Shorten it on the question's page."
                         if long else "Every question, answer and box fits at a readable size."))
    unchecked = [i for i, p in enumerate(book_pages, 1) if not p.checked]
    out.append(FileCheck("Facts checked", CheckStatus.FAIL if unchecked else CheckStatus.PASS,
                         f"You haven't ticked 'I checked the facts' on question(s) {_pages_list(unchecked)}."
                         if unchecked else f"You checked the facts on all {len(book_pages)} questions."))
    leftovers = [(i, found) for i, p in enumerate(book_pages, 1)
                 if (found := find_placeholders(p.text()) + find_boilerplate(p.text()))]
    out.append(FileCheck("No placeholders or AI remarks", CheckStatus.FAIL if leftovers else CheckStatus.PASS,
                         "Question " + "; question ".join(f"{i}: {', '.join(f[:2])}" for i, f in leftovers[:6])
                         if leftovers else "None found."))
    return out
