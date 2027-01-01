"""How good the book is: ten scores, each with what it rests on, how sure it can be and why it is not higher.

The scores are earned, not given (stricter since v0.38):

* every score is worked out from checks on the text and the files themselves. That a chapter exists, that a stage was
  passed or that somebody ticked a box earns no points: such things only hold a score down while they are missing;
* a failed critical check, or a problem that keeps the book from the shop, holds its score at 35 or lower and the whole
  book under 50, 5 points less for each one more;
* an AI's rating counts only with words quoted from the book, and it can only lower a score. An AI that says the book is
  good proves nothing, the less so when the same AI wrote it;
* every score has a ceiling for as long as something was not looked at: facts nobody looked up, sums nobody worked out,
  text no editor has been through, files that don't exist yet, rights that were not declared;
* and every score says how sure it is: checked by the app, partly checked, limited verification, or unverified.

The score says how good the book looks to these checks. Whether it may be published is a different question, answered by
``services.gate``: a book with a high score and one open blocker is not ready.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field, replace

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, SEVERITY_WEIGHT, Finding, Result, Status
from kdp_autopilot.bookcraft.edits import Rating
from kdp_autopilot.verify import model as md
from kdp_autopilot.verify.model import Basis, Problem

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
READY_OVERALL, READY_EACH = 80.0, 65.0
# Being there earns nothing. Missing, these hold a score down.
GATES = {"all_written", "ai_declared", "edited", "editor_facts", "editor_rewrites", "outline_approved", "pictures_there"}
# Which score a problem of the publication gate holds down.
HOLDS = {md.SECTIONS: k.COMPLETENESS, md.EDITING: k.EDITORIAL, md.PICTURES: k.VISUAL, md.ANSWERS: k.ACCURACY, md.SUMS: k.ACCURACY,
         md.CONSISTENCY: k.ACCURACY, md.FACTS: k.ACCURACY, md.FILES: k.PUBLISHING, md.PARTS: k.PUBLISHING, md.LAYOUT: k.PUBLISHING,
         md.METADATA: k.PUBLISHING, md.ORIGINAL: k.ORIGINALITY, md.READERS: k.AUDIENCE}

READY, UNFINISHED, WORK, STOPPED = "READY", "UNFINISHED", "WORK", "STOPPED"
STATUS_LABELS = {READY: "Good quality", UNFINISHED: "Good so far, not finished", WORK: "Needs more work", STOPPED: "Serious problems"}

LIMITS = (
    "A high score means the checks and the edit found little left to put right. It doesn't promise that readers will like the book or that it will sell.",
    "The app compares the chapters with each other, with the texts you added for comparison, with your other books and with the titles you saved. It can't "
    "search the web or other people's books, so it can't promise that nothing resembles another work.",
    "It finds claims without a source, wrong sums and facts that disagree. It can't tell whether a statement is true: that is your check.",
    "An editor's rating comes from an AI's reading, not from readers or a professional editor. It can lower a score here, never lift it.")


@dataclass(frozen=True)
class CategoryScore:
    key: str
    label: str
    score: float
    weight: float
    note: str  # why it is not higher, in a few words
    results: tuple[Result, ...] = ()
    judged: bool = True  # False: nothing could be looked at yet, so the score only holds a place
    confidence: str = md.PARTLY
    evidence: tuple[str, ...] = ()  # what the score rests on
    limits: tuple[str, ...] = ()  # what nobody looked at, or what the app can't see
    outstanding: tuple[str, ...] = ()  # what would make it surer
    checked_by: str = ""  # who looked at it, and who did not

    @property
    def confidence_label(self) -> str:
        return md.CONFIDENCE_LABELS[self.confidence]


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
    confidence: str = md.PARTLY  # of the whole score: as sure as its least sure weighty part

    @property
    def label(self) -> str:
        return STATUS_LABELS[self.status]

    @property
    def critical(self) -> tuple[Result, ...]:
        return tuple(r for r in self.results if r.severity == CRITICAL and r.status == Status.FAIL)

    def category(self, key: str) -> CategoryScore:
        return next(c for c in self.categories if c.key == key)


def _small(label: str) -> str:
    """The label inside a sentence. A name or a short form at its start ("Mrs. Abernathy", "PDF") stays as it is."""
    first, _, rest = label.partition(" ")
    if first.endswith(".") or first[1:] != first[1:].lower() or (len(rest) > 1 and rest[0].isupper()):
        return label
    return label[:1].lower() + label[1:]


# --- how sure a score can be, and how high it may go ------------------------------------------------------------------------

@dataclass(frozen=True)
class _Trust:
    ceiling: float
    why: str  # said when the ceiling holds the score
    confidence: str
    evidence: tuple[str, ...] = ()
    limits: tuple[str, ...] = ()
    outstanding: tuple[str, ...] = ()


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else many or one + 's'}"


_OPEN_AFTER, _SETTLE = "No higher while a serious problem of the second reading is open.", "Settle what the second reading found."


def _trust(key: str, b: Basis, rated: bool) -> _Trust:
    edited = b.read_share >= 0.95
    who = "you" if b.edited_by_owner else "Claude"
    round_ = f"The editing round covered {b.read_share:.0%} of the words (by {who})."
    if key == k.CONTENT:
        if not edited:
            return _Trust(UNREAD_CAP, "It can't go higher until every chapter has had its edit.", md.LIMITED, (round_,) if b.read_share else (),
                          ("Only the app's own checks looked at the text.",), ("Give every chapter its editing round.",))
        if b.second_read:
            return _Trust(90, "No higher: no professional editor or test reader has seen it.", md.PARTLY, (round_, "A second, cold reading found nothing serious that is still open."),
                          ("Both readings were made by an AI, not by readers.",) if not b.edited_by_owner else ("No outside reader has seen it.",))
        if b.second_open:
            return _Trust(88 if b.edited_by_owner else 85, _OPEN_AFTER, md.PARTLY, (round_, "A second, cold reading went through it."), (), (_SETTLE,))
        return _Trust(88 if b.edited_by_owner else 85, "No higher until a second, cold reading has been through it.", md.PARTLY, (round_,),
                      ("The editor saw the text once, and may be the AI that wrote it.",) if not b.edited_by_owner else (), ("Let a new chat read the finished text.",))
    if key in (k.STRUCTURE, k.AUDIENCE):
        own = (f"The approved outline is kept and was compared with the {'text' if key == k.STRUCTURE else 'chapters'}.",) if b.outline_kept and key == k.STRUCTURE else ()
        if not rated:
            return _Trust(UNRATED_CAP, "It can't go higher until an editor has rated it.", md.PARTLY, own, ("No reader has judged this yet.",), ("Give every chapter its editing round.",))
        return _Trust(92, "No higher: no reader from outside has tried it.", md.PARTLY, (*own, "An editor read it with this question in mind."), ("No real reader has tried it.",))
    if key == k.READABILITY:
        return _Trust(95, "", md.CHECKED, ("Sentence length, word length and rhythm were measured in every chapter.",), ("A measure can't tell whether a passage is dull.",))
    if key == k.ACCURACY:
        return _accuracy(b)
    if key == k.ORIGINALITY:
        evidence = ("Inside the book: every chapter was compared with every other one, sentence by sentence.",)
        if b.originality_run:
            evidence += (f"The approved text was compared with {_n(b.compared_with, 'text')} of yours and with the titles you saved." if b.compared_with else
                         "The approved text was compared with your other books and the titles you saved.",)
        return _Trust(85 if b.originality_run else 75, "No higher: it was compared with your own texts only, not with other people's books.", md.LIMITED, evidence,
                      ("Outside the book: no comparison with other people's books or the web took place. That the book doesn't repeat itself is no proof that nobody else wrote the same.",), () if b.originality_run else ("Run the originality check on the approved text.",))
    if key == k.COMPLETENESS:
        if b.outline_kept:
            return _Trust(97, "", md.CHECKED, ("The text was compared with the outline you approved, chapter by chapter.",))
        return _Trust(90, "No higher: there is no approved outline to compare with.", md.PARTLY, ("Every planned chapter was looked for.",), ("There is no approved outline on record.",))
    if key == k.EDITORIAL:
        found = ("Spelling, grammar, repetition and leftover marks were checked in every sentence.",)
        if not edited:
            return _Trust(60, "Only the language was checked. No editor has been through every chapter.", md.LIMITED, found,
                          ("This is a check of the language, not an edit of the content.",), ("Give every chapter its editing round.",))
        by_ai = () if b.edited_by_owner else ("The edit was made by Claude. That is not an independent proofreading.",)
        if b.second_read:
            return _Trust(94, "", md.PARTLY, (*found, round_, "A second, cold reading came after the edit."), by_ai)
        if b.second_open:
            return _Trust(88, _OPEN_AFTER, md.PARTLY, (*found, round_, "A second, cold reading came after the edit."), (), (_SETTLE,))
        return _Trust(88, "No higher until a second, cold reading has been through it.", md.PARTLY, (*found, round_), (*by_ai, "Nobody has read the text again after the edit." if not b.approved else
                      "Your own reading is the only one after the edit."), ("Let a new chat read the finished text.",))
    if key == k.VISUAL:
        if b.files != md.PASSED:
            return _Trust(75, "No higher until the book files are made and checked.", md.LIMITED, ("Figures and tables were checked in the text.",),
                          ("Nobody has seen the finished pages.",), ("Make the book files.",))
        seen = ("You looked through every printed page.",) if b.pages_looked else ()
        return _Trust(95 if b.pages_looked else 90, "" if b.pages_looked else "No higher until you have looked through the printed pages.", md.PARTLY,
                      ("Every page of the finished print PDF was drawn, and its words and pictures were looked for on the drawing.", *seen), ("The app can't see whether a picture shows what the words say, or whether a page looks good.",),
                      () if b.pages_looked else ("Look through every printed page.",))
    return _shop(b)


def _checked_by(key: str, b: Basis, rated: bool) -> str:
    """Who looked, in one line: the app's rules, an AI, a person. "Checked" alone would hide which of them it was."""
    yes, no = ["the app's rules"], []
    ai = b.read_share >= 0.95 and not b.edited_by_owner
    if key in (k.CONTENT, k.EDITORIAL, k.STRUCTURE, k.AUDIENCE) and (b.read_share >= 0.95 or rated):
        yes.append("Claude (the editing round)" if ai else "you (as the editor)")
    if key in (k.CONTENT, k.EDITORIAL, k.ACCURACY) and (b.second_read or b.second_open):
        yes.append("another Claude chat (the second reading)")
    if key == k.ACCURACY:
        if b.facts_human:
            yes.append(f"a person ({_n(b.facts_human, 'statement')})")
        if b.facts_supported:
            yes.append(f"Claude with an opened source ({_n(b.facts_supported, 'statement')})")
        if b.facts_waiting:
            no.append(f"anybody, to the end, for {_n(b.facts_waiting, 'statement')}")
    if key == k.VISUAL:
        (yes if b.pages_looked else no).append("you (every printed page)" if b.pages_looked else "anybody, for the printed pages")
    if key in (k.CONTENT, k.EDITORIAL):
        no.append("a proofreader or a reader from outside")
    if key == k.ORIGINALITY:
        no.append("a plagiarism service")
    return f"Looked at by {', '.join(yes)}." + (f" Not by {', '.join(no)}." if no else "")


def _accuracy(b: Basis) -> _Trust:
    evidence, limits, left = [], ["The app can't tell whether a statement is true."], []
    if (done := b.sums - b.sums_waiting):
        evidence.append(f"{_n(done, 'answer')} with figures {'was' if done == 1 else 'were'} worked out again from the question, by the app or by you.")
    if b.facts_human:
        evidence.append(f"{_n(b.facts_human, 'statement')} {'was' if b.facts_human == 1 else 'were'} confirmed by a person who read the source.")
    if b.facts_supported:
        evidence.append(f"{_n(b.facts_supported, 'statement')} {'is' if b.facts_supported == 1 else 'are'} supported by a source that was opened, as Claude reads it.")
        limits.append("Claude can misread a source, and no person has confirmed those statements.")
    if b.fiction:
        evidence.append("Ages, looks, family ties and dates were compared across the chapters.")
        limits = ["A slip that no list of details shows can still be there."]
    else:
        evidence.append("Figures and claims were compared with each other across the chapters.")
    if b.facts_waiting or b.sums_waiting:
        if b.facts_against:
            limits.append(f"A source says something else about {_n(b.facts_against, 'statement')}.")
            left.append(f"Correct {_n(b.facts_against, 'statement')}.")
        if (rest := b.facts_waiting - b.facts_against) > 0:
            limits.append(f"Nobody has checked {_n(rest, 'statement')} to the end.")
            left.append(f"Look up {_n(rest, 'statement')}.")
        if b.sums_waiting:
            limits.append(f"The app could not work out {_n(b.sums_waiting, 'answer')}.")
            left.append(f"Work out {_n(b.sums_waiting, 'answer')} by hand.")
        return _Trust(75, "Unverified: statements or answers are waiting for somebody to check them.", md.UNVERIFIED, tuple(evidence), tuple(limits), tuple(left))
    if b.fiction:
        return _Trust(92, "", md.PARTLY, tuple(evidence), tuple(limits))
    if b.facts_said:
        limits.append(f"{_n(b.facts_said, 'statement')} {'rests' if b.facts_said == 1 else 'rest'} on your word, without a source.")
        return _Trust(85, "No higher: some statements rest on your word alone.", md.PARTLY, tuple(evidence), tuple(limits), ("Write down where you looked.",))
    if b.facts_supported:
        return _Trust(89, "No higher: some statements rest on a source that only Claude has read.", md.PARTLY, tuple(evidence), tuple(limits), ("Open the sources of the weightiest statements, and confirm them yourself.",))
    if not b.facts:
        limits.append("The app found no statement that needs a source; it can miss one.")
        return _Trust(88, "No higher: no statement of the book was looked up.", md.PARTLY, tuple(evidence), tuple(limits))
    return _Trust(93, "", md.PARTLY, tuple(evidence), tuple(limits))


def _shop(b: Basis) -> _Trust:
    left, evidence, limits = [], [], []
    if b.files == md.PASSED:
        evidence.append("The finished PDF, EPUB and Word file were opened and compared with the approved text.")
        limits.append("EPUBCheck was run and its report read." if b.epubcheck else "EPUBCheck, the official test for EPUB files, was not run.")
        if b.epubcheck:
            evidence.append(limits.pop())
    else:
        left.append("Make the book files." if b.files == md.NOT_ASSESSED else "Correct what the file checks found, then make the files again.")
    if not b.declared:
        left.insert(0, "Declare your rights and the use of AI.")
        return _Trust(40, "It can't go higher until you declare your rights and the use of AI.", md.UNVERIFIED, tuple(evidence), (*limits, "Nobody has declared the rights or the use of AI."), tuple(left))
    evidence.append("You declared your rights and the use of AI.")
    if b.files != md.PASSED:
        return _Trust(40, "It can't go higher until the book files are made and pass.", md.LIMITED, tuple(evidence), tuple(limits), tuple(left))
    if not b.listing:
        return _Trust(60, "It can't go higher until the shop listing is saved.", md.PARTLY, tuple(evidence), tuple(limits), ("Write and save the shop listing.",))
    evidence.append("The listing was checked against KDP's rules.")
    return _Trust(100 if b.epubcheck else 95, "", md.CHECKED, tuple(evidence), tuple(limits))


# --- the scores -------------------------------------------------------------------------------------------------------------

def _category(key: str, results: Sequence[Result], rating: float | None, basis: Basis, weight: float, held: Sequence[Problem]) -> CategoryScore:
    mine = [r for r in results if r.category == key]
    # A gate only shows when it is closed: that everything is written or ticked is no merit of the text.
    judged = [r for r in mine if r.status != Status.SKIP and not (r.key in GATES and r.status == Status.PASS)]
    trust = _trust(key, basis, rating is not None)
    if not judged:
        note = "It is judged when the book files are made." if key == k.VISUAL else "Nothing could be checked yet."
        score = min(NOTHING_JUDGED, trust.ceiling) if not held else CRITICAL_CAP
        return CategoryScore(key, LABELS[key], score, weight, note if not held else f"Stopped by: {_small(held[0].title)}.", tuple(mine), False, md.NONE, (), trust.limits, trust.outstanding)
    total = sum(SEVERITY_WEIGHT[r.severity] for r in judged)
    measured = sum(r.score * SEVERITY_WEIGHT[r.severity] for r in judged) / total
    score, note = measured, ""
    if rating is not None and key in RATED and rating < measured:
        score, note = rating, f"The editor gave {rating:.0f}."
    if score > trust.ceiling:
        score, note = trust.ceiling, trust.why
    if any(r.status == Status.FAIL and r.severity == MAJOR for r in judged) and score > MAJOR_CAP:
        worst = min((r for r in judged if r.status == Status.FAIL and r.severity == MAJOR), key=lambda r: r.score)
        score, note = MAJOR_CAP, f"Held back by: {_small(worst.label)}."
    stopped = [_small(r.label) for r in judged if r.status == Status.FAIL and r.severity == CRITICAL] + [_small(p.title) for p in held]
    if stopped:
        score, note = min(score, CRITICAL_CAP), f"Stopped by: {stopped[0]}."
    if not note:
        weak = min(judged, key=lambda r: (r.score, -SEVERITY_WEIGHT[r.severity]))
        note = f"Lowest: {_small(weak.label)}." if weak.score < 85 else ""
    checks = len(judged)
    evidence = (f"{_n(checks, 'check')} on the text{' and the files' if key in (k.PUBLISHING, k.VISUAL) and basis.files != md.NOT_ASSESSED else ''}, "
                f"{sum(r.status == Status.PASS for r in judged)} passed.", *trust.evidence)
    return CategoryScore(key, LABELS[key], round(max(0.0, min(100.0, score)), 1), weight, note, tuple(mine), True, trust.confidence, evidence, trust.limits, trust.outstanding, _checked_by(key, basis, rating is not None))


NOT_DONE_YET = {"all_written", "pictures_there"}
_SURE = {md.CHECKED: 3, md.PARTLY: 2, md.LIMITED: 1, md.UNVERIFIED: 0, md.NONE: 0}


def _whole(categories: Sequence[CategoryScore]) -> str:
    """The confidence of the overall score: unverified or limited as soon as a weighty part is."""
    judged = [c for c in categories if c.judged]
    if not judged:
        return md.NONE
    if any(c.confidence == md.UNVERIFIED for c in judged if c.key in (k.ACCURACY, k.CONTENT)):
        return md.UNVERIFIED
    share = sum(c.weight * _SURE[c.confidence] for c in judged) / sum(c.weight for c in judged)
    return md.CHECKED if share > 2.6 else md.PARTLY if share >= 1.6 else md.LIMITED


def accepted_result(result: Result) -> Result:
    """A failed check whose findings the owner has all explained: it no longer stops the score, and is still no pass."""
    return replace(result, status=Status.WARN, score=max(result.score, 72.0), detail=f"{result.detail} You explained why it stays.")


def build(kind: k.WrittenKind, results: Sequence[Result], *, ratings: Sequence[Rating] = (), read_share: float = 0.0, unfinished: Sequence[str] = (),
          basis: Basis | None = None, problems: Collection[Problem] = ()) -> Report:
    """The report for one book. ``ratings`` are only those already proven with a quotation (``edits.proven_ratings``);
    ``problems`` are the open blockers that the evidence checks found."""
    basis = basis or Basis(read_share=read_share, fiction=kind.fiction)
    held: dict[str, list[Problem]] = {}
    for p in problems:
        if p.severity == md.BLOCKER and p.requirement in HOLDS:
            held.setdefault(HOLDS[p.requirement], []).append(p)
    by_area: dict[str, list[float]] = {}
    for r in ratings:
        by_area.setdefault(r.area, []).append(r.score)
    categories = tuple(_category(key, results, sum(v) / len(v) if (v := by_area.get(key)) else None, basis, WEIGHTS[key] * kind.weights.get(key, 1.0),
                                 held.get(key, ())) for key, _ in CATEGORIES)
    overall = sum(c.score * c.weight for c in categories) / sum(c.weight for c in categories)
    critical = [r for r in results if r.severity == CRITICAL and r.status == Status.FAIL]
    serious = len(critical) + sum(len(v) for v in held.values())
    if serious:
        overall = min(overall, max(10.0, 54.0 - 5.0 * serious))  # 49 for one, less for each one more
    if held or any(r.key not in NOT_DONE_YET for r in critical):
        status = STOPPED
    elif critical:  # only work that is still to come, not a fault in what is there
        status = UNFINISHED
    elif overall < READY_OVERALL - 15 or any(c.judged and c.score < READY_EACH - 5 for c in categories if c.key != k.PUBLISHING and c.key != k.EDITORIAL):
        status = WORK
    elif unfinished or overall < READY_OVERALL or any(c.score < READY_EACH for c in categories):
        status = UNFINISHED
    else:
        status = READY
    order = {CRITICAL: 0, MAJOR: 1}
    bad = [r for r in results if r.status in (Status.FAIL, Status.WARN)]
    bad.sort(key=lambda r: (r.status != Status.FAIL, order.get(r.severity, 2), r.score))
    todos = tuple(Todo(r.label, _advice(r), r.severity if r.status == Status.FAIL else "HINT", r.category, r.findings) for r in bad)
    strong = tuple(r.detail for r in results if r.status == Status.PASS and r.severity != "MINOR" and r.score >= 95 and r.key not in GATES)[:4]
    return Report(round(overall, 1), status, categories, todos, tuple(results), tuple(unfinished), strengths=strong, confidence=_whole(categories))


def _advice(result: Result) -> str:
    fix = next((f.fix for f in result.findings if f.fix), "")
    detail = result.detail.rstrip()
    return f"{detail} {fix}".strip() if fix and fix not in detail else detail
