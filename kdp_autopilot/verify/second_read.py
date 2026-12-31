"""An optional cold reading, by one copy and paste for a short book.

The editing round knows the app's findings, gives scores and proposes changes: it helps to improve a text. This reading
does the opposite job. The prompt shows only the finished text and what the buyer was promised, asks for problems and
nothing else, and never says that the text was edited, by whom, or what anyone thought of it. It is meant for a new
chat. When the same assistant wrote the book this is still not an outsider's opinion, and the report says so.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.edits import _unquote
from kdp_autopilot.verify.model import BLOCKER, CONSISTENCY, EDITING, FACTS, READERS, SECTIONS, SUMS, WARNING, Problem

WORDS_PER_READ = 16_000  # only problems come back, so more text fits than in an editing round
MOST = 25
KINDS = {"contradiction": CONSISTENCY, "fact": FACTS, "sum": SUMS, "unfinished": SECTIONS, "reader": READERS, "repeat": EDITING, "language": EDITING}


def prompt(kind: k.WrittenKind, *, title: str, reader: str, promise: str, chapters: Sequence[tuple[int, str, str]], others: str = "") -> str:
    texts = "\n\n".join(f"===== {kind.chapter_word.upper()} {n}: {name} =====\n{text}" for n, name, text in chapters)
    tie = ("who is where and when, ages, looks, who knows what, and things that are in two places at once" if kind.fiction else
           "figures, names, instructions and definitions that disagree with each other")
    return f"""You are checking a book on the day before it is printed. You did not write it and you have never seen it. Your only job is to find what would embarrass its author. Do not praise, do not rate, do not suggest nicer wording.

Book: {title} ({kind.label})
Reader: {reader or "not stated"}
Promise to the buyer: {promise or "not stated"}
{others}
Read every word below. Look for:
- contradiction: {tie}
- fact: a statement about the real world that is wrong, or that you doubt
- sum: a calculation or an answer that is wrong (work each one out yourself)
- unfinished: something announced that never comes, a step or answer that is missing, a text that breaks off
- reader: something the reader above can't follow, or that does not suit their age
- repeat: the same thing explained twice
- language: a sentence that says something other than it means, or a plain slip

Reply in exactly this form and nothing else. Copy FIND word for word from the text (one sentence or a short passage). Use "serious" when the book should not be printed with it, otherwise "small". At most {MOST}, the worst first.

=== PROBLEM 1 | {kind.chapter_word} 3 | contradiction | serious ===
FIND: the exact words
WHY: what is wrong, and where else in the text it shows
FIX: what to do

If you find nothing, reply with this one line: === NOTHING FOUND ===

{texts}"""


@dataclass(frozen=True)
class Found:
    chapter: int
    kind: str
    serious: bool
    find: str
    why: str
    fix: str


_HEAD = re.compile(r"^[ \t>*#`]*={2,}\s*PROBLEM\b([^\n=]*?)\s*={2,}[ \t*`]*$", re.I | re.M)
_FIELD = re.compile(r"^[ \t*]*(FIND|WHY|FIX)[ \t*]*:[ \t*]*", re.I | re.M)
_NOTHING = re.compile(r"={2,}\s*NOTHING FOUND\s*={2,}", re.I)


def read(answer: str) -> tuple[list[Found], bool]:
    """(the problems, whether the answer says that there are none)."""
    text = (answer or "").replace("\r\n", "\n")
    marks = list(_HEAD.finditer(text))
    out = []
    for i, m in enumerate(marks):
        body = text[m.end():marks[i + 1].start() if i + 1 < len(marks) else len(text)]
        rest = [p.strip().lower() for p in m.group(1).split("|")]
        number = next((int(x.group(0)) for p in rest[1:] if (x := re.search(r"\d+", p))), None)
        fields, found = {}, list(_FIELD.finditer(body))
        for j, f in enumerate(found):
            fields.setdefault(f.group(1).lower(), " ".join(body[f.end():found[j + 1].start() if j + 1 < len(found) else len(body)].split()))
        find = _unquote(fields.get("find", ""))
        if number is None or not find:
            continue
        kind = next((p for p in rest[1:] if p in KINDS), "language")
        out.append(Found(number, kind, "serious" in rest, find[:400], fields.get("why", "")[:500], fields.get("fix", "")[:400]))
    return out[:MOST * 2], not out and bool(_NOTHING.search(text))


def problem(found: Found, title: str) -> Problem:
    names = {"contradiction": "It contradicts another place", "fact": "This may be wrong", "sum": "This calculation may be wrong", "unfinished": "Something is missing here",
             "reader": "This may not suit your reader", "repeat": "This was said before", "language": "This does not say what it means"}
    return Problem("second_read", KINDS[found.kind], BLOCKER if found.serious else WARNING, f"{names[found.kind]}: {found.why[:180]}" if found.why else names[found.kind],
                   "The second reading marked it as serious." if found.serious else "The second reading noticed it.", found.fix or "Look at it, and change it if the reader is right.",
                   title, quote=found.find, keeps="why it is right as it is", old_books=False, mark=f"read {found.find}")
