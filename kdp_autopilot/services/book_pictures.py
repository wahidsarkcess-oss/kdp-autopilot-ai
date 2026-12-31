"""Pictures for the pages or chapters of a written book: drawn by Claude as shapes, or the owner's own files.

Kept as files in ``<data>/pictures/<book id>/`` (so they are part of every backup and of the online copy), named by
their own fingerprint, with a small list in the settings table saying which page each belongs to.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image
from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.db.models import Project
from kdp_autopilot.factory.prompts import SYSTEM_RULES
from kdp_autopilot.files import UploadError
from kdp_autopilot.production import svg_art
from kdp_autopilot.production.images import check_image_upload
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
_KEY, FOLDER = "craft-pictures:", "pictures"
PER_ANSWER = 3
DRAWN, OWN = "drawn", "own"


class PictureError(ValueError):
    """A picture was refused (shown to the owner as is)."""


@dataclass(frozen=True)
class PagePicture:
    chapter_id: int
    sha: str
    kind: str  # drawn (SVG kept as text) or own (JPEG)
    width: int
    height: int

    @property
    def filename(self) -> str:
        return f"{self.sha}.{'svg' if self.kind == DRAWN else 'jpg'}"


def pictures(session: Session, project_id: str) -> dict[int, PagePicture]:
    out = {}
    for cid, row in cr.read_json(session, _KEY + project_id).items():
        try:
            out[int(cid)] = PagePicture(int(cid), row["sha"], row["kind"], int(row["w"]), int(row["h"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _folder(files_root: Path, project_id: str) -> Path:
    base = (Path(files_root) / FOLDER).resolve()
    path = (base / project_id).resolve()
    if base not in path.parents:
        raise PictureError("That book has an unsafe id.")
    return path


def _store(session: Session, files_root: Path, project_id: str, chapter_id: int, kind: str, data: bytes, size: tuple[int, int],
           actor: str) -> PagePicture:
    row = PagePicture(chapter_id, hashlib.sha256(data).hexdigest(), kind, *size)
    folder = _folder(files_root, project_id)
    path = folder / row.filename
    if not path.exists():
        folder.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    known = cr.read_json(session, _KEY + project_id)
    known[str(chapter_id)] = {"sha": row.sha, "kind": kind, "w": size[0], "h": size[1]}
    cr.write_setting(session, _KEY + project_id, json.dumps(known))
    record_audit(session, "book_picture_saved", actor=actor, entity_type="project", entity_id=project_id,
                 details={"chapter": chapter_id, "kind": kind, "sha256": row.sha})
    return row


def _chapter(project: Project, chapter_id: int):
    found = next((c for c in project.manuscript.chapters if c.id == chapter_id), None)
    if found is None:
        raise PictureError("That page is not part of this book.")
    return found


def save_drawing(session: Session, files_root: Path, project: Project, chapter_id: int, source: str, *, actor: str = OWNER) -> PagePicture:
    _chapter(project, chapter_id)
    try:
        drawing = svg_art.check(source)
        if svg_art.is_blank(svg_art.picture(source, 200)):
            raise PictureError("the drawing is empty.")
    except svg_art.ArtError as exc:
        raise PictureError(str(exc)) from None
    return _store(session, files_root, project.id, chapter_id, DRAWN, drawing.source.encode("utf-8"),
                  (round(drawing.width), round(drawing.height)), actor)


def save_upload(session: Session, files_root: Path, project: Project, chapter_id: int, name: str, data: bytes, *, rights: bool,
                actor: str = OWNER) -> PagePicture:
    _chapter(project, chapter_id)
    if not rights:
        raise PictureError("Tick the box to say that you may use this picture in a book you sell.")
    try:
        checked = check_image_upload(name, data)
    except UploadError as exc:
        raise PictureError(str(exc)) from None
    image = Image.open(io.BytesIO(checked.png)).convert("RGB")
    out = io.BytesIO()
    image.save(out, "JPEG", quality=93, dpi=(300, 300))
    return _store(session, files_root, project.id, chapter_id, OWN, out.getvalue(), image.size, actor)


def remove(session: Session, project_id: str, chapter_id: int, *, actor: str = OWNER) -> None:
    """Take a picture off its page. Its file stays, so files that were already made can always be explained."""
    known = cr.read_json(session, _KEY + project_id)
    if known.pop(str(chapter_id), None) is not None:
        cr.write_setting(session, _KEY + project_id, json.dumps(known) if known else None)
        record_audit(session, "book_picture_removed", actor=actor, entity_type="project", entity_id=project_id, details={"chapter": chapter_id})


def read(files_root: Path, project_id: str, row: PagePicture, width_px: int = 2640) -> bytes:
    """The picture as JPEG: a drawing is drawn at the size asked for, an own picture is given as it is."""
    path = _folder(files_root, project_id) / row.filename
    try:
        data = path.read_bytes()
    except OSError:
        raise PictureError("A picture of this book is missing from the data folder. Add it again.") from None
    if hashlib.sha256(data).hexdigest() != row.sha:
        raise PictureError("A picture of this book changed on disk. Add it again.")
    return svg_art.picture(data.decode("utf-8"), width_px) if row.kind == DRAWN else data


def for_build(session: Session, files_root: Path, project: Project) -> dict[int, bytes]:
    """{chapter position: picture} for the book files."""
    rows = pictures(session, project.id)
    return {c.position: read(files_root, project.id, rows[c.id]) for c in project.manuscript.chapters if c.id in rows}


# --- asking Claude for drawings ----------------------------------------------------------------------------------------

def waiting(session: Session, project: Project) -> list[int]:
    have = pictures(session, project.id)
    return [c.id for c in project.manuscript.chapters if c.id not in have]


def drawing_request(session: Session, project: Project, chapter_ids: list[int], *, wish: str = "") -> GenerationRequest:
    craft = cr.craft_for(session, project)
    chosen = [c for c in project.manuscript.chapters if c.id in chapter_ids]
    if not chosen:
        raise PictureError("Every page has its picture.")
    first = next((r for r in pictures(session, project.id).values() if r.kind == DRAWN), None)
    people = "\n".join(f"- {p.name}: {p.looks or p.role}" for p in craft.characters) or "- no fixed characters"
    pages = []
    for c in chosen:
        rev = ms.latest_revision(session, c.id)
        words = " ".join((rev.content if rev else "").split("\n", 1)[-1].split())[:500]
        pages.append(f"PICTURE {c.position} ({c.title})\nShows: {craft.chapter(c.id).picture or c.summary}\nWords on the facing page: {words}")
    known = ("\nYou drew earlier pictures of this book in this chat or another one. Keep exactly the same characters, colors and line."
             if first else "")
    more = f"\nThe author's own wish: {wish.strip()}" if wish.strip() else ""
    prompt = f"""Task: draw {len(chosen)} picture(s) for a children's picture book as SVG code. They are printed as full pages, so they must be complete, warm and well composed, not icons.

Book: {project.manuscript.title}
Ages: {project.manuscript.age_range or '4-7'}
Place: {craft.setting or 'as in the text'}
Characters (the same shapes, sizes and colors in every picture):
{people}{known}{more}

{chr(10).join(pages)}

How to draw:
- viewBox="0 0 1000 1000". The page is square and trimmed: fill the whole square with the background and keep faces and anything important between 90 and 910.
- Plan it in layers: sky or wall, far things, ground, main characters large (about half the height), something small in front. Show the feeling with eyebrows, eyes, mouth and pose.
- 60 to 200 simple shapes for each picture: path, circle, ellipse, rect, line, polygon, g, and use with ids. Rounded shapes, 2 or 3 tones for each thing, soft shadows as see-through shapes.
- One set of 8 to 10 colors for the whole book; dark lines (#3b2f2f, about 6 wide, round ends) around the characters.
- No text, letters, numbers, images, scripts, style blocks, filters, fonts or links. Put colors straight on the shapes.
- Invent every character yourself; nothing that looks like a known character or another artist's style.

For each picture write the line "PICTURE number" and then one <svg>...</svg>. Nothing else."""
    return GenerationRequest("PICTURES", SYSTEM_RULES, prompt, max_output_tokens=30_000)


@dataclass
class DrawingResult:
    saved: list[str]
    problems: list[str]


def apply_drawings(session: Session, files_root: Path, project: Project, chapter_ids: list[int], answer: str, *, actor: str = OWNER
                   ) -> DrawingResult:
    import re

    found = list(re.finditer(r"<svg\b.*?</svg\s*>", answer or "", re.S | re.I))
    if not found:
        raise PictureError("No finished drawing was found. Copy Claude's whole answer, up to the last </svg>.")
    chosen = [c for c in project.manuscript.chapters if c.id in chapter_ids]
    by_position = {c.position: c for c in project.manuscript.chapters}
    result, used, at = DrawingResult([], []), set(), 0
    for i, m in enumerate(found):
        label = re.findall(r"PICTURE\s+(\d+)", answer[at:m.start()], re.I)
        at = m.end()
        chapter = by_position.get(int(label[-1])) if label else (chosen[i] if i < len(chosen) else None)
        if chapter is None or chapter.id in used or chapter.id not in chapter_ids:
            result.problems.append("One drawing belongs to no page that was asked for, so it was left out.")
            continue
        try:
            save_drawing(session, files_root, project, chapter.id, m.group(0), actor=actor)
        except PictureError as exc:
            result.problems.append(f"'{chapter.title}' was not saved: {exc}")
            continue
        used.add(chapter.id)
        result.saved.append(chapter.title)
    if len(re.findall(r"<svg\b", answer, re.I)) > len(found):
        result.problems.append("The last drawing stopped halfway. It is asked for again.")
    return result


