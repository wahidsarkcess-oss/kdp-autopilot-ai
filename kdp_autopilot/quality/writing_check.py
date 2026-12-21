"""The writing check: what Quality Control would block in a chapter, found right after Claude's answer is pasted
(v0.17.0), so the owner fixes it before going on instead of weeks later.

It uses the same claim screen as Quality Control. It flags a sentence that Quality Control would make the owner
verify with a source and that cites nothing itself: a sentence still marked [SOURCE NEEDED], and a health, medical,
research or science statement (or a figure, in clinical material) with no citation in it. It does not flag what the
owner can settle in one step later (a word for a person only, a calculation exercise) or what sits under a
case-study, exercise, question or answer heading (the reader is not meant to learn it as fact).

A flag is never a verdict: a flagged sentence that stays is checked against a source in Quality Control, and a
sentence that is not flagged is not verified either.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

from kdp_autopilot.quality import citations as qcit
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.quality.text import sentences

# Headings of sections whose content is teaching material rather than taught fact.
TEACHING_HEADING = re.compile(
    r"\b(?:case stud(?:y|ies)|scenario|practi[cs]e|exercises?|activit(?:y|ies)|answers?|answer (?:key|guide)|"
    r"review questions|questions to think about|check your(?:self| understanding)|quiz|worked examples?|"
    r"competency checklist|self-assessment|reflection questions|apply it yourself|warm-up|challenge|try it)\b", re.I)
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
# A label on its own line in bold ("**Case Study 1: Mr Silva**") works as a heading below every Markdown level.
_LABEL = re.compile(r"^(?:\*\*|__)([^*_\n]{2,120}?):?(?:\*\*|__):?$")
# A paragraph that starts with a teaching label ("Case study: Mr Silva, 78, …", "**Practice 2:** Calculate …").
_LEAD = re.compile(
    r"^(?:\*\*|__)?((?:case stud(?:y|ies)|scenario|practi[cs]e(?: exercises?| questions?)?|exercises?|activity|"
    r"answers?|answer (?:key|guide)|worked examples?|quiz|review questions?|try it)\b[^:\n*_]{0,60}?)"
    r"(?:\*\*|__)?\s*[:\u2013\u2014]\s*(?:\*\*|__)?\s*(.*)$", re.I)
LABEL_LEVEL = 7
# A named patient or person ("Mr Silva", "Mrs. Okafor") usually means a case study; offered to the owner, not ticked.
CASE_PERSON = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Mx)\.?\s+[A-Z][a-z]+")
MAX_FLAGS = 60


@dataclass(frozen=True)
class Flag:
    sentence: str  # whitespace-normalised, as the claim screen sees it
    reason: str
    fix: str  # what to do, in plain words
    marked: bool = False  # it carries a [SOURCE NEEDED] marker


@dataclass(frozen=True)
class Section:
    heading: str
    text: str
    teaching: bool


def sections(content: str) -> list[Section]:
    """The chapter split at its headings. A section under a case-study, exercise, question or answer heading is
    teaching material, down to the next heading of the same or a higher level."""
    out: list[Section] = []
    heading, teaching, level, lines = "", False, 0, []
    teaching_level = 0
    for line in (content or "").splitlines():
        stripped = line.strip()
        m = _HEADING.match(stripped)
        label = _LABEL.match(stripped) if not m else None
        if label and len(label.group(1).split()) > 12:
            label = None
        lead = _LEAD.match(stripped) if not (m or label) else None
        if m or label or lead:
            out.append(Section(heading, "\n".join(lines), teaching))
            if m:
                level, heading = len(m.group(1)), m.group(2)
            else:
                level, heading = LABEL_LEVEL, (label or lead).group(1).strip()
            lines = [line] if lead else []  # the label stays: it is part of the sentence
            if teaching and level > teaching_level:
                continue  # a sub-heading inside a teaching section stays teaching material
            teaching = bool(lead) or bool(TEACHING_HEADING.search(heading))
            teaching_level = level if teaching else 0
            continue
        lines.append(line)
    out.append(Section(heading, "\n".join(lines), teaching))
    return [s for s in out if s.text.strip()]


def teaching_places(content: str) -> dict[str, str]:
    """Claim key -> the teaching heading the sentence sits under (case study, exercise, answers…)."""
    places: dict[str, str] = {}
    for section in sections(content):
        if section.teaching:
            for sentence in sentences(qc._prose(section.text)):
                places.setdefault(qc.claim_key(" ".join(sentence.split())), section.heading)
    return places


def in_teaching_sections(content: str) -> set[str]:
    """Claim keys of the sentences under teaching headings (for the bulk teaching-material choice in Quality
    Control: the owner still confirms each list)."""
    return set(teaching_places(content))


def _fix_for(claim: qc.Claim) -> str:
    if qc.SCIENTIFIC in claim.kinds:
        return ("Name a source from your Reference library in brackets, or remove the research wording "
                "('studies show', 'evidence suggests').")
    return ("Cite a source from your Reference library in brackets, or teach the principle and point the reader "
            "to their organisation's chart, policy or the current national guideline instead of the figure. If it "
            "is a case study or exercise, put it under a heading such as '## Case study' or '## Practice'.")


def review(content: str, *, clinical: bool) -> list[Flag]:
    """Sentences of one chapter that Quality Control would block and that cite nothing themselves."""
    flags: list[Flag] = []
    seen: set[str] = set()
    for section in sections(content):
        prose = qc._prose(section.text)
        marked = set(qc.marked_statements(prose))
        items = [" ".join(s.split()) for s in sentences(prose)]
        for text in items:
            if text in seen or len(text.split()) < 4:
                continue
            has_marker = bool(qc._MARKER.search(text))
            if has_marker or text in marked:
                seen.add(text)
                flags.append(Flag(text, "Marked [SOURCE NEEDED]" if has_marker else
                                  "The [SOURCE NEEDED] marker after it marks this sentence",
                                  "Replace the marker with a citation from your Reference library, or reword the "
                                  "sentence so it no longer states that fact (for example, point to local policy).",
                                  marked=True))
                continue
            if section.teaching or qc.is_question(text):
                continue
            kinds = qc._kinds(text)
            if not kinds:
                continue
            claim = qc.Claim(qc.claim_key(text), section.heading, text, kinds, qcit.has_citation(text))
            if not qc.must_verify(claim, clinical) or qc.may_dismiss(claim):
                continue
            if claim.cited:
                continue  # cited in the sentence itself: Quality Control checks the source against it
            seen.add(text)
            flags.append(Flag(text, "; ".join(qc.detection_reasons(text)) or "A claim to verify", _fix_for(claim)))
            if len(flags) >= MAX_FLAGS:
                return flags
    return flags


def review_chapters(chapters: Sequence[tuple[str, str]], *, clinical: bool) -> dict[str, list[Flag]]:
    """Chapter title -> its flags, for chapters with at least one."""
    out = {}
    for title, content in chapters:
        if found := review(content, clinical=clinical):
            out[title] = found
    return out


# --- asking Claude to fix them, and reading the answer back --------------------------------------------------------

FIX_RULES = """How to fix each sentence:
- If the sentence states a fact, figure, range, threshold, dose or timing that one of the author's sources below supports, keep it and add that source in brackets, for example (Royal College of Physicians, 2017). Cite only those sources. Never invent a source, a study, a statistic or a date.
- Otherwise rewrite it so it teaches the principle without stating the unsourced fact: tell the reader to use their organisation's chart, policy or the current national guideline. Keep the teaching point and the reading level.
- Do not use "always", "never", "usually", "often" or "commonly" with a clinical fact you are not citing.
- If the sentence is part of a case study, practice calculation, exercise or answer, reply KEEP: the author will put it under a heading such as '## Case study' or '## Practice'.
- If the sentence adds nothing the chapter needs, reply DELETE.
- Never write [SOURCE NEEDED]."""

_FIX_LINE = re.compile(r"^\s*(?:\*\*)?FIX\s+(\d+)\s*(?:\*\*)?\s*[:.)\-–]\s*(.*)$", re.I)


def fix_prompt(chapter_title: str, flags: Sequence[Flag], sources: Sequence[str], *, clinical: bool) -> str:
    listed = "\n".join(f"FIX {n}: {f.sentence}\n  Problem: {f.reason}" for n, f in enumerate(flags, 1))
    library = ("\n".join(f"- {s}" for s in sources) if sources
               else "- none yet (so do not cite anything: rewrite instead)")
    kind = "clinical teaching book" if clinical else "non-fiction book"
    return f"""Task: fix {len(flags)} sentence(s) in the chapter "{chapter_title}" of a {kind}, so that no statement depends on a source the author has not checked.

{FIX_RULES}

The author's sources (the only ones you may cite):
{library}

The sentences:
{listed}

Reply with exactly one line per sentence, in this format and nothing else:
FIX 1: the new sentence (or KEEP, or DELETE)
FIX 2: ..."""


@dataclass(frozen=True)
class FixAnswer:
    replacements: dict[int, str]  # fix number -> new text ("" deletes the sentence)
    kept: list[int]
    problems: list[str]


def read_fixes(answer: str, count: int) -> FixAnswer:
    """Claude's reply to ``fix_prompt``. A replacement that still carries a marker, or a line for a number that
    was not asked, is reported rather than used."""
    replacements: dict[int, str] = {}
    kept: list[int] = []
    problems: list[str] = []
    answered: set[int] = set()
    for line in (answer or "").splitlines():
        m = _FIX_LINE.match(line)
        if not m:
            continue
        n, text = int(m.group(1)), m.group(2).strip().strip("*").strip()
        if not 1 <= n <= count:
            problems.append(f"FIX {n} was not asked for; it was ignored.")
            continue
        if n in answered:
            problems.append(f"FIX {n} appears twice; the first one was used.")
            continue
        answered.add(n)
        if text.upper().rstrip(".") == "KEEP":
            kept.append(n)
        elif text.upper().rstrip(".") == "DELETE":
            replacements[n] = ""
        elif qc._MARKER.search(text):
            problems.append(f"FIX {n} still has a [SOURCE NEEDED] marker; it was not used.")
        elif not text:
            problems.append(f"FIX {n} is empty; it was not used.")
        else:
            replacements[n] = text
    missing = [n for n in range(1, count + 1) if n not in answered]
    if not answered and not problems:
        problems.append("No 'FIX 1: ...' lines were found. Copy Claude's whole answer.")
    elif missing:
        problems.append("No answer for FIX " + ", ".join(map(str, missing)) + "; those sentences are unchanged.")
    return FixAnswer(replacements, kept, problems)


def _span_pattern(sentence: str) -> re.Pattern:
    """The sentence as it appears in the raw chapter text: any run of spaces or line breaks between its words."""
    words = sentence.split()
    return re.compile(r"\s+".join(re.escape(w) for w in words))


def apply_fixes(content: str, flags: Sequence[Flag], fixes: FixAnswer) -> tuple[str, list[str]]:
    """The chapter text with each replacement put in place of its sentence. A sentence no longer found exactly
    once is left alone and reported."""
    problems: list[str] = []
    text = content
    for n, new in sorted(fixes.replacements.items()):
        sentence = flags[n - 1].sentence
        matches = list(_span_pattern(sentence).finditer(text))
        if len(matches) != 1:
            problems.append(f"FIX {n}: the sentence was {'not found' if not matches else 'found more than once'} "
                            "in the chapter, so it was not changed.")
            continue
        m = matches[0]
        if new:
            text = text[:m.start()] + new + text[m.end():]
        else:
            end = m.end()
            while end < len(text) and text[end] == " ":
                end += 1
            text = text[:m.start()] + text[end:]
    return text, problems
