"""Grammar, spelling, worn phrases, filler, rhythm and reading level."""

from __future__ import annotations

import re
import statistics
from collections import Counter

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import MAJOR, MINOR, BookText, Finding, Outcome, check, outcome
from kdp_autopilot.quality import checks as qc


def _total(book: BookText) -> int:
    return sum(w.count(c.content) for c in book.chapters)


@check("grammar", "Grammar and punctuation", k.EDITORIAL, MAJOR)
def grammar(book: BookText) -> Outcome | None:
    total = _total(book)
    if total < 40:
        return None
    found: list[Finding] = []
    for c in book.chapters:
        text = w.straight(w.prose(c.content))
        hits: list[tuple[str, int, int]] = []
        for m in qc._REPEATED_WORD.finditer(text):
            if len(m.group(1)) > 1 and m.group(1).lower() not in ("that", "had", "is", "very", "bye", "no", "so", "ha") \
                    and not (book.kind.fiction and m.group(1).lower() == m.group(1).lower() and
                             book.kind.key == "childrens"):
                hits.append(("a word written twice", m.start(), m.end()))
        for m in qc._A_AN.finditer(text):
            if qc._article_problem(m.group(1), m.group(2)):
                hits.append((f"check '{m.group(0)}' (a or an)", m.start(), m.end()))
        hits += [("a space before punctuation", m.start(), m.end()) for m in qc._SPACE_BEFORE_PUNCT.finditer(text)]
        hits += [("doubled punctuation", m.start(), m.end()) for m in re.finditer(r"[!?]{2,}|(?<!\.)\.\.(?!\.)|,,", text)]
        hits += [("a sentence without a capital", m.start(1), m.end(1))
                 for m in re.finditer(r"[.!?] ([a-z]{2,})", text)
                 if text[m.start() - 1:m.start()] not in "gem."]  # not after "e.g.", "a.m." or a pause (...)
        found += [Finding(f"{what[0].upper()}{what[1:]}.", c.title, w.around(text, a, b)) for what, a, b in hits]
        found += [Finding("Brackets that don't close.", c.title, s[:200]) for s in w.sentence_list(text)
                  if s.count("(") != s.count(")") and ":" not in s]
    rate = w.per_thousand(len(found), total)
    return Outcome(100 - 18 * rate, f"{len(found)} possible slip(s) in {total:,} words." if found
                   else f"No slips found by the rule-based check ({total:,} words).", tuple(found))


@check("spelling", "Spelling", k.EDITORIAL, MAJOR)
def spelling(book: BookText) -> Outcome | None:
    names = {x.lower() for p in (book.craft.characters if book.craft else []) for x in p.name.split()}
    terms = {x.lower() for t in (book.craft.terms if book.craft else []) for x in re.findall(r"[A-Za-z']+", t.term)}
    data = qc.QualityInput(title=book.title, subtitle=book.subtitle, book_type=book.kind.base, chapters=book.chapters,
                           toc_titles=[c.title for c in book.chapters], spelling_allowlist=frozenset(names | terms))
    made = qc.check_spelling(data)
    if made.status.value == "NOT_EVALUABLE":
        return None
    listed = [x for x in made.evidence if not x.startswith("UK spellings")]
    total = _total(book)
    slips = sum(int(m.group(1)) for x in listed if (m := re.search(r"\((\d+)x\)", x)))
    return Outcome(100 - 25 * w.per_thousand(slips, total), made.detail,
                   tuple(Finding(f"Not in the dictionary: {x}.", fix="Correct it, or add it to your spelling list.")
                         for x in listed))


@check("spelling_style", "One kind of English", k.EDITORIAL, MINOR)
def spelling_style(book: BookText) -> Outcome | None:
    text = qc.normalize(book.text)
    us = [a for a, b in qc._SPELLING_PAIRS if a != "practice" and qc._uses(text, a)]
    uk = [b for a, b in qc._SPELLING_PAIRS if a != "practice" and qc._uses(text, b)]
    mixed = []
    if us and uk:
        fewer = us if len(us) <= len(uk) else uk
        mixed = [Finding(f"US and UK spellings are mixed ({', '.join(us[:3])} / {', '.join(uk[:3])}).",
                         fix=f"Change {', '.join(fewer[:4])}.")]
    for pair in qc._VARIANTS:
        if all(qc._uses(text, p) for p in pair):
            mixed.append(Finding(f"Written two ways: {' / '.join(pair)}.", fix="Choose one."))
    return outcome(mixed, "Spelling is of one kind throughout.", each=30)


@check("worn_phrases", "No worn or machine-like phrases", k.CONTENT, MAJOR)
def worn_phrases(book: BookText) -> Outcome | None:
    total = _total(book)
    if total < 100:
        return None
    patterns = [w.WORN_RE] + ([w.WORN_FICTION_RE] if book.kind.fiction else [])
    found = []
    for c in book.chapters:
        text = w.straight(c.content)
        for p in patterns:
            found += [Finding(f"Worn phrase: '{' '.join(m.group(0).split())}'.", c.title, w.around(text, *m.span()),
                              "Say the exact thing, or cut it.") for m in p.finditer(text)]
    rate = w.per_thousand(len(found), total)
    return Outcome(100 - 22 * rate, f"{len(found)} worn phrase(s), {rate:.1f} in every 1,000 words." if found
                   else "None of the watched phrases is used.", tuple(found))


@check("empty_sentences", "Every sentence says something", k.CONTENT, MAJOR, families=(
    k.PROSE, k.PRACTICE, k.TEACHING, k.REFERENCE))
def empty_sentences(book: BookText) -> Outcome | None:
    total = _total(book)
    if total < 200:
        return None
    found = []
    for c in book.chapters:
        text = w.straight(w.prose(c.content))
        found += [Finding("A sentence that would fit any book.", c.title, w.around(text, *m.span()),
                          "Give the exact number, step or example instead.") for m in w.EMPTY_RE.finditer(text)]
    fillers = Counter(x for c in book.chapters for x in re.findall(r"[a-z]+", c.content.lower()) if x in w.FILLERS)
    many = w.per_thousand(sum(fillers.values()), total)
    if many > 9:
        top = ", ".join(f"{x} ({n})" for x, n in fillers.most_common(5))
        found.append(Finding(f"Filler words are used {many:.0f} times in every 1,000 words: {top}.",
                             fix="Cut most of them."))
    score = 100 - 28 * w.per_thousand(len(found), total) - max(0.0, many - 9) * 4
    return Outcome(score, f"{len(found)} weak place(s)." if found else "No empty phrases found.", tuple(found))


@check("rhythm", "Sentences vary", k.READABILITY, MINOR, not_kinds=("childrens", "activity", "journal", "reference"))
def rhythm(book: BookText) -> Outcome | None:
    found, spreads = [], []
    limit = 60 if book.kind.fiction else 42  # a storyteller may run on
    for c in book.chapters:
        text = w.straight(w.prose(c.content))
        lengths = [w.count(s) for s in w.sentence_list(text)]
        if len(lengths) < 12:
            continue
        spread = statistics.pstdev(lengths) / max(statistics.mean(lengths), 1)
        spreads.append(spread)
        if spread < 0.38:
            found.append(Finding("Nearly all sentences have the same length.", c.title,
                                 fix="Mix short sentences with longer ones."))
        long = [s for s in w.sentence_list(text) if w.count(s) > limit]
        found += [Finding(f"A sentence of {w.count(s)} words.", c.title, s[:240], "Cut it in two.") for s in long[:3]]
        starts = Counter(s.split()[0].lower().strip('"') for s in w.sentence_list(text) if s.split())
        word, n = starts.most_common(1)[0]
        if n / len(lengths) > (0.34 if book.kind.fiction else 0.28) and n >= 8:
            found.append(Finding(f"{n} of {len(lengths)} sentences start with '{word}'.", c.title,
                                 fix="Start some of them another way."))
        dashes = len(re.findall(r"\s[–—]\s|\w[—]\w", c.content))
        if w.per_thousand(dashes, sum(lengths)) > 9:
            found.append(Finding(f"{dashes} dashes in this chapter.", c.title, fix="Use full stops and commas."))
        turns = re.findall(r"\b(?:isn't|is not|wasn't|not) (?:just |only |about )?[^.;,]{2,50}[,.;] (?:it's|it is|but|it was) ",
                           text, re.I)
        if len(turns) >= 4:
            found.append(Finding(f"The turn 'not this, but that' is used {len(turns)} times.", c.title,
                                 fix="Say what it is, once."))
    if not spreads and not found:
        return None
    return outcome(found, "Sentence lengths and openings vary.", each=22, per=max(1, len(book.chapters)) ** 0.8)


@check("reading_level", "Right reading level", k.READABILITY, MAJOR)
def reading_level(book: BookText) -> Outcome | None:
    scores = qc.readability_scores(w.prose(book.text))
    if scores is None:
        return None
    ease, grade = scores[0], max(0.0, scores[1])
    low, high = book.kind.grade
    bounds = qc.age_bounds(book.age_range)
    who = book.kind.label.lower()
    if bounds and bounds[1] <= 18:
        high, low, who = max(1.5, bounds[1] - 5.0), 0, f"ages {book.age_range}"
    deep = book.craft is not None and "Deeper" in book.craft.style
    high += 2 if deep else 0
    off = max(0.0, grade - high)
    under = max(0.0, low - grade) if not book.kind.fiction and not bounds else 0.0
    score = 100 - 16 * off - 3 * under
    found = []
    if off > 0.5:
        found.append(Finding(f"The text reads at US school grade {grade:.0f}; about grade {high:.0f} or lower suits "
                             f"{who}.", fix="Use shorter sentences and everyday words."))
        hard = sorted(((qc.readability_scores(w.prose(c.content)) or (0, 0))[1], c.title) for c in book.chapters)
        found += [Finding(f"Grade {g:.0f}: the hardest chapters.", t) for g, t in hard[-3:] if g > high]
    return Outcome(score, f"US school grade {grade:.0f}, reading ease {ease:.0f} (suited to {who}: up to grade "
                          f"{high:.0f}).", tuple(found))
