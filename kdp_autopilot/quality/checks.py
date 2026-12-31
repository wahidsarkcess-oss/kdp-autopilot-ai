"""Quality Control checks (spec section 9): content, formatting and compliance.

Every check returns PASS, WARNING, FAIL or NOT_EVALUABLE. A check that cannot
run is NOT_EVALUABLE, never PASS. ``owner_confirmable`` marks the few
NOT_EVALUABLE results that the owner's signed review can cover (for example
fact checking, which no offline tool can do). Every other NOT_EVALUABLE result
blocks publishing approval until the data it needs exists (formatting needs a
Phase 5 production build of this version; the listing metadata and book
description need a current Phase 6 listing saved in the KDP Listing Builder). The formatting results themselves are worked out by
``kdp_autopilot.production.validate`` from the files a build wrote.

These are rule-based screens. They do not replace an editor or KDP's own review.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from functools import lru_cache

from kdp_autopilot.domain.enums import (
    AIDisclosure,
    BookType,
    CheckStatus,
    QualityCategory,
    RevisionSource,
    RightsBasis,
)
from kdp_autopilot.factory.guards import STYLE_IMITATION, find_boilerplate, find_placeholders, normalize_title
from kdp_autopilot.quality import picture_books
from kdp_autopilot.quality.originality import FICTION_TYPES, citation_inventory, title_score, worst
from kdp_autopilot.quality.reference_lists import ADULT_THEMES
from kdp_autopilot.quality import citations as qcitations
from kdp_autopilot.quality import claims as qclaims
from kdp_autopilot.quality import quotations as qquotes
from kdp_autopilot.quality.text import (
    ChapterText,
    normalize,
    plain_text,
    prose_paragraphs,
    sentences,
    syllables,
    words,
)

ENGINE_VERSION = "6.0"
AI_SOURCES = {RevisionSource.MANUAL_CLAUDE, RevisionSource.OLLAMA}


def revision_tool(source: RevisionSource, provider: str | None, note: str | None = None) -> str:
    """The tool that wrote a revision, as shown to the owner: the generation record's provider when there is one
    (OpenRouter text is stored with the OLLAMA source class, see book_factory._SOURCE_FOR). Writing-check fixes
    have no generation record; their note names OpenRouter when it wrote them."""
    if source == RevisionSource.OWNER_EDIT:
        return "owner edit"
    if provider:
        return provider.replace("_", " ").lower()
    if note and "by OpenRouter" in note:
        return "openrouter"
    return source.value.replace("_", " ").lower()
# KDP limits change; these are configurable starting values. Check KDP's current guidance.
TITLE_SUBTITLE_MAX_CHARS = 200
LONG_SENTENCE_WORDS = 45
MIN_WORDS_BY_TYPE = {BookType.NONFICTION_GUIDE: 2500, BookType.EDUCATIONAL: 2500, BookType.WORKBOOK: 1000,
                     BookType.CHILDRENS_STORY: 100, BookType.ACTIVITY_BOOK: 0, BookType.JOURNAL_PLANNER: 0}
PHASE5 = ("No production files yet: build the interior PDF, EPUB and covers for this manuscript version in "
          "Cover Studio (Phase 5).")
PHASE6 = ("No KDP listing for this manuscript version yet: save one in the KDP Listing Builder (description, "
          "keywords, categories, prices and checklists).")


@dataclass(frozen=True)
class QualityCheck:
    category: QualityCategory
    key: str
    name: str
    status: CheckStatus
    detail: str
    evidence: tuple[str, ...] = ()
    owner_confirmable: bool = False

    @property
    def blocks_approval(self) -> bool:
        if self.status == CheckStatus.FAIL:
            return True
        return self.status == CheckStatus.NOT_EVALUABLE and not self.owner_confirmable

    def to_dict(self) -> dict:
        data = asdict(self)
        data.update(category=self.category.value, status=self.status.value, evidence=list(self.evidence),
                    blocks_approval=self.blocks_approval)
        return data


@dataclass(frozen=True)
class Declaration:
    rights_basis: RightsBasis
    ai_text: AIDisclosure
    ai_images: AIDisclosure
    ai_translation: AIDisclosure


@dataclass(frozen=True)
class OriginalitySummary:
    report_id: int
    status: CheckStatus
    open_blocking: int
    open_warnings: int
    reviewed: bool


@dataclass(frozen=True)
class QualityInput:
    title: str
    subtitle: str | None
    book_type: BookType | None
    chapters: Sequence[ChapterText]  # chapters with text in this version
    toc_titles: Sequence[str]  # every chapter in the table of contents, in order
    missing_chapters: Sequence[str] = ()
    chapter_validation: dict[str, CheckStatus] = field(default_factory=dict)  # title -> structure check result
    target_reader: str | None = None
    reading_level: str | None = None
    age_range: str | None = None
    revision_sources: frozenset[RevisionSource] = frozenset()  # every source in the text's revision history
    ai_tools: frozenset[str] = frozenset()  # the AI tools named by those revisions' generation records (v0.19)
    declaration: Declaration | None = None
    originality: OriginalitySummary | None = None
    competitor_titles: Sequence[str] = ()
    competitor_authors: Sequence[str] = ()
    spelling_allowlist: frozenset[str] = frozenset()
    # Phase 5: formatting results from the newest production build of this version (None = no build).
    formatting: Sequence[QualityCheck] | None = None
    # Phase 6: the newest KDP listing saved for this version (None = no listing).
    listing: ListingResults | None = None
    # v0.15: the owner's verdict for each claim key (VERIFIED or NOT_A_CLAIM); missing = unverified.
    claim_verdicts: Mapping[str, str] = field(default_factory=dict)
    clinical: bool = False  # clinical or health material: figures must be verified too
    # v0.16: the owner's decision for each quotation key (quality/quotations.py); missing = no decision.
    quote_dispositions: Mapping[str, str] = field(default_factory=dict)
    # v0.16 (schema v18): claims the owner added from exact passages: (chapter title, passage, kinds).
    manual_claims: Sequence[tuple[str, str, Sequence[str]]] = ()
    # v0.37: a novel or stories. What its people say and do is not a claim, and their speech is not a quotation.
    story: bool = False

    @property
    def fiction(self) -> bool:
        return self.story or self.book_type in FICTION_TYPES


@dataclass(frozen=True)
class ListingResults:
    """The checks a saved listing passed or failed, for the metadata and description checks."""

    listing_no: int
    metadata: Sequence[tuple[str, CheckStatus, str]]  # (name, status, detail) for each metadata check
    description: Sequence[tuple[str, CheckStatus, str]]
    stale: Sequence[str] = ()


def _c(key: str, name: str, status: CheckStatus, detail: str, evidence=(), *, confirmable=False):
    return QualityCheck(QualityCategory.CONTENT, key, name, status, detail, tuple(evidence), confirmable)


def _p(key: str, name: str, status: CheckStatus, detail: str, evidence=(), *, confirmable=False):
    return QualityCheck(QualityCategory.COMPLIANCE, key, name, status, detail, tuple(evidence), confirmable)


def _all_text(data: QualityInput) -> str:
    return "\n\n".join(c.content for c in data.chapters)


def _prose(data: QualityInput) -> str:
    return "\n\n".join("\n\n".join(prose_paragraphs(c.content)) for c in data.chapters)


# --- content ------------------------------------------------------------------------------

_REPEATED_WORD = re.compile(r"\b(\w+)\s+\1\b", re.I)
_A_AN = re.compile(r"\b(a|an)\s+([A-Za-z]+)", re.I)
_SPACE_BEFORE_PUNCT = re.compile(r"\w\s+[,.;:!?](?:\s|$)")
_MULTI_PUNCT = re.compile(r"[!?]{2,}")
_AN_EXCEPTIONS = ("hour", "honest", "honor", "honour", "heir", "herb")
_A_EXCEPTIONS = ("uni", "use", "usu", "uti", "eu", "one", "once", "ure", "uro")


# Letters said with a vowel sound ("an F", "an S", "an X"); every other letter takes "a" ("a B", "a U").
_VOWEL_SOUND_LETTERS = set("aefhilmnorsx")
# A word that never follows the article "a": "A is for apple", "lowercase a is round" use the letter a.
_NOT_AFTER_ARTICLE = {"is", "was", "has", "and", "or", "looks", "makes", "starts", "ends", "goes", "sits", "comes",
                      "can", "will", "says", "sounds", "stands", "begins", "turns", "curves", "means"}


def _article_problem(article: str, word: str) -> bool:
    w = word.lower()
    if article.lower() == "a" and w in _NOT_AFTER_ARTICLE:
        return False  # the letter a, not the article
    if len(w) == 1:  # a letter name: "an S" and "a U" are right
        return (article.lower() == "an") != (w in _VOWEL_SOUND_LETTERS)
    vowel = w[0] in "aeiou"
    if article.lower() == "a":
        return vowel and not w.startswith(_A_EXCEPTIONS)
    return (not vowel and not w.startswith(_AN_EXCEPTIONS)) or w.startswith(_A_EXCEPTIONS)


def check_grammar(data: QualityInput) -> QualityCheck:
    prose = _prose(data)
    if not prose.strip():
        return _c("grammar", "Grammar", CheckStatus.NOT_EVALUABLE, "No prose to check.", confirmable=True)
    issues: list[str] = []
    for m in _REPEATED_WORD.finditer(prose):
        if len(m.group(1)) > 1 and m.group(1).lower() not in ("that", "had", "is", "very", "bye", "no", "so", "ha"):
            # a single letter written twice ("z z", "b b") is letter practice, not a repeated word
            issues.append(f"Repeated word: '{m.group(0)}'")
    for m in _A_AN.finditer(prose):
        if _article_problem(m.group(1), m.group(2)):
            issues.append(f"Check the article: '{m.group(0)}'")
    for m in _SPACE_BEFORE_PUNCT.finditer(prose):
        issues.append(f"Space before punctuation: '{m.group(0).strip()}'")
    for m in _MULTI_PUNCT.finditer(prose):
        issues.append(f"Repeated punctuation: '{m.group(0)}'")
    long_sentences: list[str] = []
    for sentence in sentences(prose, items=True):  # each bullet point is a sentence of its own
        stripped = sentence.lstrip("\"'“‘(")
        if stripped and stripped[0].isalpha() and stripped[0].islower():
            issues.append(f"Sentence starts in lower case: '{sentence[:50]}'")
        if len(words(sentence)) > LONG_SENTENCE_WORDS:
            long_sentences.append(sentence)
        if sentence.count("(") != sentence.count(")"):
            issues.append(f"Unbalanced brackets: '{sentence[:50]}'")
    if long_sentences:
        issues.append(f"{len(long_sentences)} sentence(s) longer than {LONG_SENTENCE_WORDS} words")
        issues += [f"Long sentence ({len(words(x))} words): '{' '.join(x.split()[:12])} …'" for x in long_sentences[:5]]
    note = " Basic rule checks only; this is not a full grammar review."
    if not issues:
        return _c("grammar", "Grammar", CheckStatus.PASS, "No rule-based grammar problems found." + note)
    return _c("grammar", "Grammar", CheckStatus.WARNING, f"{len(issues)} possible problem(s)." + note, issues[:15])


@lru_cache(maxsize=1)
def _spellchecker():
    from spellchecker import SpellChecker  # pure-Python, offline dictionary (US English)
    return SpellChecker(language="en")


# UK spellings (v0.19.4): a word the US dictionary does not know is accepted as a UK spelling when its US form is
# known (colour/color, centre/center, recognise/recognize, travelled/traveled, catalogue/catalog, analyse/analyze).
_UK_RULES = ((re.compile(r"our"), "or"), (re.compile(r"is(e|es|ed|ing|ation|ations)$"), r"iz\1"),
             (re.compile(r"ys(e|es|ed|ing)$"), r"yz\1"), (re.compile(r"tre(s|d)?$"), r"ter\1"),
             (re.compile(r"ll(ed|ing|er|ers)$"), r"l\1"), (re.compile(r"ogue(s)?$"), r"og\1"),
             (re.compile(r"^mould"), "mold"), (re.compile(r"ence$"), "ense"), (re.compile(r"amme(s)?$"), r"am\1"))
# Sound words common in children's books, which no dictionary lists.
SOUND_WORDS = frozenset({"boing", "vroom", "whoosh", "zoom", "choo", "chug", "splish", "oink", "baa", "moo", "tweet",
                         "neigh", "hiss", "zzz", "brrr", "brr", "yay", "woohoo", "whee", "wheee", "ribbit", "tick",
                         "tock", "tok", "beep", "honk", "toot", "squeak", "plop", "boop", "kaboom", "yippee"})


def uk_spelling(word: str, known) -> str | None:
    """The US form of a UK spelling, if ``word`` is one and the US form is a known word; else None."""
    for pattern, repl in _UK_RULES:
        us = pattern.sub(repl, word)
        if us != word and known(us):
            return us
    us = word
    for pattern, repl in _UK_RULES:
        us = pattern.sub(repl, us)
    return us if us != word and known(us) else None


def check_spelling(data: QualityInput) -> QualityCheck:
    try:
        checker = _spellchecker()
    except Exception as exc:  # noqa: BLE001 - a missing dictionary is NOT_EVALUABLE, never PASS
        return _c("spelling", "Spelling", CheckStatus.NOT_EVALUABLE, f"The spelling dictionary is unavailable ({exc}).",
                  confirmable=True)
    tokens = [w for w in words(plain_text(_prose(data)))]
    if not tokens:
        return _c("spelling", "Spelling", CheckStatus.NOT_EVALUABLE, "No prose to check.", confirmable=True)
    allow = {a.lower() for a in data.spelling_allowlist}
    candidates = []
    for token in tokens:
        if any(ch.isdigit() for ch in token) or any(ch.isupper() for ch in token):
            continue  # numbers and proper nouns / acronyms are skipped
        for part in normalize(token).replace("’", "'").split("-"):
            part = part.strip("'")
            if len(part) > 2 and "'" not in part and part not in allow:
                candidates.append(part)
    unknown = {w for w in checker.unknown(set(candidates)) if w not in SOUND_WORDS}
    uk = {w for w in unknown if uk_spelling(w, lambda x: not checker.unknown([x]))}
    unknown -= uk
    uk_note = ()
    if uk:
        uk_note = (f"UK spellings, accepted: {', '.join(sorted(uk)[:10])}. Fine for UK readers; change them if the "
                   "book is for US readers.",)
    if not unknown:
        return _c("spelling", "Spelling", CheckStatus.PASS,
                  f"No unknown words among {len(tokens):,} (US and UK English; names are skipped).", uk_note)
    counts = Counter(c for c in candidates if c in unknown)
    rate = sum(counts.values()) / len(tokens)
    listed = [f"{w} ({n}x)" + (f" → {checker.correction(w)}?" if checker.correction(w) not in (None, w) else "")
              for w, n in counts.most_common(15)] + list(uk_note)
    status = CheckStatus.FAIL if rate > 0.03 else CheckStatus.WARNING
    return _c("spelling", "Spelling", status,
              f"{len(unknown)} unknown word(s), {rate:.1%} of all words. Add correct terms to your spelling list.",
              listed)


def readability_scores(text: str) -> tuple[float, float] | None:
    sents = sentences(text)
    tokens = words(text)
    if len(tokens) < 30 or not sents:
        return None
    syl = sum(syllables(w) for w in tokens)
    wps, spw = len(tokens) / len(sents), syl / len(tokens)
    ease = 206.835 - 1.015 * wps - 84.6 * spw
    grade = 0.39 * wps + 11.8 * spw - 15.59
    return round(ease, 1), round(grade, 1)


def age_bounds(age_range: str | None) -> tuple[int, int] | None:
    nums = [int(n) for n in re.findall(r"\d+", age_range or "")]
    if not nums:
        return None
    return (min(nums), max(nums))


def max_grade_for(data: QualityInput) -> tuple[float, str]:
    bounds = age_bounds(data.age_range)
    if bounds and bounds[1] <= 18:
        return max(1.0, bounds[1] - 5.0), f"ages {data.age_range}"
    return 12.0, "a general adult reader"


def check_readability(data: QualityInput) -> QualityCheck:
    scores = readability_scores(plain_text(_prose(data)))
    if scores is None:
        return _c("readability", "Readability", CheckStatus.NOT_EVALUABLE, "Too little prose to measure.",
                  confirmable=True)
    ease, grade = scores
    limit, who = max_grade_for(data)
    detail = f"Flesch reading ease {ease}, US grade level {grade}. Suggested maximum for {who}: grade {limit:.0f}."
    if grade > limit + 2:
        return _c("readability", "Readability", CheckStatus.WARNING, detail + " The text may be too hard.")
    return _c("readability", "Readability", CheckStatus.PASS, detail)


def check_completeness(data: QualityInput) -> QualityCheck:
    name = "Chapter completeness"
    if not data.toc_titles:
        return _c("completeness", name, CheckStatus.FAIL, "The book has no table of contents.")
    if data.missing_chapters:
        return _c("completeness", name, CheckStatus.FAIL,
                  f"{len(data.missing_chapters)} of {len(data.toc_titles)} chapters have no text in this version.",
                  data.missing_chapters)
    failing = [t for t, s in data.chapter_validation.items() if s == CheckStatus.FAIL]
    if failing:
        return _c("completeness", name, CheckStatus.FAIL, "Chapters fail their structure checks.", failing)
    short = [f"{c.title}: {len(words(c.content))} of {c.target_words} words" for c in data.chapters
             if c.target_words and len(words(c.content)) < 0.6 * c.target_words]
    warned = [t for t, s in data.chapter_validation.items() if s in (CheckStatus.WARNING, CheckStatus.NOT_EVALUABLE)]
    if short or warned:
        return _c("completeness", name, CheckStatus.WARNING,
                  f"All {len(data.toc_titles)} chapters have text, but some need attention.",
                  short + [f"{t}: structure check warnings" for t in warned])
    return _c("completeness", name, CheckStatus.PASS, f"All {len(data.toc_titles)} chapters are written and pass "
                                                      "their structure checks.")


def check_repetition(data: QualityInput) -> QualityCheck:
    sents = [" ".join(normalize(s).split()) for s in sentences(plain_text(_prose(data)))]
    long_ones = [s for s in sents if len(s.split()) >= 8]
    if not long_ones:
        return _c("repetition", "Repetition", CheckStatus.NOT_EVALUABLE, "Too little prose to measure.",
                  confirmable=True)
    counts = Counter(long_ones)
    repeated = {s: n for s, n in counts.items() if n > 1}
    extra = sum(n - 1 for n in repeated.values())
    if not repeated:
        return _c("repetition", "Repetition", CheckStatus.PASS, f"No sentence is repeated ({len(long_ones)} checked).")
    share = extra / len(long_ones)
    examples = [f"{n}x: {s[:90]}" for s, n in sorted(repeated.items(), key=lambda kv: -kv[1])[:5]]
    return _c("repetition", "Repetition", CheckStatus.WARNING,
              f"{len(repeated)} sentence(s) appear more than once ({share:.0%} of sentences are repeats).", examples)


STORY = "This is a story: what its people say and do is not a claim of fact. Check any real place or event yourself."


def check_accuracy(data: QualityInput) -> QualityCheck:
    return _c("accuracy", "Accuracy", CheckStatus.NOT_EVALUABLE,
              "Facts cannot be verified automatically without trusted sources. Check every fact, figure, date and "
              "name yourself, then confirm it in your review.", confirmable=True)


_CLAIMS = (
    r"\bguarantee[sd]?\b", r"\b(?:scientifically |clinically )?proven\b", r"\bcures?\b", r"\b100\s?%",
    r"\balways works\b", r"\bnever fails\b", r"\bmiracle\b", r"\bdoctors (?:recommend|agree)\b",
    r"\b(?:studies|research|science) (?:shows?|proves?)\b", r"\bexperts agree\b", r"\bget rich\b",
    r"\blose \d+ (?:pounds|lbs|kg)\b", r"\brisk[- ]free\b", r"\bno side effects\b",
)
_CLAIM = re.compile("|".join(_CLAIMS), re.I)
_STAT = re.compile(r"\b\d+(?:\.\d+)?\s?(?:%|percent\b)|\b\d+ (?:out of|in) (?:every )?\d+\b", re.I)
_CITED = re.compile(r"\[\^[^\]]+\]|\(\s*[A-Z][^)]*\d{4}[a-z]?\)|https?://|\[SOURCE NEEDED", re.I)


def check_unsupported_claims(data: QualityInput) -> QualityCheck:
    if data.story:
        return _c("unsupported_claims", "Unsupported claims", CheckStatus.PASS, STORY)
    hits = []
    for chapter in data.chapters:
        for sentence in sentences(chapter.content):
            if _CITED.search(sentence):
                continue
            if m := _CLAIM.search(sentence):
                hits.append(f"{chapter.title}: absolute claim '{m.group(0)}' in '{sentence[:80]}'")
            elif m := _STAT.search(sentence):
                hits.append(f"{chapter.title}: figure '{m.group(0)}' without a source in '{sentence[:80]}'")
    if not hits:
        return _c("unsupported_claims", "Unsupported claims", CheckStatus.PASS,
                  "No absolute claims or unsourced statistics found (rule-based screen).")
    return _c("unsupported_claims", "Unsupported claims", CheckStatus.WARNING,
              f"{len(hits)} statement(s) need a source or softer wording.", hits[:15])


def check_citation_integrity(data: QualityInput) -> QualityCheck:
    inv = citation_inventory(data.chapters)
    name = "Citation integrity"
    problems_fail = [f"Footnote [^{k}] has no definition" for k in inv["missing_defs"]]
    problems_fail += [f"Still marked: {m}" for m, _ in inv["source_needed"]]
    problems_warn = [f"Link not usable: {u[:80]}" for u, _ in inv["bad_links"]]
    problems_warn += [f"Footnote [^{k}] is never used" for k in inv["unused_defs"]]
    if inv["author_year"] and not inv["has_reference_section"]:
        problems_warn.append("Author-year citations but no References section")
    # Author-year (APA, Harvard, institutional) and numeric (Vancouver) citations against the reference list,
    # duplicates, entries missing details, malformed DOIs, and claims that must be verified with no citation
    # nearby. Warnings: the claims check itself blocks unverified claims. (v0.16 replaces the author-year-only
    # matcher, which reported properly cited numbered entries as never cited.)
    covered = (qcitations.MISSING_FOOTNOTE, qcitations.UNUSED_FOOTNOTE, qcitations.SOURCE_NEEDED, qcitations.BAD_LINK)
    for problem in qcitations.problems(data.chapters, clinical=data.clinical, verdicts=data.claim_verdicts):
        if problem.kind in covered:
            continue  # already reported above
        if problem.kind == qcitations.MISSING_ENTRY:
            problems_warn.append(f"{problem.chapter}: {problem.detail}")
            continue
        line = f"{problem.chapter}: {problem.label}: {problem.passage[:90]}"
        if problem.kind in (qcitations.MALFORMED_ENTRY, qcitations.DUPLICATE_ENTRY) and problem.detail:
            line += f" ({problem.detail})"
        problems_warn.append(line)
    total = (len(inv["footnote_refs"]) + len(inv["links"]) + len(inv["author_year"])
             + qcitations.numeric_citation_count(data.chapters))
    if problems_fail:
        return _c("citations", name, CheckStatus.FAIL, "Citations are incomplete.", problems_fail + problems_warn)
    if problems_warn:
        return _c("citations", name, CheckStatus.WARNING, "Some citations need attention.", problems_warn)
    if not total:
        return _c("citations", name, CheckStatus.PASS, "The book cites no sources, and nothing is marked as needing one.")
    return _c("citations", name, CheckStatus.PASS,
              f"{total} citation(s) are structurally complete. The app never opens links; check each source yourself.")


def _is_childrens(data: QualityInput) -> bool:
    bounds = age_bounds(data.age_range)
    return data.book_type in (BookType.CHILDRENS_STORY, BookType.ACTIVITY_BOOK) or bool(bounds and bounds[1] <= 12)


def check_audience(data: QualityInput) -> QualityCheck:
    name = "Audience suitability"
    if not (data.target_reader or "").strip():
        return _c("audience", name, CheckStatus.NOT_EVALUABLE, "No target reader is recorded for this book.")
    if not _is_childrens(data):
        return _c("audience", name, CheckStatus.PASS,
                  f"Written for: {data.target_reader[:120]}. The adult-themes screen applies to children's books.")
    if not age_bounds(data.age_range):
        return _c("audience", name, CheckStatus.WARNING, "A children's book needs an age range in the reader profile.")
    text = normalize(_all_text(data))
    found = [t for t in ADULT_THEMES if re.search(rf"\b{re.escape(t)}\b", text)]
    if found:
        return _c("audience", name, CheckStatus.WARNING,
                  f"Words that may not suit ages {data.age_range}: review them in context.", found)
    return _c("audience", name, CheckStatus.PASS, f"No watched adult themes found for ages {data.age_range}.")


_SPELLING_PAIRS = (("color", "colour"), ("favorite", "favourite"), ("organize", "organise"), ("center", "centre"),
                   ("behavior", "behaviour"), ("gray", "grey"), ("analyze", "analyse"), ("practice", "practise"),
                   ("traveled", "travelled"), ("program", "programme"), ("realize", "realise"), ("mold", "mould"))
_VARIANTS = (("email", "e-mail"), ("online", "on-line"), ("website", "web site"), ("ebook", "e-book"),
             ("wifi", "wi-fi"), ("okay", "ok"), ("healthcare", "health care"))


def _uses(text: str, word: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text) is not None


def _uk_book(text: str) -> bool:
    """More UK spellings than US ones among the watched pairs (practice/practise left out)."""
    pairs = [p for p in _SPELLING_PAIRS if p != ("practice", "practise")]
    return sum(_uses(text, uk) for _, uk in pairs) > sum(_uses(text, us) for us, _ in pairs)


def uk_book(text: str) -> bool:
    """The text uses UK spelling more than US spelling (colour, centre, favourite… against color, center…)."""
    return _uk_book(normalize(text))


def check_consistency(data: QualityInput) -> QualityCheck:
    """Consistency across chapters (Book Factory stage 10)."""
    name = "Consistency across chapters"
    if len(data.chapters) < 2:
        return _c("consistency", name, CheckStatus.NOT_EVALUABLE, "Needs at least two written chapters.",
                  confirmable=True)
    issues = []
    for c in data.chapters:
        first = c.content.strip().splitlines()[0] if c.content.strip() else ""
        heading = first.lstrip("#").strip()
        if not first.startswith("#"):
            issues.append(f"{c.title}: no chapter heading")
        elif normalize_title(heading) and normalize_title(c.title) and \
                title_score(heading, c.title) < 80 and normalize_title(c.title) not in normalize_title(heading):
            issues.append(f"Heading '{heading[:60]}' does not match the contents entry '{c.title}'")
    text = normalize(_all_text(data))
    for pair in _SPELLING_PAIRS + _VARIANTS:
        if pair == ("practice", "practise") and _uk_book(text):
            continue  # UK English: "practice" is the noun and "practise" the verb, so both are right
        used = [p for p in pair if re.search(rf"(?<![\w-]){re.escape(p)}(?![\w-])", text)]
        if len(used) > 1:
            issues.append("Mixed spellings: " + " / ".join(used))
    lengths = [len(words(c.content)) for c in data.chapters]
    median = statistics.median(lengths)
    for c, n in zip(data.chapters, lengths, strict=True):
        if median and n < 0.3 * median:
            issues.append(f"{c.title} is much shorter than the others ({n} words, median {median:.0f})")
    if issues:
        return _c("consistency", name, CheckStatus.WARNING, f"{len(issues)} inconsistency(ies) found.", issues[:15])
    return _c("consistency", name, CheckStatus.PASS,
              f"Headings match the contents, spelling is consistent and chapter lengths are balanced "
              f"({len(data.chapters)} chapters).")


def check_claims_verified(data: QualityInput) -> QualityCheck:
    """Each factual claim needs the owner's verdict; health, medical, research and science claims block approval."""
    name = "Claims verified"
    if data.story:
        return _c("claims_verified", name, CheckStatus.PASS, STORY)
    if not data.chapters:
        return _c("claims_verified", name, CheckStatus.NOT_EVALUABLE, "No chapter text to check.", confirmable=True)
    found = qclaims.merge_manual(qclaims.extract_claims(data.chapters), data.chapters, data.manual_claims)

    def strict(claim: qclaims.Claim) -> bool:
        return qclaims.must_verify(claim, data.clinical)

    def settled(claim: qclaims.Claim) -> bool:
        # A claim that must be verified is settled only by VERIFIED on a checked source: not by a typed source
        # (VERIFIED_TEXT, every verdict from before checked library sources), and not by "not a claim", except for
        # a claim the owner may dismiss with a note (qclaims.dismiss_reason: a word for a person only, or a calculation).
        return qclaims.settled_by(data.claim_verdicts.get(claim.key), claim, data.clinical)

    open_claims = [c for c in found if not settled(c)]

    blocking = [c for c in open_claims if strict(c)]
    other = [c for c in open_claims if not strict(c)]
    evidence = [f"{c.chapter}: [{', '.join(qclaims.KIND_LABELS[k] for k in c.kinds)}] {c.text[:110]}"
                for c in blocking + other][:20]
    if blocking:
        what = "health, medical, research or science claim(s)" + (" or figures (clinical material)"
                                                                   if data.clinical else "")
        return _c("claims_verified", name, CheckStatus.FAIL,
                  f"{len(blocking)} {what} are not verified. Verify each one with a source on the Quality "
                  f"Control page, or reword or remove it. {len(other)} other claim(s) are also open.", evidence)
    if other:
        return _c("claims_verified", name, CheckStatus.WARNING,
                  f"{len(other)} claim(s) have no verdict yet: verify them with a source or mark them as not "
                  "factual claims.", evidence)
    if not found:
        return _c("claims_verified", name, CheckStatus.PASS,
                  "No factual claims found by the rule-based screen. It misses claims worded plainly, so still "
                  "check every fact yourself.")
    teaching = sum(1 for c in found if data.claim_verdicts.get(c.key) == qclaims.TEACHING)
    return _c("claims_verified", name, CheckStatus.PASS,
              f"All {len(found)} claim(s) found have your verdict"
              + (f" ({teaching} recorded by you as teaching material: case studies or exercises)" if teaching else "")
              + ". The app does not check that a claim is true.")


def check_quotations_reviewed(data: QualityInput) -> QualityCheck:
    """Quotations the owner marked as needing rewriting or further review block approval; long, block, attributed
    and possibly external quotations without a decision are warnings. A decision never clears an originality
    finding, and the app never decides that a quotation is cleared."""
    name = "Quotations reviewed"
    if not data.chapters:
        return _c("quotations_reviewed", name, CheckStatus.NOT_EVALUABLE, "No chapter text to check.",
                  confirmable=True)
    found = qquotes.quotations(data.chapters, fiction=data.fiction)
    problems = [q for q in found if data.quote_dispositions.get(q.key) in ("NEEDS_REWRITE", "NEEDS_REVIEW")]
    undecided = [q for q in found if q.needs_decision and q.key not in data.quote_dispositions]

    def line(q: qquotes.Quotation) -> str:
        return f"{q.chapter}: [{q.label}, {q.words} words] {q.passage[:100]}"

    if problems:
        return _c("quotations_reviewed", name, CheckStatus.FAIL,
                  f"{len(problems)} quotation(s) you marked as needing rewriting or further review. Rewrite them or "
                  "record what they are on the Quality Control page.", [line(q) for q in problems + undecided])
    if undecided:
        return _c("quotations_reviewed", name, CheckStatus.WARNING,
                  f"{len(undecided)} quotation(s) have no decision yet: say whether each is your own wording, "
                  "attributed, public domain, licensed or used with permission.", [line(q) for q in undecided])
    if not found:
        return _c("quotations_reviewed", name, CheckStatus.PASS, "No quotations found.")
    return _c("quotations_reviewed", name, CheckStatus.PASS,
              f"{len(found)} quotation(s) found; each that needs one has your decision. The app does not establish "
              "copyright clearance.")


def check_contradictions(data: QualityInput) -> QualityCheck:
    name = "Contradictions between chapters"
    if not data.chapters:
        return _c("contradictions", name, CheckStatus.NOT_EVALUABLE, "No chapter text to check.", confirmable=True)
    found = qclaims.contradictions(data.chapters)
    if found:
        return _c("contradictions", name, CheckStatus.WARNING,
                  f"{len(found)} subject(s) are given different figures. Make them agree, or explain the "
                  "difference in the text.", [c.describe() for c in found[:15]])
    return _c("contradictions", name, CheckStatus.PASS,
              "No subject is given two different figures (rule-based screen; it compares exact wording only).")


def content_checks(data: QualityInput) -> list[QualityCheck]:
    return [check_grammar(data), check_spelling(data), check_readability(data), check_completeness(data),
            check_repetition(data), check_accuracy(data), check_unsupported_claims(data),
            check_citation_integrity(data), check_audience(data), check_consistency(data),
            check_claims_verified(data), check_contradictions(data), check_quotations_reviewed(data)]


# --- formatting (worked out from the Phase 5 production files) -----------------------------

FORMATTING_CHECKS: tuple[tuple[str, str], ...] = (
    ("page_dimensions", "Page dimensions"), ("margins", "Margins"), ("gutter", "Gutter"), ("bleed", "Bleed"),
    ("pagination", "Pagination"), ("font_embedding", "Font embedding"), ("image_resolution", "Image resolution"),
    ("missing_pages", "Missing pages"), ("cover_dimensions", "Cover dimensions"),
    ("epub_structure", "EPUB structural validation"),
)


def formatting_checks(data: QualityInput) -> list[QualityCheck]:
    """The ten formatting checks. Any check the build did not supply stays NOT_EVALUABLE (never PASS)."""
    supplied = {c.key: c for c in (data.formatting or ()) if c.category == QualityCategory.FORMATTING}
    out = []
    for key, name in FORMATTING_CHECKS:
        check = supplied.get(key)
        if check is None:
            detail = PHASE5 if data.formatting is None else "The production build did not report this check."
            check = QualityCheck(QualityCategory.FORMATTING, key, name, CheckStatus.NOT_EVALUABLE, detail)
        out.append(check)
    return out


# --- compliance ----------------------------------------------------------------------------

def check_rights(data: QualityInput) -> QualityCheck:
    name = "Rights ownership"
    d = data.declaration
    if d is None or d.rights_basis == RightsBasis.NOT_CONFIRMED:
        return _p("rights", name, CheckStatus.NOT_EVALUABLE, "Record your rights declaration for this book.")
    if data.originality and data.originality.open_blocking:
        return _p("rights", name, CheckStatus.FAIL,
                  "You declared the rights, but the Originality Guard has unresolved serious findings.")
    if d.rights_basis == RightsBasis.OWN_WITH_LICENSED_MATERIAL:
        return _p("rights", name, CheckStatus.WARNING, "Includes licensed material: keep your licences on file.")
    if d.rights_basis == RightsBasis.PUBLIC_DOMAIN_BASED:
        return _p("rights", name, CheckStatus.WARNING,
                  "Public-domain based: KDP expects such books to be clearly differentiated and labelled.")
    return _p("rights", name, CheckStatus.PASS, "You declared the content as your own original work.")


def check_ai_disclosure(data: QualityInput) -> QualityCheck:
    name = "AI-generated content disclosure"
    ai_used = bool(data.revision_sources & AI_SOURCES)
    d = data.declaration
    used = ", ".join(sorted(data.ai_tools or {s.value.replace("_", " ").lower()
                                              for s in data.revision_sources & AI_SOURCES}))
    if d is None:
        return _p("ai_disclosure", name, CheckStatus.NOT_EVALUABLE,
                  "Record whether AI tools created any text, images or translations."
                  + (f" This app's records show chapter text from: {used}." if ai_used else ""))
    if ai_used and d.ai_text != AIDisclosure.AI_GENERATED:
        return _p("ai_disclosure", name, CheckStatus.FAIL,
                  f"Chapter text in this book was created with an AI tool ({used}), so the text counts as "
                  "AI-generated even after editing. Update the declaration.")
    detail = (f"Text: {d.ai_text.value}, images: {d.ai_images.value}, translation: {d.ai_translation.value}. "
              "Give the same answers in KDP's AI content questions when you publish.")
    return _p("ai_disclosure", name, CheckStatus.PASS, detail)


_PROMO = re.compile(r"\b(best[- ]?sell(?:er|ing)|#\s?1|number one|free|sale|discount|bonus|new release|"
                    r"kindle unlimited|limited time)\b", re.I)


def check_title_metadata(data: QualityInput) -> QualityCheck:
    name = "Metadata: title and subtitle"
    title, subtitle = (data.title or "").strip(), (data.subtitle or "").strip()
    if not title:
        return _p("metadata_title", name, CheckStatus.FAIL, "The book has no title.")
    problems_fail, problems_warn = [], []
    combined = f"{title} {subtitle}".strip()
    if len(title) + len(subtitle) > TITLE_SUBTITLE_MAX_CHARS:
        problems_fail.append(f"Title and subtitle are {len(title) + len(subtitle)} characters "
                             f"(limit used here: {TITLE_SUBTITLE_MAX_CHARS}; check KDP's current limit)")
    if m := _PROMO.search(combined):
        problems_fail.append(f"Promotional wording '{m.group(0)}' is not allowed in a title")
    if re.search(r"<[^>]+>|https?://|www\.", combined):
        problems_fail.append("Markup or a web address in the title")
    for author in data.competitor_authors:
        if author and len(author.split()) >= 2 and author.lower() in combined.lower():
            problems_fail.append(f"Names the competitor author '{author}'")
    for other in data.competitor_titles:
        if title_score(title, other) >= 95:
            problems_fail.append(f"Same as the competitor title '{other}'")
    if subtitle.count(",") >= 3 or subtitle.count("|") or subtitle.count(";") >= 2:
        problems_warn.append("The subtitle looks like a keyword list")
    counts = Counter(w.lower() for w in words(combined) if len(w) > 3)
    if any(n >= 3 for n in counts.values()):
        problems_warn.append("A word is repeated three or more times (keyword stuffing)")
    if title.isupper() and len(title) > 4:
        problems_warn.append("The title is all capitals")
    if problems_fail:
        return _p("metadata_title", name, CheckStatus.FAIL, "The title would break KDP metadata rules.",
                  problems_fail + problems_warn)
    if problems_warn:
        return _p("metadata_title", name, CheckStatus.WARNING, "The title needs a look.", problems_warn)
    return _p("metadata_title", name, CheckStatus.PASS, f"'{combined[:150]}' passes the title rules.")


def _listing_check(key: str, name: str, data: QualityInput, part: str) -> QualityCheck:
    listing = data.listing
    if listing is None:
        return _p(key, name, CheckStatus.NOT_EVALUABLE, PHASE6)
    if listing.stale:
        return _p(key, name, CheckStatus.NOT_EVALUABLE,
                  f"Listing {listing.listing_no} is out of date. Save the listing again.", listing.stale)
    results = getattr(listing, part)
    if not results:
        return _p(key, name, CheckStatus.NOT_EVALUABLE, f"Listing {listing.listing_no} has no {part} checks.")
    status = worst(s for _, s, _ in results)
    problems = [f"{n}: {s.value}. {d}" for n, s, d in results if s != CheckStatus.PASS]
    detail = {CheckStatus.PASS: f"Listing {listing.listing_no} passes every {part} check.",
              CheckStatus.WARNING: f"Listing {listing.listing_no} has {part} points to look at.",
              CheckStatus.FAIL: f"Listing {listing.listing_no} breaks a {part} rule. Fix it in the KDP Listing Builder.",
              CheckStatus.NOT_EVALUABLE: f"Listing {listing.listing_no} has {part} items still to complete."}[status]
    return _p(key, name, status, detail, problems)


def check_listing_metadata(data: QualityInput) -> QualityCheck:
    return _listing_check("metadata_listing", "Metadata: description, keywords and categories", data, "metadata")


_ADS = re.compile(r"\b(buy now|click here|order now|subscribe now|use (?:the )?code|coupon|"
                  r"(?:5|five)[- ]star review)\b", re.I)


def check_content_policy(data: QualityInput) -> QualityCheck:
    name = "KDP content policy screen"
    text = _all_text(data)
    fails, warns = [], []
    for chapter in data.chapters:  # by chapter, so the owner knows where to look
        if found := find_placeholders(chapter.content):
            fails.append(f"Placeholder text in '{chapter.title}': " + ", ".join(found[:3]))
    if found := find_boilerplate(text):
        fails.append("AI assistant remarks: " + ", ".join(found[:3]))
    if STYLE_IMITATION.search(text):
        fails.append("Wording about imitating someone's style")
    total = len(words(plain_text(text)))
    minimum = MIN_WORDS_BY_TYPE.get(data.book_type, 2500) if data.book_type else 2500
    if minimum and total < minimum:
        warns.append(f"Only {total:,} words; books with very little content can disappoint readers "
                     f"(guide used here: {minimum:,} for this type)")
    links = len(re.findall(r"https?://|www\.", text))
    if links and total and links / total > 0.01:
        warns.append(f"{links} links in {total:,} words; KDP restricts link-heavy books")
    if m := _ADS.search(text):
        warns.append(f"Advertising or review-request wording: '{m.group(0)}'")
    detail_note = " Rule-based screen; it is not KDP's own review."
    if fails:
        more = f" (and {len(fails) - 1} more)" if len(fails) > 1 else ""
        return _p("content_policy", name, CheckStatus.FAIL, f"Content that KDP would reject: {fails[0]}{more}."
                  + detail_note, fails + warns)
    if warns:
        return _p("content_policy", name, CheckStatus.WARNING, "Content that may cause problems." + detail_note, warns)
    return _p("content_policy", name, CheckStatus.PASS, "No placeholders, AI remarks, ads or link stuffing." + detail_note)


def check_ip_risk(data: QualityInput) -> QualityCheck:
    name = "Trademark and copyright risk"
    o = data.originality
    if o is None:
        return _p("ip_risk", name, CheckStatus.NOT_EVALUABLE, "Run the Originality Guard on this version first.")
    if o.open_blocking:
        return _p("ip_risk", name, CheckStatus.FAIL,
                  f"Originality report {o.report_id} has {o.open_blocking} unresolved serious finding(s).")
    if o.open_warnings:
        return _p("ip_risk", name, CheckStatus.WARNING,
                  f"Originality report {o.report_id} has {o.open_warnings} open warning(s) to review.")
    if o.status == CheckStatus.NOT_EVALUABLE:
        return _p("ip_risk", name, CheckStatus.WARNING,
                  f"Originality report {o.report_id} could not run every check; see the Originality Guard.")
    return _p("ip_risk", name, CheckStatus.PASS,
              f"Originality report {o.report_id} has no open findings. This is not legal clearance.")


def check_target_audience(data: QualityInput) -> QualityCheck:
    name = "Correct target audience"
    if data.book_type is None:
        return _p("target_audience", name, CheckStatus.NOT_EVALUABLE, "The book type is not set.")
    if not (data.target_reader or "").strip():
        return _p("target_audience", name, CheckStatus.NOT_EVALUABLE, "No target reader is recorded.")
    bounds = age_bounds(data.age_range)
    if data.book_type in FICTION_TYPES and not data.story and not bounds:
        return _p("target_audience", name, CheckStatus.FAIL,
                  "Children's and activity books need an age range so KDP shows them to the right readers.")
    if bounds and bounds[0] > bounds[1]:
        return _p("target_audience", name, CheckStatus.FAIL, f"The age range '{data.age_range}' is not valid.")
    scores = readability_scores(plain_text(_prose(data)))
    if bounds and scores and scores[1] > max(1.0, bounds[1] - 5.0) + 3:
        return _p("target_audience", name, CheckStatus.WARNING,
                  f"The text reads at grade {scores[1]}, which is hard for ages {data.age_range}.")
    who = f"ages {data.age_range}" if bounds else "adult readers"
    return _p("target_audience", name, CheckStatus.PASS, f"Set for {who}: {data.target_reader[:120]}.")


def check_description(data: QualityInput) -> QualityCheck:
    return _listing_check("description", "Accurate book description", data, "description")


def check_picture_pages(data: QualityInput) -> QualityCheck:
    """A written book prints only words: a title that promises pages to color or trace would mislead buyers."""
    name = "Pages to color or trace"
    if found := picture_books.blocking(data.title, data.subtitle):
        where = (f" Make it on the {found.page_title} page instead." if found.page_title else "")
        return _p("picture_pages", name, CheckStatus.FAIL,
                  f"The title says this is {found.what}, but a written book has only words. {found.advice}{where}")
    return _p("picture_pages", name, CheckStatus.PASS, "The title promises no pages to color or trace.")


def compliance_checks(data: QualityInput) -> list[QualityCheck]:
    return [check_rights(data), check_ai_disclosure(data), check_title_metadata(data), check_listing_metadata(data),
            check_content_policy(data), check_picture_pages(data), check_ip_risk(data), check_target_audience(data),
            check_description(data)]


@dataclass(frozen=True)
class QualityResult:
    checks: list[QualityCheck]

    def category(self, category: QualityCategory) -> list[QualityCheck]:
        return [c for c in self.checks if c.category == category]

    def category_status(self, category: QualityCategory) -> CheckStatus:
        return worst(c.status for c in self.category(category))

    @property
    def overall_status(self) -> CheckStatus:
        return worst(c.status for c in self.checks)

    @property
    def blockers(self) -> list[QualityCheck]:
        return [c for c in self.checks if c.blocks_approval]


def run_quality(data: QualityInput) -> QualityResult:
    return QualityResult(content_checks(data) + formatting_checks(data) + compliance_checks(data))
