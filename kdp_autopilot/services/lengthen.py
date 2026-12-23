"""Making a chapter longer (v0.20), with OpenRouter or Claude (copy and paste).

1. ``chapters`` lists the version's chapters with their length and a length to aim for.
2. ``request_for`` asks for ONLY the new paragraphs, each group placed with a ``>>> AFTER P3`` line, for the
   chapter shown with numbered paragraphs, with the owner's optional wishes ("more three-letter words").
3. ``draft`` reads the answer with ``factory.additions``. Whatever comes back (new paragraphs, or the whole chapter
   with small changes, code fences or remarks around it) only the NEW parts are kept, in the book's quote marks
   and UK or US spelling. The chapter's own text is never taken from the answer. Nothing is stored.
4. ``save`` adds the parts the owner kept: as proposed corrections to decide in Corrections, or accepted and
   applied at once as a new manuscript version. An approved version never changes; the new one is approved again.
"""

from __future__ import annotations

import hashlib
import json
import re
import statistics
from dataclasses import asdict, dataclass, field

from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.db.models import Chapter
from kdp_autopilot.factory import additions as ad
from kdp_autopilot.factory.chapter_checks import word_count
from kdp_autopilot.quality.checks import uk_book
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.audit import record_audit

SHORT_SHARE = 0.3  # the consistency check's rule: under 30% of the median chapter length
MAX_TARGET = 6000
MAX_NEW_WORDS = 2500  # about what one request can write; press again for more
MAX_GUIDANCE = 500

SYSTEM = (
    "You are the author of this book, writing extra pages for one of its chapters. Write only NEW material: never "
    "repeat, rewrite or correct the existing text. Match the chapter's format, tone, reading level and spelling "
    "(UK spellings stay UK, US stay US). Write original material only: no quotations from other books, songs or "
    "poems, and no facts, figures, studies, references, medical or safety claims, or brand names. No notes to the "
    "author, no headings that start with a single #, and no placeholders in square brackets: where the reader "
    "writes, use a writing line such as ____________."
)


class LengthenError(ValueError):
    """The request or the answer cannot be used. The message is safe to show."""


@dataclass(frozen=True)
class ChapterLength:
    chapter_id: int
    title: str
    text: str
    words: int
    aim: int  # 90% of the median chapter, or the chapter's own target if larger
    median: float

    @property
    def short(self) -> bool:
        return self.words < self.median * SHORT_SHARE

    @property
    def default_target(self) -> int:
        """The length to suggest: the aim, or a quarter more for a chapter that already reaches it."""
        target = self.aim if self.words < self.aim - 25 else self.words + max(100, round(self.words * 0.25))
        return min(MAX_TARGET, target)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def chapters(session: Session, version_id: int) -> list[ChapterLength]:
    """The version's written chapters with their length and the length to aim for."""
    version = og.get_version(session, version_id)
    found = [(entry, rev) for entry, rev in ms.version_chapters(session, version) if rev is not None]
    if not found:
        return []
    median = statistics.median(word_count(rev.content) for _, rev in found)
    out = []
    for entry, rev in found:
        chapter = session.get(Chapter, entry["chapter_id"])
        own = chapter.target_words if chapter is not None else None
        aim = min(MAX_TARGET, max(own or 0, int(round(median * 0.9))))
        out.append(ChapterLength(entry["chapter_id"], entry["title"], rev.content, word_count(rev.content), aim,
                                 median))
    return out


def _chapter(session: Session, version_id: int, chapter_id: int) -> ChapterLength:
    match = next((c for c in chapters(session, version_id) if c.chapter_id == chapter_id), None)
    if match is None:
        raise LengthenError("That chapter has no text in this version.")
    return match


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


def numbered(text: str) -> str:
    """The chapter with its paragraphs numbered [P1], [P2]… as the prompt shows it."""
    return "\n\n".join(f"[P{i}] {b.text}" for i, b in enumerate(ad.blocks(text), 1))


def request_for(session: Session, version_id: int, chapter_id: int, *, target: int,
                guidance: str = "") -> GenerationRequest:
    version = og.get_version(session, version_id)
    match = _chapter(session, version_id, chapter_id)
    if target <= match.words + 20:
        raise LengthenError(f"Choose a length above the chapter's {match.words:,} words.")
    target = min(target, MAX_TARGET)
    new_words = min(target - match.words, MAX_NEW_WORDS)
    guidance = " ".join((guidance or "").split())[:MAX_GUIDANCE]
    manuscript = version.manuscript
    others = [c.title for c in chapters(session, version_id) if c.chapter_id != chapter_id]
    lines = [f"Book: {version.title}" + (f": {version.subtitle}" if version.subtitle else "")]
    if manuscript.age_range:
        lines.append(f"Readers: ages {manuscript.age_range}")
    lines += [f"Chapter to add to: {match.title}", *_brief(session.get(Chapter, chapter_id))]
    if others:
        lines.append("Other chapters of the book (do not repeat what they cover): " + "; ".join(others))
    lines += ["", f"The chapter has {match.words:,} words. Write about {new_words:,} NEW words for it, in the same "
                  "format as the pages already there (for example more practice pages, tracing rows, words to copy "
                  "or short activities), fitting the chapter's purpose."]
    if guidance:
        lines.append(f"What the author would like added: {guidance}")
    lines += ["",
              "Each paragraph of the chapter is numbered [P1], [P2]… below. Answer ONLY with the new paragraphs. "
              "Before each group of new paragraphs, write one line saying where it goes, either",
              ">>> AFTER P3", "(to put it after paragraph P3) or", ">>> AT THE END",
              "Do not copy the existing paragraphs or the [P] numbers, and add nothing else.", "",
              "THE CHAPTER:", numbered(match.text)]
    tokens = min(8000, max(1200, int(new_words * 2.6) + 600))
    return GenerationRequest("lengthen", SYSTEM, "\n".join(lines), max_output_tokens=tokens)


@dataclass
class DraftPart:
    after: int  # index of the chapter paragraph it goes after
    anchor: str  # the start of that paragraph, to show where it goes
    text: str
    words: int


@dataclass
class Draft:
    version_id: int
    chapter_id: int
    title: str
    tool: str
    base_hash: str
    words_before: int
    parts: list[DraftPart]
    notes: list[str] = field(default_factory=list)
    mode: str = "additions"

    @property
    def words_added(self) -> int:
        return sum(p.words for p in self.parts)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Draft:
        return cls(**{**data, "parts": [DraftPart(**p) for p in data["parts"]]})


_MARKS = re.compile(r"^\s*(?:#{1,6}\s+|[-*+•]\s+|\d+[.)]\s+|>\s*)|[*_`~]+")


def _anchor(text: str) -> str:
    """The start of a paragraph as the owner wrote it (without Markdown marks), to say where a part goes."""
    words = _MARKS.sub("", " ".join(text.split())).split()
    return " ".join(words[:10]) + (" …" if len(words) > 10 else "")


def draft(session: Session, version_id: int, chapter_id: int, answer: str, *, tool: str = "Claude") -> Draft:
    """The new parts in an answer, ready to show. Nothing is stored."""
    version = og.get_version(session, version_id)
    match = _chapter(session, version_id, chapter_id)
    if not (answer or "").strip():
        raise LengthenError("The answer is empty. Paste the whole answer, or ask again.")
    book = "\n\n".join(rev.content for _, rev in ms.version_chapters(session, version) if rev is not None)
    plan = ad.plan_additions(match.text, answer, uk=uk_book(book))
    if not plan.parts:
        raise LengthenError("The answer has no new pages to add: it only repeated the chapter, or had nothing "
                            "usable in it. Ask again.")
    paragraphs = ad.blocks(match.text)
    parts = [DraftPart(p.after, _anchor(paragraphs[p.after].text), p.text, word_count(p.text)) for p in plan.parts]
    return Draft(version_id, chapter_id, match.title, tool[:120], _hash(match.text), match.words, parts, plan.notes,
                 plan.mode)


@dataclass(frozen=True)
class Saved:
    corrections: list[int]
    words_before: int
    words_after: int
    version_id: int | None = None
    version_no: int | None = None


def save(session: Session, data: Draft, texts: list[str | None], *, apply: bool, actor: str = "owner") -> Saved:
    """Add the kept parts: ``texts`` has, for each draft part, its (possibly edited) text or None to leave it out.
    With ``apply`` the corrections are accepted and applied at once as a new version; otherwise they wait in
    Corrections."""
    version = og.get_version(session, data.version_id)
    match = _chapter(session, data.version_id, data.chapter_id)
    if _hash(match.text) != data.base_hash:
        raise LengthenError("This preview was made for different chapter text. Make it again.")
    latest = ms.latest_revision(session, data.chapter_id)
    if latest is None or latest.content != match.text:
        raise LengthenError(f"'{data.title}' has been edited since version {version.version_no}. Choose the newest "
                            "version at the top of the page and make the preview again.")
    kept = [ad.Part(part.after, (text or "").strip()) for part, text in zip(data.parts, texts, strict=True)
            if (text or "").strip()]
    if not kept:
        raise LengthenError("Tick at least one new part to add.")
    pairs = ad.correction_groups(match.text, kept)
    after_words = word_count(ad.insert_parts(match.text, kept))
    ids = []
    for n, (old, new) in enumerate(pairs, 1):
        summary = f"Chapter made longer by {data.tool}: {match.words:,} → {after_words:,} words"
        if len(pairs) > 1:
            summary += f" (part {n} of {len(pairs)})"
        try:
            row = corr.propose(session, data.version_id, data.chapter_id, old, new, kind="OTHER",
                               summary=summary[:500], actor=actor)
        except corr.CorrectionError as exc:
            raise LengthenError(str(exc)) from None
        ids.append(row.id)
    new_version = None
    if apply:
        for correction_id in ids:
            corr.accept(session, correction_id, note="Added from the 'Make a chapter longer' preview", actor=actor)
        try:
            new_version = corr.apply_accepted(session, version.manuscript.project_id, only=ids, actor=actor)
        except (corr.CorrectionError, ms.ManuscriptError) as exc:
            raise LengthenError(str(exc)) from None
    record_audit(session, "chapter_lengthened" if apply else "chapter_lengthen_proposed", actor=actor,
                 entity_type="chapter", entity_id=str(data.chapter_id),
                 details={"version": data.version_id, "corrections": ids, "before": match.words, "after": after_words,
                          "parts": len(kept), "tool": data.tool,
                          "new_version": new_version.version_no if new_version else None})
    return Saved(ids, match.words, after_words, new_version.id if new_version else None,
                 new_version.version_no if new_version else None)
