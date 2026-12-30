"""One plain verdict on a niche, why, and what to add next (pure functions, no database, no network).

Nothing is scored here. The verdict only puts the scoring engine's own result (``research/scoring.py``) into
everyday words: its recommendation becomes yes, maybe, no or "no verdict yet", and the information it is
missing becomes a short list of things to do. The limits (three books, 70% of the weight, no yes while
competition is hard) are the engine's.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field

from kdp_autopilot.domain.enums import (
    BSR_STORE_LABELS,
    BsrStore,
    Confidence,
    Freshness,
    Recommendation,
    ScoreFactor,
    default_bsr_store,
)
from kdp_autopilot.research.marketplaces import format_money
from kdp_autopilot.research.scoring import (
    HARD_RATINGS,
    MIN_COMPETITORS,
    MIN_WEIGHT_COVERAGE,
    CompetitorObservation,
    OpportunityResult,
    _competition_level,
    _measure,
    _rank_store,
    _sorted,
    _weight,
    weighted_median,
)

YES, MAYBE, NO, WAIT = "yes", "maybe", "no", "wait"
_KINDS = {Recommendation.PURSUE: YES, Recommendation.INVESTIGATE_FURTHER: MAYBE,
          Recommendation.NOT_RECOMMENDED: NO, Recommendation.GATHER_MORE_DATA: WAIT}
SHORT = {YES: "Yes, worth a book", MAYBE: "Maybe, look closer", NO: "No, try another", WAIT: "No verdict yet"}
HEADLINES = {
    YES: "Yes, this niche looks worth a book",
    MAYBE: "Maybe. Look closer before you make a book",
    NO: "No, try another niche",
    WAIT: "No verdict yet",
}

# A niche that scores enough for a yes while its competition is hard.
HELD_SHORT = "Maybe, hard competition"
HELD_HEADLINE = "Maybe. Competition is too hard for a yes"

# How a line of the "so far" list is marked.
GOOD, MIDDLE, BAD, UNKNOWN = "ok", "warn", "bad", "todo"

# What a next step is about; the page shows a place to do RANKS and NOTE on the spot.
BOOKS, RATINGS, RANKS, NOTE, SORT, FRESHEN, SMALLER, MAKE = (
    "books", "ratings", "ranks", "note", "sort", "freshen", "smaller", "make")

# Factors only the owner can judge: the question to ask, how to answer it, and what 1 and 5 mean.
NOTE_QUESTIONS: dict[ScoreFactor, tuple[str, str, str]] = {
    ScoreFactor.CONTENT_GAPS: (
        "What do readers miss in these books?",
        "Read a few 2 and 3 star reviews on Amazon and say in your own words what people wish the book had.",
        "1 = nothing is missing, 5 = you could clearly do better"),
    ScoreFactor.PRODUCTION_FEASIBILITY: (
        "Can you make this kind of book well?",
        "Think of the time, the skill and the pictures it needs.", "1 = very hard for you, 5 = easy for you"),
    ScoreFactor.LONG_TERM_RELEVANCE: (
        "Will people still want this book in two years?",
        "Say in a sentence why you think so.", "1 = a short trend, 5 = people always want it"),
}
SMALLER_LIST = ("On Amazon, open this list and pick a smaller category inside it, then copy that list. The books "
                "there often have fewer ratings, which leaves more room for a new one.")


@dataclass(frozen=True)
class Signal:
    name: str
    state: str  # GOOD, MIDDLE, BAD or UNKNOWN
    text: str


@dataclass(frozen=True)
class NextStep:
    kind: str
    title: str
    how: str
    factor: ScoreFactor | None = None  # for NOTE
    scale: str = ""  # for NOTE: what 1 and 5 mean


@dataclass(frozen=True)
class Verdict:
    kind: str  # YES, MAYBE, NO or WAIT
    headline: str
    summary: str
    signals: list[Signal] = field(default_factory=list)
    needed: list[NextStep] = field(default_factory=list)  # without these there is no verdict
    ideas: list[NextStep] = field(default_factory=list)  # worth doing, not needed for a verdict
    ranks_needed: int = 0
    rank_store: BsrStore | None = None
    hard: bool = False  # competition is hard, so the niche can't get a yes as it is


def kind_of(recommendation: Recommendation) -> str:
    return _KINDS[recommendation]


def short(recommendation: Recommendation | None) -> str:
    """The verdict in a few words, for tables and cards."""
    return "Not scored yet" if recommendation is None else SHORT[kind_of(recommendation)]


def short_result(result: OpportunityResult | None) -> str:
    """The same for a whole result, which also knows when a yes was held back."""
    if result is None:
        return short(None)
    return HELD_SHORT if result.held_back else short(result.recommendation)


def counted_books(books: Sequence[CompetitorObservation]) -> list[CompetitorObservation]:
    """The books the engine counts: all of them until they are sorted, then the direct and related ones."""
    is_sorted = _sorted(books)
    return [b for b in books if _weight(b, is_sorted) > 0]


def target_rank_store(books: Sequence[CompetitorObservation]) -> tuple[BsrStore, int]:
    """(the store to collect ranks in, how many counted books already have a rank there)."""
    store, groups = _rank_store(books)
    if groups and store is not None:
        return store, len(dict(groups)[store])
    stores = [default_bsr_store(b.book_format) or BsrStore.BOOKS for b in counted_books(books)]
    if not stores:
        return BsrStore.BOOKS, 0
    return max(BsrStore, key=lambda s: (stores.count(s), s == BsrStore.BOOKS)), 0


# --- what the numbers say so far -------------------------------------------------------------------------------

def _competition_signal(result: OpportunityResult, books) -> Signal:
    factor = result.factor(ScoreFactor.COMPETITION)
    level = result.competition_level or _competition_level(factor)
    counts = _measure(books, "review_count")
    if level is None or not len(counts):
        return Signal("Competition: not known yet", UNKNOWN, "The books have no numbers of ratings.")
    typical = f"The typical book here has {weighted_median(counts.values):,.0f} ratings"
    if level == "HIGH":
        return Signal("Competition: hard", BAD, f"{typical}. A new book starts with none.")
    if level == "MEDIUM":
        return Signal("Competition: medium", MIDDLE, f"{typical}.")
    return Signal("Competition: easier", GOOD, f"{typical}, which is few for Amazon.")


def _demand_signal(result: OpportunityResult, books) -> Signal:
    score = result.factor(ScoreFactor.READER_DEMAND).score
    store, groups = _rank_store(books)
    if score is None or not groups:
        return Signal("Readers buying: not known yet", UNKNOWN,
                      "A place on the pasted list is not enough. The app needs each book's Best Sellers Rank.")
    rank = weighted_median(dict(groups)[store].values)
    where = f" in {BSR_STORE_LABELS[store]}" if store else ""
    text = f"The typical Best Sellers Rank is {rank:,.0f}{where}. A lower number is better."
    if score >= 70:
        return Signal("Readers buying: many", GOOD, text)
    if score >= 40:
        return Signal("Readers buying: some", MIDDLE, text)
    return Signal("Readers buying: few", BAD, text)


def _price_signal(result: OpportunityResult, books) -> Signal:
    score = result.factor(ScoreFactor.PRICING).score
    priced = [b for b in counted_books(books) if b.price_cents is not None]
    if not priced:
        return Signal("Prices: not known yet", UNKNOWN, "The books have no prices.")
    currency = max({b.currency for b in priced}, key=lambda c: (sum(b.currency == c for b in priced), c))
    typical = format_money(round(statistics.median(b.price_cents for b in priced if b.currency == currency)), currency)
    text = f"The typical price is {typical}."
    if score is None:
        why = ("The app can only judge prices in US dollars." if currency != "USD"
               else f"It takes {MIN_COMPETITORS} prices to judge them.")
        return Signal("Prices: not judged", UNKNOWN, f"{text} {why}")
    if score >= 70:
        return Signal("Prices: good", GOOD, text)
    if score >= 40:
        return Signal("Prices: medium", MIDDLE, text)
    return Signal("Prices: low", BAD, text)


def _gap_signal(result: OpportunityResult) -> Signal | None:
    score = result.factor(ScoreFactor.CONTENT_GAPS).score
    if score is None:
        return None
    if score >= 70:
        return Signal("Room for a better book: yes", GOOD, "From your own notes.")
    if score >= 40:
        return Signal("Room for a better book: some", MIDDLE, "From your own notes.")
    return Signal("Room for a better book: little", BAD, "From your own notes.")


# --- what to do next -------------------------------------------------------------------------------------------

def _note_step(factor: ScoreFactor) -> NextStep:
    question, how, scale = NOTE_QUESTIONS[factor]
    return NextStep(NOTE, question, how, factor, scale)


def _needed(result: OpportunityResult, books) -> tuple[list[NextStep], int, BsrStore | None]:
    """The least that gives a verdict, in the order to do it."""
    steps: list[NextStep] = []
    counted = counted_books(books)
    with_data = sum(1 for b in counted if b.has_market_data)
    if with_data < MIN_COMPETITORS:
        more = MIN_COMPETITORS - with_data
        if len(counted) < len(books):
            steps.append(NextStep(BOOKS, f"Add {more} more book{'s' if more > 1 else ''} like the one you plan",
                                  f"Only {len(counted)} of the {len(books)} saved books compete with your planned "
                                  "book. Paste a list that is closer to it in the Market Scanner."))
        else:
            steps.append(NextStep(BOOKS, f"Add {more} more book{'s' if more > 1 else ''}",
                                  "Paste a best-seller list in the Market Scanner. The first 10 to 20 books are "
                                  "enough."))
    covered = sum(f.weight for f in result.factors if f.evaluated)
    competition, demand = result.factor(ScoreFactor.COMPETITION), result.factor(ScoreFactor.READER_DEMAND)
    if with_data >= MIN_COMPETITORS and competition.weight > 0 and not competition.evaluated:
        steps.append(NextStep(RATINGS, "Copy the list again with the ratings",
                              "The saved books have no numbers of ratings. Start copying just above #1 and take in "
                              "the stars and the number next to them."))
        covered += competition.weight
    ranks, store = 0, None
    if demand.weight > 0 and not demand.evaluated:
        store, have = target_rank_store(books)
        ranks = max(1, MIN_COMPETITORS - have)
        steps.append(NextStep(
            RANKS, f"Add the Best Sellers Rank of {ranks} book{'s' if ranks > 1 else ''}",
            "Open each one on Amazon and scroll down to its product details. Copy the first number after "
            f"**Best Sellers Rank**, the one that says **in {BSR_STORE_LABELS[store]}**."))
        covered += demand.weight
    notes = sorted((f for f in result.factors if f.factor in NOTE_QUESTIONS and f.weight > 0 and not f.evaluated),
                   key=lambda f: -f.weight)
    for factor in notes:
        if covered >= MIN_WEIGHT_COVERAGE * 100:
            break
        steps.append(_note_step(factor.factor))
        covered += factor.weight
    return steps, ranks, store


def _ideas(result: OpportunityResult, books, kind: str) -> list[NextStep]:
    out: list[NextStep] = []
    hard = (result.competition_level or _competition_level(result.factor(ScoreFactor.COMPETITION))) == "HIGH"
    if kind == YES:
        out.append(NextStep(MAKE, "Make the book", "Open Create a book, or the page for the kind of book you plan."))
    if hard or kind == NO:
        out.append(NextStep(SMALLER, "Try a smaller category", SMALLER_LIST))
    if result.freshness in (Freshness.AGING, Freshness.STALE):
        out.append(NextStep(FRESHEN, "Paste the list again",
                            f"The newest numbers are {result.newest_age_days} days old."))
    if kind != WAIT:
        if books and not _sorted(books):
            out.append(NextStep(SORT, "Describe the book you plan",
                                "Do it in the Market Scanner under Your planned book. Then only books like yours "
                                "count; now every book on the list does."))
        out.extend(_note_step(f.factor) for f in result.factors
                   if f.factor in NOTE_QUESTIONS and f.weight > 0 and not f.evaluated)
    return out[:3]


def _held_summary(result: OpportunityResult, books: Sequence[CompetitorObservation], score: float) -> str:
    counts = _measure(books, "review_count")
    if len(counts) and weighted_median(counts.values) >= HARD_RATINGS:
        change = f"A yes needs a niche where the typical book has fewer than {HARD_RATINGS:,} ratings."
    else:  # few ratings, so the owner's own competition note made it hard
        change = "Your own research note rates the competition as hard, and that counts too."
    extra = (" There is also too little or too old information behind it." if result.confidence == Confidence.LOW
             else "")
    return (f"It scores {score:.0f} out of 100, which is enough, but the app gives no yes while competition is hard. "
            f"{change}{extra}")


def explain(result: OpportunityResult, books: Sequence[CompetitorObservation]) -> Verdict:
    """The verdict for a scored niche. ``books`` are the niche's saved books, as given to the engine."""
    kind = kind_of(result.recommendation)
    signals = [s for s in (_competition_signal(result, books), _demand_signal(result, books),
                           _price_signal(result, books), _gap_signal(result)) if s is not None] if books else []
    ideas = _ideas(result, books, kind)
    if kind == WAIT:
        needed, ranks, store = _needed(result, books)
        n = len(needed)
        count = {1: "One thing is", 2: "Two things are", 3: "Three things are"}.get(n, f"{n} things are")
        summary = f"{count} missing. " if n else ""
        summary += ("A pasted list alone can't give a verdict." if books else
                    "The app has no books to judge this niche by.")
        return Verdict(kind, HEADLINES[kind], summary, signals, needed, ideas, ranks, store, result.competition_is_hard)
    score = result.overall_score or 0
    if result.held_back:
        return Verdict(kind, HELD_HEADLINE, _held_summary(result, books, score), signals, [], ideas, hard=True)
    if kind == YES:
        summary = f"It scores {score:.0f} out of 100, and 70 or more is a yes."
    elif kind == MAYBE and score >= 70 and result.confidence == Confidence.LOW:
        summary = (f"It scores {score:.0f} out of 100, which would be a yes, but there is too little or too old "
                   "information behind it.")
    elif kind == MAYBE and result.competition_is_hard:
        summary = (f"It scores {score:.1f} out of 100. A yes needs 70 or more and easier competition, and under 50 "
                   "is a no.")
    elif kind == MAYBE:
        summary = f"It scores {score:.1f} out of 100. 70 or more is a yes, and under 50 is a no."
    else:
        summary = f"It scores {score:.1f} out of 100, and under 50 is a no."
    return Verdict(kind, HEADLINES[kind], summary, signals, [], ideas, hard=result.competition_is_hard)
