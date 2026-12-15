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


def find_placeholders(text: str) -> list[str]:
    found = []
    for pattern in PLACEHOLDER_PATTERNS:
        match = re.search(pattern, text, re.I if pattern not in (r"\bTODO\b", r"\bTBD\b") else 0)
        if match:
            found.append(match.group(0))
    return found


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
