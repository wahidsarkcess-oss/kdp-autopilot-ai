"""Whether a niche's opportunity score is improving or declining between the owner's scoring runs.

Only the app's own saved scores are compared. Each score comes from the evidence the owner recorded (list
positions, BSR snapshots, ratings, notes), so a trend says how *that evidence* changed: never actual Amazon sales
or demand. With fewer than two numeric scores, or scores the engine can't compare, the answer is INSUFFICIENT DATA.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from kdp_autopilot.domain.enums import Confidence
from kdp_autopilot.services import opportunities as opp

IMPROVING, DECLINING, STEADY, INSUFFICIENT = "IMPROVING", "DECLINING", "STEADY", "INSUFFICIENT_DATA"
LABELS = {IMPROVING: "Improving", DECLINING: "Declining", STEADY: "Steady", INSUFFICIENT: "Insufficient data"}
STEADY_BAND = 5.0  # points either way that count as no real change
FACTOR_BAND = 10.0  # a factor that moved at least this much is named


@dataclass(frozen=True)
class Trend:
    status: str
    previous: float | None = None
    latest: float | None = None
    days_between: int | None = None
    factor_changes: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def change(self) -> float | None:
        return None if self.previous is None or self.latest is None else self.latest - self.previous

    @property
    def summary(self) -> str:
        if self.status == INSUFFICIENT:
            return "Insufficient data for a trend. " + (self.notes[0] if self.notes else "")
        return (f"{LABELS[self.status]}: {self.previous:.0f} → {self.latest:.0f} "
                f"({self.change:+.0f} points over {self.days_between} day(s)).")


def opportunity_trend(session: Session, niche_id: int) -> Trend:
    scored = [row for row in opp.score_history(session, niche_id) if row.overall_score is not None]
    if len(scored) < 2:
        return Trend(INSUFFICIENT, notes=("Score the niche at least twice, with fresh evidence, to see a trend.",))
    newer, older = opp.load_result(scored[0]), opp.load_result(scored[1])
    if newer.engine_version != older.engine_version:
        return Trend(INSUFFICIENT, notes=(f"The last two scores came from different scoring engines "
                                          f"({older.engine_version} and {newer.engine_version}); score again to "
                                          "compare like with like.",))
    days = max(0, (opp._aware(scored[0].scored_at) - opp._aware(scored[1].scored_at)).days)
    change = newer.overall_score - older.overall_score
    status = IMPROVING if change >= STEADY_BAND else DECLINING if change <= -STEADY_BAND else STEADY
    moved = []
    before = {f.factor: f for f in older.factors}
    for f in newer.factors:
        old = before.get(f.factor)
        if old is None or old.score is None or f.score is None:
            continue
        delta = f.score - old.score
        if abs(delta) >= FACTOR_BAND:
            moved.append(f"{f.label}: {old.score:.0f} → {f.score:.0f}")
    notes = []
    if {f.factor: f.weight for f in newer.factors} != {f.factor: f.weight for f in older.factors}:
        notes.append("Your scoring weights changed between the two runs, so part of the change comes from that.")
    if Confidence.LOW in (newer.confidence, older.confidence):
        notes.append("At least one of the two scores has low confidence: treat the trend as a rough hint.")
    if newer.competitor_count != older.competitor_count:
        notes.append(f"The books measured changed ({older.competitor_count} → {newer.competitor_count}).")
    notes.append("This compares your own recorded evidence, not Amazon sales or demand.")
    return Trend(status, older.overall_score, newer.overall_score, days, tuple(moved), tuple(notes))
