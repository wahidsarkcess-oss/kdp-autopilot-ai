"""What a check is, what it reads and what it reports. A new check is a function with the ``@check`` decorator."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING

from kdp_autopilot.quality.text import ChapterText

if TYPE_CHECKING:
    from kdp_autopilot.bookcraft.kinds import WrittenKind
    from kdp_autopilot.bookcraft.plan import Craft

# How much a check matters. A failed CRITICAL check keeps the book from being ready, whatever its other scores.
CRITICAL, MAJOR, MINOR = "CRITICAL", "MAJOR", "MINOR"
SEVERITY_WEIGHT = {CRITICAL: 3.0, MAJOR: 2.0, MINOR: 1.0}


class Status(str, Enum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"
    SKIP = "SKIP"  # could not be judged; never counted as a pass


@dataclass(frozen=True)
class Finding:
    message: str
    chapter: str | None = None
    quote: str = ""  # the exact words, when there are any
    fix: str = ""  # what to do about it, in plain words
    other: str = ""  # the exact words of the other place, when two places disagree
    other_chapter: str = ""


@dataclass(frozen=True)
class Result:
    key: str
    label: str
    category: str
    severity: str
    status: Status
    score: float  # 0 to 100
    detail: str
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class Outcome:
    """What a check function returns: its score and what it found. The registry turns it into a Result."""

    score: float
    detail: str
    findings: tuple[Finding, ...] = ()
    status: Status | None = None  # worked out from the score when left out


@dataclass(frozen=True)
class BookText:
    """Everything a check may look at (built by services.editorial, or by hand in a test)."""

    title: str
    kind: "WrittenKind"
    chapters: tuple[ChapterText, ...]
    subtitle: str | None = None
    craft: "Craft | None" = None
    chapter_ids: tuple[int | None, ...] = ()  # the stored ids, in the order of ``chapters``
    points: Mapping[str, list[str]] = field(default_factory=dict)  # chapter title -> points of its brief
    missing: tuple[str, ...] = ()  # planned chapters with no text
    target_reader: str = ""
    age_range: str | None = None
    outcomes: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()  # the author's own reference library
    pictures: Mapping[str, tuple[int, int, str]] = field(default_factory=dict)  # title -> (width, height, sha)
    clinical: bool = False

    def plan_of(self, index: int):
        from kdp_autopilot.bookcraft.plan import ChapterPlan
        if self.craft is None or index >= len(self.chapter_ids):
            return ChapterPlan()
        return self.craft.chapter(self.chapter_ids[index])

    @property
    def text(self) -> str:
        return "\n\n".join(c.content for c in self.chapters)


CheckFunction = Callable[[BookText], "Outcome | None"]


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    category: str
    severity: str
    function: CheckFunction
    families: tuple[str, ...] = ()  # empty = every family
    kinds: tuple[str, ...] = ()  # empty = every kind of those families
    not_kinds: tuple[str, ...] = ()

    def applies(self, kind: "WrittenKind") -> bool:
        if kind.key in self.not_kinds:
            return False
        if self.kinds:
            return kind.key in self.kinds
        return not self.families or kind.family in self.families


REGISTRY: dict[str, Check] = {}
WARN_BELOW, FAIL_BELOW = 85.0, 60.0


def check(key: str, label: str, category: str, severity: str, *, families: tuple[str, ...] = (),
          kinds: tuple[str, ...] = (), not_kinds: tuple[str, ...] = ()) -> Callable[[CheckFunction], CheckFunction]:
    """Register a check. A function returns None when it has nothing to judge (reported as SKIP)."""
    def add(function: CheckFunction) -> CheckFunction:
        if key in REGISTRY:
            raise ValueError(f"Two checks are called '{key}'")
        REGISTRY[key] = Check(key, label, category, severity, function, families, kinds, not_kinds)
        return function
    return add


def status_for(score: float) -> Status:
    return Status.FAIL if score < FAIL_BELOW else Status.WARN if score < WARN_BELOW else Status.PASS


def run(book: BookText, keys: set[str] | None = None) -> list[Result]:
    """Run every check that applies to this kind of book. A check that breaks is reported, never hidden."""
    out = []
    for item in REGISTRY.values():
        if not item.applies(book.kind) or (keys is not None and item.key not in keys):
            continue
        try:
            made = item.function(book)
        except Exception as exc:  # noqa: BLE001 - one broken check must not hide the others
            out.append(Result(item.key, item.label, item.category, item.severity, Status.SKIP, 0.0,
                              f"This check could not run ({type(exc).__name__})."))
            continue
        if made is None:
            out.append(Result(item.key, item.label, item.category, item.severity, Status.SKIP, 0.0,
                              "There is nothing of this kind in the book."))
            continue
        score = max(0.0, min(100.0, float(made.score)))
        out.append(Result(item.key, item.label, item.category, item.severity, made.status or status_for(score), score,
                          made.detail, tuple(made.findings[:25])))
    return out


def outcome(findings: list[Finding], ok: str, *, each: float = 15.0, floor: float = 0.0, per: float = 1.0,
            detail: str = "") -> Outcome:
    """A score that starts at 100 and loses ``each`` points for every finding (divided by ``per``)."""
    if not findings:
        return Outcome(100.0, ok)
    score = max(floor, 100.0 - each * len(findings) / max(per, 0.01))
    more = f" ({len(findings)} places)" if len(findings) > 1 else ""
    return Outcome(score, detail or findings[0].message + more, tuple(findings))
