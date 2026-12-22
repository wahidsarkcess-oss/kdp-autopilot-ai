"""Proofreading an approved chapter (v0.19.3): grammar and spelling fixes from Claude (copy and paste) or OpenRouter.

The prompt gives the chapter's text and what the rule checks found in it. The answer is a list of exact passages
and their replacements. Each becomes a proposed correction on the approved version, which the owner accepts or
rejects in Quality Control > Corrections: the approved text never changes by itself. A passage that is not found
exactly once in the chapter is left out with a note. Facts, sources and claims are not touched: the prompt forbids
it, and claim review stays with the owner.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.quality.checks import QualityInput, check_grammar, check_spelling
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


class ProofreadError(ValueError):
    """The request or the answer cannot be used. The message is safe to show."""


class _Fix(BaseModel):
    model_config = ConfigDict(extra="ignore")

    find: str = Field(min_length=1, max_length=2000)
    replace: str = Field(max_length=2000)
    why: str = Field(default="", max_length=300)


class _Answer(BaseModel):
    model_config = ConfigDict(extra="ignore")

    fixes: list[_Fix] = Field(default_factory=list, max_length=200)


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


def _json_object(text: str) -> object:
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", re.S)
    candidates = [fenced.group(1)] if fenced else []
    start, end = (text or "").find("{"), (text or "").rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise ProofreadError("The answer has no list of fixes in it (no JSON object was found). Ask again.")


def parse(text: str) -> list[_Fix]:
    try:
        return _Answer.model_validate(_json_object(text)).fixes
    except ValidationError:
        raise ProofreadError("The answer's fixes are not in the expected shape. Ask again.") from None


def apply(session: Session, version_id: int, chapter_id: int, answer: str, *, tool: str = "Claude",
          actor: str = "owner") -> ProofreadResult:
    """Turn the answer into proposed corrections on the approved version. Nothing in the text changes until the
    owner accepts each one."""
    fixes = parse(answer)
    result = ProofreadResult()
    if not fixes:
        return result
    for n, fix in enumerate(fixes[:MAX_FIXES], 1):
        if fix.find.strip() == fix.replace.strip():
            continue
        try:
            row = corr.propose(session, version_id, chapter_id, fix.find, fix.replace, kind="OTHER",
                               summary=f"Proofreading fix from {tool}: {fix.why or 'grammar or spelling'}"[:500],
                               actor=actor)
        except corr.CorrectionError as exc:
            result.skipped.append(f"Fix {n} ('{fix.find[:60]}'): {exc}")
            continue
        result.proposed.append(row.id)
    if len(fixes) > MAX_FIXES:
        result.skipped.append(f"Only the first {MAX_FIXES} fixes were used.")
    record_audit(session, "proofread_fixes_proposed", actor=actor, entity_type="chapter", entity_id=str(chapter_id),
                 details={"version": version_id, "proposed": result.proposed, "skipped": len(result.skipped),
                          "tool": tool[:120]})
    return result
