"""Books whose pages must be pictures, which a written book can't give: coloring, tracing and dot-to-dot books,
and question-and-answer books that are better made with a picture on every page.

Copy and paste (and every text model) brings back words only, and a written book prints only words. A coloring
book made that way has nothing to color, and a tracing workbook has nothing to trace. ``find`` spots such a book
from its title, subtitle or topic, so Create a book can send the owner to the right page before any writing, and
Quality Control can stop a written book that promises pages it can't have.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PictureBook:
    key: str  # coloring / tracing / why / lessons / facts / wyr / picture
    what: str  # "a coloring book"
    blocks: bool  # a written book with this title would mislead buyers (Quality Control fails it)
    page_key: str | None  # the menu page that makes this kind, if the app has one
    page_title: str | None
    advice: str


_KINDS: tuple[tuple[re.Pattern[str], PictureBook], ...] = (
    (re.compile(r"\bcolou?ring (?:book|pages?|activit(?:y|ies)|sheets?)\b|\bcolou?r[- ]in\b|"
                r"\bcolou?r[- ]by[- ](?:number|numbers)\b", re.I),
     PictureBook("coloring", "a coloring book", True, "coloring-book", "Coloring book",
                 "A written book prints only words, so a coloring book made here has nothing to color. The Coloring "
                 "book page draws real pages to color (mandalas, geometric tiles, doodles, quilt blocks) and makes "
                 "the KDP files.")),
    (re.compile(r"\b(?:letter|line|number|shape|word|name|alphabet|abc)s? tracing\b|"
                r"\btracing (?:book|workbook|practice|pages?|letters?|lines?|activit(?:y|ies)|sheets?)\b|"
                r"\btrace (?:and|&) (?:write|color|colour|learn)\b|\bdot[- ]to[- ]dots?\b|\bconnect[- ]the[- ]dots\b|"
                r"\bhandwriting (?:practice|workbook|book|sheets?)\b|\bpencil control\b", re.I),
     PictureBook("tracing", "a tracing or dot-to-dot book", True, "tracing-book", "Tracing book",
                 "A written book prints only words in normal-size type, so a tracing or dot-to-dot book made here "
                 "has no big dotted lines or letters for a child to trace. The Tracing book page draws real ones (lines, "
                 "shapes, letters, numbers and first words) and makes the KDP files. It has no dot-to-dot pictures.")),
    (re.compile(r"\bwould you rather\b", re.I),
     PictureBook("wyr", "a Would you rather book", False, "why-book", "Why book",
                 "The Why book page makes this kind of book with one question on every page: open it and choose "
                 "'Would you rather'. Claude writes the choices and the app lays out the pages.")),
    (re.compile(r"\blife lessons? for (?:kids|children|teens?|teenagers|tweens|boys|girls)\b", re.I),
     PictureBook("lessons", "a life lessons book for young readers", False, "why-book", "Why book",
                 "The Why book page makes this kind of book with one lesson on every page: open it and choose 'Life "
                 "lessons'. Claude writes the rules, stories and fixes, and the app lays out the pages.")),
    (re.compile(r"\b(?:fun|amazing|weird|incredible|awesome|interesting) facts\b|"
                r"\bfacts? (?:book )?for (?:kids|children|teens)\b", re.I),
     PictureBook("facts", "a fun facts book", False, "why-book", "Why book",
                 "The Why book page makes this kind of book with a bright picture on every page: open it and choose "
                 "'Fun facts'. Claude writes the facts, you add a picture for each, and the app lays out the "
                 "pages.")),
    (re.compile(r"\bwhy (?:book|questions?)\b|\bquestions? (?:and|&) answers?\b|\b\d+\+? whys?\b|\bbig whys?\b|"
                r"\bkids'? encyclopedia\b", re.I),
     PictureBook("why", "a question-and-answer book", False, "why-book", "Why book",
                 "The Why book page makes this kind of book with a bright picture on every page: Claude writes the "
                 "questions and answers, you add a picture for each, and the app lays out the pages.")),
    (re.compile(r"\bpicture book\b|\billustrated (?:story|stories|book)\b", re.I),
     PictureBook("picture", "a picture book", False, None, None,
                 "The app doesn't draw illustrations, so a picture book made here has only its words. The text can "
                 "be written here, but the pictures must come from somewhere else.")),
)


def find(*texts: str | None) -> PictureBook | None:
    """The first kind of picture book the texts (title, subtitle, topic) describe, or None."""
    text = " ".join(t for t in texts if t)
    for pattern, book in _KINDS:
        if pattern.search(text):
            return book
    return None


def blocking(*texts: str | None) -> PictureBook | None:
    """Like ``find``, but only the kinds a written book must not promise (coloring and tracing books)."""
    text = " ".join(t for t in texts if t)
    for pattern, book in _KINDS:
        if book.blocks and pattern.search(text):
            return book
    return None
