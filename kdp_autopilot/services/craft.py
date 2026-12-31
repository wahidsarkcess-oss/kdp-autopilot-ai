"""What the app knows about a written book beyond its text: its kind, people, terms, notes and unfinished chapters.

Everything is kept in the settings table under the book's id. No table changes, so an older version of the app still
opens every book, and a backup made before v0.37 can still be restored. A book without a record is treated as the usual
kind of its type, and nothing about its approved text or files changes.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft import notes as nt
from kdp_autopilot.bookcraft import plan as pl
from kdp_autopilot.bookcraft.checks.base import Result
from kdp_autopilot.db.models import Project, UserSetting
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
_CRAFT, _NOTES, _PARTS = "craft:", "craft-notes:", "craft-parts:"


class CraftError(ValueError):
    """A change was refused (shown to the owner as is)."""


def read_setting(session: Session, key: str) -> str | None:
    return session.scalar(select(UserSetting.value).where(UserSetting.key == key))


def write_setting(session: Session, key: str, value: str | None) -> None:
    """Save one row; None removes it."""
    row = session.scalar(select(UserSetting).where(UserSetting.key == key))
    if value is None:
        if row is not None:
            session.delete(row)
    elif row is None:
        session.add(UserSetting(key=key, value=value))
    elif row.value != value:
        row.value = value
    session.flush()


def read_json(session: Session, key: str) -> dict:
    try:
        data = json.loads(read_setting(session, key) or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


# --- the craft record -----------------------------------------------------------------------------------------------

def stored(session: Session, project_id: str) -> pl.Craft | None:
    return pl.load(read_setting(session, _CRAFT + project_id))


def craft_for(session: Session, project: Project) -> pl.Craft:
    """The book's record, or an empty one of the usual kind for its type (books made before v0.37)."""
    return stored(session, project.id) or pl.Craft(kind=k.for_type(project.book_type).key)


def save(session: Session, project_id: str, craft: pl.Craft, *, actor: str = OWNER, what: str = "saved") -> None:
    write_setting(session, _CRAFT + project_id, craft.dump())
    record_audit(session, "book_craft_saved", actor=actor, entity_type="project", entity_id=project_id,
                 details={"kind": craft.kind, "what": what})


def kind_of(session: Session, project: Project) -> k.WrittenKind:
    return craft_for(session, project).spec


def tick_fact(session: Session, project: Project, index: int, checked: bool, note: str = "", *, actor: str = OWNER) -> None:
    craft = craft_for(session, project)
    if not 0 <= index < len(craft.facts):
        raise CraftError("That fact is no longer in the plan.")
    fact = craft.facts[index]
    note = " ".join(note.split())[:300]
    if (fact.checked, fact.note) == (checked, note):
        return
    craft.facts[index] = fact.model_copy(update={"checked": checked, "note": note})
    save(session, project.id, craft, actor=actor, what="fact checked" if checked else "fact opened")


# --- the outline ------------------------------------------------------------------------------------------------------

def outline_rows(project: Project) -> list[tuple[int, str, str, list[str]]]:
    return [(c.id, c.title, c.summary, ms.chapter_points(c)) for c in project.manuscript.chapters]


def fingerprint(project: Project) -> str:
    m = project.manuscript
    text = json.dumps([m.title, m.subtitle, [[c.title, c.summary, ms.chapter_points(c)] for c in m.chapters]], ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def outline_checks(session: Session, project: Project) -> list[Result]:
    return pl.outline_checks(craft_for(session, project), outline_rows(project)) if project.manuscript.chapters else []


def outline_approved(session: Session, project: Project) -> bool:
    craft = stored(session, project.id)
    return craft is not None and craft.approved_outline == fingerprint(project)


def approve_outline(session: Session, project: Project, *, actor: str = OWNER) -> None:
    if not project.manuscript.chapters:
        raise CraftError("Plan the book first.")
    craft = craft_for(session, project)
    craft.approved_outline = fingerprint(project)
    craft.approved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save(session, project.id, craft, actor=actor, what="outline approved")
    from kdp_autopilot.services import verification  # imported here: it reads this module's records
    verification.keep_outline(session, project)


def edit_outline(session: Session, project: Project, changes: dict[int, tuple[str, str]], *, actor: str = OWNER) -> int:
    """New titles and points for chapters that have no text yet: {chapter id: (title, points, one on each line)}."""
    done = 0
    chapters = {c.id: c for c in project.manuscript.chapters}
    titles = {c.id: c.title for c in project.manuscript.chapters}
    for cid, (title, points) in changes.items():
        chapter = chapters.get(cid)
        if chapter is None:
            raise CraftError("That chapter is not part of this book.")
        title = " ".join(title.split())
        if not 2 <= len(title) <= 200:
            raise CraftError("A chapter title needs 2 to 200 characters.")
        rows = [" ".join(x.strip(" -•*").split()) for x in points.splitlines() if x.strip(" -•*")]
        if not rows:
            raise CraftError(f"'{title}' needs at least one point to cover.")
        if (title, rows) == (chapter.title, ms.chapter_points(chapter)):
            continue
        if ms.latest_revision(session, cid) is not None:
            raise CraftError(f"'{chapter.title}' is already written; change its text instead.")
        titles[cid] = title
        chapter.title, chapter.brief_points_json = title, json.dumps(rows[:20])
        chapter.key_points_json = json.dumps(rows[:15])
        done += 1
    if len({t.lower() for t in titles.values()}) != len(titles):
        raise CraftError("Two chapters have the same title.")
    if done:
        session.flush()
        record_audit(session, "outline_edited", actor=actor, entity_type="project", entity_id=project.id, details={"chapters": done})
    return done


# --- notes for consistency, and chapters that stopped halfway --------------------------------------------------------

def notes(session: Session, project_id: str) -> dict[str, nt.ChapterNote]:
    out = {}
    for cid, item in read_json(session, _NOTES + project_id).items():
        try:
            out[cid] = nt.ChapterNote.model_validate(item)
        except ValueError:
            continue
    return out


def save_note(session: Session, project_id: str, chapter_id: int, note: nt.ChapterNote) -> None:
    data = read_json(session, _NOTES + project_id)
    data[str(chapter_id)] = note.model_dump(exclude_defaults=True)
    write_setting(session, _NOTES + project_id, json.dumps(data, ensure_ascii=False))


def story_so_far(session: Session, project: Project, before: int) -> str:
    """What the chapters before this position said (their notes, or notes made from their newest text)."""
    known = notes(session, project.id)
    rows = []
    for c in project.manuscript.chapters:
        if c.position >= before:
            break
        rev = ms.latest_revision(session, c.id)
        if rev is None:
            continue
        rows.append((c.position, c.title, nt.complete(known.get(str(c.id)), rev.content)))
    return nt.story_so_far(rows)


def parts(session: Session, project_id: str) -> dict[int, str]:
    """Chapters whose answer stopped partway: {chapter id: the text so far}."""
    return {int(cid): text for cid, text in read_json(session, _PARTS + project_id).items() if isinstance(text, str) and cid.isdigit()}


def save_part(session: Session, project_id: str, chapter_id: int, text: str | None) -> None:
    data = read_json(session, _PARTS + project_id)
    if text:
        data[str(chapter_id)] = text
    else:
        data.pop(str(chapter_id), None)
    write_setting(session, _PARTS + project_id, json.dumps(data, ensure_ascii=False) if data else None)


def join_part(so_far: str, more: str) -> str:
    """The text so far with its continuation. Words Claude repeated at the join are taken out."""
    lines = more.strip().split("\n")
    if lines and lines[0].startswith("# "):
        more = "\n".join(lines[1:]).strip()
    so_far, more = so_far.rstrip(), more.strip()
    if not more:
        return so_far
    tail = so_far[-1500:]
    for size in range(min(len(tail), len(more), 1200), 24, -1):
        if tail.endswith(more[:size]):
            more = more[size:].lstrip()
            break
    if not more:
        return so_far
    ended = so_far[-1] in ".!?\"”’)*:|" or so_far.split("\n")[-1].startswith("#")
    starts_block = more.startswith(("#", "-", "*", ">", "|", "1.", "```"))
    return so_far + ("\n\n" if ended or starts_block else " ") + more
