"""KDP listing words for tracing books: the rights checklist, the notes, the first description, keywords, categories and
the "matches the book" check. ``listing/coloring.py`` runs the same draft and checks for every book the app makes
itself. Pure functions of the book's facts; nothing here contacts Amazon or KDP or is based on sales figures.
"""

from __future__ import annotations

import html
import re

from kdp_autopilot.makers.tracing import plans

RIGHTS = (
    ("hold_rights", "I hold the publishing rights to this book. Its lines, letters and pictures were drawn by this app's own "
                    "drawing code, and I added no one else's pictures or text."),
    ("cover_rights", "The cover uses only the app's own pictures and lettering, its built-in font and words I wrote."),
)
AI_NOTE = ("KDP asks whether the text, images or translations were made with AI tools. The short texts in a tracing book (what to "
           "say, the tips and the steps of each letter) were written with an AI assistant (Claude). The letters and pictures are "
           "not from an AI picture tool: the app draws them from shapes in its own code, and that code was written with the same "
           "AI assistant. KDP calls content made by an AI tool AI-generated, even after you edit it. You choose the answers; "
           "read KDP's own explanation on its website before you answer there.")
AI_START = ("The AI answers start at 'AI-generated' for the text and for the images, which is the careful answer, because an AI "
            "assistant wrote the texts and the drawing code. Read the note next to the question and change them if you see it "
            "differently.")
LOW_CONTENT_NOTE = ("KDP's help doesn't name tracing workbooks. It calls books with the same page over and over low-content, and "
                    "says activity books and children's books are generally not. Every page of this book is different, so the app "
                    "treats it as not low-content, which also keeps KDP's free ISBN available. Read KDP's current help page and "
                    "answer the question yourself.")

UNITS = {
    "letters": (plans.CAPITALS, plans.SMALL), "words": (plans.WORD_PAGES,), "shapes": (plans.SHAPES,),
}
_SAY = {
    plans.LINES: "12 pages of lines: down, across, slanting and crossing",
    plans.CURVES: "12 pages of curves, waves, zigzags, loops and winding paths",
    plans.SHAPES: "8 pages of shapes, from circles to stars and hearts",
    plans.CAPITALS: "Every capital letter A to Z on its own page",
    plans.SMALL: "Every small letter a to z on its own page",
    plans.NUMBERS: "Numbers 0 to 10, each with pictures to count",
    plans.TEENS: "Numbers 11 to 20 with boxes of ten to count and color",
    plans.MATCHING: "Matching big and small letters",
    plans.WORDS: "First words to trace and copy: cat, dog, sun and hat",
    plans.WORD_PAGES: "36 first words, each with a picture, rows to write and a word hunt",
    plans.WRITING: "A first page to draw and write alone",
}
_MENTIONS = (
    (r"numbers?|counting", (plans.NUMBERS, plans.TEENS), "numbers"),
    (r"alphabet|letters?|abc", (plans.CAPITALS, plans.SMALL, plans.MATCHING), "letters"),
    (r"shapes?", (plans.SHAPES,), "shapes"),
    (r"words?", (plans.WORDS, plans.WORD_PAGES), "words"),
    (r"cursive|joined[- ]up", (), "cursive writing"),
    (r"dot[- ]to[- ]dots?|connect[- ]the[- ]dots", (), "dot-to-dot pictures"),
    (r"mazes?", (), "mazes"),
    (r"stickers?", (), "stickers"),
)
PROMISES = re.compile(r"\b(guarantee[ds]?|guaranteed|proven|scientifically|clinically|doctor[- ]approved|"
                      r"(?:teacher|therapist|school)s?[- ](?:approved|recommended)|cures?|treats?|best[- ]?sell(?:er|ing))\b", re.I)
_AGES = re.compile(r"\bages?\s+(\d{1,2})\s*(?:-|to|\u2013)\s*(\d{1,2})\b", re.I)
_PAGES = re.compile(r"\b(\d{1,4})\s+((?:[a-z-]+\s+){0,3}?)pages?\b", re.I)


def preset(facts) -> plans.Preset:
    return plans.get_preset(facts.ready_made)


def _parts(facts) -> tuple[str, ...]:
    return plans.ordered(tuple(k for k, n in facts.type_counts if n))


def description(facts) -> str:
    low, high = preset(facts).ages
    parts = _parts(facts)
    items = [_SAY[p] for p in parts]
    items += ["A numbered start dot and arrows, so your child sees where to start and which way to go",
              "Dots that fade from row to row, then space to write alone" if any(
                  p in parts for p in (plans.CAPITALS, plans.SMALL, plans.NUMBERS, plans.TEENS, plans.WORD_PAGES)) else
              "Steps that get a little harder from page to page",
              "Big, friendly pictures to color", "A star path to fill in and a certificate for the end",
              f"{facts.page_count} pages, {facts.trim_key.replace('x', ' x ')} inches, black and white on white paper"
              if facts.page_count else f"{facts.trim_key.replace('x', ' x ')} inch pages, black and white on white paper"]
    lis = "".join(f"<li>{html.escape(i)}</li>" for i in items)
    lead = f"Learning to write starts with one small line. A tracing workbook for ages {low} to {high}, from {facts.author}."
    body = ("Each page has one clear thing to do, one line to read aloud and a short tip for the grown-up beside them. Five to "
            "ten minutes a day is plenty.")
    return f"<p>{html.escape(lead)}</p><p>{html.escape(body)}</p><p><b>Inside this workbook:</b></p><ul>{lis}</ul>"


def keywords(facts) -> list[str]:
    return list(preset(facts).keywords)


def categories(facts) -> list[str]:
    return list(preset(facts).categories)


def vocabulary(facts) -> str:
    ready = preset(facts)
    low, high = ready.ages
    words = ["tracing", "trace", "tracing book", "workbook", "activity book", "handwriting", "handwriting practice", "writing",
             "write", "learn to write", "practice", "pencil control", "fine motor skills", "pre writing", "prewriting",
             "preschool", "preschoolers", "pre k", "kindergarten", "kindergarten readiness", "toddlers", "kids", "children",
             "homeschool", "school", "beginner", "first", "easy", "coloring", "color", "pictures", "gift", "paperback", "large",
             "pages", "boys", "girls", f"ages {low}-{high}", ready.title, ready.subtitle, ready.label]
    parts = _parts(facts)
    words += [_SAY[p] for p in parts]
    if plans.CAPITALS in parts or plans.SMALL in parts:
        words += ["alphabet", "abc", "letters", "letter tracing", "uppercase", "lowercase", "print"]
    if plans.NUMBERS in parts or plans.TEENS in parts:
        words += ["numbers", "number tracing", "counting", "count", "math", "0-10", "0-20"]
    if plans.WORDS in parts or plans.WORD_PAGES in parts:
        words += ["words", "sight word", "sight words", "word tracing", "spelling"]
    if plans.LINES in parts or plans.CURVES in parts:
        words += ["line", "lines", "line tracing", "curves", "shapes"]
    return " ".join(words)


def claims(text: str, facts, page_claim) -> tuple[list[str], list[str]]:
    """(what is wrong, what to look at) in a description, compared with the book."""
    fails: list[str] = []
    warns: list[str] = []
    counts = set(facts.counts.values())
    for number, words in _PAGES.findall(_AGES.sub(" ", text)):
        n = int(number)
        if n in counts:  # "12 pages of lines": one part, not the whole book
            continue
        page_claim(n, facts, "practice pages", fails, warns)
    low, high = preset(facts).ages
    for a, b in _AGES.findall(text):
        if int(a) < low - 1 or int(b) > high + 2:
            warns.append(f"Says ages {a}-{b}, but the pages are made for ages {low}-{high}")
    parts = _parts(facts)
    for pattern, needs, what in _MENTIONS:
        if (m := re.search(rf"\b(?:{pattern})\b", text, re.I)) and not any(p in parts for p in needs):
            warns.append(f"Mentions {what} ('{m.group(0)}'), but this book has none")
    if m := re.search(r"\b(full[- ]colou?r|in colou?r|colou?red pages)\b", text, re.I):
        fails.append(f"Says '{m.group(0)}', but this book is printed in black and white")
    if m := PROMISES.search(text):
        fails.append(f"Says '{m.group(0)}': the book can't promise or prove that")
    return fails, warns
