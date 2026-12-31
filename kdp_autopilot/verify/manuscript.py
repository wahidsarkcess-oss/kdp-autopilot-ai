"""The newest text against what was agreed: the approved outline, and the changes of the editing rounds."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from kdp_autopilot.bookcraft import checks as ck
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import BookText, Status
from kdp_autopilot.bookcraft.checks.structure import _ANSWERS
from kdp_autopilot.factory import additions
from kdp_autopilot.quality.text import ChapterText, sentences
from kdp_autopilot.verify.model import BLOCKER, EDITING, NOTE, SECTIONS, WARNING, Problem as _Problem



def Problem(*args, **more) -> _Problem:  # noqa: N802 - books made before v0.37 have no outline or edits on record, so these only advise there
    return _Problem(*args, **{"old_books": False, **more})


# --- the approved outline -----------------------------------------------------------------------------------------------


def outline_problems(book: BookText, outline: Sequence[dict]) -> list[_Problem]:
    """``outline`` is the approved list of {"id", "title"}; the text must still have those chapters, in that order."""
    if not outline:
        return []
    word = book.kind.chapter_word
    now = dict(zip(book.chapter_ids, book.chapters, strict=False))
    ids = [row["id"] for row in outline]
    out = []
    for row in outline:
        chapter = now.get(row["id"])
        if chapter is None and row["title"] not in book.missing:
            out.append(Problem("outline_missing", SECTIONS, BLOCKER, f"The approved outline has '{row['title']}', but the book has no text for it",
                               "The buyer would miss a part that the plan promised.", f"Write this {word}, or plan the book again without it.", row["title"]))
        elif chapter is not None and " ".join(chapter.title.split()).lower() != " ".join(row["title"].split()).lower():
            out.append(Problem("outline_renamed", SECTIONS, WARNING, f"'{row['title']}' in the approved outline is now called '{chapter.title}'",
                               "The contents page shows the new name.", "Nothing to do if you meant it.", chapter.title, mark=f"renamed {row['id']}"))
    for cid, chapter in now.items():
        if cid not in ids:
            out.append(Problem("outline_added", SECTIONS, WARNING, f"'{chapter.title}' is not in the approved outline", "Nobody approved this part when the book was planned.",
                               "Read it with extra care, or take it out.", chapter.title))
    kept = [cid for cid in book.chapter_ids if cid in ids]
    if kept != [cid for cid in ids if cid in now]:
        out.append(Problem("outline_order", SECTIONS, WARNING, f"The {word}s stand in another order than in the approved outline",
                           "Later parts may rest on things that now come after them.", "Read the book once from start to end."))
    return out


def unfinished(book: BookText) -> list[_Problem]:
    """Chapters that are far too short for their plan, or that end on an announcement of something that never comes."""
    out = []
    for c in book.chapters:
        if _ANSWERS.search(c.title):
            continue
        n = w.count(c.content)
        if c.target_words and c.target_words >= 300 and n < 0.35 * c.target_words:
            out.append(Problem("chapter_thin", SECTIONS, BLOCKER, f"Only {n:,} of about {c.target_words:,} planned words", "It looks unfinished: a part of the text is probably lost.",
                               "Ask Claude for the rest, or write this part again.", c.title, mark="thin", keeps="why this part is meant to be this short"))
        last = c.content.rstrip().split("\n")[-1].strip()
        if re.search(r"[:,;]\W*$", last) and not last.startswith(("|", "#", "[", "```")) or re.search(r"\b(?:to be continued|more on this (?:below|later))\W*$", last, re.I):
            out.append(Problem("chapter_abrupt", SECTIONS, BLOCKER, "It ends by announcing something that does not follow", "The reader sees at once that the end is missing.",
                               "Ask Claude for the rest, or change the last sentence.", c.title, quote=last[-200:]))
    return out


# --- did the agreed edits go in, and did they break anything? ----------------------------------------------------------------

@dataclass(frozen=True)
class Edit:
    """One change an editor proposed, and whether the owner ticked it."""

    chapter: int  # chapter id
    kind: str  # structure / language / fact / proof / continuity
    find: str
    replace: str
    why: str
    taken: bool


def edit_problems(book: BookText, edits: Sequence[Edit]) -> tuple[list[_Problem], int]:
    """(problems, how many agreed changes are really in the text)."""
    texts = dict(zip(book.chapter_ids, book.chapters, strict=False))
    out, there = [], 0
    for e in edits:
        chapter = texts.get(e.chapter)
        if chapter is None:
            continue
        old_there = additions.locate(chapter.content, e.find) is not None
        new_there = bool(e.replace) and additions.locate(chapter.content, e.replace) is not None
        if e.taken and old_there and not new_there and e.find not in e.replace:
            out.append(Problem("edit_lost", EDITING, BLOCKER, "A change you agreed to is not in the text", "The old words would be printed.",
                               f"Change it to: {e.replace[:300]}" if e.replace else "Take these words out.", chapter.title, quote=e.find[:300], detail=e.why))
        elif e.taken:
            there += 1
        elif old_there and e.kind in ("fact", "continuity"):
            out.append(Problem("edit_refused", EDITING, BLOCKER, f"The editor called this {'a wrong fact' if e.kind == 'fact' else 'a contradiction'}, and it was left as it was",
                               "A reader may find the same mistake.", f"The editor's words: {e.replace[:300]}" if e.replace else "The editor would take it out.", chapter.title,
                               quote=e.find[:300], detail=e.why, keeps="why your words are right"))
        elif old_there and e.kind == "structure":
            out.append(Problem("edit_open", EDITING, WARNING, "A change of the editor that you did not take", "It was about how the text is built.",
                               f"The editor's words: {e.replace[:300]}" if e.replace else "The editor would take it out.", chapter.title, quote=e.find[:300], detail=e.why))
    return out, there


# The checks a small change can break. Checks of the whole book's shape are left out: they run on the newest text anyway.
_AFTER_EDIT = {"grammar", "spelling", "spelling_style", "arithmetic", "contradictions", "placeholders", "figures_work", "repeated_passages", "answers_match", "continuity",
               "source_markers", "made_up_authority", "promises", "whole_chapters", "worn_phrases"}
_WHAT = {"grammar": "grammar", "spelling": "spelling", "spelling_style": "spelling", "worn_phrases": "a worn phrase"}


def new_mistakes(book: BookText, before: dict[int, str]) -> tuple[list[_Problem], int]:
    """(what is wrong now and was not before the edits, how many chapters were compared). ``before`` holds the text of the edited chapters
    as it stood before their edits."""
    pairs = list(zip(book.chapter_ids, book.chapters, strict=False))
    changed = {cid for cid, c in pairs if cid in before and before[cid].strip() != c.content.strip()}
    if not changed:
        return [], 0
    old = replace(book, chapters=tuple(ChapterText(c.position, c.title, before.get(cid, c.content), c.target_words) for cid, c in pairs))
    known = {(r.key, f.message, f.quote) for r in ck.run(old, _AFTER_EDIT) for f in r.findings}
    titles = {c.title for cid, c in pairs if cid in changed}
    out = []
    for r in ck.run(book, _AFTER_EDIT):
        if r.status not in (Status.FAIL, Status.WARN, Status.PASS):
            continue
        for f in r.findings:
            if (r.key, f.message, f.quote) in known or (f.chapter and f.chapter not in titles):
                continue
            small = r.key in _WHAT
            out.append(Problem("came_with_edit", EDITING, NOTE if small else WARNING, f"Came in with a correction: {f.message[:1].lower()}{f.message[1:]}",
                               "It was not there before the text was edited.", f.fix or "Correct it in the chapter.", f.chapter, quote=f.quote[:300], mark=f"{r.key} {f.message}"))
    return out[:20], len(changed)


def changed_share(old: str, new: str) -> tuple[int, float]:
    """(words in sentences that are new, their share of the text) since an older text."""
    had = {" ".join(s.split()) for s in sentences(old, items=True)}
    fresh = sum(len(s.split()) for s in sentences(new, items=True) if " ".join(s.split()) not in had)
    return fresh, fresh / max(1, len(new.split()))
