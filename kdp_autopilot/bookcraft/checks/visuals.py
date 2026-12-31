"""Figures, tables and boxes: they must work, belong where they stand, and never pretend to be data."""

from __future__ import annotations

import re

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, MINOR, BookText, Finding, Outcome, check, outcome
from kdp_autopilot.production import figures as fig


def _figures(book: BookText):
    return [(c, body) for c in book.chapters for body in fig.blocks(c.content)]


@check("figures_work", "Every figure can be drawn", k.VISUAL, CRITICAL)
def figures_work(book: BookText) -> Outcome | None:
    items = _figures(book)
    if not items:
        return None
    found = []
    for c, body in items:
        try:
            fig.read(body)
        except fig.FigureError as exc:
            found.append(Finding(f"A figure can't be drawn: {exc}", c.title, body[:160]))
    return outcome(found, f"All {len(items)} figures can be drawn.", each=60)


@check("figures_honest", "Charts show real or marked numbers", k.VISUAL, MAJOR)
def figures_honest(book: BookText) -> Outcome | None:
    found, seen, n = [], {}, 0
    for c, body in _figures(book):
        try:
            f = fig.read(body)
        except fig.FigureError:
            continue
        n += 1
        words = f"{f.title} {f.caption}"
        if f.type in ("bars", "line", "dots", "scatter") and not re.search(r"\bexample|\bimagin|\bmade[- ]up|\bpractice\b|\(\w[^)]*\d{4}\)|\bsource\b", words, re.I):
            found.append(Finding(f"The chart '{f.title}' does not say where its numbers come from.", c.title,
                                 fix="Name the source in the caption, or call it an example."))
        key = (f.type, tuple(f.items))
        if key in seen:
            found.append(Finding(f"The same figure as in '{seen[key]}'.", c.title, f.title))
        seen[key] = c.title
        if not f.title or not f.caption:
            found.append(Finding("A figure without a title or caption.", c.title, f.title, "Say what to notice."))
    return None if not n else outcome(found, f"The {n} figures are different, titled and honest about their numbers.", each=35)


@check("useful_visuals", "Shown where it helps", k.VISUAL, MINOR, kinds=("textbook", "guide", "business", "nonfiction", "reference", "self_help"))
def useful_visuals(book: BookText) -> Outcome | None:
    n = len([c for c in book.chapters if not re.search(r"\banswers?\b", c.title, re.I)])
    if not n:
        return None
    having = sum(1 for c in book.chapters if not re.search(r"\banswers?\b", c.title, re.I) and ("```figure" in c.content or re.search(r"^\s*\|.*\|\s*$", c.content, re.M)
                 or c.title in book.pictures))
    want = {"textbook": 0.6, "guide": 0.4, "business": 0.4}.get(book.kind.key, 0.15)
    share = having / n
    planned = [book.plan_of(i).visual for i in range(len(book.chapters))]
    found = [] if share >= want else [Finding(f"Only {having} of {n} chapters show anything (a figure, table or picture).",
                                              fix="Add a figure where a process, comparison or number is explained. "
                                              + (f"Planned: {next(p for p in planned if p)}" if any(planned) else ""))]
    return Outcome(100 if share >= want else 45 + 50 * share / want, f"{having} of {n} chapters have a figure, table or picture.", tuple(found))


@check("tables_fit", "Tables fit the page", k.VISUAL, MINOR)
def tables_fit(book: BookText) -> Outcome | None:
    found, n = [], 0
    for c in book.chapters:
        for m in re.finditer(r"(?:^\s*\|.*\|\s*$\n?){2,}", c.content, re.M):
            n += 1
            cols = m.group(0).strip().split("\n")[0].count("|") - 1
            if cols > 5:
                found.append(Finding(f"A table with {cols} columns is hard to read on a book page.", c.title, m.group(0)[:120], "Use five at most."))
    return None if not n else outcome(found, f"The {n} tables fit.", each=40)


@check("boxes", "Boxes are used sparingly", k.VISUAL, MINOR, families=(k.PROSE, k.PRACTICE, k.TEACHING), not_kinds=("activity", "journal"))
def boxes(book: BookText) -> Outcome | None:
    found = [Finding(f"{n} boxes in one chapter.", c.title, fix="Keep the two that matter.")
             for c in book.chapters if (n := len(re.findall(r"^>\s*\*\*[^*\n]{2,30}\*\*", c.content, re.M))) > 4]
    return outcome(found, "No chapter is crowded with boxes.", each=30) if book.chapters else None


