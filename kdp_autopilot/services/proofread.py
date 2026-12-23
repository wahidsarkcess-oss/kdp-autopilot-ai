"""Proofreading a chapter (v0.19.3, rebuilt in v0.20): grammar and spelling fixes from OpenRouter or Claude.

The prompt gives the chapter's text and what the rule checks found in it. The answer is a list of passages and
their corrections. ``draft`` reads it generously, the way free models actually answer (other key names, a bare
list, code fences, trailing commas, straight quotes where the book has curly ones), and finds each passage in the
chapter even when the quote marks, dashes or spacing differ. A fix is left out, with a note, when its passage is
not in the chapter or is there more than once, when it overlaps another fix, when it would only change UK spelling
to US, or when it would delete text. Nothing is stored by ``draft``.

``save`` adds the fixes the owner kept: as proposed corrections to decide in Corrections, or accepted and applied
at once as a new manuscript version. The approved text never changes by itself. Facts, sources and claims are not
touched: the prompt forbids it, and claim review stays with the owner.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field

from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.factory import additions as ad
from kdp_autopilot.quality.checks import QualityInput, check_grammar, check_spelling, uk_book
from kdp_autopilot.quality.text import ChapterText
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.quality import load_spelling_allowlist

MAX_FIXES = 40
MAX_CHAPTER_CHARS = 40_000

SYSTEM = (
    "You are a careful proofreader. Fix only real spelling, grammar and punctuation mistakes. Keep the author's "
    "words, meaning, tone, facts, numbers, names, sources and formatting. Do not add or remove content. In "
    "handwriting, phonics and alphabet books, single letters, letter names, letter rows (like 'a a a' or 'z z') "
    "and tracing lines are intentional: leave them. Keep the book's spelling: UK spellings (colour, centre, "
    "recognise, practise) stay UK and US spellings stay US. Answer with one JSON object and nothing else."
)

_FIND = ("find", "original", "old", "from", "before", "text", "error", "incorrect", "wrong", "mistake", "passage",
         "source")
_REPLACE = ("replace", "replacement", "corrected", "correction", "fix", "fixed", "new", "to", "after", "correct",
            "suggestion", "revised")
_WHY = ("why", "reason", "explanation", "note", "issue", "type", "comment")
_LISTS = ("fixes", "corrections", "changes", "edits", "errors", "mistakes", "issues", "items", "suggestions")


class ProofreadError(ValueError):
    """The request or the answer cannot be used. The message is safe to show."""


@dataclass(frozen=True)
class Fix:
    find: str
    replace: str
    why: str = ""


@dataclass(frozen=True)
class Chapter:
    chapter_id: int
    title: str
    text: str
    hints: tuple[str, ...]


@dataclass
class ProofreadResult:
    proposed: list[int] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def chapters(session: Session, version_id: int) -> list[Chapter]:
    """The version's chapters with the grammar and spelling findings of each (the same rule checks as the
    quality report)."""
    version = og.get_version(session, version_id)
    allow = frozenset(load_spelling_allowlist(session))
    out = []
    for entry, rev in ms.version_chapters(session, version):
        if rev is None:
            continue
        data = QualityInput(title=version.title, subtitle=version.subtitle, book_type=None,
                            chapters=[ChapterText(entry["position"], entry["title"], rev.content)],
                            toc_titles=[entry["title"]], spelling_allowlist=allow)
        hints = tuple(e for c in (check_grammar(data), check_spelling(data)) for e in c.evidence)
        out.append(Chapter(entry["chapter_id"], entry["title"], rev.content, hints))
    return out


def request_for(chapter: Chapter) -> GenerationRequest:
    if len(chapter.text) > MAX_CHAPTER_CHARS:
        raise ProofreadError(f"'{chapter.title}' is longer than {MAX_CHAPTER_CHARS:,} characters; proofread it in "
                             "the Manuscript Editor instead.")
    lines = [f"Proofread this chapter: {chapter.title}", ""]
    if chapter.hints:
        lines.append("A rule check found these possible problems (some may be fine in context, such as letter "
                     "names in an alphabet book):")
        lines += [f"- {h}" for h in chapter.hints]
        lines.append("")
    lines += [
        "For each real mistake give the exact passage as it appears in the text (copy enough words, about 4 to 12, "
        "so it appears only once) and the corrected passage. Leave out anything that is already correct.",
        f"At most {MAX_FIXES} fixes.",
        'Answer with exactly: {"fixes": [{"find": "exact passage", "replace": "corrected passage", '
        '"why": "short reason"}]}. If nothing needs fixing, answer {"fixes": []}.',
        "",
        "CHAPTER TEXT:",
        chapter.text,
    ]
    return GenerationRequest("proofread", SYSTEM, "\n".join(lines), max_output_tokens=4000)


def _loads(text: str) -> object:
    for candidate in (text, re.sub(r",\s*([}\]])", r"\1", text)):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise ValueError


def _json(text: str) -> object:
    text = ad.clean_answer(text)
    candidates = []
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = text.find(opener), text.rfind(closer)
        if start != -1 and end > start:
            candidates.append((start, text[start:end + 1]))
    for _, candidate in sorted(candidates):
        try:
            return _loads(candidate)
        except ValueError:
            continue
    raise ProofreadError("The answer has no list of fixes in it (no JSON was found). Ask again.")


def _field(item: dict, names: tuple[str, ...]) -> str | None:
    lowered = {str(k).strip().lower(): v for k, v in item.items()}
    for name in names:
        value = lowered.get(name)
        if isinstance(value, str):
            return value
    return None


def parse(text: str) -> list[Fix]:
    """The fixes in an answer: {"fixes": [...]}, another list name, a bare list or one fix; other key names
    such as original/corrected are understood."""
    data = _json(text)
    if isinstance(data, dict):
        lists = [data[k] for k in data if str(k).lower() in _LISTS and isinstance(data[k], list)]
        others = [v for v in data.values() if isinstance(v, list)]
        if lists:
            data = lists[0]
        elif len(others) == 1:
            data = others[0]
        elif _field(data, _FIND) is not None:
            data = [data]
    if not isinstance(data, list):
        raise ProofreadError("The answer's fixes are not in the expected shape. Ask again.")
    fixes = []
    for item in data:
        if not isinstance(item, dict):
            raise ProofreadError("The answer's fixes are not in the expected shape. Ask again.")
        find, replace = _field(item, _FIND), _field(item, _REPLACE)
        if find is None or replace is None:
            raise ProofreadError("The answer's fixes are not in the expected shape. Ask again.")
        fixes.append(Fix(find[:2000], replace[:2000], (_field(item, _WHY) or "")[:300]))
    return fixes


@dataclass
class FixDraft:
    start: int
    end: int
    original: str
    replacement: str
    why: str


@dataclass
class ProofDraft:
    version_id: int
    chapter_id: int
    title: str
    tool: str
    base_hash: str
    fixes: list[FixDraft]
    skipped: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> ProofDraft:
        return cls(**{**data, "fixes": [FixDraft(**f) for f in data["fixes"]]})


def _chapter_text(session: Session, version_id: int, chapter_id: int) -> tuple[str, str, str]:
    version = og.get_version(session, version_id)
    found = [(entry, rev) for entry, rev in ms.version_chapters(session, version) if rev is not None]
    for entry, rev in found:
        if entry["chapter_id"] == chapter_id:
            book = "\n\n".join(r.content for _, r in found)
            return entry["title"], rev.content, book
    raise ProofreadError("That chapter has no text in this version.")


def draft(session: Session, version_id: int, chapter_id: int, answer: str, *, tool: str = "Claude") -> ProofDraft:
    """The answer's fixes found in the chapter, ready to show. Nothing is stored."""
    title, text, book = _chapter_text(session, version_id, chapter_id)
    fixes = parse(answer)
    uk = uk_book(book)
    kept: list[tuple[int, FixDraft]] = []
    skipped: list[str] = []
    for n, fix in enumerate(fixes[:MAX_FIXES], 1):
        find, replace = fix.find.strip(), fix.replace.strip()
        label = f"Fix {n} ('{find[:60]}')"
        if not find or ad.key(find) == ad.key(replace) and find.replace("’", "'") == replace.replace("’", "'"):
            continue  # nothing to change
        if not replace:
            skipped.append(f"{label}: it would delete text. Delete it yourself in the Manuscript Editor if needed.")
            continue
        span = ad.locate(text, find)
        if span is None:
            times = max(text.count(find), ad.occurrences(text, find))
            skipped.append(f"{label}: that passage appears {times} times in the chapter; the fix needs more words "
                           "around it." if times > 1 else f"{label}: that passage is not in this chapter.")
            continue
        start, end = span
        original = text[start:end]
        replacement = ad.match_quotes(replace, original if re.search(r"[\"'“”‘’]", original) else text)
        if uk:
            replacement, _ = ad.uk_spelling(replacement)
        if replacement == original:
            if uk and replace != original:
                skipped.append(f"{label}: it would only change UK spelling to US.")
            continue
        clash = next((k for k, other in kept if start < other.end and other.start < end), None)
        if clash is not None:
            skipped.append(f"{label}: it overlaps fix {clash}.")
            continue
        kept.append((n, FixDraft(start, end, original, replacement, fix.why.strip())))
    if len(fixes) > MAX_FIXES:
        skipped.append(f"Only the first {MAX_FIXES} fixes were used.")
    kept.sort(key=lambda pair: pair[1].start)
    while kept:  # corrections apply one after another: a fix whose passage is no longer unique at its turn is out
        current, bad = text, None
        for n, fix in kept:
            if current.count(fix.original) != 1:
                bad = n
                break
            current = current.replace(fix.original, fix.replacement, 1)
        if bad is None:
            break
        skipped.append(f"Fix {bad}: an earlier fix makes its passage appear twice.")
        kept = [(n, f) for n, f in kept if n != bad]
    return ProofDraft(version_id, chapter_id, title, tool[:120], _hash(text), [f for _, f in kept], skipped)


@dataclass(frozen=True)
class Saved:
    corrections: list[int]
    version_id: int | None = None
    version_no: int | None = None


def save(session: Session, data: ProofDraft, keep: list[bool], *, apply: bool, actor: str = "owner") -> Saved:
    """Add the kept fixes as proposed corrections; with ``apply`` they are accepted and applied at once as a new
    version."""
    version = og.get_version(session, data.version_id)
    title, text, _ = _chapter_text(session, data.version_id, data.chapter_id)
    if _hash(text) != data.base_hash:
        raise ProofreadError("This preview was made for different chapter text. Make it again.")
    chosen = [f for f, k in zip(data.fixes, keep, strict=True) if k]
    if not chosen:
        raise ProofreadError("Tick at least one fix.")
    if apply:
        latest = ms.latest_revision(session, data.chapter_id)
        if latest is None or latest.content != text:
            raise ProofreadError(f"'{title}' has been edited since version {version.version_no}. Choose the newest "
                                 "version at the top of the page and make the preview again.")
    ids = []
    for fix in chosen:
        try:
            row = corr.propose(session, data.version_id, data.chapter_id, fix.original, fix.replacement,
                               kind="OTHER",
                               summary=f"Proofreading fix from {data.tool}: {fix.why or 'grammar or spelling'}"[:500],
                               actor=actor)
        except corr.CorrectionError as exc:
            raise ProofreadError(f"'{fix.original[:60]}': {exc}") from None
        ids.append(row.id)
    new_version = None
    if apply:
        for correction_id in ids:
            corr.accept(session, correction_id, note="Accepted in the proofreading preview", actor=actor)
        try:
            new_version = corr.apply_accepted(session, version.manuscript.project_id, only=ids, actor=actor)
        except (corr.CorrectionError, ms.ManuscriptError) as exc:
            raise ProofreadError(str(exc)) from None
    record_audit(session, "proofread_fixes_applied" if apply else "proofread_fixes_proposed", actor=actor,
                 entity_type="chapter", entity_id=str(data.chapter_id),
                 details={"version": data.version_id, "proposed": ids, "skipped": len(data.skipped),
                          "tool": data.tool, "new_version": new_version.version_no if new_version else None})
    return Saved(ids, new_version.id if new_version else None, new_version.version_no if new_version else None)


def apply(session: Session, version_id: int, chapter_id: int, answer: str, *, tool: str = "Claude",
          actor: str = "owner") -> ProofreadResult:
    """Every usable fix in the answer as a proposed correction (nothing is accepted or applied)."""
    found = draft(session, version_id, chapter_id, answer, tool=tool)
    if not found.fixes:
        return ProofreadResult([], found.skipped)
    saved = save(session, found, [True] * len(found.fixes), apply=False, actor=actor)
    return ProofreadResult(saved.corrections, found.skipped)
