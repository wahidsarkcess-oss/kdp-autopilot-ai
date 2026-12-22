"""Making a short chapter longer (v0.19.5), with Claude (copy and paste) or OpenRouter.

The prompt gives the chapter's text, its brief, the book's reader and the typical chapter length. The answer is the
whole chapter, longer. Every paragraph already in the chapter must still be in it, word for word: an answer that
drops or rewrites existing text is refused. The result becomes ONE proposed correction (the old chapter text ->
the longer one), which the owner accepts or rejects in Quality Control > Corrections; the approved version never
changes by itself, and accepting makes a new version that needs approving again.
"""

from __future__ import annotations

import json
import re
import statistics
from dataclasses import dataclass

from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.db.models import Chapter
from kdp_autopilot.quality.text import words
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.audit import record_audit

SHORT_SHARE = 0.3  # the consistency check's rule: under 30% of the median chapter length
MAX_TARGET = 3000

SYSTEM = (
    "You are the author of this book, adding pages to one of its chapters. Keep every paragraph that is already in "
    "the chapter exactly as it is, word for word and in the same order; add new paragraphs, activities or pages "
    "between or after them. Match the book's format, tone, reading level and spelling (UK spellings stay UK, US "
    "stay US). Write only new, original material: no quotations from other books, songs or poems, no facts, "
    "figures, medical or safety claims, studies, references or brand names. Answer with the whole chapter in "
    "Markdown, starting with its heading, and nothing else."
)


class LengthenError(ValueError):
    """The request or the answer cannot be used. The message is safe to show."""


@dataclass(frozen=True)
class ChapterLength:
    chapter_id: int
    title: str
    text: str
    words: int
    target: int
    median: float

    @property
    def short(self) -> bool:
        return self.words < self.median * SHORT_SHARE


def chapters(session: Session, version_id: int) -> list[ChapterLength]:
    """The version's written chapters with their length and the length to aim for: 90% of the median chapter
    length, or the chapter's own target if that is larger."""
    version = og.get_version(session, version_id)
    found = [(entry, rev) for entry, rev in ms.version_chapters(session, version) if rev is not None]
    if not found:
        return []
    median = statistics.median(len(words(rev.content)) for _, rev in found)
    out = []
    for entry, rev in found:
        chapter = session.get(Chapter, entry["chapter_id"])
        own = chapter.target_words if chapter is not None else None
        target = min(MAX_TARGET, max(own or 0, int(round(median * 0.9))))
        out.append(ChapterLength(entry["chapter_id"], entry["title"], rev.content, len(words(rev.content)), target,
                                 median))
    return out


def _brief(chapter: Chapter | None) -> list[str]:
    if chapter is None:
        return []
    lines = []
    if chapter.brief_purpose:
        lines.append(f"Purpose: {chapter.brief_purpose}")
    for label, raw in (("Points to cover", chapter.brief_points_json), ("Activities", chapter.brief_activities_json)):
        try:
            items = [str(i) for i in json.loads(raw or "[]") if str(i).strip()]
        except (ValueError, TypeError):
            items = []
        if items:
            lines.append(f"{label}: " + "; ".join(items))
    if not lines and chapter.summary:
        lines.append(f"Summary: {chapter.summary}")
    return lines


def request_for(session: Session, version_id: int, chapter_id: int) -> GenerationRequest:
    version = og.get_version(session, version_id)
    match = next((c for c in chapters(session, version_id) if c.chapter_id == chapter_id), None)
    if match is None:
        raise LengthenError("That chapter has no text in this version.")
    if match.words >= match.target:
        raise LengthenError(f"'{match.title}' already has {match.words:,} words, as long as the others "
                            f"(aim: {match.target:,}).")
    manuscript = version.manuscript
    lines = [f"Book: {version.title}" + (f": {version.subtitle}" if version.subtitle else "")]
    if manuscript.age_range:
        lines.append(f"Readers: ages {manuscript.age_range}")
    lines += [f"Chapter: {match.title}", *_brief(session.get(Chapter, chapter_id)), "",
              f"The chapter has {match.words:,} words; the other chapters have about {match.target:,}. Make it about "
              f"{match.target:,} words by adding new material that fits the chapter's purpose and the format "
              "already used (for example more practice pages, tracing rows, words to copy or short activities).",
              "Keep every existing paragraph exactly as written.", "", "CHAPTER TEXT:", match.text]
    tokens = min(8000, int(match.target * 2.2) + 500)
    return GenerationRequest("lengthen", SYSTEM, "\n".join(lines), max_output_tokens=tokens)


def _paragraphs(text: str) -> list[str]:
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", text) if p.strip()]


def clean_answer(text: str) -> str:
    text = (text or "").strip()
    fenced = re.fullmatch(r"```(?:markdown|md)?\s*\n(.*)\n```", text, re.S)
    return (fenced.group(1) if fenced else text).strip()


@dataclass(frozen=True)
class Lengthened:
    correction_id: int
    words_before: int
    words_after: int


def apply(session: Session, version_id: int, chapter_id: int, answer: str, *, tool: str = "Claude",
          actor: str = "owner") -> Lengthened:
    """Check the answer and propose it as one correction. Nothing in the text changes until the owner accepts."""
    match = next((c for c in chapters(session, version_id) if c.chapter_id == chapter_id), None)
    if match is None:
        raise LengthenError("That chapter has no text in this version.")
    new = clean_answer(answer)
    if not new.startswith("#"):
        raise LengthenError("The answer is not a chapter: it should start with the chapter's heading (#). Ask again.")
    flat_new = " ".join(new.split())
    missing = [p for p in _paragraphs(match.text) if p not in flat_new]
    if missing:
        raise LengthenError(f"The answer changed or left out {len(missing)} paragraph(s) that are already in the "
                            f"chapter, for example: '{missing[0][:80]}'. Nothing was proposed; ask again.")
    after = len(words(new))
    if after <= match.words:
        raise LengthenError("The answer is not longer than the chapter. Ask again.")
    try:
        row = corr.propose(session, version_id, chapter_id, match.text.strip(), new, kind="OTHER",
                           summary=f"Chapter made longer by {tool}: {match.words:,} → {after:,} words"[:500],
                           actor=actor)
    except corr.CorrectionError as exc:
        raise LengthenError(str(exc)) from None
    record_audit(session, "chapter_lengthen_proposed", actor=actor, entity_type="chapter", entity_id=str(chapter_id),
                 details={"version": version_id, "correction": row.id, "before": match.words, "after": after,
                          "tool": tool[:120]})
    return Lengthened(row.id, match.words, after)
