"""Children's books: words for the age, a safe story, a rhythm to read aloud, and a picture for every page."""

from __future__ import annotations

import re
from collections import Counter

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, MINOR, BookText, Finding, Outcome, check, outcome
from kdp_autopilot.quality.checks import age_bounds
from kdp_autopilot.quality.text import syllables, word_tokens

_KIDS = ("childrens", "activity")
_BANDS = ((5, 45, 9), (7, 90, 12), (9, 180, 15), (13, 400, 18))  # (up to age, words on a page, words in a sentence)


def band(book: BookText) -> tuple[int, int, str]:
    bounds = age_bounds(book.age_range)
    top = bounds[1] if bounds else 7
    for age, page, sentence in _BANDS:
        if top <= age:
            return page, sentence, book.age_range or "4 to 7"
    return 600, 22, book.age_range or ""


def _is_young(book: BookText) -> bool:
    bounds = age_bounds(book.age_range)
    return book.kind.key == "childrens" or bool(bounds and bounds[1] <= 12)


@check("age_given", "The age is known", k.AUDIENCE, MAJOR, kinds=_KIDS)
def age_given(book: BookText) -> Outcome | None:
    if age_bounds(book.age_range):
        return Outcome(100, f"For ages {book.age_range}.")
    return Outcome(30, "No age range is set.", (Finding("Say for which ages the book is.", fix="Plan it with an age range."),))


@check("page_words", "Few enough words on a page", k.AUDIENCE, MAJOR, kinds=("childrens",))
def page_words(book: BookText) -> Outcome | None:
    if not book.chapters:
        return None
    page, sentence, ages = band(book)
    found = []
    for c in book.chapters:
        text = w.prose(c.content)
        n = w.count(text)
        if n > page * 1.25:
            found.append(Finding(f"{n} words; about {page} is enough for ages {ages}.", c.title, fix="Cut, or spread over two pages."))
        if n < 4:
            found.append(Finding("Hardly any words on this page.", c.title))
        long = [s for s in w.sentence_list(text) if w.count(s) > sentence + 4]
        found += [Finding(f"A sentence of {w.count(s)} words.", c.title, s[:200], "Cut it in two.") for s in long[:2]]
    return outcome(found, f"Every page suits ages {ages}.", each=70, per=max(1, len(book.chapters) / 2))


@check("word_choice", "Words a child knows", k.AUDIENCE, MAJOR, kinds=("childrens",))
def word_choice(book: BookText) -> Outcome | None:
    tokens = [t for t in word_tokens(w.prose(book.text)) if len(t) > 2]
    if len(tokens) < 40:
        return None
    names = {x.lower() for p in (book.craft.characters if book.craft else []) for x in p.name.split()}
    _, sentence, ages = band(book)
    long = Counter(t for t in tokens if syllables(t) >= (3 if sentence <= 9 else 4) and t not in names)
    share = sum(long.values()) / len(tokens)
    allowed = 0.035 if sentence <= 12 else 0.05
    found = [Finding(f"Hard for ages {ages}: {', '.join(x for x, _ in long.most_common(8))}.",
                     fix="Keep one or two that the story explains.")] if share > allowed else []
    return Outcome(100 - max(0, share - allowed) * 1200, f"{share:.1%} of the words are long ones.", tuple(found))


@check("safe_for_children", "Kind and safe", k.AUDIENCE, CRITICAL, kinds=_KIDS + ("journal", "workbook", "textbook"))
def safe_for_children(book: BookText) -> Outcome | None:
    if not _is_young(book):
        return None
    found = []
    for c in book.chapters:
        for word in w.UNSAFE_FOR_CHILDREN:
            for m in re.finditer(rf"\b{re.escape(word)}\b", c.content, re.I):
                found.append(Finding(f"'{m.group(0)}' in a book for ages {book.age_range or 'under 12'}.", c.title, w.around(c.content, *m.span())))
        for m in re.finditer(r"\b(?:climb(?:ed|s)? (?:into|out of) (?:the |a )?(?:window|oven|fridge)|play(?:ed|s|ing)? with (?:matches|fire|the stove)|"
                             r"(?:followed|went with|got into .{0,15}car with) (?:a |the )?stranger|don'?t tell (?:mom|mum|dad|your parents|anyone)|"
                             r"(?:drank|ate|swallowed) (?:the |some )?(?:medicine|pills))\b", c.content, re.I):
            found.append(Finding("Something a child could copy and get hurt.", c.title, w.around(c.content, *m.span()), "Change what happens."))
    return outcome(found, "No unsafe words or copyable dangers found.", each=45)


@check("read_aloud", "Good to read aloud", k.CONTENT, MINOR, kinds=("childrens",))
def read_aloud(book: BookText) -> Outcome | None:
    if len(book.chapters) < 5:
        return None
    runs: Counter = Counter()
    for c in book.chapters:
        tokens = word_tokens(w.prose(c.content))
        runs.update({" ".join(tokens[i:i + 3]) for i in range(len(tokens) - 2)})
    refrain = [r for r, n in runs.items() if n >= 3 and any(len(x) > 3 for x in r.split())]
    talk = sum('"' in w.straight(c.content) for c in book.chapters)
    found = []
    if not refrain:
        found.append(Finding("No line comes back for a child to join in with.", fix="Repeat one short line on three or four pages."))
    if talk < len(book.chapters) / 5:
        found.append(Finding("Hardly anyone speaks.", fix="Let the characters talk."))
    last = w.straight(w.prose(book.chapters[-1].content))
    if re.search(r"\b(?:learned (?:that|a lesson)|the moral|always remember|and that is why (?:we|you) should|it'?s important to)\b", last, re.I):
        found.append(Finding("The last page explains the lesson.", book.chapters[-1].title, last[:200], "Let the story show it."))
    return outcome(found, "It has a line that comes back, and people who talk.", each=30)


@check("pictures_planned", "Every page knows its picture", k.VISUAL, MAJOR, kinds=("childrens",))
def pictures_planned(book: BookText) -> Outcome | None:
    if not book.chapters or book.craft is None:
        return None
    found, seen = [], {}
    for i, c in enumerate(book.chapters):
        text = book.plan_of(i).picture
        if not text:
            found.append(Finding("No picture is described.", c.title))
            continue
        key = " ".join(word_tokens(text))
        if key in seen:
            found.append(Finding(f"The same picture as '{seen[key]}'.", c.title, text[:160]))
        seen[key] = c.title
    return outcome(found, "Each page has its own picture described.", each=80, per=max(1, len(book.chapters) / 2))


@check("pictures_there", "Every page has its picture", k.VISUAL, CRITICAL, kinds=("childrens",))
def pictures_there(book: BookText) -> Outcome | None:
    """A picture book without pictures can't be sold as one."""
    if not book.chapters:
        return None
    missing = [c.title for c in book.chapters if c.title not in book.pictures]
    seen: dict[str, str] = {}
    found = [Finding("No picture yet.", t, fix="Ask Claude to draw it, or add your own.") for t in missing]
    for c in book.chapters:
        if c.title in book.pictures:
            _, _, sha = book.pictures[c.title]
            if sha in seen:
                found.append(Finding(f"The same picture is used for '{seen[sha]}'.", c.title))
            seen[sha] = c.title
    n = len(book.chapters)
    return Outcome(100 * (n - len(found)) / n * (0.55 if missing else 1.0), f"{n - len(missing)} of {n} pages have a picture.", tuple(found))
