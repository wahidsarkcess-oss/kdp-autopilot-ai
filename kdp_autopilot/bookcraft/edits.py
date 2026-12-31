"""One editing round: what an editor of this kind of book is asked, and how the answer is read and applied.

One copy and paste covers four stages at once (developmental, copy, fact and last proofreading) for as many chapters
as fit in a chat answer. The editor quotes the exact words, so every change is found again in the text or refused:
nothing is ever replaced by guesswork. Ratings count only when they come with words that are really in the book.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.factory import additions
from kdp_autopilot.factory.guards import find_boilerplate, find_placeholders

WORDS_PER_ROUND = 9000  # text sent in one round; the answer is much shorter than the text
MAX_FIXES = 60
AREAS = {"content": k.CONTENT, "structure": k.STRUCTURE, "audience": k.AUDIENCE, "readability": k.READABILITY}
FIX_KINDS = ("structure", "language", "fact", "proof", "continuity")


def editor_prompt(kind: k.WrittenKind, *, book: str, bible: str, found: Sequence[str],
                  chapters: Sequence[tuple[int, str, str]], earlier: str = "") -> str:
    questions = "\n".join(f"- {q}" for q in kind.editing)
    known = "\n".join(f"- {f}" for f in found[:25]) or "- nothing"
    texts = "\n\n".join(f"===== {kind.chapter_word.upper()} {n}: {title} =====\n{text}" for n, title, text in chapters)
    return f"""Task: edit part of a finished draft. You are a demanding editor of this kind of book ({kind.label}), not its writer. Be exact and unimpressed: a weak page is worth more to find than a good page is to praise.

{book}
{bible}
{earlier}

Read the whole text below, then work through it four times:
1. Structure: {questions.replace(chr(10), chr(10) + '   ')}
2. Language: worn phrases, filler, sentences that say nothing, clumsy or repeated wording, a wrong tone for the reader.
3. Facts: anything stated as fact that is wrong, doubtful or needs a source; numbers that do not add up; anything that contradicts another place. Never add a fact, a figure or a source yourself.
4. Proof: spelling, grammar, punctuation, numbering, wrong names.

The app's own checks already found:
{known}

Reply in exactly this form, with no other words. Copy FIND word for word from the text (one sentence or a short passage that appears only once). REPLACE holds the finished new words, or DELETE.

=== RATINGS ===
content: 0-10 | the exact words that show it best or worst
structure: 0-10 | the exact words
audience: 0-10 | the exact words
readability: 0-10 | the exact words
=== FIX 1 | {kind.chapter_word} 1 | language ===
FIND: the exact words
REPLACE: the new words
WHY: a few words
=== REWRITE 1 | {kind.chapter_word} 2 | the heading of the part ===
WHY: what is wrong with this part, when single changes are not enough
=== FACT 1 | {kind.chapter_word} 1 ===
FIND: the exact words
CHECK: what the author must look up

The kind of a FIX is one of: {', '.join(FIX_KINDS)}. Give the fixes that matter most first, at most {MAX_FIXES}. A 7 is good published work, a 10 is rare. If a {kind.chapter_word} needs nothing, leave it out.

{texts}"""


@dataclass(frozen=True)
class Fix:
    chapter: int  # its number in the book
    kind: str
    find: str
    replace: str  # "" = delete
    why: str


@dataclass(frozen=True)
class Rewrite:
    chapter: int
    heading: str
    why: str


@dataclass(frozen=True)
class FactNote:
    chapter: int
    find: str
    check: str


@dataclass(frozen=True)
class Rating:
    area: str  # one of AREAS
    score: float  # 0 to 100
    quote: str


@dataclass
class EditorAnswer:
    ratings: list[Rating] = field(default_factory=list)
    fixes: list[Fix] = field(default_factory=list)
    rewrites: list[Rewrite] = field(default_factory=list)
    facts: list[FactNote] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.ratings or self.fixes or self.rewrites or self.facts)


_BLOCK = re.compile(r"^[ \t>*#`]*={2,}\s*(RATINGS|FIX|REWRITE|FACT)\b([^\n=]*?)\s*={2,}[ \t*`]*$", re.I | re.M)
_FIELD = re.compile(r"^[ \t*]*(FIND|REPLACE|WHY|CHECK)[ \t*]*:[ \t*]*", re.I | re.M)
_RATING = re.compile(r"^[\s*\-]*(content|structure|audience|readability)[\s*]*:?\s*(\d{1,2}(?:\.\d)?)\s*(?:/\s*10)?\s*"
                     r"(?:[|:\u2013\u2014-]\s*(.*))?$", re.I)


def _fields(body: str) -> dict[str, str]:
    marks = list(_FIELD.finditer(body))
    out = {}
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
        out.setdefault(m.group(1).lower(), body[m.end():end].strip())
    return out


def _unquote(text: str) -> str:
    text = text.strip().strip("`").strip()
    pairs = (('"', '"'), ("“", "”"), ("«", "»"))
    for a, b in pairs:
        if len(text) > 2 and text.startswith(a) and text.endswith(b) and a not in text[1:-1] and b not in text[1:-1]:
            return text[1:-1].strip()
    return text


def read_answer(answer: str) -> EditorAnswer:
    out = EditorAnswer()
    text = (answer or "").replace("\r\n", "\n")
    marks = list(_BLOCK.finditer(text))
    for i, m in enumerate(marks):
        body = text[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(text)].strip()
        what, rest = m.group(1).upper(), [p.strip() for p in m.group(2).split("|")]
        number = next((int(n.group(0)) for p in rest[1:] if (n := re.search(r"\d+", p))), None)
        if what == "RATINGS":
            for line in body.splitlines():
                if r := _RATING.match(line.strip()):
                    score = min(10.0, float(r.group(2)))
                    out.ratings.append(Rating(AREAS[r.group(1).lower()], score * 10, _unquote(r.group(3) or "")))
            continue
        parts = _fields(body)
        label = f"{what.title()} {rest[0] if rest and rest[0] else i + 1}"
        if number is None:
            out.problems.append(f"{label} does not say which chapter it is about.")
            continue
        if what == "FIX":
            find, new = _unquote(parts.get("find", "")), parts.get("replace")
            if not find or new is None:
                out.problems.append(f"{label} has no FIND or no REPLACE.")
                continue
            quoted = find != parts["find"].strip()
            new = "" if re.fullmatch(r"\W*DELETE\W*", new) else _unquote(new) if quoted else new.strip()
            kind = next((p.lower() for p in rest[2:] if p.lower() in FIX_KINDS), "language")
            out.fixes.append(Fix(number, kind, find, new, " ".join(parts.get("why", "").split())[:300]))
        elif what == "REWRITE":
            heading = rest[2] if len(rest) > 2 else ""
            out.rewrites.append(Rewrite(number, heading.strip("# "), " ".join(parts.get("why", body).split())[:600]))
        else:
            find = _unquote(parts.get("find", ""))
            if find:
                out.facts.append(FactNote(number, find, " ".join(parts.get("check", "").split())[:400]))
    out.fixes = out.fixes[:MAX_FIXES * 2]
    return out


@dataclass(frozen=True)
class Planned:
    """A fix with the place it goes, or the reason it can't be used."""

    fix: Fix
    ok: bool
    reason: str = ""


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+(?:[.,]\d+)?", text))


def plan_fixes(texts: dict[int, str], fixes: Sequence[Fix], *, protected: Sequence[str] = ()) -> list[Planned]:
    """Which fixes can go in: the words must be in that chapter once, and the new words must bring no new figure,
    no source marker and no assistant's remark."""
    out, taken = [], {}
    for fix in fixes:
        text = texts.get(fix.chapter)
        if text is None:
            out.append(Planned(fix, False, "That chapter was not part of this round."))
            continue
        times = additions.occurrences(text, fix.find)
        if times != 1:
            out.append(Planned(fix, False, "Those words are not in the chapter." if not times
                               else f"Those words are in the chapter {times} times, so it is not clear which is meant."))
            continue
        if fix.replace == fix.find:
            out.append(Planned(fix, False, "The new words are the same."))
            continue
        if find_placeholders(fix.replace) or find_boilerplate(fix.replace) or "[source needed" in fix.replace.lower():
            out.append(Planned(fix, False, "The new words hold a placeholder or a remark of the assistant."))
            continue
        new = _numbers(fix.replace) - _numbers(fix.find) - _numbers(text)
        if new and fix.kind != "proof":
            out.append(Planned(fix, False, f"It adds a figure that is not in the book ({', '.join(sorted(new)[:3])})."))
            continue
        if fix.replace.count("\n#") or fix.replace.startswith("# "):
            out.append(Planned(fix, False, "It would change the chapter's heading."))
            continue
        span = additions.locate(text, fix.find)
        if span is None or any(a < span[1] and span[0] < b for a, b in taken.get(fix.chapter, [])):
            out.append(Planned(fix, False, "It overlaps another change."))
            continue
        taken.setdefault(fix.chapter, []).append(span)
        out.append(Planned(fix, True))
    return out


def apply_fixes(text: str, fixes: Sequence[Fix]) -> str:
    """The chapter with its fixes put in (all of them already checked by ``plan_fixes``)."""
    spans = sorted(((additions.locate(text, f.find), f) for f in fixes), key=lambda x: x[0][0] if x[0] else -1,
                   reverse=True)
    for span, fix in spans:
        if span is None:
            continue
        new = additions.match_quotes(fix.replace, text) if fix.replace else ""
        text = text[:span[0]] + new + text[span[1]:]
    text = re.sub(r"[ \t]{2,}(?=\S)", " ", text) if any(not f.replace for f in fixes) else text
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def proven_ratings(ratings: Sequence[Rating], text: str) -> list[Rating]:
    """Only the ratings whose quoted words are really in the book."""
    return [r for r in ratings if len(r.quote.split()) >= 3 and additions.locate(text, r.quote) is not None]


# --- the parts of a chapter, for writing one of them again ----------------------------------------------------------

@dataclass(frozen=True)
class Section:
    index: int
    heading: str  # "" for the words before the first heading
    start: int
    end: int
    words: int


def sections(content: str) -> list[Section]:
    """The ## parts of a chapter; a chapter without headings is cut at its scene breaks (***), or is one part."""
    lines = content.split("\n")
    offset, marks, fence = 0, [], False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```"):
            fence = not fence
        if not fence and i and (m := re.match(r"^##\s+(.*?)\s*#*$", stripped)):
            marks.append((offset, m.group(1)))
        offset += len(line) + 1
    first = content.find("\n") + 1 if content.startswith("# ") else 0
    if not marks:
        for m in re.finditer(r"^\s*(?:\*\s*\*\s*\*|\*{3,}|-{3,}|#)\s*$", content[first:], re.M):
            marks.append((first + m.end(), ""))
    points = [(first, "")] + marks
    out = []
    for i, (start, heading) in enumerate(points):
        end = points[i + 1][0] if i + 1 < len(points) else len(content)
        body = content[start:end]
        if body.strip():
            out.append(Section(len(out), heading, start, end, len(body.split())))
    return out


def replace_section(content: str, section: Section, answer: str) -> str:
    """The chapter with one part written again; everything outside the part stays letter for letter."""
    old = content[section.start:section.end]
    new = re.sub(r"<think>.*?</think>", "", (answer or "").replace("\r\n", "\n"), flags=re.S | re.I).strip()
    if (m := re.match(r"^```(?:markdown|md|text)?\n(.*)\n```$", new, re.S)) and "```" not in m.group(1):
        new = m.group(1).strip()  # the whole answer was put in a code box
    if new.startswith("# "):
        new = new.split("\n", 1)[1].strip() if "\n" in new else ""
    if section.heading and not re.match(r"^##\s", new):
        new = f"## {section.heading}\n\n{new}"
    trailing = old[len(old.rstrip()):] or ("\n\n" if section.end < len(content) else "")
    leading = old[: len(old) - len(old.lstrip())]
    return content[:section.start] + leading + new + trailing + content[section.end:]
