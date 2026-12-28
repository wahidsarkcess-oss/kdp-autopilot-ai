"""Basic content guards applied before any generated text is accepted.

These are the Phase 3 safety rails, not the Phase 4 Originality Guard:

* refuse a concept or title that repeats or closely matches a competitor's
  title recorded in Market Scanner (normalised text, difflib ratio);
* refuse answers that name a recorded competitor author, or ask to write
  "in the style of" someone;
* refuse answers that contain placeholders or AI boilerplate instead of content.

Passing these checks does not mean the text is original or legally clear.
The full similarity, citation and copyright-risk review is Phase 4.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher

TITLE_SIMILARITY_LIMIT = 0.85
_STOP = {"the", "a", "an", "of", "for", "and", "to", "in", "on", "with", "your", "my", "book", "guide"}

PLACEHOLDER_PATTERNS = (
    r"\[insert[^\]]*\]",
    r"\blorem ipsum\b",
    r"\bTODO\b",
    r"\bTBD\b",
    r"\{\{[^}]*\}\}",
    r"\[(?:your|author|chapter|name|title) [^\]]*\]",
    r"<placeholder>",
)
# Fill-ins the author meant to replace before publishing: square brackets around a short phrase naming a detail
# of the book itself ("[KDP-assigned ISBN]", "[Year]", "[Publisher]", "[Author Name]"). They are known by the
# phrase's last word (or first: "[ISBN to come]"), so a bracketed aside ("[two years later]"), a citation ("[12]"),
# "[sic]", a tick box ("[x]"), "[SOURCE NEEDED]" or a Markdown link ("[our website](https://...)") is left alone.
# A bare "[Name]" or "[Date]" may be meant for the reader to fill in, so only an author's or publisher's name counts.
_BRACKETED = re.compile(r"\[([^\[\]\n]{1,60})\](?!\()")
_FILL_IN_LAST = frozenset({"isbn", "isbn-10", "isbn-13", "asin", "publisher", "imprint", "edition", "copyright",
                           "holder", "author", "year", "price", "placeholder", "subtitle", "title", "website", "url",
                           "email", "e-mail"})
_FILL_IN_FIRST = frozenset({"isbn", "isbn-10", "isbn-13", "asin", "kdp", "insert", "placeholder", "website", "url",
                            "email", "e-mail"})
_NAME_OF = frozenset({"author", "author's", "pen", "publisher", "publisher's", "imprint"})
_MORE_PLACEHOLDERS = (
    re.compile(r"\b(?:ISBN(?:-1[03])?|copyright|publisher|imprint|author|title|year|price)\s+placeholder\b", re.I),
    re.compile(r"\bISBN(?:-1[03])?[\s:#-]*[\d\s-]*X{2,}", re.I),  # "ISBN: 978-1-XXXX-XXXX-X"
    re.compile(r"(?:©|\(c\)|\b[Cc]opyright\b)\s*(?:©\s*)?(?:20[Xx]{2}|19[Xx]{2}|XXXX|YEAR)\b"),  # "© 20XX", "© YEAR"
)

BOILERPLATE_PATTERNS = (
    r"\bas an ai\b",
    r"\bas a large language model\b",
    r"\bi am an ai\b",
    r"\bi'?m an ai\b",
    r"\bi cannot (?:write|create|help|fulfil|fulfill)\b",
    r"\bi can'?t (?:write|create|help with)\b",
    r"\bmy knowledge cutoff\b",
)
STYLE_IMITATION = re.compile(r"\b(?:in the (?:style|voice|manner) of|written like|imitat(?:e|ing) (?:the )?(?:style|voice))\b", re.I)


@dataclass(frozen=True)
class GuardFinding:
    blocking: bool
    message: str


def normalize_title(title: str) -> str:
    text = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    return " ".join(w for w in text.split() if w not in _STOP)


def title_matches(candidate: str, competitor_titles: Iterable[str], limit: float = TITLE_SIMILARITY_LIMIT) -> list[str]:
    """Competitor titles that the candidate repeats or closely resembles."""
    cand = normalize_title(candidate)
    if not cand:
        return []
    hits = []
    for title in competitor_titles:
        other = normalize_title(title)
        if not other:
            continue
        ratio = SequenceMatcher(None, cand, other).ratio()
        contains = len(other.split()) >= 3 and (other in cand or cand in other)
        if ratio >= limit or contains:
            hits.append(title)
    return hits


def _fill_ins(text: str) -> list[str]:
    out = []
    for match in _BRACKETED.finditer(text):
        words = [w for w in (w.strip(".,;:!?\"'()").lower() for w in match.group(1).split()) if w]
        if not words or len(words) > 5:
            continue
        first, last = words[0], words[-1]
        if last in _FILL_IN_LAST or first in _FILL_IN_FIRST or re.fullmatch(r"x{2,}", first) or (
                last == "name" and len(words) > 1 and words[-2] in _NAME_OF):
            out.append(match.group(0))
    return out


# Words that stand in a name's or a title's place until the real one is typed: the app's own example ("Your name"
# on the sample journals), the labels of its boxes, and what people type to try something out. Whole names only, so
# "Write your name" on a page and a title such as "What's in a Name" are fine.
_NAME_WORDS = frozenset("""your name|your name here|your full name|your pen name|your author name|name|full name|
first name last name|first last|firstname lastname|name here|insert name|author|author name|author name here|
authors name|the author|book author|pen name|author or pen name|test|testing|test author|sample author|
example author|unknown|unknown author|none|na|tbd|tba|abc|asdf|qwerty|xx|xxx|xxxx""".replace("\n", "").split("|"))
_TITLE_WORDS = frozenset("""title|your title|your title here|title here|insert title|book title|your book title|
your book title here|working title|untitled|untitled book|untitled journal|no title|subtitle|your subtitle|
your subtitle here|book subtitle|subtitle here|test|testing|test book|test title|sample title|sample book|
example title|none|na|tbd|tba|asdf|qwerty|xx|xxx|xxxx""".replace("\n", "").split("|"))


def is_stand_in(text: str | None, *, title: bool = False) -> bool:
    """Whether an author name (or, with ``title``, a title or subtitle) is still a stand-in for the real one."""
    raw = (text or "").strip()
    if not raw:
        return False
    words = " ".join(re.sub(r"[^\w ]+", " ", re.sub(r"['\u2019/]", "", raw.lower()).replace("_", " ")).split())
    if words in (_TITLE_WORDS if title else _NAME_WORDS) or (title and re.match(r"untitled book\s*:", raw, re.I)):
        return True
    return any(found not in ("TODO", "TBD") for found in find_placeholders(raw))  # "My TODO List" is a planner


def find_placeholders(text: str) -> list[str]:
    """Text standing in for content still to come: "[Insert ...]", "TODO", "{{name}}", "lorem ipsum", and fill-ins
    the author meant to replace before publishing, such as "[KDP-assigned ISBN]", "[Year]" or "© 20XX"."""
    found = []
    for pattern in PLACEHOLDER_PATTERNS:
        match = re.search(pattern, text, re.I if pattern not in (r"\bTODO\b", r"\bTBD\b") else 0)
        if match:
            found.append(match.group(0))
    found += [m.group(0) for pattern in _MORE_PLACEHOLDERS if (m := pattern.search(text))]
    found += _fill_ins(text)
    return list(dict.fromkeys(found))


def find_boilerplate(text: str) -> list[str]:
    return [m.group(0) for p in BOILERPLATE_PATTERNS if (m := re.search(p, text, re.I))]


def check_text(text: str, *, competitor_authors: Iterable[str] = ()) -> list[GuardFinding]:
    findings: list[GuardFinding] = []
    if placeholders := find_placeholders(text):
        findings.append(GuardFinding(True, "contains placeholder text instead of content: " + ", ".join(placeholders[:3])))
    if boiler := find_boilerplate(text):
        findings.append(GuardFinding(True, "contains AI assistant remarks instead of book content: " + ", ".join(boiler[:3])))
    if STYLE_IMITATION.search(text):
        findings.append(GuardFinding(True, "asks to imitate someone's style; every book must be written in an original voice"))
    lowered = text.lower()
    for author in competitor_authors:
        name = (author or "").strip()
        if len(name) >= 5 and len(name.split()) >= 2 and re.search(rf"\b{re.escape(name.lower())}\b", lowered):
            findings.append(GuardFinding(True, f"names the competitor author '{name}'"))
    return findings


def check_titles(titles: Iterable[str], competitor_titles: Iterable[str]) -> list[GuardFinding]:
    competitor_titles = list(competitor_titles)
    findings = []
    for title in titles:
        for hit in title_matches(title, competitor_titles):
            findings.append(GuardFinding(True, f"'{title}' is too close to the competitor title '{hit}'"))
    return findings
