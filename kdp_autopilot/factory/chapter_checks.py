"""Chapter structure validation (Book Factory stage 9).

Checks one chapter's text against its brief. Each check returns PASS,
WARNING, FAIL or NOT_EVALUABLE; a check that cannot run is never PASS.
Consistency across chapters, facts and references, originality and
editorial review are Phase 4.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.factory.guards import find_boilerplate, find_placeholders, STYLE_IMITATION

PICTURE_PAGE_WORDS = 120  # a brief this short is a page of a picture story, not a chapter
MIN_SHARE_FAIL = 0.25
MIN_SHARE_WARN = 0.6
MAX_SHARE_WARN = 1.6
SOURCE_MARKER = re.compile(r"\[SOURCE NEEDED:[^\]]*\]", re.I)
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’-]*")
_STOP = {
    "the", "and", "for", "with", "that", "this", "your", "from", "into", "about", "what", "when", "how", "why",
    "are", "you", "can", "will", "their", "they", "them", "its", "use", "using", "make", "making", "more", "each",
}


@dataclass(frozen=True)
class ChapterCheck:
    name: str
    status: CheckStatus
    detail: str


def word_count(text: str) -> int:
    return len(_WORD.findall(text or ""))


def overall_status(checks: list[ChapterCheck]) -> CheckStatus:
    statuses = {c.status for c in checks}
    for status in (CheckStatus.FAIL, CheckStatus.NOT_EVALUABLE, CheckStatus.WARNING):
        if status in statuses:
            return status
    return CheckStatus.PASS if checks else CheckStatus.NOT_EVALUABLE


def checks_to_dicts(checks: list[ChapterCheck]) -> list[dict[str, str]]:
    return [{**asdict(c), "status": c.status.value} for c in checks]


def _significant(text: str) -> set[str]:
    return {w.lower().strip("'’-") for w in _WORD.findall(text) if len(w) > 3 and w.lower() not in _STOP}


def validate_chapter(text: str, *, title: str, target_words: int | None, points: list[str]) -> list[ChapterCheck]:
    checks: list[ChapterCheck] = []
    body = (text or "").strip()
    words = word_count(body)

    if not body:
        return [ChapterCheck("Content present", CheckStatus.FAIL, "The chapter is empty.")]
    checks.append(ChapterCheck("Content present", CheckStatus.PASS, f"{words:,} words"))

    # Length against the brief
    if not target_words:
        checks.append(ChapterCheck("Length", CheckStatus.NOT_EVALUABLE, "No target length in the brief yet."))
    else:
        share = words / target_words
        if share < MIN_SHARE_FAIL:  # a page of a picture story may hold one word on purpose
            status = CheckStatus.FAIL if target_words > PICTURE_PAGE_WORDS else CheckStatus.WARNING
        elif share < MIN_SHARE_WARN or share > MAX_SHARE_WARN:
            status = CheckStatus.WARNING
        else:
            status = CheckStatus.PASS
        checks.append(ChapterCheck("Length", status, f"{words:,} of about {target_words:,} target words ({share:.0%})"))

    # Heading
    first = body.splitlines()[0].strip()
    if first.startswith("#"):
        checks.append(ChapterCheck("Chapter heading", CheckStatus.PASS, first.lstrip("# ").strip()[:120]))
    else:
        checks.append(ChapterCheck("Chapter heading", CheckStatus.WARNING,
                                   f"The text does not start with a Markdown heading such as '# {title}'."))

    # Placeholders and assistant remarks
    problems = find_placeholders(body) + find_boilerplate(body)
    if STYLE_IMITATION.search(body):
        problems.append("style-imitation wording")
    checks.append(ChapterCheck(
        "No placeholders or AI remarks",
        CheckStatus.FAIL if problems else CheckStatus.PASS,
        ("Found: " + ", ".join(problems[:4])) if problems else "None found",
    ))

    # Cut-off ending
    last = body.rstrip()[-1]
    if last in ".!?\"'”’)*_:":
        checks.append(ChapterCheck("Complete ending", CheckStatus.PASS, "Ends on a full sentence or list item"))
    else:
        checks.append(ChapterCheck("Complete ending", CheckStatus.WARNING,
                                   "The last sentence looks cut off; the answer may have been truncated."))

    # Coverage of the brief's points
    if not points:
        checks.append(ChapterCheck("Covers the brief", CheckStatus.NOT_EVALUABLE, "The brief has no points to check."))
    else:
        present = _significant(body)
        missing = [p for p in points if _significant(p) and not (_significant(p) & present)]
        if not missing:
            checks.append(ChapterCheck("Covers the brief", CheckStatus.PASS, f"All {len(points)} points are mentioned"))
        else:
            checks.append(ChapterCheck("Covers the brief", CheckStatus.WARNING,
                                       f"{len(missing)} of {len(points)} points look unaddressed: "
                                       + "; ".join(m[:80] for m in missing[:3])))

    # Repeated paragraphs inside the chapter
    paragraphs = [" ".join(p.split()).lower() for p in re.split(r"\n\s*\n", body) if len(p.split()) >= 12]
    repeats = len(paragraphs) - len(set(paragraphs))
    checks.append(ChapterCheck(
        "No repeated paragraphs",
        CheckStatus.WARNING if repeats else CheckStatus.PASS,
        f"{repeats} paragraph(s) appear more than once" if repeats else "No paragraph repeats",
    ))

    # Claims flagged for a source
    markers = SOURCE_MARKER.findall(body)
    checks.append(ChapterCheck(
        "Sources flagged",
        CheckStatus.WARNING if markers else CheckStatus.PASS,
        f"{len(markers)} statement(s) marked [SOURCE NEEDED] must be checked before publishing"
        if markers else "No statements marked as needing a source",
    ))
    return checks
