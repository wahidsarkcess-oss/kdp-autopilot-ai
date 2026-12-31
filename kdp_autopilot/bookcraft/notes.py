"""The short notes that keep a long book consistent.

Claude ends an answer with chapters with one line, ``<<<APP NOTES>>>``, and a small JSON object: what each chapter
said, which facts it fixed, which terms and examples it used and what it left open. The app takes the notes off
before the text is saved, keeps them, and shows the ones that matter in the next prompt. When the notes are missing or
broken (an answer that stopped early), the app makes plain ones from the text itself: a book is never blocked by them.
"""

from __future__ import annotations

import json
import re
from collections import Counter

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from kdp_autopilot.bookcraft.plan import _text, _texts
from kdp_autopilot.quality.text import plain_text, prose_paragraphs, sentences

MARK = "<<<APP NOTES>>>"
_MARK = re.compile(r"^[ \t>*`]*<{2,3}\s*APP[ _]NOTES\s*>{2,3}[ \t*`]*$", re.I | re.M)


class ChapterNote(BaseModel):
    model_config = ConfigDict(extra="ignore")

    summary: str = ""
    facts: list[str] = Field(default_factory=list)  # fixed now: ages, places, figures, who knows what
    terms: list[str] = Field(default_factory=list)
    examples: list[str] = Field(default_factory=list)
    open: list[str] = Field(default_factory=list)  # left open for a later chapter
    opening: str = ""  # its first sentence (taken from the text)
    ending: str = ""  # its last sentences (taken from the text)
    made_by_app: bool = False

    @field_validator("facts", "terms", "examples", "open", mode="before")
    @classmethod
    def _list(cls, value: object) -> list[str]:
        return _texts(value, 220)[:12]

    @field_validator("summary", "opening", "ending", mode="before")
    @classmethod
    def _short(cls, value: object) -> str:
        return _text(value, 700)


def split(answer: str) -> tuple[str, dict[str, ChapterNote]]:
    """(the answer without its notes, {chapter title or number as Claude wrote it: its note})."""
    match = None
    for match in _MARK.finditer(answer or ""):
        pass  # the last mark counts
    if match is None:
        return answer, {}
    text, tail = answer[:match.start()].rstrip(), answer[match.end():]
    text = re.sub(r"\n+`{3}(?:json)?\s*$", "", text) if text.count("```") % 2 else text
    start, end = tail.find("{"), tail.rfind("}")
    if start < 0 or end <= start:
        return text, {}
    try:
        data = json.loads(tail[start:end + 1])
    except ValueError:
        return text, {}
    items = data.get("chapters", data) if isinstance(data, dict) else {}
    if isinstance(items, list):
        items = {str(x.get("title") or x.get("chapter") or i): x for i, x in enumerate(items, 1) if isinstance(x, dict)}
    out = {}
    for name, item in (items.items() if isinstance(items, dict) else ()):
        if isinstance(item, dict):
            try:
                out[str(name)] = ChapterNote.model_validate(item)
            except ValidationError:
                continue
    return text, out


def for_chapter(found: dict[str, ChapterNote], position: int, title: str) -> ChapterNote | None:
    wanted = {title.lower().strip(), str(position), f"chapter {position}", f"{position}. {title.lower().strip()}",
              f"chapter {position}: {title.lower().strip()}"}
    for name, note in found.items():
        if name.lower().strip() in wanted:
            return note
    return next(iter(found.values())) if len(found) == 1 else None


def edges(content: str) -> tuple[str, str]:
    """The first sentence of a chapter and its last two (for a natural join and no repeated openings)."""
    paras = prose_paragraphs(content)
    if not paras:
        return "", ""
    first = sentences(plain_text(paras[0]))
    last = sentences(plain_text(paras[-1]))
    return _text(first[0] if first else "", 260), _text(" ".join(last[-2:]), 400)


_NAME = re.compile(r"(?<![.!?\"“] )(?<!^)\b([A-Z][a-z]{2,}(?: [A-Z][a-z]{2,})?)\b", re.M)


def fallback(content: str) -> ChapterNote:
    """Notes made from the text, when Claude's are missing: the start of each part and the names used."""
    paras = prose_paragraphs(content)
    leads = [s[0] for p in paras[:: max(1, len(paras) // 4)] if (s := sentences(plain_text(p)))][:4]
    names = [n for n, c in Counter(_NAME.findall(plain_text("\n\n".join(paras)))).most_common(8) if c > 1]
    return ChapterNote(summary=" ".join(leads)[:600], terms=names, made_by_app=True)


def complete(note: ChapterNote | None, content: str) -> ChapterNote:
    note = note if note is not None and (note.summary or note.facts) else fallback(content)
    opening, ending = edges(content)
    return note.model_copy(update={"opening": opening, "ending": ending})


def story_so_far(notes: list[tuple[int, str, ChapterNote]], *, limit: int = 9000) -> str:
    """What earlier chapters fixed, for the next prompt. The newest chapters keep the most detail."""
    if not notes:
        return ""
    lines, openings, examples = [], [], []
    for i, (position, title, note) in enumerate(notes):
        near = i >= len(notes) - 4
        lines.append(f"{position}. {title}: {note.summary[:600 if near else 220]}")
        facts = note.facts if near else note.facts[:4]
        if facts:
            lines.append("   Fixed facts: " + "; ".join(facts))
        if note.open:
            lines.append("   Left open: " + "; ".join(note.open[:4]))
        if note.opening:
            openings.append(note.opening)
        examples += note.examples
    text = "\n".join(lines)
    while len(text) > limit and len(lines) > 6:
        lines.pop(0)
        text = "\n".join(lines)
    out = ["What earlier chapters already said (keep every fact; do not say it again):", text]
    if openings:
        out += ["First sentences already used (start in a different way):"] + [f"- {o}" for o in dict.fromkeys(openings[-8:])]
    if examples:
        out += ["Examples already used (use new ones):", "- " + "; ".join(dict.fromkeys(examples[-24:]))]
    return "\n".join(out)
