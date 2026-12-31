"""How good the book is and whether it is ready: ten scores, what stops it, and what to do next.

The scores are earned, not given:

* every score is worked out from checks on the text itself; a check that had nothing to judge lowers trust, never raises it;
* a failed critical check holds its score at 35 or lower, and the whole book under 50, 5 points less for each one more;
* the app can't read like an editor, so content quality can't pass 70 until an editor (Claude, or the owner) has been
  through the text. An editor's rating counts only with words quoted from the book. It can lower a score all the way, and
  lift it by at most 15 points; the four scores that need a reader stay at 85 or lower without a rating;
* "publication-ready" needs every stage done and no critical problem, whatever the average is.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, SEVERITY_WEIGHT, Finding, Result, Status
from kdp_autopilot.bookcraft.edits import Rating

CATEGORIES: tuple[tuple[str, str], ...] = (
    (k.CONTENT, "Content quality"), (k.ACCURACY, "Accuracy and reliability"), (k.ORIGINALITY, "Originality"),
    (k.STRUCTURE, "Structure and organization"), (k.READABILITY, "Readability"), (k.AUDIENCE, "Suits its readers"),
    (k.COMPLETENESS, "Completeness"), (k.EDITORIAL, "Editing"), (k.VISUAL, "Look and pictures"),
    (k.PUBLISHING, "Ready for the shop"))
LABELS = dict(CATEGORIES)
WEIGHTS = {k.CONTENT: 1.6, k.ACCURACY: 1.2, k.ORIGINALITY: 1.0, k.STRUCTURE: 1.0, k.READABILITY: 0.8, k.AUDIENCE: 1.0,
           k.COMPLETENESS: 1.2, k.EDITORIAL: 1.0, k.VISUAL: 0.8, k.PUBLISHING: 1.0}
CRITICAL_CAP, MAJOR_CAP, UNREAD_CAP, NOTHING_JUDGED = 35.0, 70.0, 70.0, 50.0
RATED = (k.CONTENT, k.STRUCTURE, k.AUDIENCE, k.READABILITY)
UNRATED_CAP = 85.0  # what checks alone can give a score that needs a reader
BLIND = {k.ACCURACY: (95.0, "No higher: the app can't tell whether a statement is true."),
         k.ORIGINALITY: (95.0, "No higher: the app can't search other books.")}
READY_OVERALL, READY_EACH = 80.0, 65.0

READY, UNFINISHED, WORK, STOPPED = "READY", "UNFINISHED", "WORK", "STOPPED"
STATUS_LABELS = {READY: "Publication-ready", UNFINISHED: "Good so far, not finished", WORK: "Needs more work",
                 STOPPED: "Not ready: serious problems"}

LIMITS = (
    "A high score means the checks and the edit found little left to put right. It doesn't promise that readers will like the book or that it will sell.",
    "The app compares the chapters with each other, with the texts you added for comparison and with the titles you saved. It can't "
    "search the web or other books, so it can't promise that nothing resembles another work.",
    "It finds claims without a source, wrong sums and facts that disagree. It can't tell whether a statement is true: that is your check.",
    "An editor's rating comes from an AI's reading, not from readers or a professional editor.")


@dataclass(frozen=True)
class CategoryScore:
    key: str
    label: str
    score: float
    weight: float
    note: str  # why it is not higher, in a few words
    results: tuple[Result, ...] = ()
    judged: bool = True  # False: nothing could be looked at yet, so the score only holds a place


@dataclass(frozen=True)
class Todo:
    """One thing to do, the most useful first."""

    title: str
    detail: str
    severity: str
    category: str
    findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class Report:
    overall: float
    status: str
    categories: tuple[CategoryScore, ...]
    todos: tuple[Todo, ...]
    results: tuple[Result, ...]
    unfinished: tuple[str, ...] = ()  # stages still open, in plain words
    limits: tuple[str, ...] = LIMITS
    strengths: tuple[str, ...] = field(default_factory=tuple)

    @property
    def label(self) -> str:
        return STATUS_LABELS[self.status]

    @property
    def critical(self) -> tuple[Result, ...]:
        return tuple(r for r in self.results if r.severity == CRITICAL and r.status == Status.FAIL)

    def category(self, key: str) -> CategoryScore:
        return next(c for c in self.categories if c.key == key)


def _small(label: str) -> str:
    return label[:1].lower() + label[1:]


def _category(key: str, results: Sequence[Result], rating: float | None, read: float, weight: float) -> CategoryScore:
    mine = [r for r in results if r.category == key]
    judged = [r for r in mine if r.status != Status.SKIP]
    if not judged:
        return CategoryScore(key, LABELS[key], NOTHING_JUDGED, weight, "It is judged when the book files are made." if key == k.VISUAL else "Nothing could be checked yet.",
                             tuple(mine), False)
    total = sum(SEVERITY_WEIGHT[r.severity] for r in judged)
    measured = sum(r.score * SEVERITY_WEIGHT[r.severity] for r in judged) / total
    score, note = measured, ""
    if rating is not None and key in RATED:
        score = rating if rating < measured else min(measured + 15, 0.5 * measured + 0.5 * rating)
        note = f"The editor gave {rating:.0f}." if rating < measured else ""
    elif key in RATED and score > UNRATED_CAP:
        score, note = UNRATED_CAP, "It can't go higher until an editor has rated it."
    if key == k.CONTENT and read < 0.95 and score > UNREAD_CAP:
        score, note = UNREAD_CAP, "It can't go higher until every chapter has had its edit."
    if key in BLIND and score > BLIND[key][0]:
        score, note = BLIND[key]
    if any(r.status == Status.FAIL and r.severity == MAJOR for r in judged) and score > MAJOR_CAP:
        worst = min((r for r in judged if r.status == Status.FAIL and r.severity == MAJOR), key=lambda r: r.score)
        score, note = MAJOR_CAP, f"Held back by: {_small(worst.label)}."
    if stopped := [r for r in judged if r.status == Status.FAIL and r.severity == CRITICAL]:
        score, note = min(score, CRITICAL_CAP), f"Stopped by: {_small(stopped[0].label)}."
    if not note:
        weak = min(judged, key=lambda r: (r.score, -SEVERITY_WEIGHT[r.severity]))
        note = f"Lowest: {_small(weak.label)}." if weak.score < 85 else ""
    return CategoryScore(key, LABELS[key], round(max(0.0, min(100.0, score)), 1), weight, note, tuple(mine))


NOT_DONE_YET = {"all_written", "pictures_there"}


def build(kind: k.WrittenKind, results: Sequence[Result], *, ratings: Sequence[Rating] = (), read_share: float = 0.0,
          unfinished: Sequence[str] = ()) -> Report:
    """The report for one book. ``ratings`` are only those already proven with a quotation (``edits.proven_ratings``)."""
    by_area: dict[str, list[float]] = {}
    for r in ratings:
        by_area.setdefault(r.area, []).append(r.score)
    categories = tuple(_category(key, results, sum(v) / len(v) if (v := by_area.get(key)) else None, read_share,
                                 WEIGHTS[key] * kind.weights.get(key, 1.0)) for key, _ in CATEGORIES)
    overall = sum(c.score * c.weight for c in categories) / sum(c.weight for c in categories)
    critical = [r for r in results if r.severity == CRITICAL and r.status == Status.FAIL]
    if critical:
        overall = min(overall, max(10.0, 54.0 - 5.0 * len(critical)))  # 49 for one, less for each one more
    if any(r.key not in NOT_DONE_YET for r in critical):
        status = STOPPED
    elif critical:  # only work that is still to come, not a fault in what is there
        status = UNFINISHED
    elif overall < READY_OVERALL - 5 or any(c.judged and c.score < READY_EACH - 5 for c in categories):
        status = WORK
    elif unfinished or overall < READY_OVERALL or any(c.score < READY_EACH for c in categories):
        status = UNFINISHED
    else:
        status = READY
    order = {CRITICAL: 0, MAJOR: 1}
    bad = [r for r in results if r.status in (Status.FAIL, Status.WARN)]
    bad.sort(key=lambda r: (r.status != Status.FAIL, order.get(r.severity, 2), r.score))
    todos = tuple(Todo(r.label, _advice(r), r.severity if r.status == Status.FAIL else "HINT", r.category, r.findings) for r in bad)
    strong = tuple(r.detail for r in results if r.status == Status.PASS and r.severity != "MINOR" and r.score >= 95)[:4]
    return Report(round(overall, 1), status, categories, todos, tuple(results), tuple(unfinished), strengths=strong)


def _advice(result: Result) -> str:
    fix = next((f.fix for f in result.findings if f.fix), "")
    detail = result.detail.rstrip()
    return f"{detail} {fix}".strip() if fix and fix not in detail else detail
