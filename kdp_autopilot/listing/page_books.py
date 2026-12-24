"""KDP listing words for the page books added in v0.22: life lessons, fun facts and Would you rather.

``listing/coloring.py`` runs the same draft and checks for every book the app makes itself; this module holds what
is different for these three: the rights checklist, the notes, the first description, keywords and categories, and
the "matches the book" check. Why books keep their own texts there. Pure functions of the book's facts; nothing
here contacts Amazon or KDP.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers.kinds import FACTS, LESSONS, WYR

AGES = {"young": (4, 7), "older": (8, 12), "teens": (12, 17)}
COLOR_PAPERS = (PaperType.STANDARD_COLOR_WHITE, PaperType.PREMIUM_COLOR_WHITE)

_AI_NOTE = ("KDP asks whether the text, images or translations were made with AI tools. In a {book} the {items} came "
            "from an AI assistant (Claude, or a model on OpenRouter) and you read and checked them, and any pictures "
            "you added came from the AI picture tool you used. KDP calls content made by an AI tool AI-generated, "
            "even after you edit it; it calls your own work that an AI tool only helped to improve AI-assisted. You "
            "choose the answers; read KDP's own explanation on its website before you answer there.")
_PICTURE_RIGHTS = ("I hold the publishing rights to this book. I read every page, and any pictures in it were made "
                   "with a picture tool whose terms let me sell them in a book.")
_COVER_RIGHTS = ("cover_rights", "The cover uses only this book's own pictures or the app's pattern art, the app's "
                                 "built-in font and words I wrote.")


@dataclass(frozen=True)
class ListingWords:
    label: str  # "Life lessons book"
    what: str  # plural, for the notes: "life lessons books"
    items: str  # what the pages hold: "lessons"
    rights: tuple[tuple[str, str], ...]  # the first items of the rights checklist
    ai_note: str
    low_content_note: str
    claim: re.Pattern[str]  # numbers the description may state about the pages
    competitor: str  # a research title of the same kind of book


def _low_content(book: str) -> str:
    return (f"A {book} has its own text on every page, so it is not a 'low-content' book: leave KDP's low-content box "
            "unticked. That also keeps KDP's free ISBN available. Check KDP's current help page if you are unsure.")


def _claim(units: str) -> re.Pattern[str]:
    return re.compile(rf"\b(\d{{1,4}})\+?\s+(?:[a-z-]+\s+){{0,3}}?({units}|pages)\b", re.I)


WORDS: dict[str, ListingWords] = {
    LESSONS: ListingWords(
        "Life lessons book", "life lessons books", "lessons",
        (("hold_rights", _PICTURE_RIGHTS),
         ("content_checked", "I read every lesson: the advice is kind and safe for its readers, the stories are made "
                             "up, and any facts are right."),
         _COVER_RIGHTS),
        _AI_NOTE.format(book="life lessons book", items="lessons and stories"), _low_content("life lessons book"),
        _claim("lessons|laws|rules|stories"),
        r"life lessons?|murphy'?s law|life skills?|growing up|advice for (?:kids|teens|tweens)"),
    FACTS: ListingWords(
        "Fun facts book", "fun facts books", "facts",
        (("hold_rights", _PICTURE_RIGHTS),
         ("facts_checked", "I checked the facts on every page against reliable sources, so the book teaches nothing "
                           "wrong."),
         _COVER_RIGHTS),
        _AI_NOTE.format(book="fun facts book", items="facts"), _low_content("fun facts book"), _claim("facts"),
        r"\bfacts?\b|trivia|encyclopedia|did you know"),
    WYR: ListingWords(
        "Would you rather book", "Would you rather books", "questions",
        (("hold_rights", _PICTURE_RIGHTS),
         ("content_checked", "I read every question: the choices are kind and safe for the book's readers."),
         _COVER_RIGHTS),
        _AI_NOTE.format(book="Would you rather book", items="questions"), _low_content("Would you rather book"),
        _claim("questions"), r"would you rather|this or that|silly questions?"),
}

SUGGESTED_CATEGORIES = {
    (LESSONS, "kids"): ["Children's Books > Growing Up & Facts of Life > Friendship, Social Skills & School Life",
                        "Children's Books > Growing Up & Facts of Life",
                        "Children's Books > Humor"],
    (LESSONS, "teens"): ["Teen & Young Adult > Personal Health > Self-Esteem",
                         "Teen & Young Adult > Social & Family Issues",
                         "Teen & Young Adult > Education & Reference"],
    (FACTS, "kids"): ["Children's Books > Education & Reference",
                      "Children's Books > Science, Nature & How It Works",
                      "Children's Books > Education & Reference > Encyclopedias"],
    (FACTS, "teens"): ["Teen & Young Adult > Education & Reference",
                       "Teen & Young Adult > Education & Reference > Science & Technology"],
    (WYR, "kids"): ["Children's Books > Activities, Crafts & Games > Games",
                    "Children's Books > Activities, Crafts & Games > Activity Books",
                    "Children's Books > Humor"],
    (WYR, "teens"): ["Teen & Young Adult > Hobbies & Games", "Humor & Entertainment > Puzzles & Games"],
}


def is_color(paper: PaperType) -> bool:
    return paper in COLOR_PAPERS


def readers(level: str) -> str:
    return "teens" if level == "teens" else "kids"


def ages(level: str) -> tuple[int, int]:
    return AGES.get(level, AGES["older"])


def categories(kind: str, level: str) -> list[str]:
    return SUGGESTED_CATEGORIES[(kind, readers(level))]


def vocabulary(facts) -> str:
    """Words that describe the book honestly (its keywords and description are compared with them)."""
    words = ["book", "paperback", "gift", "pages", "fun", "funny", "pictures", "illustrated", "boys", "girls",
             "family", "school", "homeschool", facts.level_label]
    words += [t.lower() for t in facts.topics]
    words += {"young": ["kids", "children", "preschool", "kindergarten", "early readers"],
              "older": ["kids", "children", "tweens", "middle grade", "elementary"],
              "teens": ["teens", "teen", "teenagers", "tweens", "young adult", "high school", "middle school"]
              }.get(facts.level, [])
    words += {LESSONS: ["life lessons", "life lesson", "lessons", "laws", "rules", "stories", "short stories",
                        "advice", "mistakes", "problems", "resilience", "confidence", "social", "emotional", "skills",
                        "life skills", "growth mindset", "friends", "feelings", "growing up", "fix", "cheat codes",
                        "activities", "humor"],
              FACTS: ["facts", "fun facts", "amazing", "weird", "trivia", "did you know", "learn", "learning",
                      "science", "nature", "world", "reference", "encyclopedia", "curious", "curiosity", "stem",
                      "interesting", "facts book"],
              WYR: ["would you rather", "questions", "question", "choices", "game", "games", "activity", "silly",
                    "hilarious", "conversation starters", "conversation", "road trip", "travel", "party", "laugh",
                    "family game night", "icebreaker", "icebreakers", "writing prompts"]}[facts.kind]
    if is_color(facts.paper):
        words += ["full color", "color", "colour"]
    return " ".join(words)


def _list(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{html.escape(i)}</li>" for i in items) + "</ul>"


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def description(facts) -> str:
    low, high = ages(facts.level)
    n, who = facts.designs, readers(facts.level)
    topics = [t.lower() for t in dict.fromkeys(t for t in facts.topics if t)][:5]
    about = f" about {_join(topics)}" if topics else ""
    paper = {PaperType.PREMIUM_COLOR_WHITE: "premium color", PaperType.STANDARD_COLOR_WHITE: "full color",
             PaperType.BW_CREAM: "black and white on cream paper"}.get(facts.paper, "black and white")
    size = f"{facts.trim_key.replace('x', ' x ')} inch pages printed in {paper}"
    if facts.kind == LESSONS:
        fix = "A cheat code" if facts.level == "teens" else "A fix"
        lead = f"{n} funny life lessons for {who}{about}, from {facts.author}."
        body = ("Things go wrong for everyone. Every page takes one rule of everyday life, tells a short story of it, "
                "says why it happens and shows what to do about it.")
        items = [f"{n} lessons{about}, one on every page", "A short, funny story for each lesson",
                 f"{fix} for every problem, and one small thing to try",
                 f"Written for ages {low} to {high}", size, "A 'What's inside' list of every lesson"]
    elif facts.kind == FACTS:
        lead = f"{n} amazing facts for curious {who}{about}, from {facts.author}."
        body = "Every page has one true fact, a picture and a plain explanation that makes sense of it."
        items = [f"{n} facts{about}", "One fact on every page, with a picture",
                 f"Clear, friendly explanations written for ages {low} to {high}",
                 "Extra 'did you know' facts", size, "A 'What's inside' list of every fact"]
    else:
        lead = f"{n} funny questions for {who}{about}, from {facts.author}."
        body = ("Every page gives two choices and asks why, with lines to write an answer. Play it with family or "
                "friends, or on your own.")
        items = [f"{n} questions, one on every page", "Two choices and a follow-up question each time",
                 "Room to write your answer", f"Written for ages {low} to {high}", size]
    return f"<p>{html.escape(lead)}</p><p>{html.escape(body)}</p><p><b>Inside this book:</b></p>{_list(items)}"


def keywords(facts) -> list[str]:
    low, high = ages(facts.level)
    who = readers(facts.level)
    topics = [t.lower() for t in dict.fromkeys(facts.topics) if t][:2]
    if facts.kind == LESSONS:
        return [f"life lessons for {who}", f"life skills book for {who} ages {low}-{high}",
                f"funny advice book for {who}", f"learning from mistakes for {who}",
                f"social emotional learning for {who}", f"growing up book for {who}", f"gift for {who}"]
    if facts.kind == FACTS:
        return ([f"fun facts for {who}", f"amazing facts book ages {low}-{high}", f"trivia book for {who}"]
                + [f"{t} facts for {who}" for t in topics]
                + [f"did you know facts for {who}", f"gift for curious {who}"])
    return [f"would you rather for {who}", f"funny questions for {who}", f"silly question game for {who}",
            f"family game book ages {low}-{high}", "road trip activity book", f"conversation starters for {who}",
            f"funny gift for {who}"]


_AGE_RANGE = re.compile(r"\bages?\s+(\d{1,2})\s*(?:-|to|–)\s*(\d{1,2})\b", re.I)
_BLACK_AND_WHITE = re.compile(r"\b(black and white|black & white|colou?ring pages?)\b", re.I)
_FULL_COLOR = re.compile(r"\b(?:full|premium|standard)[- ]colou?r\b|\bcolou?r (?:pictures?|pages?|illustrations?)\b",
                         re.I)


def claims(text: str, facts, page_claim) -> tuple[list[str], list[str]]:
    """(what is wrong, what to look at) in a description, compared with the book. ``page_claim`` checks a number of
    pages (shared with the other made books)."""
    words = WORDS[facts.kind]
    fails: list[str] = []
    warns: list[str] = []
    for number, unit in words.claim.findall(_AGE_RANGE.sub(" ", text)):
        n = int(number)
        if unit.lower() == "pages":
            page_claim(n, facts, words.items, fails, warns)
        elif n != facts.designs:
            fails.append(f"Says {n} {unit.lower()}; the book has {facts.designs} {words.items}")
    low, high = ages(facts.level)
    for a, b in _AGE_RANGE.findall(text):
        if int(a) < low - 1 or int(b) > high + 2:
            warns.append(f"Says ages {a}-{b}, but the pages are written for ages {low}-{high}")
    if is_color(facts.paper):
        if _BLACK_AND_WHITE.search(text):
            warns.append("Speaks of black-and-white or coloring pages, but the pages are printed in full color")
    elif _FULL_COLOR.search(text):
        fails.append("Promises color pages, but this book is printed in black and white")
    if not facts.pictures and re.search(r"\b(illustrated|illustrations?|pictures?)\b", text, re.I):
        warns.append("Mentions pictures, but the book has none")
    return fails, warns
