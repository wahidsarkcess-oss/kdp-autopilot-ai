"""Originality Guard checks (spec section 8).

Combines TF-IDF similarity (scikit-learn), word n-gram (shingle) matching,
fuzzy title matching (RapidFuzz) and an optional local embedding comparison
(Ollama). Every finding carries its source evidence and a confidence level.

Severity rules:
* SERIOUS findings are suspected infringement. They block the publishing
  approval stage until the owner resolves them (changes the text and runs the
  review again, or records a reviewed explanation).
* HIGH and MEDIUM findings are warnings for the owner's review.
* LOW findings are notes.

A clean result is not legal clearance. Human review is mandatory.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field

from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from kdp_autopilot.domain.enums import (
    ORIGINALITY_CHECK_LABELS,
    BookType,
    CheckStatus,
    ComparisonRights,
    Confidence,
    FindingSeverity,
    OriginalityCheck,
)
from kdp_autopilot.factory.guards import normalize_title
from kdp_autopilot.quality.reference_lists import BUILTIN_CHARACTERS, BUILTIN_TRADEMARKS
from kdp_autopilot.quality.text import (
    ChapterText,
    excerpt,
    plain_text,
    prose_paragraphs,
    shingles,
    word_tokens,
    words,
)

ENGINE_VERSION = "4.0"
FICTION_TYPES = {BookType.CHILDRENS_STORY, BookType.ACTIVITY_BOOK}
SEVERITY_ORDER = {FindingSeverity.LOW: 0, FindingSeverity.MEDIUM: 1, FindingSeverity.HIGH: 2,
                  FindingSeverity.SERIOUS: 3}

# Embedder: list of texts -> list of vectors. Supplied by the service when the owner enables it.
Embedder = Callable[[list[str]], list[list[float]]]


@dataclass(frozen=True)
class OriginalitySettings:
    shingle_size: int = 8  # words per n-gram for phrase matching
    phrase_serious_run: int = 30  # one copied run this long from restricted material is serious
    phrase_serious_total: int = 60  # or this many matched words in total
    tfidf_warn: float = 0.50
    tfidf_high: float = 0.80
    chapter_repeat_warn: float = 0.60
    chapter_repeat_run: int = 12  # shared run of words between two chapters worth reporting
    title_warn: float = 85.0
    title_serious: float = 95.0
    long_quote_words: int = 40
    quote_min_words: int = 8
    embedding_warn: float = 0.92
    embedding_max_words: int = 1500


@dataclass(frozen=True)
class ComparisonText:
    """Something the book is compared against: a comparison-library text or another of the owner's books."""

    key: str
    title: str
    kind: str  # "comparison" or "book"
    text: str
    rights: ComparisonRights | None = None  # None for the owner's other books


@dataclass(frozen=True)
class OriginalityInput:
    title: str
    subtitle: str | None
    chapters: Sequence[ChapterText]
    book_type: BookType | None = None
    comparisons: Sequence[ComparisonText] = ()
    other_books: Sequence[ComparisonText] = ()
    competitor_titles: Sequence[str] = ()
    competitor_authors: Sequence[str] = ()
    other_project_titles: Sequence[str] = ()
    watchlist: Sequence[str] = ()
    embedder: Embedder | None = None
    story: bool = False  # v0.37: a novel or stories, whatever broad type the book is stored as

    @property
    def fiction(self) -> bool:
        return self.story or self.book_type in FICTION_TYPES


@dataclass
class Finding:
    check: OriginalityCheck
    severity: FindingSeverity
    confidence: Confidence
    message: str
    location: str | None = None
    evidence: dict = field(default_factory=dict)

    @property
    def blocking(self) -> bool:
        return self.severity == FindingSeverity.SERIOUS


@dataclass(frozen=True)
class CheckOutcome:
    check: OriginalityCheck
    status: CheckStatus
    detail: str
    optional: bool = False

    @property
    def label(self) -> str:
        return ORIGINALITY_CHECK_LABELS[self.check]

    def to_dict(self) -> dict:
        return {"check": self.check.value, "label": self.label, "status": self.status.value,
                "detail": self.detail, "optional": self.optional}


@dataclass
class OriginalityResult:
    checks: list[CheckOutcome]
    findings: list[Finding]

    @property
    def overall_status(self) -> CheckStatus:
        return worst([c.status for c in self.checks if not (c.optional and c.status == CheckStatus.NOT_EVALUABLE)])

    @property
    def blocking_findings(self) -> list[Finding]:
        return [f for f in self.findings if f.blocking]


def worst(statuses: Iterable[CheckStatus]) -> CheckStatus:
    statuses = set(statuses)
    if not statuses:
        return CheckStatus.NOT_EVALUABLE
    for status in (CheckStatus.FAIL, CheckStatus.NOT_EVALUABLE, CheckStatus.WARNING):
        if status in statuses:
            return status
    return CheckStatus.PASS


def status_from_findings(findings: Sequence[Finding]) -> CheckStatus:
    if any(f.severity == FindingSeverity.SERIOUS for f in findings):
        return CheckStatus.FAIL
    if any(f.severity in (FindingSeverity.HIGH, FindingSeverity.MEDIUM) for f in findings):
        return CheckStatus.WARNING
    return CheckStatus.PASS


def _outcome(check: OriginalityCheck, findings: list[Finding], clean: str, *, optional: bool = False) -> CheckOutcome:
    mine = [f for f in findings if f.check == check]
    status = status_from_findings(mine)
    if not mine:
        return CheckOutcome(check, status, clean, optional)
    counts = defaultdict(int)
    for f in mine:
        counts[f.severity] += 1
    parts = [f"{counts[s]} {s.value.lower()}" for s in sorted(counts, key=SEVERITY_ORDER.get, reverse=True)]
    return CheckOutcome(check, status, f"{len(mine)} finding(s): " + ", ".join(parts), optional)


# --- n-gram (shingle) matching ----------------------------------------------------------

def shingle_index(tokens: list[str], size: int) -> set[tuple[str, ...]]:
    return set(shingles(tokens, size))


def matched_runs(tokens: list[str], index: set[tuple[str, ...]], size: int) -> list[tuple[int, int]]:
    """(start, length) of every run of ``tokens`` covered by shingles that also occur in ``index``."""
    if len(tokens) < size or not index:
        return []
    covered = [False] * len(tokens)
    for i, sh in enumerate(shingles(tokens, size)):
        if sh in index:
            for j in range(i, i + size):
                covered[j] = True
    runs, start = [], None
    for i, flag in enumerate(covered + [False]):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            runs.append((start, i - start))
            start = None
    return runs


# --- TF-IDF -----------------------------------------------------------------------------

def tfidf_matrix(texts: list[str]):
    vectorizer = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True, min_df=1)
    return vectorizer.fit_transform(texts)


def _book_tokens(chapters: Sequence[ChapterText]) -> list[tuple[ChapterText, list[str]]]:
    return [(c, word_tokens(plain_text(c.content))) for c in chapters]


def _chapter_label(chapter: ChapterText) -> str:
    return f"Chapter {chapter.position}: {chapter.title}"


# --- individual checks -------------------------------------------------------------------

def check_internal_similarity(data: OriginalityInput, settings: OriginalitySettings) -> tuple[list[Finding], str | None]:
    sources = list(data.comparisons) + list(data.other_books)
    chapters = [c for c in data.chapters if plain_text(c.content).strip()]
    if not sources or not chapters:
        return [], "No other books or comparison texts to compare against yet."
    texts = [plain_text(c.content) for c in chapters] + [plain_text(s.text) for s in sources]
    try:
        matrix = tfidf_matrix(texts)
    except ValueError:
        return [], "The texts have too few meaningful words to compare."
    sims = cosine_similarity(matrix[: len(chapters)], matrix[len(chapters):])
    findings = []
    for ci, chapter in enumerate(chapters):
        for si, source in enumerate(sources):
            score = float(sims[ci, si])
            if score < settings.tfidf_warn:
                continue
            if score >= settings.tfidf_high:
                restricted = source.kind == "comparison" and source.rights in (ComparisonRights.SHORT_EXCERPT,)
                severity = FindingSeverity.SERIOUS if restricted else FindingSeverity.HIGH
                confidence = Confidence.MEDIUM
            else:
                severity, confidence = FindingSeverity.MEDIUM, Confidence.LOW
            what = "another of your books" if source.kind == "book" else "a comparison text"
            findings.append(Finding(
                OriginalityCheck.INTERNAL_SIMILARITY, severity, confidence,
                f"{_chapter_label(chapter)} is {score:.0%} similar in vocabulary to {what}, '{source.title}'.",
                _chapter_label(chapter),
                {"source": source.title, "source_kind": source.kind,
                 "rights": source.rights.value if source.rights else None, "tfidf_cosine": round(score, 3)},
            ))
    return findings, None


def check_chapter_repetition(data: OriginalityInput, settings: OriginalitySettings) -> tuple[list[Finding], str | None]:
    chapters = [(c, t) for c, t in _book_tokens(data.chapters) if t]
    if len(chapters) < 2:
        return [], "Needs at least two written chapters."
    findings: list[Finding] = []
    try:
        matrix = tfidf_matrix([" ".join(t) for _, t in chapters])
        sims = cosine_similarity(matrix)
    except ValueError:
        sims = None
    size = settings.shingle_size
    for i in range(len(chapters)):
        for j in range(i + 1, len(chapters)):
            (a, ta), (b, tb) = chapters[i], chapters[j]
            runs = [r for r in matched_runs(tb, shingle_index(ta, size), size) if r[1] >= settings.chapter_repeat_run]
            score = float(sims[i, j]) if sims is not None else 0.0
            if runs or score >= settings.chapter_repeat_warn:
                longest = max(runs, key=lambda r: r[1]) if runs else None
                repeated = sum(length for _, length in runs)
                msg = f"{_chapter_label(b)} repeats material from {_chapter_label(a)}"
                msg += f" ({repeated} words in repeated passages)" if runs else f" ({score:.0%} similar vocabulary)"
                findings.append(Finding(
                    OriginalityCheck.CHAPTER_REPETITION, FindingSeverity.MEDIUM,
                    Confidence.HIGH if runs else Confidence.LOW, msg + ".", _chapter_label(b),
                    {"other_chapter": _chapter_label(a), "tfidf_cosine": round(score, 3), "repeated_words": repeated,
                     "excerpt": excerpt(tb, longest[0], longest[1]) if longest else None},
                ))
    return findings, None


def _phrase_severity(source: ComparisonText, total: int, longest: int, s: OriginalitySettings) -> FindingSeverity:
    big = longest >= s.phrase_serious_run or total >= s.phrase_serious_total
    if source.kind == "comparison" and source.rights == ComparisonRights.SHORT_EXCERPT:
        return FindingSeverity.SERIOUS if big else FindingSeverity.MEDIUM
    if source.kind == "comparison" and source.rights == ComparisonRights.LICENSED:
        return FindingSeverity.HIGH if big else FindingSeverity.MEDIUM
    if source.kind == "comparison" and source.rights == ComparisonRights.PUBLIC_DOMAIN:
        return FindingSeverity.MEDIUM if big else FindingSeverity.LOW
    # the owner's own earlier writing or another of their books: duplicate-content risk, not infringement
    return FindingSeverity.HIGH if big else FindingSeverity.LOW


_PHRASE_NOTES = {
    ComparisonRights.SHORT_EXCERPT: "Text matches third-party material kept only for comparison.",
    ComparisonRights.LICENSED: "Text matches licensed material; check that your licence covers this use.",
    ComparisonRights.PUBLIC_DOMAIN: "Text matches public-domain material; KDP expects public-domain books to "
                                    "be clearly differentiated and labelled.",
    ComparisonRights.OWN_WORK: "Text repeats your own earlier writing; KDP may reject books that duplicate "
                               "other books.",
}


def check_phrase_matching(data: OriginalityInput, settings: OriginalitySettings) -> tuple[list[Finding], str | None]:
    sources = list(data.comparisons) + list(data.other_books)
    if not sources:
        return [], "No comparison material yet. Add your own earlier writing or public-domain texts to compare."
    size = settings.shingle_size
    indexes = [(s, shingle_index(word_tokens(plain_text(s.text)), size)) for s in sources]
    findings = []
    for chapter, tokens in _book_tokens(data.chapters):
        for source, index in indexes:
            runs = matched_runs(tokens, index, size)
            if not runs:
                continue
            total = sum(length for _, length in runs)
            start, longest = max(runs, key=lambda r: r[1])
            severity = _phrase_severity(source, total, longest, settings)
            note = _PHRASE_NOTES.get(source.rights) if source.rights else _PHRASE_NOTES[ComparisonRights.OWN_WORK]
            findings.append(Finding(
                OriginalityCheck.PHRASE_MATCHING, severity, Confidence.HIGH,
                f"{_chapter_label(chapter)} shares {total} words in {len(runs)} passage(s) with "
                f"'{source.title}' (longest {longest} words). {note}",
                _chapter_label(chapter),
                {"source": source.title, "source_kind": source.kind,
                 "rights": source.rights.value if source.rights else None, "matched_words": total,
                 "passages": len(runs), "longest_run": longest, "shingle_size": size,
                 "excerpt": excerpt(tokens, start, longest)},
            ))
    return findings, None


def title_score(a: str, b: str) -> float:
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return 0.0
    return float(max(fuzz.ratio(na, nb), fuzz.token_sort_ratio(na, nb)))


def check_titles(data: OriginalityInput, settings: OriginalitySettings) -> tuple[list[Finding], str | None]:
    candidates = [data.title] + ([f"{data.title} {data.subtitle}"] if data.subtitle else [])
    pools = [("competitor", t) for t in data.competitor_titles] + [("own_project", t) for t in data.other_project_titles]
    pools += [("comparison", c.title) for c in data.comparisons]
    if not data.title.strip():
        return [], "The book has no title yet."
    if not pools:
        return [], "No competitor or other titles recorded to compare against."
    findings, seen = [], set()
    for kind, other in pools:
        score = max(title_score(c, other) for c in candidates)
        if score < settings.title_warn or (kind, other) in seen:
            continue
        seen.add((kind, other))
        if kind == "competitor":
            severity = FindingSeverity.SERIOUS if score >= settings.title_serious else FindingSeverity.HIGH
            msg = f"The title is {score:.0f}% similar to the competitor title '{other}'. Never reuse a competitor's title."
        elif kind == "own_project":
            severity = FindingSeverity.HIGH
            msg = f"The title is {score:.0f}% similar to your other book '{other}'; readers may confuse them."
        else:
            severity = FindingSeverity.MEDIUM
            msg = f"The title is {score:.0f}% similar to the comparison text '{other}'."
        findings.append(Finding(OriginalityCheck.TITLE_MATCHING, severity,
                                Confidence.HIGH if score >= settings.title_serious else Confidence.MEDIUM,
                                msg, "Title", {"compared_title": other, "compared_kind": kind,
                                               "similarity": round(score, 1)}))
    return findings, None


_FOOTNOTE_REF = re.compile(r"\[\^([^\]]+)\](?!:)")
_FOOTNOTE_DEF = re.compile(r"^\[\^([^\]]+)\]:", re.M)
_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)[^)]*\)|(?<![(\w])(https?://[^\s)>\]]+|www\.[^\s)>\]]+)")
_AUTHOR_YEAR = re.compile(r"\(([A-Z][A-Za-z'’-]+(?: (?:et al\.|and|&) [A-Z][A-Za-z'’-]+)?),? (?:19|20)\d{2}[a-z]?\)")
_SOURCE_NEEDED = re.compile(r"\[SOURCE NEEDED:[^\]]*\]", re.I)
_REFERENCES_HEADING = re.compile(r"^#{1,6}\s*(references|sources|bibliography|notes|further reading|works cited)\b",
                                 re.I | re.M)


def citation_inventory(chapters: Sequence[ChapterText]) -> dict:
    """Counts and problems in the book's citations (structure only: links are never opened)."""
    refs, defs, links, author_year, markers = defaultdict(list), set(), [], [], []
    has_reference_section = False
    for c in chapters:
        label = _chapter_label(c)
        for m in _FOOTNOTE_REF.finditer(c.content):
            refs[m.group(1)].append(label)
        defs.update(m.group(1) for m in _FOOTNOTE_DEF.finditer(c.content))
        links += [(m.group(1) or m.group(2), label) for m in _LINK.finditer(c.content)]
        author_year += [(m.group(0), label) for m in _AUTHOR_YEAR.finditer(c.content)]
        markers += [(m.group(0), label) for m in _SOURCE_NEEDED.finditer(c.content)]
        has_reference_section |= bool(_REFERENCES_HEADING.search(c.content))
    bad_links, insecure = [], []
    for url, label in links:
        lowered = url.lower()
        if lowered.startswith("www."):
            insecure.append((url, label))
        elif lowered.startswith("http://"):
            insecure.append((url, label))
        elif not lowered.startswith("https://") or "localhost" in lowered or re.match(r"https://\d+\.\d+", lowered) \
                or "." not in lowered[8:].split("/")[0]:
            bad_links.append((url, label))
    return {
        "footnote_refs": dict(refs), "footnote_defs": sorted(defs),
        "missing_defs": sorted(set(refs) - defs), "unused_defs": sorted(defs - set(refs)),
        "links": links, "bad_links": bad_links, "insecure_links": insecure,
        "author_year": author_year, "source_needed": markers, "has_reference_section": has_reference_section,
    }


def check_citations(data: OriginalityInput, settings: OriginalitySettings) -> tuple[list[Finding], str | None]:
    inv = citation_inventory(data.chapters)
    findings = []
    for key in inv["missing_defs"]:
        findings.append(Finding(OriginalityCheck.CITATIONS, FindingSeverity.HIGH, Confidence.HIGH,
                                f"Footnote [^{key}] is used but never defined.", ", ".join(inv["footnote_refs"][key][:3]),
                                {"footnote": key}))
    for key in inv["unused_defs"]:
        findings.append(Finding(OriginalityCheck.CITATIONS, FindingSeverity.LOW, Confidence.HIGH,
                                f"Footnote [^{key}] is defined but never used.", None, {"footnote": key}))
    for url, label in inv["bad_links"]:
        findings.append(Finding(OriginalityCheck.CITATIONS, FindingSeverity.MEDIUM, Confidence.HIGH,
                                "A source link is not a public https address and cannot be checked by readers.",
                                label, {"link": url[:200]}))
    for url, label in inv["insecure_links"]:
        findings.append(Finding(OriginalityCheck.CITATIONS, FindingSeverity.LOW, Confidence.HIGH,
                                "A source link does not use https.", label, {"link": url[:200]}))
    for marker, label in inv["source_needed"]:
        findings.append(Finding(OriginalityCheck.CITATIONS, FindingSeverity.HIGH, Confidence.HIGH,
                                "A statement is still marked as needing a source.", label, {"marker": marker[:200]}))
    if inv["author_year"] and not inv["has_reference_section"]:
        sample = inv["author_year"][0]
        findings.append(Finding(OriginalityCheck.CITATIONS, FindingSeverity.MEDIUM, Confidence.MEDIUM,
                                f"{len(inv['author_year'])} author-year citation(s) but no References or Sources "
                                "section.", sample[1], {"example": sample[0]}))
    return findings, None


_QUOTE = re.compile(r"[\"“]([^\"“”]{3,2000})[\"”]")
_ATTRIBUTION = re.compile(r"(—|–|\bsaid\b|\bsays\b|\bwrote\b|\bwrites\b|\baccording to\b|\[\^|\(\s*[A-Z][^)]*\d{4}\)"
                          r"|\bquoted\b|\basked\b|\breplied\b)", re.I)


def check_quotations(data: OriginalityInput, settings: OriginalitySettings) -> tuple[list[Finding], str | None]:
    fiction = data.fiction
    findings = []
    for chapter in data.chapters:
        label = _chapter_label(chapter)
        for para in prose_paragraphs(chapter.content) + [p for p in chapter.content.split("\n\n")
                                                          if p.lstrip().startswith(">")]:
            quotes = [m.group(1) for m in _QUOTE.finditer(para)]
            if para.lstrip().startswith(">"):
                quotes.append(" ".join(line.lstrip("> ") for line in para.splitlines()))
            for quote in quotes:
                n = len(words(quote))
                if n < settings.quote_min_words:
                    continue
                attributed = bool(_ATTRIBUTION.search(para.replace(quote, " ")))
                if n >= settings.long_quote_words and not data.story:  # a long speech in a novel is the author's own
                    findings.append(Finding(
                        OriginalityCheck.QUOTATIONS, FindingSeverity.HIGH, Confidence.MEDIUM,
                        f"A {n}-word quotation needs the rights holder's permission unless it is public domain or "
                        "your own words.", label, {"words": n, "attributed": attributed,
                                                   "excerpt": " ".join(words(quote)[:25]) + " …"}))
                elif not attributed and not fiction:
                    findings.append(Finding(
                        OriginalityCheck.QUOTATIONS, FindingSeverity.MEDIUM, Confidence.LOW,
                        f"A {n}-word quotation has no attribution nearby.", label,
                        {"words": n, "excerpt": " ".join(words(quote)[:25])}))
    return findings, None


def _term_hits(term: str, text: str) -> int:
    return len(re.findall(rf"(?<![\w-]){re.escape(term)}(?![\w-])", text))


def check_trademarks(data: OriginalityInput, settings: OriginalitySettings) -> tuple[list[Finding], str | None]:
    terms = list(dict.fromkeys([*BUILTIN_TRADEMARKS, *(t.strip() for t in data.watchlist if t and t.strip())]))
    title_text = f"{data.title} {data.subtitle or ''}"
    findings = []
    for term in terms:
        if _term_hits(term, title_text):
            findings.append(Finding(OriginalityCheck.TRADEMARK_RISK, FindingSeverity.SERIOUS, Confidence.MEDIUM,
                                    f"The title or subtitle uses '{term}', which may be a trademark.", "Title",
                                    {"term": term}))
        locations = [(_chapter_label(c), n) for c in data.chapters if (n := _term_hits(term, c.content))]
        if locations:
            total = sum(n for _, n in locations)
            findings.append(Finding(OriginalityCheck.TRADEMARK_RISK, FindingSeverity.MEDIUM, Confidence.LOW,
                                    f"'{term}' appears {total} time(s). Refer to trademarks only factually, never to "
                                    "suggest endorsement.", ", ".join(l for l, _ in locations[:3]),
                                    {"term": term, "occurrences": total, "chapters": [l for l, _ in locations]}))
    return findings, None


def check_characters(data: OriginalityInput, settings: OriginalitySettings) -> tuple[list[Finding], str | None]:
    fiction = data.fiction
    title_text = f"{data.title} {data.subtitle or ''}"
    findings = []
    for name in BUILTIN_CHARACTERS:
        in_title = _term_hits(name, title_text)
        locations = [(_chapter_label(c), n) for c in data.chapters if (n := _term_hits(name, c.content))]
        if not in_title and not locations:
            continue
        severity = FindingSeverity.SERIOUS if in_title or fiction else FindingSeverity.HIGH
        where = "the title" if in_title else ", ".join(l for l, _ in locations[:3])
        findings.append(Finding(
            OriginalityCheck.CHARACTER_BRAND_SCREEN, severity, Confidence.MEDIUM,
            f"'{name}' is a protected character or franchise name. Books may not use other people's characters.",
            where, {"name": name, "occurrences": in_title + sum(n for _, n in locations)}))
    for author in dict.fromkeys(a.strip() for a in data.competitor_authors if a):
        if len(author) < 5 or len(author.split()) < 2:
            continue
        hits = [_chapter_label(c) for c in data.chapters if _term_hits(author, c.content)]
        if _term_hits(author, title_text) or hits:
            findings.append(Finding(
                OriginalityCheck.CHARACTER_BRAND_SCREEN, FindingSeverity.HIGH, Confidence.HIGH,
                f"The book names the competitor author '{author}'. Do not imitate or invoke a competitor.",
                ", ".join(hits[:3]) or "Title", {"author": author}))
    return findings, None


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def check_embeddings(data: OriginalityInput, settings: OriginalitySettings) -> tuple[list[Finding], str | None]:
    if data.embedder is None:
        return [], "Optional and not enabled. Turn it on under Originality Guard settings to use a local Ollama model."
    sources = list(data.comparisons) + list(data.other_books)
    chapters = [c for c in data.chapters if c.content.strip()]
    if not sources or not chapters:
        return [], "No other books or comparison texts to compare against yet."

    def clip(text: str) -> str:
        return " ".join(words(plain_text(text))[: settings.embedding_max_words])

    try:
        vectors = data.embedder([clip(c.content) for c in chapters] + [clip(s.text) for s in sources])
    except Exception as exc:  # noqa: BLE001 - any embedder failure becomes NOT_EVALUABLE, never PASS
        return [], f"The local embedding model could not be used: {exc}"
    if len(vectors) != len(chapters) + len(sources):
        return [], "The local embedding model returned the wrong number of results."
    findings = []
    for ci, chapter in enumerate(chapters):
        for si, source in enumerate(sources):
            score = _cosine(vectors[ci], vectors[len(chapters) + si])
            if score >= settings.embedding_warn:
                findings.append(Finding(
                    OriginalityCheck.EMBEDDING_SIMILARITY, FindingSeverity.MEDIUM, Confidence.LOW,
                    f"{_chapter_label(chapter)} is very close in meaning to '{source.title}' ({score:.0%}).",
                    _chapter_label(chapter), {"source": source.title, "embedding_cosine": round(score, 3)}))
    return findings, None


COPYRIGHT_SOURCES = (OriginalityCheck.PHRASE_MATCHING, OriginalityCheck.INTERNAL_SIMILARITY,
                     OriginalityCheck.QUOTATIONS, OriginalityCheck.CHARACTER_BRAND_SCREEN,
                     OriginalityCheck.EMBEDDING_SIMILARITY)


def copyright_review(findings: list[Finding], checks: list[CheckOutcome]) -> CheckOutcome:
    """Summary of everything that suggests copying. It adds no findings of its own."""
    related = [f for f in findings if f.check in COPYRIGHT_SOURCES]
    ran = [c for c in checks if c.check in COPYRIGHT_SOURCES and c.status != CheckStatus.NOT_EVALUABLE]
    if not ran:
        return CheckOutcome(OriginalityCheck.COPYRIGHT_RISK, CheckStatus.NOT_EVALUABLE,
                            "None of the copying checks could run.")
    status = status_from_findings(related)
    serious = sum(f.blocking for f in related)
    warn = sum(f.severity in (FindingSeverity.HIGH, FindingSeverity.MEDIUM) for f in related)
    skipped = [c.label for c in checks if c.check in COPYRIGHT_SOURCES and c.status == CheckStatus.NOT_EVALUABLE
               and not c.optional]
    detail = f"{serious} serious and {warn} other copying risk(s) from {len(ran)} check(s)."
    if skipped:
        detail += " Could not run: " + ", ".join(skipped) + "."
    detail += " This is a risk screen, not legal clearance."
    return CheckOutcome(OriginalityCheck.COPYRIGHT_RISK, status, detail)


RUNNERS: tuple[tuple[OriginalityCheck, Callable, str], ...] = (
    (OriginalityCheck.INTERNAL_SIMILARITY, check_internal_similarity, "No chapter is close to another document."),
    (OriginalityCheck.CHAPTER_REPETITION, check_chapter_repetition, "No chapter repeats another."),
    (OriginalityCheck.PHRASE_MATCHING, check_phrase_matching, "No shared passages found."),
    (OriginalityCheck.TITLE_MATCHING, check_titles, "The title is not close to any recorded title."),
    (OriginalityCheck.CITATIONS, check_citations,
     "Citation structure is sound. The app never opens links: check each source yourself."),
    (OriginalityCheck.QUOTATIONS, check_quotations, "No long or unattributed quotations found."),
    (OriginalityCheck.TRADEMARK_RISK, check_trademarks, "No watched trademark found (the list is not complete)."),
    (OriginalityCheck.CHARACTER_BRAND_SCREEN, check_characters,
     "No watched character, franchise or competitor author found (the list is not complete)."),
    (OriginalityCheck.EMBEDDING_SIMILARITY, check_embeddings, "No chapter is close in meaning to another document."),
)


def run_originality(data: OriginalityInput, settings: OriginalitySettings | None = None) -> OriginalityResult:
    settings = settings or OriginalitySettings()
    findings: list[Finding] = []
    checks: list[CheckOutcome] = []
    if not any(c.content.strip() for c in data.chapters):
        checks = [CheckOutcome(check, CheckStatus.NOT_EVALUABLE, "No chapter text in this version.",
                               optional=check == OriginalityCheck.EMBEDDING_SIMILARITY) for check, _, _ in RUNNERS]
        checks.append(CheckOutcome(OriginalityCheck.COPYRIGHT_RISK, CheckStatus.NOT_EVALUABLE,
                                   "No chapter text in this version."))
        return OriginalityResult(checks, [])
    for check, runner, clean in RUNNERS:
        optional = check == OriginalityCheck.EMBEDDING_SIMILARITY
        found, not_evaluable = runner(data, settings)
        findings.extend(found)
        if not_evaluable:
            checks.append(CheckOutcome(check, CheckStatus.NOT_EVALUABLE, not_evaluable, optional))
        else:
            checks.append(_outcome(check, found, clean, optional=optional))
    checks.insert(len(checks) - 1, copyright_review(findings, checks))
    findings.sort(key=lambda f: (-SEVERITY_ORDER[f.severity], f.check.value))
    return OriginalityResult(checks, findings)


def settings_dict(settings: OriginalitySettings) -> dict:
    return {**asdict(settings), "engine_version": ENGINE_VERSION}
