"""The statements of a book that a reader could look up, and which of them somebody did look up.

The app can't tell whether a statement is true. It can tell which statements rest on something outside the book, and
whether anybody has checked them: so a report never says "accurate" when it means "nobody looked".

A statement is one sentence, known by its words. When the sentence changes, what was said about it no longer counts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import BookText
from kdp_autopilot.bookcraft.checks.structure import key_stems
from kdp_autopilot.quality import claims as qclaims
from kdp_autopilot.quality.text import sentences

SOURCED, SAID, WAITING, FOUND = "SOURCED", "SAID", "WAITING", "FOUND"
STATE_LABELS = {SOURCED: "Looked up", SAID: "You said it is right, without a source", WAITING: "Nobody looked it up yet",
                FOUND: "Claude named a source; open it"}
MEASURE, HISTORY, CLAIM, HEALTH, PLAN = "MEASURE", "HISTORY", "CLAIM", "HEALTH", "PLAN"
KIND_LABELS = {MEASURE: "Figure or amount", HISTORY: "Date or history", CLAIM: "Claim or statistic", HEALTH: "Health or safety", PLAN: "From your plan"}

_UNIT = (r"(?:%|percent|per cent|°\s?[cf]\b|degrees?|hours?|days?|weeks?|months?|years?|minutes?|seconds?|inch(?:es)?|in\.|feet|foot|miles?|"
         r"cm|mm|km|m\b|kg|g\b|grams?|pounds?|lbs?|ounces?|oz|ml|liters?|litres?|cups?|tablespoons?|teaspoons?|calories|kcal|volts?|watts?|"
         r"dollars?|euros?|times)")
_COUNT = r"(?:\d[\d,.]*|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|ninety|a hundred|a thousand)"
_MEASURED = re.compile(rf"\b(?!one cup\b){_COUNT}(?:\s*(?:to|-|–|or|and)\s*{_COUNT})?\s?{_UNIT}|\$\s?\d", re.I)
# "Wait ten minutes" tells the reader what to do; "it keeps for ten days" says how the world is.
_IS = re.compile(r"\b(?:is|are|was|were|has|have|had|can|can't|cannot|will|won't|needs?|takes?|lasts?|keeps?|grows?|lives?|dies?|contains?|holds?|"
                 r"weighs?|costs?|reach(?:es)?|becomes?|turns?|starts?|stops?|happens?|suffers?|requires?|drops?|falls?|rises?|spreads?|stays?|"
                 r"should|must|dries|dry|rots?|loses?|gains?|works?|comes?|goes|makes?|gives?|means?|boils?|melts?|freezes?|burns?|expires?|bakes?|cooks?)\b", re.I)
_YEAR = re.compile(r"\b(?:in|since|by|until|from|before|after|around|about) (?:1[0-9]{3}|20[0-4]\d)\b|\b(?:1[5-9]\d{2}|20[0-4]\d)s\b|\b(?:\w+teenth|twentieth|nineteenth) century\b", re.I)
_PAST = re.compile(r"\b(?:invented|discovered|founded|born|died|wrote|written|published|introduced|brought to|first (?:used|made|grown|built|sold)|"
                   r"named after|native to|originat\w+|was built|won|signed|passed (?:a|the) law)\b", re.I)
_TOP = re.compile(r"\bthe (?:largest|biggest|oldest|smallest|fastest|first|most (?:common|popular|expensive|dangerous|important)|longest|highest) [a-z]+(?: [a-z]+){0,4} "
                  r"(?:in|of|on|ever)\b|\bmore [a-z]+ than (?:any|beef|milk|most)\b", re.I)
_COMPARED = re.compile(r"\b(?:contains?|has|have|holds?) (?:more|less|fewer|twice|three times|half) [a-z ]{2,30} (?:than|as)\b", re.I)
_SAFETY = re.compile(r"\b(?:toxic|poison\w*|safe to (?:eat|drink|use|take)|botulism|mold|mould|bacteria|food poisoning|allerg\w+|flammable|electrocut\w+|"
                     r"carbon monoxide|unsafe|breathe (?:it )?in|refrigerat\w+|dose|dosage)\b", re.I)
_MADE_UP = re.compile(r"\b(?:for example|for instance|suppose|imagine|say you|say that|let's say|example|pretend|picture (?:a|this)|if you|if your)\b", re.I)
# How long a job takes or what to have ready is the author's own plan, not a fact about the world.
_JOB = re.compile(r"^(?:it|this|that|the (?:job|whole thing)|all of this) (?:takes?|is worth)\b[^.]*\b(?:minutes?|hours?|seconds?|afternoon|evening)\b|"
                  r"^(?:you(?:'ll| will)? need|allow|have ready|plan on)\b", re.I)
_OPINION = re.compile(r"\b(?:I think|I believe|I find|in my (?:view|opinion|experience)|seems?|feels?|perhaps|maybe|probably|I like)\b", re.I)
_ANSWERS = re.compile(r"\banswers?\b|\bpractice\b|\bcheck yourself\b|\bexercises?\b|\bworked example\b|\bexample\b|\bshopping list\b|\bobjectives?\b", re.I)


# "Looked it up" says that somebody looked, not where. A source names something a reader could open.
_NO_SOURCE = re.compile(r"^\W*(?:(?:i|we)\s+)?(?:have\s+)?(?:looked (?:it |this |them )?up|checked(?: it| this| them)?|verified|confirmed|ok(?:ay)?|yes|right|correct|true|done|known|"
                        r"it is (?:right|true|correct)|i know (?:it|this)|own (?:knowledge|experience)|common knowledge|google|the internet|internet|online|web)\W*$", re.I)


def state_of(source: str) -> str:
    """What the owner's word is worth: with a source somebody could open, or on its own."""
    words = " ".join((source or "").split())
    return SAID if len(words) < 6 or _NO_SOURCE.match(words) else SOURCED


@dataclass(frozen=True)
class Statement:
    text: str
    chapter: str | None  # None: a fact of the plan
    kind: str
    state: str = WAITING
    source: str = ""  # where somebody looked it up, or what Claude named
    index: int = -1  # of a fact of the plan

    @property
    def key(self) -> str:
        return qclaims.claim_key(self.text)


def _tables(content: str) -> list[str]:
    """Rows of figures ("Basil | 5 to 6 hours") read as statements."""
    out = []
    for block in re.finditer(r"(?:^[ \t]*\|.*\|[ \t]*$\n?){3,}", content, re.M):
        rows = [[c.strip().strip("*") for c in line.strip().strip("|").split("|")] for line in block.group(0).strip().split("\n")]
        rows = [r for r in rows if not all(re.fullmatch(r":?-+:?", c or "-") for c in r)]
        if len(rows) > 1 and any(_MEASURED.search(" ".join(r[1:])) for r in rows[1:]):
            out.append(f"The table '{' / '.join(rows[0])[:120]}' ({len(rows) - 1} rows with figures: {rows[1][0]}, ...).")
    return out


def _kind(sentence: str) -> str | None:
    s = w.straight(sentence)
    if s.endswith("?") or _OPINION.search(s) or _MADE_UP.search(s) or _JOB.search(s):
        return None
    if _SAFETY.search(s) and _IS.search(s):
        return HEALTH
    if _PAST.search(s) and (_YEAR.search(s) or re.search(r"\b[A-Z][a-z]+ [A-Z][a-z]+\b|\bnative to\b", s)) or _YEAR.search(s) and _IS.search(s):
        return HISTORY
    if _TOP.search(s) or _COMPARED.search(s):
        return CLAIM
    if _MEASURED.search(s) and _IS.search(s):
        first = re.sub(r"^\W+", "", s).split(" ")[0].lower()
        from kdp_autopilot.bookcraft.checks.practice import _VERBS
        return None if first in _VERBS - {"water", "plant", "set", "time", "color", "colour", "paint", "sand", "plan"} and not re.search(r"\b(?:is|are|needs?|lasts?)\b", s) else MEASURE
    return None


def _parts(book: BookText, chapter) -> str:
    """The text that speaks about the world: not the questions, worked examples and made-up data of a course book."""
    if book.kind.family not in (k.TEACHING,) and book.kind.key not in ("workbook", "activity"):
        return chapter.content
    if _ANSWERS.search(chapter.title):
        return ""
    return "\n\n".join(p.body for p in w.parts(chapter.content) if not _ANSWERS.search(p.heading))


def applies(book: BookText) -> bool:
    """Whether the book speaks about the real world at all."""
    return not book.kind.fiction and book.kind.key not in ("journal", "activity")


def find(book: BookText) -> list[Statement]:
    """Every statement to look up, in reading order: the facts of the plan first, then the sentences of the text."""
    out, seen = [], set()
    for i, f in enumerate(book.craft.facts if book.craft else []):
        out.append(Statement(f.text, None, PLAN, state_of(f.note) if f.checked else WAITING, f.note, i))
    if not applies(book):
        return out
    teaching = book.kind.family == k.TEACHING or book.kind.key == "workbook"
    for c in book.chapters:
        text = _parts(book, c)
        marked = {" ".join(x.split()) for x in qclaims.marked_statements(text)}
        listed = {qclaims.claim_key(x.text) for x in qclaims.extract_claims([type(c)(c.position, c.title, text)])}
        body = "\n\n".join(line for line in text.split("\n") if not line.lstrip().startswith(("|", "#", "```", "[")))
        for s in sentences(body, items=True):
            s = re.sub(r"^(?:>\s*)+|^\s*(?:[-*+]|\d+[.)])\s+(?:\[ ?\]\s*)?", "", " ".join(s.split())).replace("**", "").strip()
            key = qclaims.claim_key(s)
            if len(s.split()) < 4 or key in seen:
                continue
            kind = CLAIM if s in marked else _kind(s)
            if teaching and kind == MEASURE:  # its figures are examples; the sums are worked out elsewhere
                kind = None
            if kind is None and key in listed and not _MADE_UP.search(s) and not teaching:
                kind = CLAIM
            if kind is None:
                continue
            seen.add(key)
            out.append(Statement(s, c.title, kind))
        if not teaching:
            out += [Statement(t, c.title, MEASURE) for t in _tables(c.content)]
    return out


def cited(statement: Statement) -> bool:
    return bool(qclaims._CITED.search(statement.text)) and "[SOURCE NEEDED" not in statement.text.upper()


def backed_by_plan(statement: Statement, facts: list[Statement]) -> Statement | None:
    """The fact of the plan that says the same thing (most of its words, and its figures)."""
    mine = key_stems(statement.text)
    numbers = set(re.findall(r"\d+(?:\.\d+)?", statement.text))
    for f in facts:
        theirs = key_stems(f.text)
        if f.kind == PLAN and theirs and numbers and numbers <= set(re.findall(r"\d+(?:\.\d+)?", f.text)) and len(mine & theirs) >= max(2, 0.3 * len(theirs)):
            return f
    return None


def settle(found: list[Statement], known: dict[str, dict], verdicts: dict[str, str]) -> list[Statement]:
    """The statements with what is known about each: the owner's word with or without a source, a verified claim of
    Quality Control, a citation in the text, or a checked fact of the plan. ``known`` is {key: {"source", "by"}}."""
    from dataclasses import replace

    plan = [s for s in found if s.kind == PLAN]
    out = []
    for s in found:
        if s.kind != PLAN:
            row = known.get(s.key)
            if row and row.get("by") == "owner":
                s = replace(s, state=state_of(str(row.get("source", ""))), source=str(row.get("source", "")))
            elif verdicts.get(s.key, "").startswith("VERIFIED"):
                s = replace(s, state=SOURCED, source="Verified in Quality Control")
            elif (f := backed_by_plan(s, plan)) is not None and f.state != WAITING:
                s = replace(s, state=f.state, source=f.source)
            elif row and row.get("verdict") == "right":
                s = replace(s, state=FOUND, source=str(row.get("source", "")))
        out.append(s)
    return out


# --- let Claude look for sources (by copy and paste, optional) -------------------------------------------------------------

PER_ROUND = 25


def lookup_prompt(title: str, waiting: list[Statement]) -> str:
    lines = "\n".join(f"{n}. {s.text}" for n, s in enumerate(waiting[:PER_ROUND], 1))
    return f"""Task: check statements from a book called "{title}" before it is printed. Search the web for each one. Do not answer from memory.

Use sources a careful reader would trust: universities, public bodies, museums, standard reference works, makers' manuals. For each statement reply with one line in exactly this form, and nothing else:

number | right, wrong, depends or not found | the source: who and what | its web address | if wrong or depends: the correct words

If you can't open a source, write "not found". Never name a source you did not open.

{lines}"""


_LINE = re.compile(r"^\W*(\d{1,3})\s*[|.)]\s*\|?\s*\**(right|wrong|depends|not found|correct|incorrect)\**\s*\|(.*)$", re.I)


@dataclass(frozen=True)
class Looked:
    statement: Statement
    verdict: str  # right / wrong / depends / not found
    source: str
    better: str = ""


def read_lookup(answer: str, waiting: list[Statement]) -> list[Looked]:
    out = {}
    for line in (answer or "").splitlines():
        if not (m := _LINE.match(line.strip().strip("|").strip())):
            continue
        n = int(m.group(1))
        if not 1 <= n <= min(len(waiting), PER_ROUND):
            continue
        cells = [" ".join(x.split()).strip("*") for x in m.group(3).split("|")]
        verdict = {"correct": "right", "incorrect": "wrong"}.get(m.group(2).lower(), m.group(2).lower())
        source = ", ".join(x for x in cells[:2] if x and x.lower() not in ("-", "none", "n/a"))[:400]
        if verdict == "right" and not source:
            verdict = "not found"
        out[n] = Looked(waiting[n - 1], verdict, source, (cells[2] if len(cells) > 2 else "")[:400])
    return [out[n] for n in sorted(out)]
