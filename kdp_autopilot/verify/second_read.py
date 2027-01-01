"""A cold reading, by one copy and paste for a short book.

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
KINDS = {"contradiction": CONSISTENCY, "person": CONSISTENCY, "time": CONSISTENCY, "place": CONSISTENCY, "story": CONSISTENCY, "fact": FACTS, "sum": SUMS, "unfinished": SECTIONS, "reader": READERS, "repeat": EDITING, "language": EDITING}


def prompt(kind: k.WrittenKind, *, title: str, reader: str, promise: str, chapters: Sequence[tuple[int, str, str]], others: str = "") -> str:
    texts = "\n\n".join(f"===== {kind.chapter_word.upper()} {n}: {name} =====\n{text}" for n, name, text in chapters)
    ties = ("""- person: somebody's name, age, family, looks, past or motive that differs from another place
- time: days, dates, ages and lengths of time that can't all be right, or an event that is told in two orders
- place: somebody who is in two places at once, who left and is there again, or a journey that can't be made in that time
- story: an event, a promise, an important object or a piece of talk that another place contradicts, and a thread that is opened and never taken up""" if kind.fiction else
            "- contradiction: figures, names, instructions and definitions that disagree with each other")
    ledger = ("""
Before you answer, make a list for yourself, and keep it out of your reply: for every scene its day and place, who is there, who has said that they will leave or come back, what each important object is doing, and what each person knows. Then hold every scene against that list. Mysteries, lies, wrong beliefs of a character, memories, dreams and repetition for effect are not mistakes: if it may be meant that way, say so in ON PURPOSE.
""" if kind.fiction else "")
    return f"""You are checking a book on the day before it is printed. You did not write it and you have never seen it. Your only job is to find what would embarrass its author. Do not praise, do not rate, do not suggest nicer wording.

Book: {title} ({kind.label})
Reader: {reader or "not stated"}
Promise to the buyer: {promise or "not stated"}
{others}
Read every word below. Look for:
{ties}
- fact: a statement about the real world that is wrong, or that you doubt
- sum: a calculation or an answer that is wrong (work each one out yourself)
- unfinished: something announced that never comes, a step or answer that is missing, a text that breaks off
- reader: something the reader above can't follow, or that does not suit their age
- repeat: the same thing explained twice
- language: a sentence that says something other than it means, or a plain slip
{ledger}
Reply in exactly this form and nothing else. Copy FIND word for word from the text (one sentence or a short passage). Use "serious" when the book should not be printed with it, otherwise "small". At most {MOST}, the worst first.

=== PROBLEM 1 | {kind.chapter_word} 3 | {"time" if kind.fiction else "contradiction"} | serious ===
FIND: the exact words
AND: {kind.chapter_word} 1: the exact words of the other place (only when two places disagree)
WHY: what is wrong
FIX: what to do
NEW: the FIND words, corrected (only when a change of these words is enough)
ON PURPOSE: no, maybe or yes, and why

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
    other: str = ""  # the exact words of the other place
    other_chapter: int = 0
    new: str = ""  # corrected words, as a suggestion
    on_purpose: str = ""  # "maybe" or "yes" when it may be meant this way


_HEAD = re.compile(r"^[ \t>*#`]*={2,}\s*PROBLEM\b([^\n=]*?)\s*={2,}[ \t*`]*$", re.I | re.M)
_FIELD = re.compile(r"^[ \t*]*(FIND|AND|WHY|FIX|NEW|ON PURPOSE)[ \t*]*:[ \t*]*", re.I | re.M)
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
        m2 = re.match(r"[\W_]*(?:[A-Za-z]+ )?(\d+)\b[^:]{0,80}:\s*(.*)", fields.get("and", ""))
        other = _unquote(m2.group(2)) if m2 else _unquote(fields.get("and", ""))
        other = "" if re.fullmatch(r"\W*(?:none|n/?a|-|only)?\W*", other, re.I) else other
        new = _unquote(fields.get("new", ""))
        meant = re.match(r"\W*(maybe|yes)\b", fields.get("on purpose", ""), re.I)
        out.append(Found(number, kind, "serious" in rest, find[:400], fields.get("why", "")[:500], fields.get("fix", "")[:400], other[:400], int(m2.group(1)) if m2 and other else 0,
                         "" if new == find or re.fullmatch(r"\W*(?:none|n/?a|-)?\W*", new, re.I) else new[:600], meant.group(1).lower() if meant else ""))
    return out[:MOST * 2], not out and bool(_NOTHING.search(text))


def problem(found: Found, title: str, other_title: str = "") -> Problem:
    names = {"contradiction": "It contradicts another place", "person": "Somebody is not the same as in another place", "time": "The days or times don't agree", "place": "Somebody can't be in this place",
             "story": "The story contradicts itself here", "fact": "This may be wrong", "sum": "This calculation may be wrong", "unfinished": "Something is missing here",
             "reader": "This may not suit your reader", "repeat": "This was said before", "language": "This does not say what it means"}
    return Problem("second_read", KINDS[found.kind], BLOCKER if found.serious and not found.on_purpose else WARNING, names[found.kind] + (", or it is meant this way" if found.on_purpose else ""),
                   (found.why + " " if found.why else "") + ("The second reading marked it as serious." if found.serious else "The second reading noticed it."), found.fix or "Look at it, and change it if the reader is right.",
                   title, quote=found.find, keeps="why it is right as it is", old_books=False, mark=f"read {found.find}", other=found.other if other_title else "", other_chapter=other_title if found.other else "", better=found.new, on_purpose=bool(found.on_purpose))
