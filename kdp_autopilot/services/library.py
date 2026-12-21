"""My books (v0.17.3): every book in one place, to open, download as one ZIP, or delete.

A written book is "deleted" by hiding it (its approved versions and history can't be removed; see
book_factory.delete_project) and can be restored. A coloring, puzzle or journal book is deleted for real with its
files, unless it was approved for KDP: then it is hidden the same way, with its files and approval history kept
(coloring.hide_book), and can be restored.
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

from sqlalchemy.orm import Session

from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import production as prod

TEXT = "text"


class LibraryError(ValueError):
    """Shown to the owner as is."""


def slug(title: str) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")
    return (words[:60].rstrip("-") or "book")


def _text_files(session: Session, files_root: Path, project_id: str) -> tuple[str, list[tuple[str, bytes]]]:
    project = bf.get_project(session, project_id)
    title = bf.book_title(project)
    chapters = []
    for chapter in project.manuscript.chapters:
        revision = ms.latest_revision(session, chapter.id)
        if revision is not None:
            chapters.append(revision.content.strip())
    files: list[tuple[str, bytes]] = []
    if chapters:
        files.append((f"{slug(title)}-text.md", (f"# {title}\n\n" + "\n\n".join(chapters) + "\n").encode()))
    version = ms.latest_version(session, project.manuscript.id)
    build = prod.latest_build(session, version.id) if version is not None else None
    if build is not None:
        for asset in prod.build_files(build).values():
            try:
                files.append((asset.filename, prod.read_asset(files_root, asset)))
            except prod.ProductionError:
                continue  # a missing or changed file is left out, never sent as is
    return title, files


def _maker_files(session: Session, files_root: Path, book_id: str) -> tuple[str, list[tuple[str, bytes]]]:
    book = cs.get_book(session, book_id)
    files = []
    for kind in cs.FILE_KINDS:
        try:
            name, data, _ = cs.read_file(files_root, book, kind)
        except cs.ColoringError:
            continue
        files.append((name, data))
    return book.title, files


def book_files(session: Session, files_root: Path, kind: str, book_id: str) -> tuple[str, list[tuple[str, bytes]]]:
    """(title, [(file name, bytes)]): the text (written books) and every made file that is still intact."""
    if kind == TEXT:
        return _text_files(session, files_root, book_id)
    return _maker_files(session, files_root, book_id)


def package(session: Session, files_root: Path, kind: str, book_id: str) -> tuple[str, bytes]:
    """(ZIP file name, ZIP bytes) of a book's files."""
    title, files = book_files(session, files_root, kind, book_id)
    if not files:
        raise LibraryError("Nothing to download yet: write a chapter or make the book files first.")
    out = io.BytesIO()
    seen: set[str] = set()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files:
            base = Path(name).name or "file"
            while base in seen:
                base = "copy-" + base
            seen.add(base)
            archive.writestr(base, data)
    return f"{slug(title)}.zip", out.getvalue()


def has_files(session: Session, files_root: Path, kind: str, book_id: str) -> bool:
    """Something to download (cheap: no files are read)."""
    if kind == TEXT:
        project = bf.get_project(session, book_id)
        return any(ms.latest_revision(session, c.id) is not None for c in project.manuscript.chapters)
    build = cs.last_build(cs.get_book(session, book_id))
    return bool(build and build.get("files"))


def delete(session: Session, files_root: Path, kind: str, book_id: str, *, confirmed: bool) -> str:
    """Delete a book; returns what happened, in plain words."""
    if not confirmed:
        raise LibraryError("Tick the box to confirm that you want to delete this book.")
    try:
        if kind == TEXT:
            project = bf.delete_project(session, book_id, confirmed=True)
            return f"'{bf.book_title(project)}' was deleted. You can restore it under 'Deleted books'."
        from kdp_autopilot.services import coloring_publishing as cp

        book = cs.get_book(session, book_id)
        title = book.title
        if cp.deletion_problem(session, book_id):
            cs.hide_book(session, book)
            return (f"'{title}' was deleted from your books. It was approved for KDP, so its files and approval "
                    "history are kept and you can restore it under 'Deleted books'.")
        cs.delete_book(session, book, files_root)
        return f"'{title}' and its files were deleted."
    except (bf.FactoryError, cs.ColoringError) as exc:
        raise LibraryError(str(exc)) from exc
