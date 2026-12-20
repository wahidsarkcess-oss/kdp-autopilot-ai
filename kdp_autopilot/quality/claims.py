"""Factual claims in a manuscript: extraction, contradictions between chapters and reference matching.

Rule-based screens only (pure functions, no database, no network). They find sentences a careful editor
would check, never decide whether a claim is true: the owner records a verdict and a source for each claim
(``services/claims.py``), and unverified medical or scientific claims block publishing approval.

* **Claims** are sentences with a figure, an absolute promise ("guaranteed", "cures"), a research claim
  ("studies show") or a health or medical statement. Each has a key made from its normalised text, so a
  verdict stays with the sentence while it is unchanged and is asked for again when it is reworded.
* **Contradictions** are the same thing given different figures ("lilies need 6 hours of sun" and "lilies
  need 4 hours of sun"). Only exact subject matches are compared, so few false alarms, and many misses.
* **References**: every author-year citation should have an entry in the References section, and every
  entry should be cited.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from kdp_autopilot.quality.text import normalize, sentences

MEDICAL, SCIENTIFIC, STATISTIC, ABSOLUTE = "MEDICAL", "SCIENTIFIC", "STATISTIC", "ABSOLUTE"
KIND_LABELS = {MEDICAL: "Health or medical", SCIENTIFIC: "Research or science", STATISTIC: "Figure or statistic",
               ABSOLUTE: "Absolute promise"}
# Claims that must be verified with a source before publishing approval (never covered by a general review).
STRICT_KINDS = frozenset({MEDICAL, SCIENTIFIC})
MAX_CLAIMS = 400

_MEDICAL_TERMS = re.compile(
    r"\b(?:dos(?:e|es|age|ing)|mg|mcg|milligrams?|medications?|medicines?|drugs?|prescri\w+|diagnos\w+|"
    r"symptoms?|disease|disorders?|infections?|antibiotics?|vaccines?|insulin|blood pressure|blood sugar|"
    r"cholesterol|heart rate|pulse|patients?|clinical|contraindicat\w+|side effects?|overdose|toxic|"
    r"pregnan\w+|cancer|diabet\w+|asthma|depression|anxiety disorder|therapy|treatments?|cures?|heal\w*|"
    r"immune|wound|sterile|aseptic|iv\b|intravenous|injection|vital signs|oxygen saturation|sepsis)\b", re.I)
_ASSERTIVE = re.compile(
    r"\b(?:should|must|never|always|is safe|are safe|is effective|are effective|reduces?|prevents?|causes?|"
    r"treats?|cures?|lowers?|raises?|increases?|decreases?|protects?|recommended|normal|maximum|minimum|"
    r"at least|no more than|every \d+|\d+(?:\.\d+)?\s?(?:mg|mcg|ml|units?|%|percent|hours?|minutes?))\b", re.I)
_SCIENCE = re.compile(
    r"\b(?:stud(?:y|ies) (?:shows?|found|prove[sd]?|suggests?)|research (?:shows?|proves?|found|suggests?)|"
    r"science (?:shows?|says|proves?)|scientists? (?:say|found|agree)|(?:scientifically|clinically) proven|"
    r"evidence (?:shows?|suggests?)|according to (?:research|studies|experts|scientists)|experts agree|"
    r"proven to)\b", re.I)
_ABSOLUTE = re.compile(
    r"\b(?:guarantee[sd]?|100\s?%|always works|never fails|miracle|risk[- ]free|no side effects|get rich|"
    r"instantly|permanently|completely safe)\b", re.I)
_STAT = re.compile(r"\b\d+(?:\.\d+)?\s?(?:%|percent\b)|\b\d+ (?:out of|in) (?:every )?\d+\b", re.I)
_CITED = re.compile(r"\[\^[^\]]+\]|\(\s*[A-Z][^)]*\d{4}[a-z]?\)|https?://|\[SOURCE NEEDED", re.I)


@dataclass(frozen=True)
class Claim:
    key: str  # SHA-256 of the normalised sentence (first 32 hex characters)
    chapter: str
    text: str
    kinds: tuple[str, ...]
    cited: bool  # the sentence carries a footnote, author-year citation or link

    @property
    def strict(self) -> bool:
        return bool(STRICT_KINDS & set(self.kinds))


def claim_key(sentence: str) -> str:
    return hashlib.sha256(" ".join(normalize(sentence).split()).encode("utf-8")).hexdigest()[:32]


def _kinds(sentence: str) -> tuple[str, ...]:
    kinds = []
    if _MEDICAL_TERMS.search(sentence) and _ASSERTIVE.search(sentence):
        kinds.append(MEDICAL)
    if _SCIENCE.search(sentence):
        kinds.append(SCIENTIFIC)
    if _STAT.search(sentence):
        kinds.append(STATISTIC)
    if _ABSOLUTE.search(sentence):
        kinds.append(ABSOLUTE)
    return tuple(kinds)


def _prose(content: str) -> str:
    """Chapter text without headings, code and the reference list (whose entries are not claims)."""
    out, skip = [], False
    in_code = False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if stripped.startswith("#"):
            skip = bool(_REF_HEADING.match(stripped))
            continue
        if not skip and not re.match(r"^\[\^[^\]]+\]:", stripped):
            out.append(line)
    return "\n".join(out)


def extract_claims(chapters: Sequence) -> list[Claim]:
    """Claims in reading order; a sentence repeated word for word is listed once (its first place)."""
    seen: set[str] = set()
    claims: list[Claim] = []
    for chapter in chapters:
        for sentence in sentences(_prose(chapter.content)):
            text = " ".join(sentence.split())
            if len(text.split()) < 4:
                continue
            kinds = _kinds(text)
            if not kinds:
                continue
            key = claim_key(text)
            if key in seen:
                continue
            seen.add(key)
            claims.append(Claim(key, chapter.title, text[:600], kinds, bool(_CITED.search(text))))
            if len(claims) >= MAX_CLAIMS:
                return claims
    return claims


# --- contradictions -------------------------------------------------------------------------------------------

_UNITS = {"%": "%", "percent": "%", "hour": "hour", "hours": "hour", "day": "day", "days": "day",
          "week": "week", "weeks": "week", "month": "month", "months": "month", "year": "year", "years": "year",
          "minute": "minute", "minutes": "minute", "mg": "mg", "mcg": "mcg", "ml": "ml", "g": "g", "kg": "kg",
          "cm": "cm", "mm": "mm", "inch": "inch", "inches": "inch", "feet": "foot", "foot": "foot",
          "degrees": "degree", "degree": "degree", "calories": "calorie", "liters": "liter", "litres": "liter",
          "times": "time"}
_FACT = re.compile(
    r"(?P<subject>\b[a-z][a-z' -]{2,60}?)\s+(?P<verb>is|are|was|were|needs?|takes?|lasts?|requires?|contains?|"
    r"has|have|grows?|weighs?|holds?)\s+(?:about |around |roughly |approximately |nearly |at least |up to |"
    r"only |over |under |less than |more than )?(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>%|percent|hours?|days?|"
    r"weeks?|months?|years?|minutes?|mg|mcg|ml|g|kg|cm|mm|inch(?:es)?|feet|foot|degrees?|calories|liters|"
    r"litres|times)\b", re.I)
_STOP = {"the", "a", "an", "this", "that", "these", "those", "your", "our", "their", "its", "his", "her", "my",
         "each", "every", "most", "many", "some", "it", "they", "which", "who", "and", "of", "in", "for", "to"}


@dataclass(frozen=True)
class Contradiction:
    subject: str
    first: tuple[str, str]  # (chapter, sentence)
    second: tuple[str, str]
    values: tuple[str, str]

    def describe(self) -> str:
        return (f"'{self.subject}': {self.values[0]} in {self.first[0]} but {self.values[1]} in {self.second[0]} "
                f"('{self.first[1][:70]}' / '{self.second[1][:70]}')")


def _subject(raw: str) -> str:
    words = [w for w in re.findall(r"[a-z']+", raw.lower()) if w not in _STOP]
    return " ".join(words[-3:])


def contradictions(chapters: Sequence, limit: int = 20) -> list[Contradiction]:
    """The same subject, verb and unit given different figures in two sentences."""
    facts: dict[tuple[str, str, str], tuple[float, str, str, str]] = {}
    found: list[Contradiction] = []
    reported: set[tuple[str, str, str]] = set()
    for chapter in chapters:
        for sentence in sentences(_prose(chapter.content)):
            text = " ".join(sentence.split())
            for match in _FACT.finditer(text):
                subject = _subject(match.group("subject"))
                if len(subject.split()) < 2:
                    continue  # "it is 5 days" says nothing comparable
                verb = re.sub(r"s$", "", match.group("verb").lower())
                verb = {"i": "be", "are": "be", "wa": "be", "were": "be", "ha": "have"}.get(verb, verb)
                key = (subject, verb, _UNITS[match.group("unit").lower()])
                value = float(match.group("number"))
                shown = f"{match.group('number')} {match.group('unit')}"
                if key not in facts:
                    facts[key] = (value, shown, chapter.title, text)
                    continue
                first_value, first_shown, first_chapter, first_text = facts[key]
                if first_value != value and key not in reported:
                    reported.add(key)
                    found.append(Contradiction(subject, (first_chapter, first_text), (chapter.title, text),
                                               (first_shown, shown)))
                    if len(found) >= limit:
                        return found
    return found


# --- references -------------------------------------------------------------------------------------------

_REF_HEADING = re.compile(r"^#{1,6}\s*(?:references|bibliography|sources|works cited|further reading)\s*$", re.I)
_PAREN_CITE = re.compile(r"\(([^()]{2,200}?\b(?:1[5-9]|20)\d{2}[a-z]?)\)")
_NARRATIVE_CITE = re.compile(
    r"\b([A-Z][A-Za-z'\-]+)(?:\s+(?:and|&)\s+[A-Z][A-Za-z'\-]+|\s+et al\.)?\s+\(((?:1[5-9]|20)\d{2})[a-z]?\)")
_ONE_CITE = re.compile(r"([A-Z][A-Za-z'\-]+)(?:[^;()]*?)[, ]\s*((?:1[5-9]|20)\d{2})[a-z]?")
_ENTRY = re.compile(r"^\s*(?:[-*]\s+|\d+[.)]\s+)?([A-Z][A-Za-z'\-]+)\b.*?\(?((?:1[5-9]|20)\d{2})[a-z]?\)?")


def citations(chapters: Sequence) -> list[tuple[str, str, str]]:
    """(surname, year, chapter) for every author-year citation in the prose, e.g. (Smith, 2020), Lee (2019)."""
    out = []
    for chapter in chapters:
        text = _prose(chapter.content)
        for group in _PAREN_CITE.findall(text):
            for part in group.split(";"):
                if m := _ONE_CITE.search(part.strip()):
                    out.append((m.group(1).lower(), m.group(2), chapter.title))
        for surname, year in _NARRATIVE_CITE.findall(text):
            out.append((surname.lower(), year, chapter.title))
    return out


def reference_entries(chapters: Sequence) -> list[tuple[str, str, str]]:
    """(surname, year, entry text) for each entry under a References / Bibliography / Sources heading."""
    out = []
    for chapter in chapters:
        inside = False
        for line in chapter.content.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                inside = bool(_REF_HEADING.match(stripped))
                continue
            if inside and stripped and (m := _ENTRY.match(stripped)):
                out.append((m.group(1).lower(), m.group(2), stripped[:160]))
    return out


def reference_problems(chapters: Sequence) -> list[str]:
    """Citations with no reference entry, and entries never cited. Empty when the book uses no author-year style."""
    cited = citations(chapters)
    entries = reference_entries(chapters)
    if not entries:
        return []  # no reference list: the citation check already reports author-year citations without one
    listed = {(s, y) for s, y, _ in entries}
    problems = []
    seen = set()
    for surname, year, chapter in cited:
        if (surname, year) not in listed and (surname, year) not in seen:
            seen.add((surname, year))
            problems.append(f"{chapter}: ({surname.title()}, {year}) has no entry in the reference list")
    used = {(s, y) for s, y, _ in cited}
    for surname, year, text in entries:
        if (surname, year) not in used:
            problems.append(f"Reference never cited in the text: {text[:100]}")
    return problems
