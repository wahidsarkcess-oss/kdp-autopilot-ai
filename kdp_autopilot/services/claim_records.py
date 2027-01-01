"""One record for each factual statement of a book: which source, who opened it, who read it, and what came of it.

A statement goes through steps that are never taken for one another:

    found in the text -> a source is suggested -> the source is opened -> somebody reads it against the statement

Claude may suggest and compare; the app may open an address and search the page; only a person can make a statement *human
verified*. The state is worked out from the append-only events every time it is asked for (``state_of``), so it always
agrees with its history.

Earlier versions kept facts in two places: the verdicts and the reference library of Quality Control (``services.claims``,
``services.evidence``) and the rows of the v0.38 check. Both use the same key for a sentence, so they are read here as
older events of the same record. Nothing of them is copied, changed or lost, and Quality Control reads the owner's word
from here (``owner_words``), so nothing has to be confirmed twice.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone

from rapidfuzz import fuzz
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import ClaimEvent, ClaimRecord, ManuscriptCorrection, Project
from kdp_autopilot.factory import additions
from kdp_autopilot.quality import claims as qclaims
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import evidence as ev
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import source_check as sc
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.verify import facts as fc
from kdp_autopilot.verify import risk as rk
from kdp_autopilot.verify import sources as src
from kdp_autopilot.verify.facts import Statement

OWNER, APP, AI = "OWNER", "APP", "AI"
YOU, CLAUDE, THE_APP = "You, the author", "Claude, by copy and paste", "The app"
SUPPORTS, CONTRADICTS, INSUFFICIENT, DEPENDS = "SUPPORTS", "CONTRADICTS", "INSUFFICIENT", "DEPENDS"
OLD_FACTS = "gate-facts:"  # the rows of v0.38
OPEN_AT_ONCE, WORKERS = 12, 4
WORDS_NEEDED = 15  # letters an explanation needs for a statement that can harm somebody
KEEP_EXCERPT = 2400
ALIKE = 72  # how close (0-100) a new sentence must be to one that is gone, to count as the same statement in new words
BY_LABELS = {OWNER: "a person", APP: "the app", AI: "Claude"}


class RecordError(ValueError):
    """A step was refused (shown to the owner as is)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _iso(value: datetime | None) -> str:
    if value is None:
        return ""
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat(timespec="microseconds")


def _line(text: str | None, most: int = 1000) -> str:
    return " ".join((text or "").split())[:most]


# --- what a record consists of ------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Source:
    """A source as somebody named it. Missing details stay missing; nothing is filled in by guessing."""

    name: str = ""
    organisation: str = ""
    title: str = ""
    url: str = ""
    published: str = ""
    accessed: str = ""  # the day somebody or the app opened it
    section: str = ""  # page, section or table

    @property
    def key(self) -> str:
        what = self.url.lower().rstrip("/") or " ".join(f"{self.organisation} {self.title or self.name}".lower().split())
        return hashlib.sha256(what.encode()).hexdigest()[:32] if what else ""

    @property
    def label(self) -> str:
        parts = [self.organisation, self.title or (self.name if self.name != self.url else "")]
        text = ", ".join(x for x in dict.fromkeys(parts) if x)
        return text or self.name or self.url

    @property
    def link(self) -> str:
        """An address that is safe to show as a link, or ""."""
        if not self.url:
            return ""
        return f"https://doi.org/{self.url}" if ev._DOI.match(self.url) else self.url if self.url.startswith("https://") else ""


def make_source(*, name: str = "", organisation: str = "", title: str = "", url: str = "", published: str = "", accessed: str = "", section: str = "", strict: bool = True) -> Source:
    """A source from what somebody typed or pasted. ``strict`` refuses an address that can't be a source; otherwise it is left out."""
    address = _line(url)
    if address:
        if address.lower().startswith("http://"):
            address = "https://" + address[7:]
        try:
            address = ev.normalize_locator(address) or ""
        except ev.EvidenceError as exc:
            if strict:
                raise RecordError(str(exc)) from None
            address = ""
        if "@" in address.split("//")[-1].split("/")[0]:
            if strict:
                raise RecordError("An address with a user name in it is not a source.")
            address = ""
    day = _line(accessed, 10)
    if day and day > date.today().isoformat():
        raise RecordError("The day you opened it can't be in the future.")
    return Source(_line(name, 400), _line(organisation, 300), _line(title, 500), address, _line(published, 40), day, _line(section, 300))


@dataclass(frozen=True)
class Event:
    kind: str
    by: str
    at: str
    reviewer: str = ""
    verdict: str = ""
    source: Source | None = None
    excerpt: str = ""
    explanation: str = ""
    detail: dict = field(default_factory=dict)
    correction_id: int | None = None
    version_no: int | None = None
    text_hash: str = ""
    id: int = 0
    older: str = ""  # which older part of the app recorded it

    @property
    def inspection(self) -> src.Inspection | None:
        data = self.detail.get("inspection")
        return src.Inspection.from_dict(data) if data else None


def _event(row: ClaimEvent) -> Event:
    s = Source(row.source_name or "", row.organisation or "", row.title or "", row.url or "", row.published or "", row.accessed_on or "", row.section or "")
    try:
        detail = json.loads(row.detail or "{}")
    except ValueError:
        detail = {}
    return Event(row.kind, row.by_whom, _iso(row.occurred_at), row.reviewer or "", row.verdict or "", s if s.key else None, row.excerpt or "", row.explanation or "", detail, row.correction_id,
                 row.version_no, row.text_hash or "", row.id)


@dataclass(frozen=True)
class Record:
    """A statement that stands in the book now, with everything known about it."""

    statement: Statement
    events: tuple[Event, ...] = ()
    earlier: tuple[Event, ...] = ()  # of the sentence it took the place of
    replaces: str = ""  # that sentence
    origin: str = "APP"

    @property
    def key(self) -> str:
        return self.statement.key

    @property
    def state(self) -> str:
        return self.statement.state

    @property
    def fresh(self) -> tuple[Event, ...]:
        """The events that still count: those after the owner opened the statement again."""
        return _fresh(self.events)

    def last(self, *kinds: str, by: str = "") -> Event | None:
        return next((e for e in reversed(self.fresh) if e.kind in kinds and (not by or e.by == by)), None)

    @property
    def deciding(self) -> Event | None:
        """The event that its state rests on."""
        if self.state in (fc.HUMAN, fc.CONTRADICTED, fc.SUPPORTED, fc.INSUFFICIENT):
            want = {fc.HUMAN: SUPPORTS, fc.SUPPORTED: SUPPORTS, fc.CONTRADICTED: CONTRADICTS, fc.INSUFFICIENT: INSUFFICIENT}[self.state]
            return next((e for e in reversed(self.fresh) if e.kind == "READ" and e.verdict == want), None) or next((e for e in reversed(self.fresh) if e.kind == "COMPARED" and e.verdict == want), None)
        return self.fresh[-1] if self.fresh else None

    @property
    def sources(self) -> list[Source]:
        """Every source on record, the newest details of each, the last used first."""
        out: dict[str, Source] = {}
        for e in self.fresh:
            if e.source is not None:
                old = out.pop(e.source.key, None)
                out[e.source.key] = e.source if old is None else Source(*(getattr(e.source, n) or getattr(old, n) for n in ("name", "organisation", "title", "url", "published", "accessed", "section")))
        return list(out.values())[::-1]

    @property
    def best_source(self) -> Source | None:
        d = self.deciding
        if d is not None and d.source is not None:
            return next((s for s in self.sources if s.key == d.source.key), d.source)
        if not self.sources and self.earlier:
            return next((e.source for e in reversed(self.earlier) if e.source is not None), None)
        return self.sources[0] if self.sources else None

    @property
    def opened(self) -> Event | None:
        """The last time a source was opened by the app, or its words were copied in by the owner."""
        return self.last("OPENED", "PASTED")

    @property
    def unopened(self) -> list[Source]:
        """Suggested addresses that the app has not visited."""
        seen = {e.source.key for e in self.fresh if e.kind in ("OPENED", "NOT_OPENED", "PASTED", "READ") and e.source is not None}
        return [s for s in self.sources if s.link and s.key not in seen]

    @property
    def proposal(self) -> Event | None:
        """A correction that waits for the owner's answer."""
        last = self.last("PROPOSED", "REJECTED")
        return last if last is not None and last.kind == "PROPOSED" else None

    @property
    def better(self) -> str:
        """Corrected words that Claude suggested, if any: the newest since the owner last rejected a suggestion."""
        if self.proposal is not None:
            return self.proposal.detail.get("text", "")
        for e in reversed(self.fresh):
            if e.kind == "REJECTED":
                return ""
            if e.detail.get("better"):
                return e.detail["better"]
        return ""

    @property
    def disputed(self) -> bool:
        """A person confirmed it, and another source on record says something else."""
        return self.state == fc.HUMAN and any(e.kind in ("COMPARED", "READ") and e.verdict == CONTRADICTS for e in self.fresh)

    @property
    def doubted(self) -> str:
        """What Claude thinks of it when it named a source ("wrong", "depends"), as long as nobody opened that source."""
        e = self.last("SUGGESTED", by=AI)
        if e is None or self.state not in (fc.SUGGESTED, fc.ACCESSED):
            return ""
        return {CONTRADICTS: "wrong", DEPENDS: "depends"}.get(e.verdict, "")


def _fresh(events: Sequence[Event]) -> tuple[Event, ...]:
    cut = max((i for i, e in enumerate(events) if e.kind == "RESET"), default=-1)
    return tuple(events[cut + 1:])


def state_of(events: Sequence[Event], *, corrected: bool = False, earlier: str = "") -> str:
    """The state that follows from the events. ``corrected``: the sentence came in with a correction; ``earlier``: the state of the
    sentence it took the place of."""
    rows = _fresh(events)
    if any(e.kind == "CORRECTED" for e in rows):  # it was replaced, and here it stands again
        return fc.RECHECK
    aside = next((e for e in reversed(rows) if e.kind in ("NO_FACT", "READ")), None)
    if aside is not None and aside.kind == "NO_FACT":
        return fc.NO_FACT
    person, claude = {}, {}
    for e in rows:
        if e.kind == "READ":
            person.pop(e.source.key if e.source else "", None)
            person[e.source.key if e.source else ""] = e.verdict
        elif e.kind == "COMPARED":
            claude[e.source.key if e.source else ""] = e.verdict
    decided = [v for v in person.values() if v in (SUPPORTS, CONTRADICTS)]
    if decided:
        return fc.HUMAN if decided[-1] == SUPPORTS else fc.CONTRADICTED
    claude = {key: v for key, v in claude.items() if key not in person}  # a person's word about a source stands above Claude's
    if CONTRADICTS in claude.values():
        return fc.CONTRADICTED
    if SUPPORTS in claude.values():
        return fc.SUPPORTED
    opened = [e.source.key for e in rows if e.kind in ("OPENED", "PASTED") and e.source is not None]
    if any(key not in person and key not in claude for key in opened):
        return fc.ACCESSED
    if person or claude:
        return fc.INSUFFICIENT
    if corrected or earlier == fc.CONTRADICTED:
        return fc.CORRECTED
    if earlier in (fc.HUMAN, fc.SUPPORTED, fc.SAID, fc.RECHECK):
        return fc.RECHECK
    if any(e.kind == "SUGGESTED" and e.source is not None for e in rows):
        return fc.SUGGESTED
    return fc.SAID if any(e.kind == "SAID" for e in rows) else fc.NOT_CHECKED


# --- reading everything there is about one book ------------------------------------------------------------------------------------

class _Shelf:
    """The records, their events and what older versions wrote down, for one book."""

    def __init__(self, session: Session, project_id: str):
        self.rows = {r.claim_key: r for r in session.scalars(select(ClaimRecord).where(ClaimRecord.project_id == project_id).order_by(ClaimRecord.number))}
        self.by_id = {r.id: r for r in self.rows.values()}
        self.events: dict[int, list[Event]] = {}
        if self.rows:
            for e in session.scalars(select(ClaimEvent).where(ClaimEvent.project_id == project_id).order_by(ClaimEvent.id)):
                self.events.setdefault(e.record_id, []).append(_event(e))
        self.typed = cr.read_json(session, OLD_FACTS + project_id)
        self.verdicts = claims_svc.latest_verdicts(session, project_id)
        self.linked = ev.evidence_by_claim(session, project_id)
        ids = {x.source_id for rows in self.linked.values() for x in rows}
        self.library = {i: ev.get_source(session, i) for i in ids}

    def older(self, key: str) -> list[Event]:
        """What earlier versions of the app recorded about this sentence, as events."""
        out: list[Event] = []
        row = self.typed.get(key)
        if isinstance(row, dict):
            text, at = str(row.get("source", "")), str(row.get("at", ""))
            named = make_source(name=text, url=m.group(0) if (m := fc._URL.search(text)) else "", strict=False)
            if row.get("by") == "owner":
                kind = "READ" if fc.names_a_source(text) else "SAID"
                out.append(Event(kind, OWNER, at, YOU, SUPPORTS if kind == "READ" else "", named if kind == "READ" else None, explanation="You typed where you looked, in version 0.38.", older="v0.38"))
            else:
                verdict = {"right": SUPPORTS, "wrong": CONTRADICTS, "depends": DEPENDS}.get(str(row.get("verdict")), "")
                out.append(Event("SUGGESTED", AI, at, CLAUDE, verdict, named if text else None, detail={"better": str(row["better"])} if row.get("better") else {}, older="v0.38"))
        for x in self.linked.get(key, []):
            s = self.library[x.source_id]
            named = Source(s.title, s.author_org, s.title, s.locator or "", s.published or "", s.last_checked_on.isoformat() if s.last_checked_on else "", x.section or "")
            checked = x.status == ev.CHECKED
            out.append(Event("READ" if checked else "SUGGESTED", OWNER, _iso(x.recorded_at), YOU, SUPPORTS if checked else "", named, explanation=x.note or "", older="Quality Control"))
        if (v := self.verdicts.get(key)) is not None:
            verdict, note = claims_svc._effective(v)
            at = _iso(v.reviewed_at)
            if verdict == claims_svc.VERIFIED and v.evidence_id is None and v.source:
                out.append(Event("READ", OWNER, at, YOU, SUPPORTS, make_source(name=v.source, strict=False), older="Quality Control"))
            elif verdict in (claims_svc.NOT_A_CLAIM, claims_svc.TEACHING):
                out.append(Event("NO_FACT", OWNER, at, YOU, explanation=note or "", older="Quality Control"))
            elif verdict == claims_svc.REOPENED:
                out.append(Event("RESET", OWNER, at, YOU, explanation=note or "", older="Quality Control"))
        return sorted(out, key=lambda e: e.at)

    def about(self, key: str, *others: str) -> tuple[Event, ...]:
        row = self.rows.get(key)
        own = self.events.get(row.id, []) if row is not None else []
        return tuple(sorted([*(e for k in dict.fromkeys((key, *others)) if k for e in self.older(k)), *own], key=lambda e: (e.at, e.id)))


def _standing(text: str, texts: Mapping[int, str]) -> int | None:
    """The chapter in which these words stand."""
    return next((cid for cid, body in texts.items() if additions.locate(body, text) is not None or text in " ".join(body.split())), None)


def view(session: Session, project: Project, found: Sequence[Statement], texts: Mapping[int, str], titles: Mapping[int, str], *, asked: Sequence[Mapping] = (), must: Sequence[qclaims.Claim] = ()) -> list[Record]:
    """Every statement of the book with its record. ``found`` is what the rules picked, ``asked`` what the editor wants looked up, ``must`` the claims
    Quality Control needs verified. What stands in the text and was added by the owner or came in with a correction is there too."""
    shelf = _Shelf(session, project.id)
    ids = {title: cid for cid, title in titles.items()}
    rows: dict[str, tuple[Statement, str]] = {}
    for s in found:
        rows.setdefault(s.key, (s, "PLAN" if s.kind == fc.PLAN else "APP"))

    def add(text: str, cid: int | None, kind: str, origin: str) -> None:
        words = _line(text, 2000)
        s = fc._judged(Statement(words, titles.get(cid) if cid is not None else None, kind, chapter_id=cid))
        if s.key not in rows and not (origin == "EDITOR" and any(words in x.text or x.text in words for x, _ in rows.values())):
            rows[s.key] = (s, origin)
    for r in asked:
        if r.get("chapter") in texts and additions.locate(texts[r["chapter"]], r.get("find", "")) is not None:
            add(r["find"], r["chapter"], fc.CLAIM, "EDITOR")
    for c in must:
        add(c.text, ids.get(c.chapter), fc.HEALTH if qclaims.MEDICAL in c.kinds else fc.CLAIM, "OWNER" if c.manual else "APP")
    for r in shelf.rows.values():
        if r.origin in ("CORRECTION", "OWNER") and r.claim_key not in rows and (cid := _standing(r.claim_text, texts)) is not None:
            add(r.claim_text, cid, r.category, r.origin)
    closed = {" ".join(str(r.get("find", "")).split()): r for r in asked if r.get("done")}
    gone = [r for key, r in shelf.rows.items() if key not in rows and r.origin != "PLAN"]
    out = []
    for key, (s, origin) in rows.items():
        row, events = shelf.rows.get(key), shelf.about(key, s.old_key)
        if s.kind == fc.PLAN and s.state != fc.NOT_CHECKED:  # ticked in the plan
            events = _ticked(events, s.source, "your plan")
        if (r := closed.get(s.text)) is not None:
            events = _ticked(events, str(r.get("source", "")), "the editing round")
        before, earlier_state, old_words, came = (), "", "", False
        if row is not None and row.replaces_id in shelf.by_id:
            old = shelf.by_id[row.replaces_id]
            before, old_words, came = shelf.about(old.claim_key), old.claim_text, row.origin == "CORRECTION"
        elif row is None and gone and s.kind != fc.PLAN and (old := _like(s, gone)) is not None:
            before, old_words = shelf.about(old.claim_key), old.claim_text
        if before:
            earlier_state = state_of([e for e in before if e.kind != "CORRECTED"])
        level = s.risk
        for e in _fresh(events):
            if e.kind == "RISK" and rk.RISK_ORDER.get(e.detail.get("risk"), 9) < rk.RISK_ORDER[level]:
                level = e.detail["risk"]
        state = state_of(events, corrected=came, earlier=earlier_state)
        made = Record(replace(s, state=state, risk=level, number=row.number if row else 0, record_id=row.id if row else None, chapter_id=s.chapter_id or ids.get(s.chapter)), events, before, old_words,
                      row.origin if row else origin)
        named = made.best_source
        out.append(replace(made, statement=replace(made.statement, source=named.label if named and state != fc.SAID else s.source if state == fc.SAID else "")))
    plan = [r.statement for r in out if r.statement.kind == fc.PLAN]
    return [_lent(r, plan) for r in out]


def _ticked(events: tuple[Event, ...], source: str, where: str) -> tuple[Event, ...]:
    """A tick that the owner set in the plan or in the editing round, as an event. Opening a statement again takes the tick off, so one that
    is there came later than that; whatever the record itself says about it stands above the tick."""
    cut = len(events) - len(_fresh(events))
    if any(e.by == OWNER and e.kind in ("READ", "SAID", "NO_FACT") for e in events[cut:]):
        return events
    named = fc.names_a_source(source)
    mine = Event("READ" if named else "SAID", OWNER, "", YOU, SUPPORTS if named else "", make_source(name=source, strict=False) if named else None, older=where)
    return (*events[:cut], mine, *events[cut:])


def _mirror(session: Session, project: Project, r: Record, done: bool, source: str = "") -> None:
    """The plan and the editor's list show the same as the record."""
    from kdp_autopilot.services import editorial as el

    if r.statement.kind == fc.PLAN:
        cr.tick_fact(session, project, r.statement.index, done, source if done else "")
    el.mirror_fact(session, project.id, r.statement.text, done, source)


def _like(s: Statement, gone: Sequence[ClaimRecord]) -> ClaimRecord | None:
    """The record whose sentence was reworded into this one, in the same chapter."""
    near = [(fuzz.ratio(s.text, r.claim_text), r) for r in gone if r.chapter_id == s.chapter_id]
    score, best = max(near, key=lambda x: x[0], default=(0, None))
    return best if score >= ALIKE else None


def _lent(r: Record, plan: Sequence[Statement]) -> Record:
    """A sentence that repeats a fact of the plan rests on what was found out about that fact."""
    s = r.statement
    if s.kind == fc.PLAN or r.events or r.replaces or s.risk == rk.HIGH or (f := fc.backed_by_plan(s, list(plan))) is None or f.state not in (fc.HUMAN, fc.SUPPORTED, fc.SAID):
        return r
    return replace(r, statement=replace(s, state=f.state, source=f.source, why=f"{s.why} It repeats a fact of your plan, which was looked up."))


# --- writing ------------------------------------------------------------------------------------------------------------------------

def sync(session: Session, project: Project, records: Sequence[Record]) -> int:
    """Give every statement that has none a record and a number. Called when the book is checked, never by a mere look."""
    known = {key for key, in session.execute(select(ClaimRecord.claim_key).where(ClaimRecord.project_id == project.id))}
    fresh = [r for r in records if r.key not in known]
    for r in fresh:
        _create(session, project.id, r)
    return len(fresh)


def _create(session: Session, project_id: str, r: Record, *, replaces: ClaimRecord | None = None, origin: str = "") -> ClaimRecord:
    s = r.statement
    number = (session.scalar(select(func.max(ClaimRecord.number)).where(ClaimRecord.project_id == project_id)) or 0) + 1
    if replaces is None and r.replaces:
        replaces = session.scalar(select(ClaimRecord).where(ClaimRecord.project_id == project_id, ClaimRecord.claim_key == qclaims.claim_key(r.replaces)))
    row = ClaimRecord(project_id=project_id, number=number, claim_key=s.key, claim_text=s.text, chapter_id=s.chapter_id, chapter_title=(s.chapter or "")[:300] or None, category=s.kind, subject=s.subject,
                      risk=s.risk, origin=origin or r.origin, replaces_id=replaces.id if replaces is not None else None)
    session.add(row)
    session.flush()
    return row


def records(session: Session, project_id: str) -> list[Record]:
    """The records of the newest text."""
    from kdp_autopilot.services import editorial as el  # it reads this module
    return el.report(session, project_id).evidence.records


def _pick(session: Session, project_id: str, key: str) -> tuple[Project, Record, ClaimRecord]:
    """The statement ``key`` of this book and its row. A key of another book is not found here."""
    project = bf.get_project(session, project_id)
    r = next((r for r in records(session, project_id) if r.key == key), None)
    if r is None:
        raise RecordError("That statement is no longer in the book. Check again.")
    row = session.scalar(select(ClaimRecord).where(ClaimRecord.project_id == project_id, ClaimRecord.claim_key == key)) or _create(session, project_id, r)
    return project, r, row


def _where(session: Session, project: Project) -> tuple[int | None, str]:
    """(the saved version with exactly this text, the hash of the text)."""
    state, newest = ms.current_state(session, project.manuscript), ms.latest_version(session, project.manuscript.id)
    return newest.version_no if newest is not None and newest.content_hash == state.content_hash else None, state.content_hash


def _write(session: Session, project: Project, row: ClaimRecord, kind: str, by: str, *, reviewer: str = "", verdict: str = "", source: Source | None = None, excerpt: str = "", explanation: str = "",
           detail: dict | None = None, correction_id: int | None = None, at: tuple[int | None, str] | None = None) -> ClaimEvent:
    if row.project_id != project.id:
        raise RecordError("That statement belongs to another book.")
    version, text = at or _where(session, project)
    s = source or Source()
    e = ClaimEvent(record_id=row.id, project_id=project.id, kind=kind, by_whom=by, reviewer=reviewer or {OWNER: YOU, AI: CLAUDE, APP: THE_APP}[by], verdict=verdict or None, source_key=s.key or None,
                   source_name=s.name or None, organisation=s.organisation or None, title=s.title or None, url=s.url or None, published=s.published or None, accessed_on=s.accessed or None,
                   section=s.section or None, excerpt=excerpt[:KEEP_EXCERPT] or None, explanation=explanation[:2000] or None, detail=json.dumps(detail, ensure_ascii=False) if detail else None,
                   correction_id=correction_id, version_no=version, text_hash=text)
    session.add(e)
    session.flush()
    record_audit(session, f"statement_{kind.lower()}", actor={OWNER: "owner", AI: "claude", APP: "system"}[by], entity_type="project", entity_id=project.id,
                 details={"statement": f"F-{row.number:03d}", "verdict": verdict or None, "source": s.label[:200] or None, "version": version})
    return e


def owner_words(session: Session, project_id: str) -> dict[str, tuple[str, str, str, datetime, bool]]:
    """{key: (VERIFIED / NOT_A_CLAIM / REOPENED, source, note, when, whether the source can be opened again)} from the owner's own events, for Quality Control."""
    keys = {r.id: r.claim_key for r in session.scalars(select(ClaimRecord).where(ClaimRecord.project_id == project_id))}
    if not keys:
        return {}
    by_record: dict[int, list[tuple[Event, ClaimEvent]]] = {}
    for row in session.scalars(select(ClaimEvent).where(ClaimEvent.project_id == project_id, ClaimEvent.by_whom == OWNER, ClaimEvent.kind.in_(("READ", "NO_FACT", "RESET"))).order_by(ClaimEvent.id)):
        by_record.setdefault(row.record_id, []).append((_event(row), row))
    out: dict[str, tuple[str, str, str, datetime, bool]] = {}
    for record_id, events in by_record.items():
        out[keys[record_id]] = _owner_verdict(events)
    return out


def _owner_verdict(events: list[tuple[Event, ClaimEvent]]) -> tuple[str, str, str, datetime, bool]:
    """The owner's word on one statement by the same rule as ``state_of``: the last reading of each source counts, and a source
    read as agreeing keeps the statement verified when another source is then read as not settling it."""
    when = events[-1][1].occurred_at  # the newest word, so it stands above an older verdict on the Quality Control page
    cut = max((i for i, (e, _) in enumerate(events) if e.kind == "RESET"), default=-1)
    fresh = events[cut + 1:]
    aside = next((x for x in reversed(fresh) if x[0].kind in ("NO_FACT", "READ")), None)
    if aside is not None and aside[0].kind == "NO_FACT":
        return claims_svc.NOT_A_CLAIM, "", aside[0].explanation, when, False
    last_of: dict[str, Event] = {}
    for e, _ in fresh:
        if e.kind == "READ":
            last_of.pop(e.source.key if e.source else "", None)
            last_of[e.source.key if e.source else ""] = e
    decided = [e for e in last_of.values() if e.verdict in (SUPPORTS, CONTRADICTS)]
    if decided and decided[-1].verdict == SUPPORTS:
        e = decided[-1]
        s = e.source or Source()
        return (claims_svc.VERIFIED, _line(f"{s.label} {s.link} {('At: ' + s.section) if s.section else ''}"), e.explanation, when,
                bool((s.title or s.organisation) and (s.url or s.section)))
    return claims_svc.REOPENED, "", events[-1][0].explanation, when, False


def to_look_up(rows: Sequence[Record], keys: Sequence[str] = ()) -> list[Statement]:
    """What Claude can look for on the web: statements without a source, and those whose source could not be opened. ``keys`` asks for
    another look at these, whatever is on record."""
    if keys:
        return [r.statement for r in rows if r.key in keys and r.state != fc.NO_FACT]

    def wants(r: Record) -> bool:
        if r.statement.settled or r.state in (fc.CONTRADICTED, fc.ACCESSED):
            return False
        if r.state == fc.SUGGESTED:  # only when every address that was named turned out closed
            failed = {e.source.key for e in r.fresh if e.kind == "NOT_OPENED" and e.source is not None}
            return bool(failed) and all(s.key in failed for s in r.sources)
        return not any(e.kind == "SUGGESTED" and e.by == AI for e in r.fresh)
    return [r.statement for r in rows if wants(r)]


# --- a source is named ----------------------------------------------------------------------------------------------------------------

def suggest(session: Session, project_id: str, key: str, source: Source) -> None:
    """The owner names a source that nobody has opened yet."""
    if not source.url and not fc.names_a_source(source.label):
        raise RecordError("Name the source: who wrote it and its title, or its web address.")
    project, _, row = _pick(session, project_id, key)
    _write(session, project, row, "SUGGESTED", OWNER, source=source)


def apply_lookup(session: Session, project_id: str, looked: Sequence[fc.Looked]) -> None:
    """What Claude found on the web. Every line of it is a suggestion."""
    project = bf.get_project(session, project_id)
    at = _where(session, project)
    rows = {r.key: r for r in records(session, project_id)}
    for x in looked:
        r = rows.get(x.statement.key)
        if r is None:
            continue
        row = session.scalar(select(ClaimRecord).where(ClaimRecord.project_id == project_id, ClaimRecord.claim_key == r.key)) or _create(session, project_id, r)
        source = make_source(name=x.source, organisation=x.organisation, title=x.title, url=x.url, published=x.published, strict=False)
        verdict = {"right": SUPPORTS, "wrong": CONTRADICTS, "depends": DEPENDS}.get(x.verdict, "")
        detail = {name: value for name, value in (("better", x.better), ("quote", x.quote), ("answer", x.verdict)) if value}
        _write(session, project, row, "SUGGESTED", AI, verdict=verdict, source=source if source.key else None, explanation="" if source.key else "Claude found no source.", detail=detail, at=at)


# --- a source is opened ---------------------------------------------------------------------------------------------------------------

def to_open(rows: Sequence[Record]) -> list[tuple[Record, Source]]:
    """The suggested addresses that nobody has visited, for statements that still need one."""
    return [(r, r.unopened[0]) for r in rows if not r.statement.settled and r.unopened]


def open_sources(session: Session, project_id: str, keys: Sequence[str] = (), *, fetch: sc.Fetcher | None = None, resolve: sc.Resolver | None = None, today: date | None = None) -> dict[str, int]:
    """The app visits the suggested addresses, reads the pages and writes down what it found. It never says that a page supports a statement.

    Only when the owner asks, only https, only public addresses, never Amazon (``services.source_check``)."""
    if not sc.enabled(session):
        raise RecordError("The app opens web addresses only when you allow it. Switch it on first.")
    project = bf.get_project(session, project_id)
    jobs = [(r, s) for r, s in to_open(records(session, project_id)) if not keys or r.key in keys][:OPEN_AT_ONCE]
    if not jobs:
        raise RecordError("There is no address left to open.")
    resolve = resolve or sc._resolve
    fetch = fetch or sc.urllib_fetcher(resolve, max_bytes=sc.MAX_PAGE_BYTES)
    links = list(dict.fromkeys(s.url for _, s in jobs))
    with ThreadPoolExecutor(WORKERS) as pool:
        got = dict(zip(links, pool.map(lambda url: sc.open_page(url, fetch, resolve), links), strict=True))
    at, day, count = _where(session, project), (today or date.today()).isoformat(), {"opened": 0, "about": 0, "failed": 0}
    pages: dict[str, src.Page | None] = {}
    for r, s in jobs:
        row = session.scalar(select(ClaimRecord).where(ClaimRecord.project_id == project_id, ClaimRecord.claim_key == r.key)) or _create(session, project_id, r)
        outcome, response = got[s.url]
        if response is not None and s.url not in pages:
            pages[s.url] = src.read(response.body, response.content_type)
        page = pages.get(s.url)
        why = "" if response is not None else outcome.detail
        if response is not None and (page is None or len(page.text) < 40):
            why = "The app got something it can't read, such as a picture or a page that only works in a browser. Open it yourself."
        elif page is not None and src.looks_gone(page):
            why = "The site answers that there is no such page."
        if why:
            _write(session, project, row, "NOT_OPENED", APP, source=replace(s, accessed=day), explanation=why, detail={"outcome": outcome.outcome, "status": outcome.http_status}, at=at)
            count["failed"] += 1
            continue
        look = src.inspect(page, r.statement.text, url=(response.url or s.link), organisation=s.organisation, title=s.title, subject=r.statement.subject, today=today)
        passages, detail = list(look.passages), {"inspection": look.to_dict()}
        quote = next((e.detail.get("quote", "") for e in reversed(r.fresh) if e.kind == "SUGGESTED" and e.source is not None and e.source.key == s.key and e.detail.get("quote")), "")
        if quote:  # Claude said that this sentence stands on the page
            detail["quote_there"] = src.holds_quote(page.text, quote)
            if detail["quote_there"] and not any(src.holds_quote(p, quote) for p in passages):
                passages.insert(0, quote)
        if response.url and src.host_of(response.url) != src.host_of(s.link):
            detail["went_to"] = src.host_of(response.url)
        _write(session, project, row, "OPENED", APP, source=replace(s, accessed=day, published=s.published or look.date), excerpt="\n".join(passages), detail=detail, at=at,
               explanation="The page speaks about this." if passages else "The app found nothing about this on the page.")
        count["opened"] += 1
        count["about"] += bool(passages)
    return count


def paste_source(session: Session, project_id: str, key: str, source: Source, words: str) -> None:
    """The owner opened the source and copied what it says."""
    words = " ".join((words or "").split())
    if len(words) < 20:
        raise RecordError("Copy the sentence or two of the source that speak about this.")
    if not source.url and not fc.names_a_source(source.label):
        raise RecordError("Say which source these words are from: who wrote it and its title, or its web address.")
    project, _, row = _pick(session, project_id, key)
    _write(session, project, row, "PASTED", OWNER, source=replace(source, accessed=source.accessed or date.today().isoformat()), excerpt=words)


# --- a source is read against the statement ----------------------------------------------------------------------------------------------

def to_compare(rows: Sequence[Record]) -> list[fc.Compare]:
    """Statements with words of an opened source that nobody has compared yet."""
    out = []
    for r in rows:
        if r.statement.state != fc.ACCESSED or r.statement.settled:
            continue
        done = {e.source.key for e in r.fresh if e.kind in ("COMPARED", "READ") and e.source is not None}
        e = next((e for e in reversed(r.fresh) if e.kind in ("OPENED", "PASTED") and e.excerpt and e.source is not None and e.source.key not in done), None)
        if e is not None:
            out.append(fc.Compare(r.statement, e.source.label or e.source.url, tuple(e.excerpt.split("\n")), e.id))
    return out


def compare_request(session: Session, project_id: str, keys: Sequence[str] = ()) -> tuple[list[fc.Compare], str] | None:
    project = bf.get_project(session, project_id)
    items = [x for x in to_compare(records(session, project_id)) if not keys or x.statement.key in keys][:fc.PER_COMPARE]
    return (items, fc.compare_prompt(project.manuscript.title or "", items)) if items else None


def apply_compare(session: Session, project_id: str, items: Sequence[fc.Compare], answer: str) -> tuple[dict[str, int], int]:
    """Keep Claude's comparison. Returns ({verdict: how many}, how many verdicts were worth nothing because their words don't stand in the source).

    With a LIST line each number means the source words listed there, among every comparison still waiting."""
    listed = fc.read_list(answer)
    if listed is not None:
        items = to_compare(records(session, project_id)) or list(items)
        if not set(listed) & {str(x.ref) for x in items}:
            raise RecordError("Every statement of that answer was compared, corrected or taken out after the prompt was made, so nothing "
                              "was kept. Copy the new prompt and paste the answer to it.")
    verdicts, made_up = fc.read_compare(answer, list(items))
    if not verdicts:
        raise RecordError("No line of the answer could be read. Each one must look like '1 | supports | the words of the passage | why'. Copy Claude's whole answer.")
    project = bf.get_project(session, project_id)
    at, count = _where(session, project), {SUPPORTS: 0, CONTRADICTS: 0, INSUFFICIENT: 0}
    for v in verdicts:
        base = session.get(ClaimEvent, v.item.ref)
        if base is None or base.project_id != project_id:
            raise RecordError("That source belongs to another book.")
        row, e = session.get(ClaimRecord, base.record_id), _event(base)
        why = v.why or ("Claude gave no words of the source that show it, so this counts as not enough." if v.verdict == INSUFFICIENT else "")
        _write(session, project, row, "COMPARED", AI, verdict=v.verdict, source=e.source, excerpt=v.quote, explanation=why, detail={"better": v.better} if v.better else None, at=at)
        count[v.verdict] += 1
    return count, len(made_up)


def read_by_person(session: Session, project_id: str, key: str, verdict: str, source: Source, *, confirmed: bool, explanation: str = "", reader: str = "") -> None:
    """A person read the source and says what it says about this statement. This is the only way to "Human verified"."""
    if verdict not in (SUPPORTS, CONTRADICTS, INSUFFICIENT):
        raise RecordError("Say what the source says: it agrees, it says something else, or it does not settle it.")
    if not confirmed:
        raise RecordError("Tick the box to say that you opened this source and read it yourself.")
    if not source.url and not fc.names_a_source(source.label):
        raise RecordError("Say which source you read: who wrote it and its title, or its web address.")
    project, r, row = _pick(session, project_id, key)
    explanation = _line(explanation, 2000)
    kept = next((s for s in r.sources if s.key == source.key), None)
    if kept is not None:
        source = Source(*(getattr(source, n) or getattr(kept, n) for n in ("name", "organisation", "title", "url", "published", "accessed", "section")))
    if verdict == SUPPORTS and r.statement.risk == rk.HIGH:
        level, why = src.authority(source.url, r.statement.subject)
        if level == src.WEAK:
            raise RecordError(f"Somebody could be harmed if this is wrong, so it needs a stronger source. {why}")
        if not fc.names_a_source(source.organisation or source.title or source.name) or not (source.url or source.section):
            raise RecordError("Somebody could be harmed if this is wrong. Write down who published the source and its title, with its web address or the page.")
        if len(explanation) < WORDS_NEEDED:
            raise RecordError("Somebody could be harmed if this is wrong. Write in a few words what the source says about it.")
    _write(session, project, row, "READ", OWNER, reviewer=_line(reader, 200) or YOU, verdict=verdict, source=replace(source, accessed=source.accessed or date.today().isoformat()), explanation=explanation)
    _mirror(session, project, r, verdict == SUPPORTS, source.label)


def set_aside(session: Session, project_id: str, key: str, note: str) -> None:
    """The owner says that this is no fact to look up: an opinion, an example, or the author's own plan."""
    project, r, row = _pick(session, project_id, key)
    if r.statement.risk == rk.HIGH:
        raise RecordError("Somebody could be harmed if this is wrong, so it can't be set aside. Look it up, correct it, or take it out of the book.")
    if len(_line(note)) < 10:
        raise RecordError("Say in a few words why there is nothing to look up, for example 'my own opinion' or 'an invented example'.")
    _write(session, project, row, "NO_FACT", OWNER, explanation=_line(note))
    _mirror(session, project, r, True, "")


def reopen(session: Session, project_id: str, key: str, note: str = "") -> None:
    """Start again with this statement. What was recorded stays in its history and no longer counts."""
    project, r, row = _pick(session, project_id, key)
    if not r.fresh:
        raise RecordError("Nothing is recorded for this statement yet.")
    _write(session, project, row, "RESET", OWNER, explanation=_line(note))
    _mirror(session, project, r, False)


def raise_risk(session: Session, project_id: str, key: str) -> None:
    """The owner knows that a mistake here could hurt somebody. The risk can be raised by hand, never lowered."""
    project, r, row = _pick(session, project_id, key)
    if r.statement.risk == rk.HIGH:
        raise RecordError("It is treated as high risk already.")
    _write(session, project, row, "RISK", OWNER, detail={"risk": rk.HIGH})


def add_statement(session: Session, project_id: str, chapter_id: int, words: str) -> str:
    """The owner adds a sentence of the text that the rules did not pick. Returns its key."""
    project = bf.get_project(session, project_id)
    chapter = next((c for c in project.manuscript.chapters if c.id == chapter_id), None)
    rev = ms.latest_revision(session, chapter_id) if chapter is not None else None
    words = _line(words, 1200)
    if rev is None or len(words.split()) < 3:
        raise RecordError("Copy the exact sentence from the chapter.")
    if _standing(words, {chapter_id: rev.content}) is None:
        raise RecordError("Those exact words are not in this chapter. Copy them again from the text.")
    key = qclaims.claim_key(words)
    if any(r.key == key for r in records(session, project_id)):
        raise RecordError("That statement is on the list already.")
    s = fc._judged(Statement(words, chapter.title, fc.CLAIM, chapter_id=chapter_id))
    _create(session, project_id, Record(s, origin="OWNER"))
    record_audit(session, "statement_added", actor="owner", entity_type="project", entity_id=project_id, details={"chapter": chapter.title[:200]})
    return key


# --- a statement is corrected ----------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Corrected:
    """What came of a correction, checked again in the new text."""

    old_gone: bool
    new_there: bool
    version_no: int
    state: str  # of the new sentence
    key: str


def propose(session: Session, project_id: str, key: str, text: str, *, why: str = "", by: str = OWNER) -> None:
    """Put corrected words beside a statement. Nothing in the book changes."""
    project, r, row = _pick(session, project_id, key)
    text = (text or "").strip()
    if len(text) < 3 or " ".join(text.split()) == r.statement.text:
        raise RecordError("Write the corrected words. They are the same as before.")
    _write(session, project, row, "PROPOSED", by, explanation=_line(why), detail={"text": text[:2000], "was": r.statement.text})


def reject(session: Session, project_id: str, key: str, why: str = "") -> None:
    project, r, row = _pick(session, project_id, key)
    if not r.better:
        raise RecordError("There is no suggested correction to reject.")
    _write(session, project, row, "REJECTED", OWNER, explanation=_line(why), detail={"text": r.better})


def passage_in(session: Session, r: Record) -> str | None:
    """The exact words of the chapter that hold this statement (with their marks), or None when they are not there just once."""
    if r.statement.chapter_id is None or r.statement.in_table:
        return None
    rev = ms.latest_revision(session, r.statement.chapter_id)
    spot = additions.locate(rev.content, r.statement.text) if rev is not None else None
    return rev.content[spot[0]:spot[1]] if spot else None


def correct(session: Session, project_id: str, key: str, text: str, *, confirmed: bool, acknowledge_locked: bool = False, source_says_so: bool = False, why: str = "") -> Corrected:
    """Put corrected words into the book, as a new version, and look at the new text again.

    The new sentence has its own record. It counts as *corrected*, not as checked, until somebody reads a source against it; the owner can say in the same
    step that the source on record says exactly this (``source_says_so``)."""
    from kdp_autopilot.services import corrections as co

    if not confirmed:
        raise RecordError("Tick the box to say that these words may go into your book.")
    project, r, row = _pick(session, project_id, key)
    text = (text or "").strip()
    was = passage_in(session, r)
    if was is None:
        raise RecordError("The app can't find these words just once in the chapter. Change them in the Manuscript Editor.")
    if " ".join(text.split()) == r.statement.text:
        raise RecordError("Write the corrected words. They are the same as before.")
    if ms.is_locked(session, project.manuscript.id) and not acknowledge_locked:
        raise RecordError("The text is approved. Tick the box to change it; you read and approve the new text afterwards.")
    evidence = r.best_source
    before = ms.latest_revision(session, r.statement.chapter_id).content
    version = change_text(session, project, r.statement.chapter_id, was, text, kind="CLAIM", finding=key, summary=f"F-{row.number:03d}: {r.statement.text}", note=why)
    made = session.scalar(select(ManuscriptCorrection).where(ManuscriptCorrection.project_id == project_id).order_by(ManuscriptCorrection.id.desc()).limit(1))
    suggested = r.better if by_claude(r) else ""
    _write(session, project, row, "CORRECTED", OWNER, source=evidence, explanation=_line(why), correction_id=made.id,
           detail={"was": was, "suggested": suggested, "text": text, "result": "The old words are gone from the chapter, and the new ones are in it."})
    words = fc._clean(" ".join(text.split()))
    content = ms.latest_revision(session, r.statement.chapter_id).content
    # The old passage is gone when it stands in the chapter once less than before, not counting where the new words repeat it
    # (a correction may keep the old sentence and add to it).
    old_gone = content.count(was) == before.count(was) - 1 + text.count(was)
    new_there = not words or _standing(words, {0: content}) is not None
    new_key, state = "", fc.CORRECTED
    if words and len(words.split()) >= 3:
        new_key = qclaims.claim_key(words)
        fresh = session.scalar(select(ClaimRecord).where(ClaimRecord.project_id == project_id, ClaimRecord.claim_key == new_key))
        if fresh is None:
            s = fc._judged(Statement(words, r.statement.chapter, r.statement.kind if r.statement.kind != fc.PLAN else fc.CLAIM, chapter_id=r.statement.chapter_id))
            s = replace(s, risk=min(s.risk, r.statement.risk, key=rk.RISK_ORDER.__getitem__))
            fresh = _create(session, project_id, Record(s), replaces=row, origin="CORRECTION")
        if source_says_so and evidence is not None:
            read_by_person(session, project_id, new_key, SUPPORTS, evidence, confirmed=True, explanation=why or f"Corrected after reading {evidence.label}.")
        state = next((x.state for x in records(session, project_id) if x.key == new_key), fc.CORRECTED)
    if not old_gone or not new_there:
        raise RecordError("The correction did not go in as it should. Nothing was changed.")
    assert co.APPLIED == made.status
    return Corrected(old_gone, new_there, version.version_no, state, new_key)


def by_claude(r: Record) -> bool:
    return r.proposal is None or r.proposal.by == AI


def change_text(session: Session, project: Project, chapter_id: int, was: str, text: str, *, kind: str, finding: str, summary: str, note: str = ""):
    """One accepted change of the book: the correction on record, a new revision of the chapter and a new version. The old text stays in the history."""
    from kdp_autopilot.services import corrections as co

    newest = ms.latest_version(session, project.manuscript.id)
    if newest is None or newest.content_hash != ms.current_state(session, project.manuscript).content_hash:
        newest = ms.create_version(session, project.manuscript.id, note="Kept before a correction")
    try:
        row = co.propose(session, newest.id, chapter_id, was, text, kind=kind, finding_key=finding[:64], summary=summary)
        co.accept(session, row.id, note=note or None)
        return co.apply_accepted(session, project.id, only=[row.id])
    except (co.CorrectionError, ms.ManuscriptError) as exc:
        raise RecordError(str(exc)) from None


# --- numbers for the report ----------------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Tally:
    """How many statements stand where. A statement is counted once."""

    total: int = 0  # that need checking
    human: int = 0
    supported: int = 0  # by a source the app opened, read by Claude; no person has confirmed it
    contradicted: int = 0
    unresolved: int = 0  # everything that still holds the book
    said: int = 0  # rest on the owner's word
    aside: int = 0
    high: int = 0
    high_open: int = 0
    states: dict = field(default_factory=dict)


def tally(rows: Sequence[Record]) -> Tally:
    facts = [r.statement for r in rows if r.state != fc.NO_FACT]
    states: dict[str, int] = {}
    for s in facts:
        states[s.state] = states.get(s.state, 0) + 1
    return Tally(len(facts), states.get(fc.HUMAN, 0), states.get(fc.SUPPORTED, 0), states.get(fc.CONTRADICTED, 0), sum(not s.settled for s in facts), states.get(fc.SAID, 0),
                 len(rows) - len(facts), sum(s.risk == rk.HIGH for s in facts), sum(s.risk == rk.HIGH and not s.settled for s in facts), states)


Fetch = Callable[[str, str], sc.Response]
