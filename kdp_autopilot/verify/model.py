"""Problems, statuses and confidence: the words the publication gate speaks in."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, replace

# How serious a problem is. BLOCKER keeps a book from final approval; STEP is work that is still to be done and holds
# the approval too, but nothing is wrong; WARNING and NOTE stay visible and stop nothing.
BLOCKER, STEP, WARNING, NOTE = "BLOCKER", "STEP", "WARNING", "NOTE"
SEVERITY_LABELS = {BLOCKER: "Must fix", STEP: "Still to do", WARNING: "Look at", NOTE: "Good to know"}
SEVERITY_ORDER = {BLOCKER: 0, STEP: 1, WARNING: 2, NOTE: 3}

# What a mandatory requirement is about (one line each in the report).
(SECTIONS, EDITING, PICTURES, ANSWERS, SUMS, CONSISTENCY, FACTS, RIGHTS, AI_USE, FILES, PARTS, LAYOUT, METADATA, STAGES,
 ORIGINAL, READERS) = ("sections", "editing", "pictures", "answers", "sums", "consistency", "facts", "rights", "ai_use", "files",
                       "parts", "layout", "metadata", "stages", "original", "readers")
REQUIREMENTS: tuple[tuple[str, str], ...] = (
    (SECTIONS, "Every part of the text is there and finished"),
    (EDITING, "No serious editing problem is open"),
    (PICTURES, "Every picture and figure that belongs in the book is there and works"),
    (ANSWERS, "Every question that needs an answer has one"),
    (SUMS, "Sums and worked answers are right"),
    (CONSISTENCY, "Facts, names, ages and details agree with each other"),
    (FACTS, "Statements a reader could look up have been looked up"),
    (READERS, "The text suits its readers"),
    (ORIGINAL, "No serious likeness to other texts is open"),
    (RIGHTS, "You declared your rights to the content"),
    (AI_USE, "You declared how AI was used"),
    (PARTS, "The title page, copyright page and other required parts are there"),
    (LAYOUT, "Pages, margins and page numbers are in order"),
    (FILES, "The PDF, EPUB and Word file are whole and hold the approved text"),
    (METADATA, "Title and listing follow the shop's rules"),
    (STAGES, "The editing stages are done and you approved the newest text"))
REQUIREMENT_LABELS = dict(REQUIREMENTS)

# Statuses, for one part of the report or for the whole book.
NOT_ASSESSED, IN_PROGRESS, NEEDS_ATTENTION, AWAITING, PASSED, BLOCKED, TECHNICALLY_READY, AWAITING_APPROVAL, AUTHOR_APPROVED, READY = (
    "NOT_ASSESSED", "IN_PROGRESS", "NEEDS_ATTENTION", "AWAITING", "PASSED", "BLOCKED", "TECHNICALLY_READY", "AWAITING_APPROVAL", "AUTHOR_APPROVED", "READY")
STATUS_LABELS = {NOT_ASSESSED: "Not assessed", IN_PROGRESS: "In progress", NEEDS_ATTENTION: "Needs attention",
                 AWAITING: "Awaiting verification", PASSED: "Passed", BLOCKED: "Blocked", TECHNICALLY_READY: "Technically ready", AWAITING_APPROVAL: "Awaiting author approval", AUTHOR_APPROVED: "Author approved", READY: "Publication-ready"}


_COUNTED = re.compile(r"\b(\d[\d,]*)( [a-z]+)?( [a-z]+)\(s\)(?:( (?:that|of|with|from|about)\b[^.:;(]*?)?( (?:hold|have|rest|stand|wait|need|are|were|still need))\b)?")
_ONE = {"hold": "holds", "have": "has", "rest": "rests", "stand": "stands", "wait": "waits", "need": "needs", "are": "is", "were": "was", "still need": "still needs"}


def grammar(text: str) -> str:
    """"1 page(s) hold" becomes "1 page holds", and "3 page(s) hold" becomes "3 pages hold"."""
    def said(m: re.Match) -> str:
        n, extra, word, more, verb = (x or "" for x in m.groups())
        one = n == "1"
        return f"{n}{extra}{word if one else word + 's'}{more}" + (f" {_ONE.get(verb.strip(), verb.strip())}" if one and verb else verb)
    return _COUNTED.sub(said, text)


@dataclass(frozen=True)
class Problem:
    """One thing a check found, before it becomes a tracked issue."""

    check: str  # which check found it, for example "answer_wrong"
    requirement: str
    severity: str
    title: str  # what is wrong, in one line
    why: str  # why it matters
    fix: str  # what to do
    chapter: str | None = None
    page: int | None = None  # of the print PDF
    quote: str = ""  # the exact words, when there are any
    detail: str = ""  # more about it
    items: tuple[str, ...] = ()  # a grouped problem: what it is about, one line each
    keeps: str = ""  # what an explanation must say when the owner may keep it; "" = it can only be fixed
    mark: str = ""  # tells two problems of one check apart when neither quote nor title does
    old_books: bool = True  # also stops books made without a kind (before v0.37)
    advice: bool = False  # it would stop a newer book; this one is only told about it
    other: str = ""  # the exact words of the other place, when two places disagree
    other_chapter: str = ""  # where that is ("the plan" for a detail of the outline)
    better: str = ""  # words that could take the place of the quoted ones; never put in by itself
    on_purpose: bool = False  # it may well be meant this way (a memory, a lie, a riddle)

    @property
    def key(self) -> str:
        """The same problem keeps its key from one check to the next, while its words stay the same."""
        what = self.mark or self.quote or re.sub(r"\d+", "#", self.title)
        raw = "\x00".join((self.check, self.chapter or "", " ".join(what.split()).lower()))
        return hashlib.sha256(raw.encode()).hexdigest()[:20]

    @property
    def holds(self) -> bool:
        return self.severity in (BLOCKER, STEP)

    def where(self) -> str:
        parts = [self.chapter or "", f"page {self.page}" if self.page else ""]
        return ", ".join(p for p in parts if p) or "The whole book"

    def on_page(self, page: int | None) -> Problem:
        return self if page is None or self.page is not None else replace(self, page=page)


# How sure a score can be. The label says who looked and how far, never that the book is certified.
CHECKED, PARTLY, LIMITED, UNVERIFIED, NONE = "CHECKED", "PARTLY", "LIMITED", "UNVERIFIED", "NONE"
CONFIDENCE_LABELS = {CHECKED: "Checked by the app", PARTLY: "Partly checked", LIMITED: "Limited verification",
                     UNVERIFIED: "Unverified", NONE: "Not assessed"}


@dataclass(frozen=True)
class Basis:
    """What stands behind the scores of one book at this moment (made by ``services.gate``)."""

    read_share: float = 0.0  # of the words, how many had their edit since they were last changed much
    edited_by_owner: bool = False
    second_read: bool = False  # a cold reading of the text as it is now
    second_open: bool = False  # it took place, and something serious that it found is still open
    facts: int = 0  # statements to look up
    facts_human: int = 0  # a person read the source and confirmed it
    facts_supported: int = 0  # an opened source supports it, as Claude reads it; no person confirmed it
    facts_said: int = 0  # rest on the owner's word, without a source
    facts_against: int = 0  # an opened source says otherwise
    facts_waiting: int = 0  # not settled, for whatever reason
    facts_high: int = 0  # can harm somebody
    facts_high_open: int = 0
    sums: int = 0  # answers the app worked out again
    sums_waiting: int = 0  # answers with figures it couldn't work out and nobody confirmed
    fiction: bool = False
    originality_run: bool = False
    compared_with: int = 0  # the owner's own books and texts it was compared with
    outline_kept: bool = False  # the approved outline is on record to compare with
    declared: bool = False
    files: str = NOT_ASSESSED  # of the files made from the newest text
    epubcheck: bool = False  # a matching EPUBCheck report was read
    listing: bool = False
    approved: bool = False
    pages_looked: bool = False
    limits: tuple[str, ...] = field(default_factory=tuple)  # of the file checks
