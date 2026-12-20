"""Citation integrity: in-text citations against the reference list, entry by entry (pure functions, no network).

Recognised styles:

* **Author-year (APA, Harvard)**: ``(Smith, 2020)``, ``(Smith & Lee, 2019; Brown et al., 2021)``, ``Smith (2020)``.
* **Institutional authors**: ``(World Health Organization, 2023)`` and ``(WHO, 2023)`` match an entry such as
  ``World Health Organization (WHO). (2023). ...`` (an acronym in brackets, or the initials of the name).
* **Numeric (Vancouver)**: ``[1]``, ``[2, 3]``, ``[4-6]`` against entries numbered ``1.`` or ``[1]``.
* **Footnotes and endnotes**: ``[^1]`` with a definition ``[^1]: ...``.
* **Links and DOIs**: https addresses, ``doi:10.xxxx/...``, ``https://doi.org/10.xxxx/...``.
* **SOURCE NEEDED markers**: ``[SOURCE NEEDED: ...]`` left in the text.

The screen checks structure only. It never opens a link, never looks a reference up, never fills in a missing
detail and never decides that an entry supports a claim: a citation next to a sentence is not evidence that the
source says it. Each problem carries the exact passage, so the owner can repair it in the correction workspace.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from kdp_autopilot.quality import claims as qc
from kdp_autopilot.quality.text import normalize, paragraphs, sentences

MISSING_ENTRY, UNCITED_ENTRY, DUPLICATE_ENTRY, MALFORMED_ENTRY = ("MISSING_ENTRY", "UNCITED_ENTRY",
                                                                  "DUPLICATE_ENTRY", "MALFORMED_ENTRY")
MISSING_FOOTNOTE, UNUSED_FOOTNOTE, SOURCE_NEEDED, CLAIM_NO_CITATION = ("MISSING_FOOTNOTE", "UNUSED_FOOTNOTE",
                                                                      "SOURCE_NEEDED", "CLAIM_NO_CITATION")
BAD_LINK, BAD_DOI = "BAD_LINK", "BAD_DOI"
KIND_LABELS = {
    MISSING_ENTRY: "Citation with no reference entry", UNCITED_ENTRY: "Reference never cited",
    DUPLICATE_ENTRY: "Duplicate reference", MALFORMED_ENTRY: "Reference missing details",
    MISSING_FOOTNOTE: "Footnote with no text", UNUSED_FOOTNOTE: "Footnote never used",
    SOURCE_NEEDED: "Still marked SOURCE NEEDED", CLAIM_NO_CITATION: "Must-verify claim with no citation nearby",
    BAD_LINK: "Link readers can't safely use", BAD_DOI: "Malformed DOI",
}
# Problems that block approval in the quality report (the rest are warnings for the owner).
BLOCKING_KINDS = frozenset({MISSING_FOOTNOTE, SOURCE_NEEDED})
APA, NUMERIC, INSTITUTIONAL, FOOTNOTE, LINK_ONLY, UNKNOWN = ("APA", "NUMERIC", "INSTITUTIONAL", "FOOTNOTE",
                                                              "LINK_ONLY", "UNKNOWN")
STYLE_LABELS = {APA: "Author-year (APA/Harvard)", NUMERIC: "Numeric (Vancouver)", INSTITUTIONAL: "Institutional author",
                FOOTNOTE: "Footnote or endnote", LINK_ONLY: "Link or DOI only", UNKNOWN: "Not recognised"}

_REF_HEADING = re.compile(r"^#{1,6}\s*(?:references|bibliography|sources|works cited|further reading|notes|"
                          r"endnotes)\s*$", re.I)
_YEAR = r"(?:1[5-9]|20)\d{2}[a-z]?"
_NUMERIC_CITE = re.compile(r"(?<![\^\w])\[(\d{1,3}(?:\s*[-–,]\s*\d{1,3})*)\](?![(:])"
                           r"|<sup>\s*\[?(\d{1,3}(?:\s*[-–,]\s*\d{1,3})*)\]?\s*</sup>")
_NUMBERED_ENTRY = re.compile(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})[.)])\s+(.+)$")
_FOOTNOTE_REF = re.compile(r"\[\^([^\]\s]+)\](?!:)")
_FOOTNOTE_DEF = re.compile(r"^\s*\[\^([^\]\s]+)\]:\s*(.*)$")
_URL = re.compile(r"https?://[^\s)>\]]+|www\.[^\s)>\]]+", re.I)
_DOI_TOKEN = re.compile(r"(?:\bdoi:\s*|https?://(?:dx\.)?doi\.org/)(\S+)", re.I)
_DOI_OK = re.compile(r"^10\.\d{4,9}/[^\s]+[^\s.,;]$")
_SOURCE_NEEDED = re.compile(r"\[SOURCE NEEDED[^\]]*\]", re.I)
_APA_ENTRY = re.compile(r"^[A-Z][A-Za-z'’\-]+,\s+(?:[A-Z]\.\s?)+.*?\((?:" + _YEAR + r"|n\.d\.)[^)]*\)\.?\s+\S")
_VANCOUVER_BODY = re.compile(r"^[A-Z][A-Za-z'’\-]+\s+[A-Z]{1,3}\b")
_ORG_ENTRY = re.compile(r"^((?:[A-Z][A-Za-z&'’\-]*\s+){1,8}[A-Z][A-Za-z&'’\-]*)\s*(?:\(([A-Z]{2,10})\))?[.,]?\s*"
                        r"\(?(" + _YEAR + r"|n\.d\.)")
_ACRONYM = re.compile(r"\(([A-Z]{2,10})\)")
_STOP_INITIALS = {"of", "for", "and", "the", "on", "in", "&"}


@dataclass(frozen=True)
class Entry:
    chapter: str
    text: str
    style: str
    number: str | None  # for numbered (Vancouver) entries
    footnote: str | None  # for footnote definitions
    names: tuple[str, ...]  # lower-case surnames, organisation names and acronyms it can be cited by
    year: str | None


@dataclass(frozen=True)
class CitationProblem:
    kind: str
    chapter: str
    passage: str  # the exact text in the manuscript
    detail: str

    @property
    def key(self) -> str:
        raw = f"{self.kind}|{self.chapter}|{normalize(self.passage)}|{self.detail}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    @property
    def blocking(self) -> bool:
        return self.kind in BLOCKING_KINDS

    @property
    def label(self) -> str:
        return KIND_LABELS[self.kind]


def _initials(name: str) -> str:
    return "".join(w[0] for w in name.split() if w.lower() not in _STOP_INITIALS and w[:1].isalpha()).lower()


def classify_entry(text: str) -> tuple[str, tuple[str, ...], str | None]:
    """(style, names it can be cited by, year) for one reference-list line."""
    year_match = re.search(r"\b(" + _YEAR + r")\b|\(n\.d\.\)", text)
    year = (year_match.group(1) or "n.d.")[:4] if year_match and year_match.group(1) else (
        "n.d." if year_match else None)
    names: set[str] = set()
    acronym = _ACRONYM.search(text[:200])
    if _APA_ENTRY.match(text):
        names.add(re.match(r"[A-Za-z'’\-]+", text).group(0).lower())
        return APA, tuple(sorted(names)), year
    if (org := _ORG_ENTRY.match(text)) and len(org.group(1).split()) >= 2:
        name = org.group(1).strip()
        names.update({name.lower(), name.split()[0].lower(), _initials(name)})
        if org.group(2):
            names.add(org.group(2).lower())
        return INSTITUTIONAL, tuple(sorted(n for n in names if n)), year
    if acronym:
        names.add(acronym.group(1).lower())
    first = re.match(r"[A-Z][A-Za-z'’\-]+", text)
    if first:
        names.add(first.group(0).lower())
    if _VANCOUVER_BODY.match(text):
        return NUMERIC, tuple(sorted(names)), year
    if not first and (_URL.search(text) or _DOI_TOKEN.search(text)):
        return LINK_ONLY, (), year
    return (APA if first and year else UNKNOWN), tuple(sorted(names)), year


def _reference_lines(content: str):
    inside = False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            inside = bool(_REF_HEADING.match(stripped))
            continue
        if inside and stripped:
            yield re.sub(r"^[-*]\s+", "", stripped)


def entries(chapters: Sequence) -> list[Entry]:
    out = []
    for chapter in chapters:
        for line in _reference_lines(chapter.content):
            if m := _FOOTNOTE_DEF.match(line):
                continue  # footnote definitions are handled with the footnotes
            number = None
            if m := _NUMBERED_ENTRY.match(line):
                number, line = m.group(1) or m.group(2), m.group(3)
            style, names, year = classify_entry(line)
            if number is not None and style in (APA, UNKNOWN):
                style = NUMERIC
            out.append(Entry(chapter.title, line[:400], style, number, None, names, year))
        for line in chapter.content.splitlines():
            if m := _FOOTNOTE_DEF.match(line):
                out.append(Entry(chapter.title, m.group(2)[:400], FOOTNOTE, None, m.group(1), (), None))
    return out


def _numbers(group: str) -> list[str]:
    out = []
    for part in re.split(r"\s*,\s*", group):
        if m := re.match(r"(\d+)\s*[-–]\s*(\d+)$", part):
            lo, hi = int(m.group(1)), int(m.group(2))
            out += [str(n) for n in range(lo, min(hi, lo + 50) + 1)] if hi >= lo else [m.group(1), m.group(2)]
        elif part.strip().isdigit():
            out.append(part.strip())
    return out


def _body(content: str) -> str:
    """The chapter without its reference list and footnote definitions (where citations are made)."""
    out, inside = [], False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            inside = bool(_REF_HEADING.match(stripped))
            out.append(line if not inside else "")
            continue
        if not inside and not _FOOTNOTE_DEF.match(stripped):
            out.append(line)
    return "\n".join(out)


def _sentence_with(text: str, needle: str) -> str:
    for sentence in sentences(text):
        if needle in sentence:
            return " ".join(sentence.split())[:600]
    return needle


def has_citation(text: str) -> bool:
    return bool(qc._CITED.search(text) or _NUMERIC_CITE.search(text) or _FOOTNOTE_REF.search(text)
                or qc._PAREN_CITE.search(text) or qc._NARRATIVE_CITE.search(text))


def problems(chapters: Sequence, *, clinical: bool = False, verdicts: Mapping[str, str] | None = None
             ) -> list[CitationProblem]:
    """Every structural citation problem, with the exact passage. ``verdicts``: claim key -> settled verdict, so a
    claim the owner has verified with a checked source is not reported as lacking a nearby citation."""
    verdicts = verdicts or {}
    found: list[CitationProblem] = []
    listed = entries(chapters)
    ref_entries = [e for e in listed if e.style != FOOTNOTE]
    by_name_year: dict[tuple[str, str], list[Entry]] = defaultdict(list)
    for e in ref_entries:
        for name in e.names:
            by_name_year[(name, (e.year or "")[:4])].append(e)
    numbered: dict[str, Entry] = {}
    for e in ref_entries:
        if e.number and e.number in numbered:
            found.append(CitationProblem(DUPLICATE_ENTRY, e.chapter, e.text,
                                         f"Two reference entries are numbered {e.number}."))
        elif e.number:
            numbered[e.number] = e
    if numbered:
        numbers = sorted(int(n) for n in numbered)
        gaps = sorted(set(range(1, numbers[-1] + 1)) - set(numbers))
        if gaps:
            first = numbered[str(numbers[0])]
            found.append(CitationProblem(MALFORMED_ENTRY, first.chapter, f"Numbered reference list 1–{numbers[-1]}",
                                         "The numbered reference list skips "
                                         + ", ".join(str(g) for g in gaps[:20]) + "."))
    defs = {e.footnote: e for e in listed if e.style == FOOTNOTE}
    used_entries: set[int] = set()
    used_footnotes: set[str] = set()
    reported: set[tuple[str, str]] = set()

    for chapter in chapters:
        body = _body(chapter.content)
        # author-year and institutional
        for match in qc._PAREN_CITE.finditer(body):
            for part in match.group(1).split(";"):
                m = qc._ONE_CITE.search(part.strip()) or re.search(r"\b([A-Z]{2,10})\b[^;]*?((?:1[5-9]|20)\d{2})",
                                                                   part)
                if not m:
                    continue
                name_part = part.strip()[:m.end(1)]
                candidates = {m.group(1).lower()}
                org = re.match(r"((?:[A-Z][A-Za-z&'’\-]*\s+){1,8}[A-Z][A-Za-z&'’\-]*)", part.strip())
                if org and len(org.group(1).split()) >= 2:
                    candidates |= {org.group(1).lower(), _initials(org.group(1))}
                year = m.group(2)[:4]
                hits = [e for c in candidates for e in by_name_year.get((c, year), [])]
                if hits:
                    used_entries.update(id(e) for e in hits)
                elif ref_entries and (name_part, year) not in reported:
                    reported.add((name_part, year))
                    found.append(CitationProblem(MISSING_ENTRY, chapter.title, _sentence_with(body, match.group(0)),
                                                 f"{match.group(0)} has no entry in the reference list."))
        for match in qc._NARRATIVE_CITE.finditer(body):
            name, year = match.group(1).lower(), match.group(2)
            hits = by_name_year.get((name, year), [])
            if hits:
                used_entries.update(id(e) for e in hits)
            elif ref_entries and (name, year) not in reported:
                reported.add((name, year))
                found.append(CitationProblem(MISSING_ENTRY, chapter.title, _sentence_with(body, match.group(0)),
                                             f"{match.group(0)} has no entry in the reference list."))
        # numeric
        for match in _NUMERIC_CITE.finditer(body):
            for number in _numbers(match.group(1) or match.group(2)):
                if number in numbered:
                    used_entries.add(id(numbered[number]))
                elif ("#", number) not in reported:
                    reported.add(("#", number))
                    found.append(CitationProblem(MISSING_ENTRY, chapter.title, _sentence_with(body, match.group(0)),
                                                 f"Reference [{number}] is cited but no entry is numbered {number}."))
        # footnotes
        for match in _FOOTNOTE_REF.finditer(body):
            key = match.group(1)
            used_footnotes.add(key)
            if key not in defs and ("^", key) not in reported:
                reported.add(("^", key))
                found.append(CitationProblem(MISSING_FOOTNOTE, chapter.title, _sentence_with(body, match.group(0)),
                                             f"Footnote [^{key}] is used but has no text."))
        for match in _SOURCE_NEEDED.finditer(chapter.content):
            found.append(CitationProblem(SOURCE_NEEDED, chapter.title, _sentence_with(chapter.content, match.group(0)),
                                         "A statement is still marked as needing a source."))
        for match in _URL.finditer(chapter.content):
            url = match.group(0).rstrip(".,;")
            lowered = url.lower()
            if lowered.startswith(("http://", "www.")):
                found.append(CitationProblem(BAD_LINK, chapter.title, url[:300], "The link does not use https."))
            elif "localhost" in lowered or re.match(r"https://\d+\.\d+", lowered) or "." not in lowered[8:].split("/")[0]:
                found.append(CitationProblem(BAD_LINK, chapter.title, url[:300], "Not a public https address."))
        for match in _DOI_TOKEN.finditer(chapter.content):
            doi = match.group(1).rstrip(".,;)")
            if not _DOI_OK.match(doi):
                found.append(CitationProblem(BAD_DOI, chapter.title, match.group(0)[:300],
                                             f"'{doi[:80]}' is not a well-formed DOI (10.xxxx/...)."))

    # entries never cited, missing details, duplicates
    seen: dict[str, Entry] = {}
    uses_numeric = any(_NUMERIC_CITE.search(_body(c.content)) for c in chapters)
    for e in ref_entries:
        if id(e) not in used_entries and (e.number is None or uses_numeric):
            found.append(CitationProblem(UNCITED_ENTRY, e.chapter, e.text, "No citation in the text points to this "
                                                                             "entry."))
        missing = []
        if e.year is None:
            missing.append("a year (or n.d.)")
        title_part = re.sub(r"^.*?\((?:" + _YEAR + r"|n\.d\.)[^)]*\)\.?", "", e.text) if e.style == APA else e.text
        if len(re.findall(r"[A-Za-z]{2,}", title_part)) < 3:
            missing.append("a title")
        if e.style == UNKNOWN:
            missing.append("a recognisable author or organisation")
        if missing:
            found.append(CitationProblem(MALFORMED_ENTRY, e.chapter, e.text, "The entry lacks " + ", ".join(missing)
                                         + ". Add the details from the source itself; never guess them."))
        doi = _DOI_TOKEN.search(e.text)
        keys = [" ".join(re.findall(r"[a-z0-9]+", normalize(e.text)))]
        if doi:
            keys.append("doi:" + doi.group(1).lower().rstrip(".,;"))
        for key in keys:
            if key in seen and seen[key] is not e:
                found.append(CitationProblem(DUPLICATE_ENTRY, e.chapter, e.text,
                                             f"Same reference as '{seen[key].text[:100]}' ({seen[key].chapter})."))
                break
            seen.setdefault(key, e)
    for key, e in defs.items():
        if key not in used_footnotes:
            found.append(CitationProblem(UNUSED_FOOTNOTE, e.chapter, f"[^{key}]: {e.text}"[:400],
                                         f"Footnote [^{key}] is defined but never used."))

    # must-verify claims with no citation in the sentence or the sentences beside it
    for chapter in chapters:
        for para in paragraphs(qc._prose(chapter.content)):
            items = [" ".join(s.split()) for s in sentences(para)]
            for i, text in enumerate(items):
                kinds = qc._kinds(text)
                if not kinds or qc.is_question(text):
                    continue
                claim = qc.Claim(qc.claim_key(text), chapter.title, text, kinds, has_citation(text))
                if not qc.must_verify(claim, clinical) or qc.settled_by(verdicts.get(claim.key), claim, clinical):
                    continue
                nearby = items[max(0, i - 1):i + 2]
                if not any(has_citation(s) for s in nearby):
                    found.append(CitationProblem(CLAIM_NO_CITATION, chapter.title, text[:600],
                                                 "No citation in this sentence or the ones beside it. A citation is "
                                                 "not proof: the claim still needs a checked source."))
    # The same problem at the same passage is reported once (a marker, link, entry or sentence that repeats word
    # for word): one repair fixes every copy, and each problem's key must be unique on the page.
    unique: dict[str, CitationProblem] = {}
    for problem in found:
        unique.setdefault(problem.key, problem)
    return list(unique.values())


def numeric_citation_count(chapters: Sequence) -> int:
    """How many numeric (Vancouver) citation marks the text has: [1], [2, 3], [4-6] or <sup>1</sup>."""
    return sum(len(_NUMERIC_CITE.findall(_body(c.content))) for c in chapters)


def style_summary(chapters: Sequence) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for e in entries(chapters):
        counts[e.style] += 1
    return dict(counts)
