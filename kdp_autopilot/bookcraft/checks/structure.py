"""Completeness, coverage of the plan, balance, depth, and clear parts."""

from __future__ import annotations

import re
import statistics

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, MINOR, BookText, Finding, Outcome, Status, check, outcome
from kdp_autopilot.quality.text import prose_paragraphs, word_tokens

_ANSWERS = re.compile(r"\banswers?\b|\bsolutions?\b", re.I)
_STOP = frozenset("the a an and or of for to in on with your you how what why when is are be it its this that from by as "
                  "at into about chapter book reader they them their will can each every not than then have has some "
                  "more most make makes using used use one two three which who whom these those there here also such "
                  "explain describe show list name include example examples point points step steps".split())


def stem(word: str) -> str:
    for end in ("ingly", "ation", "ing", "ies", "ed", "es", "ly", "s"):
        if word.endswith(end) and len(word) - len(end) >= 4:
            return word[:-len(end)]
    return word


def key_stems(text: str) -> set[str]:
    return {stem(t) for t in word_tokens(text) if len(t) > 3 and t not in _STOP}


@check("all_written", "Every chapter is written", k.COMPLETENESS, CRITICAL)
def all_written(book: BookText) -> Outcome | None:
    total = len(book.chapters) + len(book.missing)
    if not total:
        return Outcome(0, "The book has no text yet.")
    found = [Finding(f"'{t}' has no text yet.", t) for t in book.missing]
    return Outcome(100 * len(book.chapters) / total if not found else min(55, 100 * len(book.chapters) / total),
                   f"{len(book.chapters)} of {total} are written.", tuple(found))


_END_OK = re.compile(r"[.!?…\"'”’)\]*_:|`]\s*$")


@check("whole_chapters", "No chapter stops halfway", k.COMPLETENESS, CRITICAL)
def whole_chapters(book: BookText) -> Outcome | None:
    if not book.chapters:
        return None
    found = []
    for c in book.chapters:
        body = c.content.rstrip()
        last = body.split("\n")[-1].strip()
        listed = re.match(r"^(?:[-*+]|\d+[.)])\s", last) or last.startswith(("|", "#", "["))
        if last.startswith("#"):
            found.append(Finding("The last line is a heading with nothing under it.", c.title, last))
        elif not listed and not _END_OK.search(body) and book.kind.key != "childrens":
            found.append(Finding("The last sentence is not finished.", c.title, last[-200:],
                                 "Ask for the rest of the chapter."))
        if body.count("```") % 2:
            found.append(Finding("A figure or code block is not closed.", c.title))
    return outcome(found, "Every chapter ends properly.", each=60)


@check("length", "Long enough to be worth its price", k.COMPLETENESS, MAJOR)
def length(book: BookText) -> Outcome | None:
    if not book.chapters:
        return None
    total = sum(w.count(c.content) for c in book.chapters)
    need = book.kind.min_words
    found = [Finding(f"{w.count(c.content):,} of about {c.target_words:,} planned words.", c.title,
                     fix="Ask for it again, or add what is missing.")
             for c in book.chapters if c.target_words and w.count(c.content) < 0.6 * c.target_words
             and not _ANSWERS.search(c.title)]
    if total < need:
        found.insert(0, Finding(f"The whole book has {total:,} words; {need:,} is a sensible least for this kind."))
    score = min(100.0, 100.0 * total / need) if total < need else 100.0
    return Outcome(score - 45 * max(0, len(found) - (total < need)) / len(book.chapters),
                   f"{total:,} words in {len(book.chapters)} {book.kind.chapters_word}.", tuple(found))


@check("covers_plan", "Each chapter does what was planned", k.COMPLETENESS, MAJOR, not_kinds=("childrens",))
def covers_plan(book: BookText) -> Outcome | None:
    found, total = [], 0
    for c in book.chapters:
        have = key_stems(c.content)
        for point in book.points.get(c.title, []):
            need = key_stems(point)
            if len(need) < 2:
                continue
            total += 1
            if len(need & have) / len(need) < (0.34 if book.kind.fiction else 0.5):
                found.append(Finding(f"Planned but hard to find: {point[:160]}", c.title,
                                     fix="Add it, or change the plan if you left it out on purpose."))
    if not total:
        return None
    return Outcome(100 - 130 * len(found) / total, f"{total - len(found)} of {total} planned points are covered.",
                   tuple(found))


@check("balance", "Chapters are balanced", k.STRUCTURE, MINOR, not_kinds=("childrens",))
def balance(book: BookText) -> Outcome | None:
    lengths = [(w.count(c.content), c.title) for c in book.chapters if not _ANSWERS.search(c.title)]
    if len(lengths) < 3:
        return None
    middle = statistics.median(n for n, _ in lengths)
    found = [Finding(f"{n:,} words, while most have about {middle:,.0f}.", t) for n, t in lengths
             if n < 0.4 * middle or n > 2.5 * middle]
    return outcome(found, "Chapters are of similar length.", each=60, per=len(lengths) / 2)


@check("headings", "Clear parts", k.STRUCTURE, MINOR, families=(k.PROSE, k.PRACTICE, k.TEACHING, k.REFERENCE),
       not_kinds=("journal", "activity"))
def headings(book: BookText) -> Outcome | None:
    found = []
    for c in book.chapters:
        ps = w.parts(c.content)
        inner = [p for p in ps if p.level >= 2]
        n = w.count(c.content)
        if n > 900 and not inner:
            found.append(Finding(f"{n:,} words without one heading.", c.title, fix="Add two to five headings."))
        found += [Finding(f"Nothing stands under the heading '{p.heading}'.", c.title) for i, p in enumerate(ps)
                  if p.level >= 2 and not p.body and (i + 1 == len(ps) or ps[i + 1].level <= p.level)]
        names = [p.heading.lower() for p in inner if p.level == 2]
        found += [Finding(f"Two parts are called '{x}'.", c.title) for x in sorted({x for x in names if names.count(x) > 1})]
        found += [Finding("A very long paragraph (over 220 words).", c.title, p[:160], "Cut it in two or three.")
                  for p in prose_paragraphs(c.content) if w.count(p) > 220]
        if any(p.level == 1 for p in ps[1:]):
            found.append(Finding("A second chapter heading stands inside this chapter.", c.title))
    return outcome(found, "Every chapter has clear parts.", each=40, per=max(1, len(book.chapters)))


_DETAIL = re.compile(r"\d|\bfor (?:example|instance)\b|\bsuch as\b|\bsay you\b|\bimagine\b|\bsuppose\b|[\"“]|\bbecause\b|"
                     r"\bif\b|\binstead of\b|\buntil\b|\bcompared (?:to|with)\b", re.I)


@check("depth", "Goes into detail", k.CONTENT, MAJOR, families=(k.PROSE, k.PRACTICE, k.TEACHING), not_kinds=(
    "activity", "journal"))
def depth(book: BookText) -> Outcome | None:
    """How many paragraphs give a figure, an example, a reason or a condition instead of a general statement."""
    found, good, total = [], 0, 0
    for c in book.chapters:
        if _ANSWERS.search(c.title):
            continue
        paras = [p for p in prose_paragraphs(c.content) if w.count(p) >= 25]
        shown = 0  # a set of steps or a table is detail too, and in a practical book most of it
        if book.kind.family in (k.PRACTICE, k.TEACHING):
            shown = len(re.findall(r"^\s{0,3}1[.)]\s", c.content, re.M)) + len(re.findall(r"^\|?\s*:?-{3,}", c.content, re.M))
        total += len(paras) + 2 * shown
        good += 2 * shown
        flat = [p for p in paras if len(_DETAIL.findall(p)) == 0]
        good += len(paras) - len(flat)
        if len(paras) >= 4 and len(flat) / (len(paras) + 2 * shown) > 0.5:
            found.append(Finding(f"{len(flat)} of {len(paras)} paragraphs give no example, figure, reason or condition.",
                                 c.title, w.plain_text(flat[0])[:240], "Show it: a case, a number, a because."))
    if total < 4:
        return None
    share = good / total
    return Outcome(min(100, 25 + 95 * share), f"{share:.0%} of the paragraphs give an example, figure, reason or "
                                               "condition.", tuple(found))


@check("placeholders", "Nothing is left to fill in", k.COMPLETENESS, CRITICAL)
def placeholders(book: BookText) -> Outcome | None:
    from kdp_autopilot.factory.guards import STYLE_IMITATION, find_boilerplate, find_placeholders
    found = []
    for c in book.chapters:
        found += [Finding(f"Left to fill in: {x}", c.title, x) for x in find_placeholders(c.content)]
        found += [Finding(f"A remark of the AI, not of the book: {x}", c.title, x) for x in find_boilerplate(c.content)]
        found += [Finding("App notes were left in the text.", c.title) for _ in range("APP NOTES>>>" in c.content)]
        if m := STYLE_IMITATION.search(c.content):
            found.append(Finding("Speaks of imitating someone's style.", c.title, w.around(c.content, *m.span())))
    return outcome(found, "Nothing is left to fill in.", each=60) if book.chapters else None


@check("terms", "One word for one thing", k.STRUCTURE, MINOR, families=(k.PROSE, k.PRACTICE, k.TEACHING, k.REFERENCE))
def terms(book: BookText) -> Outcome | None:
    planned = book.craft.terms if book.craft else []
    if not planned:
        return None
    text = w.straight(book.text)
    low = text.lower()
    found = []
    for t in planned:
        name = w.straight(t.term).strip()
        if len(name) < 3:
            continue
        if name.lower() not in low and stem(name.lower()) not in low:
            found.append(Finding(f"'{name}' was planned as a fixed term, but the book never uses it."))
            continue
        loose = re.sub(r"[\s-]+", r"[\\s-]?", re.escape(name.lower()).replace(r"\ ", " ").replace(r"\-", "-"))
        forms = {" ".join(m.group(0).split()) for m in re.finditer(rf"\b{loose}\b", low)}
        if len(forms) > 1:
            found.append(Finding(f"Written in different ways: {', '.join(sorted(forms))}.", fix=f"Always write '{name}'."))
    return outcome(found, f"The {len(planned)} fixed terms are used and written one way.", each=60, per=max(1, len(planned) / 2))
