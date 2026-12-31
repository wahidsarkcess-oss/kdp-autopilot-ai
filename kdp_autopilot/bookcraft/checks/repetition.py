"""Nothing said twice: sentences, passages, chapters that open or close alike, and pet phrases."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, MINOR, BookText, Finding, Outcome, Status, check, outcome
from kdp_autopilot.quality.text import normalize, prose_paragraphs, word_tokens

_ANSWERS = re.compile(r"\banswers?\b", re.I)


def _chapters(book: BookText):
    return [c for c in book.chapters if not _ANSWERS.search(c.title)]


@check("repeated_passages", "No passage appears twice", k.ORIGINALITY, CRITICAL, not_kinds=("childrens",))
def repeated_passages(book: BookText) -> Outcome | None:
    """The same sentence, or nearly the same paragraph, in two places."""
    seen: dict[str, str] = {}
    found, total = [], 0
    for c in _chapters(book):
        for s in w.sentence_list(w.prose(c.content)):
            key = " ".join(normalize(s).split())
            if len(key.split()) < 9:
                continue
            total += 1
            if key in seen:
                found.append(Finding(f"This sentence is also in '{seen[key]}'." if seen[key] != c.title else
                                     "This sentence is in the chapter twice.", c.title, s[:240], "Keep one of them."))
            else:
                seen[key] = c.title
    if total < 5:
        return None
    share = len(found) / total
    status = Status.FAIL if share > 0.05 else Status.WARN if found else Status.PASS
    return Outcome(100 - 700 * share, f"{len(found)} of {total:,} longer sentences are repeats." if found
                   else f"No sentence is repeated ({total:,} checked).", tuple(found), status)


@check("repeated_ideas", "No idea is explained twice", k.ORIGINALITY, MAJOR, families=(
    k.PROSE, k.PRACTICE, k.TEACHING, k.FICTION), not_kinds=("activity", "journal"))
def repeated_ideas(book: BookText) -> Outcome | None:
    """Paragraphs in different places that use nearly the same words (compared by their rarer words)."""
    items = [(c.title, p) for c in _chapters(book) for p in prose_paragraphs(c.content) if w.count(p) >= 30]
    if len(items) < 6:
        return None
    from sklearn.feature_extraction.text import TfidfVectorizer
    matrix = TfidfVectorizer(stop_words="english", ngram_range=(1, 2), sublinear_tf=True).fit_transform(
        [w.plain_text(p) for _, p in items])
    near = (matrix @ matrix.T).tocoo()
    pairs = sorted(((v, i, j) for i, j, v in zip(near.row, near.col, near.data) if i < j and v > 0.42), reverse=True)
    found = [Finding(f"Says much the same as a passage in '{items[i][0]}'.", items[j][0], items[j][1][:240],
                     "Keep the better one, or say what is new here.") for _, i, j in pairs[:20]]
    share = len({j for _, _, j in pairs}) / len(items)
    return Outcome(100 - 300 * share, f"{len(pairs)} pair(s) of passages say much the same." if found
                   else f"No two passages say the same thing ({len(items)} compared).", tuple(found))


@check("openings", "Chapters open in different ways", k.STRUCTURE, MAJOR, not_kinds=(
    "childrens", "reference", "activity"))
def openings(book: BookText) -> Outcome | None:
    firsts = []
    for c in _chapters(book):
        paras = prose_paragraphs(c.content)
        if paras and (s := w.sentence_list(w.plain_text(paras[0]))):
            firsts.append((c.title, s[0]))
    if len(firsts) < 2:
        return None
    found = [Finding("Opens by announcing itself.", t, s[:200], "Start with a problem, a scene or a fact.")
             for t, s in firsts if re.search(r"\b(?:in this (?:chapter|section|unit|book)|this (?:chapter|section|unit) "
                                             r"(?:will|covers|explores|is about)|welcome (?:to|back))\b", s, re.I)]
    groups = defaultdict(list)
    for t, s in firsts:
        groups[" ".join(word_tokens(s)[:3])].append((t, s))
    found += [Finding(f"Opens with the same words as '{g[0][0]}'.", t, s[:200], "Start in a different way.")
              for g in groups.values() for t, s in g[1:]]
    return outcome(found, "Each one opens in its own way.", each=70, per=len(firsts))


@check("closings", "Chapters end without a summary speech", k.STRUCTURE, MINOR, not_kinds=(
    "childrens", "reference", "activity", "journal"))
def closings(book: BookText) -> Outcome | None:
    found, n = [], 0
    for c in _chapters(book):
        paras = prose_paragraphs(c.content)
        if len(paras) < 3:
            continue
        n += 1
        last = w.straight(w.plain_text(paras[-1]))
        if re.search(r"\b(?:in (?:conclusion|summary|short)|to (?:sum up|summari[sz]e|conclude)|all in all|as we(?:'ve| have) "
                     r"seen|remember,? (?:that )?|in the next chapter,? (?:we|you)|you(?:'ve| have) (?:now )?learned|"
                     r"with (?:these|this) (?:tips|tools|knowledge|steps))\b", last, re.I):
            found.append(Finding("Ends by summing up or announcing the next one.", c.title, last[:220],
                                 "Stop after the last useful sentence."))
    return None if not n else outcome(found, "Chapters end on content.", each=70, per=n)


@check("pet_phrases", "No phrase is overused", k.EDITORIAL, MINOR, not_kinds=("childrens", "journal", "reference"))
def pet_phrases(book: BookText) -> Outcome | None:
    total = sum(w.count(c.content) for c in book.chapters)
    if total < 1500:
        return None
    runs, where = Counter(), defaultdict(set)
    known = {" ".join(word_tokens(t.term)) for t in (book.craft.terms if book.craft else [])}
    known.add(" ".join(word_tokens(book.title)))
    for c in _chapters(book):
        tokens = word_tokens(w.prose(c.content))
        for i in range(len(tokens) - 3):
            run = " ".join(tokens[i:i + 4])
            runs[run] += 1
            where[run].add(c.title)
    limit = max(5, total // 2500)
    found = [Finding(f"'{run}' is used {n} times.", sorted(where[run])[0], fix="Vary or cut some of them.")
             for run, n in runs.most_common(60) if n >= limit and len(where[run]) > 1
             and not any(run in t or t in run for t in known if t)
             and any(len(x) > 4 for x in run.split())]
    return outcome(found[:8], "No four words are used together too often.", each=14)
