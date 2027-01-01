"""From the checks of the text (``bookcraft.checks``) to problems of the publication gate."""

from __future__ import annotations

from collections.abc import Sequence

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, Finding, Result, Status
from kdp_autopilot.verify.model import (
    ANSWERS, BLOCKER, CONSISTENCY, EDITING, FACTS, LAYOUT, METADATA, NOTE, ORIGINAL, PICTURES, READERS, SECTIONS, SUMS, WARNING, Problem)

# What each check of the text is about. A check that is not here follows its category.
_REQUIREMENT = {"arithmetic": SUMS, "answers_match": ANSWERS, "puzzles_right": ANSWERS, "contradictions": CONSISTENCY, "continuity": CONSISTENCY, "source_markers": FACTS,
                "made_up_authority": FACTS, "credentials": FACTS, "promises": FACTS, "quotes_by_name": FACTS, "facts_checked": FACTS, "placeholders": SECTIONS,
                "whole_chapters": SECTIONS, "all_written": SECTIONS, "covers_plan": SECTIONS, "length": SECTIONS, "title_rules": METADATA, "title_clear": METADATA,
                "other_peoples_characters": ORIGINAL, "safe_for_children": READERS, "safety_first": READERS, "page_design": LAYOUT}
_BY_CATEGORY = {k.ACCURACY: FACTS, k.ORIGINALITY: ORIGINAL, k.COMPLETENESS: SECTIONS, k.VISUAL: PICTURES, k.AUDIENCE: READERS, k.READABILITY: READERS, k.PUBLISHING: METADATA}

# Not critical for the score, but the shop's gate stops at them all the same.
_STOPS_TOO = {"contradictions", "editor_rewrites"}
# Work that the gate names itself, or that other checks look at more closely.
_ELSEWHERE = {"editor_facts", "facts_checked", "ai_declared", "originality_review", "edited"}
# Rules that can be wrong about a good sentence: the owner may keep it, and must say why.
_KEEPS = {"continuity": "why both are right", "contradictions": "why both figures are right", "repeated_passages": "why the passage is meant to come twice",
          "credentials": "that this is true of you", "promises": "why the promise holds", "made_up_authority": "which study or person is meant, and where to find it",
          "arithmetic": "why the sum is right", "safe_for_children": "why it suits the child", "answers_match": "why the question needs no answer",
          "whole_chapters": "why the chapter ends there", "editor_rewrites": "why the part is good as it is", "other_peoples_characters": "why you may use the name",
          "puzzles_right": "why the puzzle is right", "source_markers": ""}
# These also stop books made before v0.37, whose reports only advise about everything else.
_OLD_TOO = {"arithmetic", "figures_work"}

_WHY = {SUMS: "A reader who works it out will find the mistake.", ANSWERS: "The reader can't check their work.", CONSISTENCY: "A reader who notices it stops trusting the book.",
        FACTS: "The book claims something that nobody can check.", SECTIONS: "The buyer would get an unfinished book.", METADATA: "The shop can refuse the title.",
        ORIGINAL: "The shop and the reader expect text of your own.", READERS: "It can put off or harm the reader it is written for.", PICTURES: "The reader would miss it on the page.",
        EDITING: "It makes the book look careless.", LAYOUT: "The pages would not look as they should."}


def _severity(r: Result) -> str:
    if r.status == Status.FAIL:
        return BLOCKER if r.severity == CRITICAL or r.key in _STOPS_TOO else WARNING if r.severity == MAJOR else NOTE
    return WARNING if r.severity in (CRITICAL, MAJOR) and r.score < 75 else NOTE


def problems_of(result: Result) -> list[Problem]:
    """The problems behind a check that did not pass, one for each finding."""
    if result.status not in (Status.FAIL, Status.WARN) or result.key in _ELSEWHERE or result.key.startswith("file_"):
        return []
    about = _REQUIREMENT.get(result.key, _BY_CATEGORY.get(result.category, EDITING))
    severity = _severity(result)
    out = []
    for f in result.findings or (Finding(result.detail),):
        fix = f.fix or next((x.fix for x in result.findings if x.fix), "") or "Change it in the chapter."
        out.append(Problem(result.key, about, severity, f"{result.label}: {f.message}" if f.message else result.label, _WHY[about], fix, f.chapter, quote=f.quote[:300],
                           keeps=_KEEPS.get(result.key, "") if severity == BLOCKER else "", mark=f.quote or f.message, old_books=result.key in _OLD_TOO,
                           other=f.other[:300], other_chapter=f.other_chapter))
    return out


def explained(results: Sequence[Result], accepted: set[str]) -> list[Result]:
    """Failed checks whose every finding the owner has explained count as looked at, not as passed."""
    from kdp_autopilot.bookcraft.score import accepted_result

    out = []
    for r in results:
        found = problems_of(r) if r.status == Status.FAIL else []
        out.append(accepted_result(r) if found and all(p.key in accepted for p in found) else r)
    return out
