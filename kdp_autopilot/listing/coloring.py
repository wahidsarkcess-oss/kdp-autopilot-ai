"""KDP listings for the books the app makes itself (coloring books, puzzle books, journals and planners):
the first draft and the checks. Puzzle books and journals use the same steps; the words, the draft and the
"matches the book" checks follow the book's kind.

A coloring book has no chapters or text, so the text-originality and
"matches the manuscript" checks of a written book do not apply. What stays:
KDP's rules for the title, author, keywords, categories, description and
prices, the claim, trademark and competitor-name screens, and the owner's own
rights and AI checklists. The specifications come from the book's last
made files (trim, paper, page count), and the description is checked against
the book's real design count, page count and detail level.

Coloring books are sold here as paperbacks only: the pages are meant to be
colored on paper, and the app makes no Kindle file for them.

Nothing here contacts Amazon or KDP. Like every check in this app, these are
rule-based screens; they do not replace KDP's own review or predict sales.
"""

from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass, field, replace

from kdp_autopilot.domain.enums import AIDisclosure, CheckStatus, PaperType, RightsBasis
from kdp_autopilot.listing import designed_journals as djl
from kdp_autopilot.listing import page_books as pbk
from kdp_autopilot.listing import tracing_books as trl
from kdp_autopilot.listing.draft import Draft
from kdp_autopilot.listing.model import AI_LABELS, BuildInfo, CompetitorInfo, ListingContext, ListingData
from kdp_autopilot.listing.rules import ListingRules, median_price, minimum_paperback_price, paperback_royalty
from kdp_autopilot.listing.validate import (
    ListingCheck,
    _d,
    _m,
    _result,
    check_author,
    check_categories,
    check_description_rules,
    check_keywords,
    check_market,
    check_prices,
    check_reading_age,
    description_text,
)
from kdp_autopilot.makers import large_print as lp
from kdp_autopilot.makers.kinds import PAGE_KINDS
from kdp_autopilot.quality.reference_lists import check_first_note
from kdp_autopilot.quality.text import normalize

# The rights checklist for a coloring book drawn by the app's own pattern engine.
COLORING_RIGHTS_CHECKLIST: tuple[tuple[str, str], ...] = (
    ("hold_rights", "I hold the publishing rights to this book. Its designs were drawn by this app's own pattern "
                    "engine, and I added no one else's pictures."),
    ("cover_rights", "The cover uses only the app's pattern art, its built-in font and words I wrote."),
    ("no_trademarks", "The title, cover and description use no brand names, characters or trademarks I have no "
                      "permission to use."),
    ("not_misleading", "The title, author name, description and keywords do not mislead buyers about what is "
                       "inside."),
)

# Shown next to the AI questions. A statement about how this app works, not advice on KDP's wording.
AI_NOTE = ("KDP asks whether the text, images or translations were made with AI tools. This app draws the "
           "designs and the cover art with its own pattern code (shapes, lines and random numbers), not with an "
           "AI image tool. The draft description comes from a fixed template, not from AI. You choose the answers; "
           "read KDP's own explanation on its website before you answer there.")
LOW_CONTENT_NOTE = ("KDP's help pages say activity books such as coloring books are generally not "
                    "'low-content' books, so leave KDP's low-content box unticked. That also keeps KDP's free ISBN "
                    "available. Check KDP's current help page if you are unsure.")

PUZZLE_RIGHTS_CHECKLIST: tuple[tuple[str, str], ...] = (
    ("hold_rights", "I hold the publishing rights to this book. Its puzzles were made by this app's own puzzle "
                    "code, from its built-in word lists or words I wrote."),
    COLORING_RIGHTS_CHECKLIST[1],
    COLORING_RIGHTS_CHECKLIST[2],
    COLORING_RIGHTS_CHECKLIST[3],
)
JOURNAL_RIGHTS_CHECKLIST: tuple[tuple[str, str], ...] = (
    ("hold_rights", "I hold the publishing rights to this book. Its pages were drawn by this app's own layout code, "
                    "and I added no one else's pictures or text."),
    COLORING_RIGHTS_CHECKLIST[1],
    COLORING_RIGHTS_CHECKLIST[2],
    COLORING_RIGHTS_CHECKLIST[3],
)
PUZZLE_AI_NOTE = ("KDP asks whether the text, images or translations were made with AI tools. This app makes the "
                  "puzzles with its own puzzle code (fixed rules and random numbers, checked by a solver) and its "
                  "built-in word lists, and draws the cover art with its own pattern code, not with an AI tool. "
                  "The draft description comes from a fixed template, not from AI. You choose the answers; read "
                  "KDP's own explanation on its website before you answer there.")
JOURNAL_AI_NOTE = ("KDP asks whether the text, images or translations were made with AI tools. This app draws the "
                   "journal pages with its own layout code and the cover art with its own pattern code, not with "
                   "an AI tool. The draft description comes from a fixed template, not from AI. You choose the "
                   "answers; read KDP's own explanation on its website before you answer there.")
PUZZLE_LOW_CONTENT_NOTE = ("KDP's help pages list puzzle books as generally not 'low-content' books, so leave KDP's "
                           "low-content box unticked. That also keeps KDP's free ISBN available. Check KDP's "
                           "current help page if you are unsure.")
JOURNAL_LOW_CONTENT_NOTE = ("KDP's help pages say journals, planners and notebooks are 'low-content' books. Tick "
                            "KDP's 'Low-content book' box on the paperback details page, or KDP may reject the "
                            "book. KDP gives no free ISBN to low-content books: use your own ISBN or publish "
                            "without one. They can't be part of a series or use Expanded Distribution, and Amazon "
                            "may show no preview of the inside. Check KDP's current help page if you are unsure.")
WHY_RIGHTS_CHECKLIST: tuple[tuple[str, str], ...] = (
    ("hold_rights", "I hold the publishing rights to this book. I read every answer, and I made its pictures with "
                    "a picture tool whose terms let me sell them in a book."),
    ("facts_checked", "I checked the facts on every page against reliable sources, so the book teaches nothing "
                      "wrong."),
    ("cover_rights", "The cover uses only this book's own pictures, the app's built-in font and words I wrote."),
    COLORING_RIGHTS_CHECKLIST[2],
    COLORING_RIGHTS_CHECKLIST[3],
)
WHY_AI_NOTE = ("KDP asks whether the text, images or translations were made with AI tools. In a Why book the "
               "questions and answers came from an AI assistant (Claude, or a model on OpenRouter) and you read and "
               "checked them, and the pictures came from the AI picture tool you used. KDP calls content made by "
               "an AI tool AI-generated, even after you edit it; it calls your own work that an AI tool only helped "
               "to improve AI-assisted. You choose the answers; read KDP's own explanation on its website before "
               "you answer there.")
WHY_LOW_CONTENT_NOTE = ("A Why book is full of text and pictures, so it is not a 'low-content' book: leave KDP's "
                        "low-content box unticked. That also keeps KDP's free ISBN available. Check KDP's current "
                        "help page if you are unsure.")
KIND_TEXTS = {
    "coloring": (COLORING_RIGHTS_CHECKLIST, AI_NOTE, LOW_CONTENT_NOTE, "Coloring book"),
    "why": (WHY_RIGHTS_CHECKLIST, WHY_AI_NOTE, WHY_LOW_CONTENT_NOTE, "Why book"),
    "puzzle": (PUZZLE_RIGHTS_CHECKLIST, PUZZLE_AI_NOTE, PUZZLE_LOW_CONTENT_NOTE, "Puzzle book"),
    "journal": (JOURNAL_RIGHTS_CHECKLIST, JOURNAL_AI_NOTE, JOURNAL_LOW_CONTENT_NOTE, "Journal and planner"),
    "tracing": (trl.RIGHTS + (COLORING_RIGHTS_CHECKLIST[2], COLORING_RIGHTS_CHECKLIST[3]), trl.AI_NOTE,
                trl.LOW_CONTENT_NOTE, "Tracing book"),
}
# v0.22: the other page books, made on the Why book page too.
KIND_TEXTS.update({kind: (words.rights + (COLORING_RIGHTS_CHECKLIST[2], COLORING_RIGHTS_CHECKLIST[3]), words.ai_note,
                          words.low_content_note, "Why book") for kind, words in pbk.WORDS.items()})


def rights_items(kind: str = "coloring") -> tuple[tuple[str, str], ...]:
    return KIND_TEXTS[kind][0]


def ai_note(kind: str = "coloring", *, designed: bool = False) -> str:
    return djl.AI_NOTE if designed else KIND_TEXTS[kind][1]


def low_content_note(kind: str = "coloring") -> str:
    return KIND_TEXTS[kind][2]


def maker_page(kind: str = "coloring") -> str:
    """Name of the menu page where the book is made."""
    return KIND_TEXTS[kind][3]


PUZZLE_UNITS = {"word search": "word_search", "word searches": "word_search", "wordsearch": "word_search",
                "wordsearches": "word_search", "sudoku": "sudoku", "sudokus": "sudoku", "maze": "maze",
                "mazes": "maze"}
PUZZLE_CLAIM = re.compile(r"\b(\d{1,4})\s+(?:[a-z-]+\s+){0,3}?(puzzles?|word ?search(?:es)?|sudokus?|mazes?|"
                          r"pages?)\b", re.I)
JOURNAL_CLAIM = re.compile(r"\b(\d{1,4})\s+(?:[a-z-]+\s+){0,3}?(pages?|sheets?)\b", re.I)
DESIGN_CLAIM = re.compile(r"\b(\d{1,4})\s+(?:\w+\s+){0,3}?(designs?|patterns?|pictures?|illustrations?|"
                          r"coloring pages?|pages?)\b", re.I)
SIZE_PHRASE = re.compile(r"\b\d+(?:\.\d+)?\s*[x\u00d7]\s*\d+(?:\.\d+)?(?:\s*(?:inch(?:es)?|in\b\.?|\"))?", re.I)
KINDLE_WORDS = re.compile(r"\b(kindle|e-?book|digital download|printable|pdf download)\b", re.I)
LEVEL_WORDS = {
    "easy": re.compile(r"\b(intricate|highly detailed|advanced|expert)\b", re.I),
    "medium": re.compile(r"\b(expert level)\b", re.I),
    "detailed": re.compile(r"\b(toddlers?|preschool(?:ers)?|big simple shapes|beginners?|ages? [1-4]\b)", re.I),
}
LEVEL_PHRASES = {
    "easy": "Big shapes and bold lines, a good choice for beginners and younger colorists.",
    "medium": "A relaxing amount of detail for teens and adults.",
    "detailed": "Fine lines and small shapes for patient, relaxing coloring.",
}


def ai_items(ai_text: AIDisclosure, ai_images: AIDisclosure) -> tuple[tuple[str, str], ...]:
    """The AI answers the owner will give on KDP. A coloring book has no translation."""
    return (
        ("ai_text", f"On KDP I will answer that the text is: {AI_LABELS.get(ai_text, ai_text.value)}."),
        ("ai_images", f"On KDP I will answer that the images are: {AI_LABELS.get(ai_images, ai_images.value)}."),
        ("ai_translation", "On KDP I will answer that there is no translation (this book is not translated)."),
    )


class ColoringListingData(ListingData):
    """A coloring book listing: the written-book fields plus the AI answers, which live here, not in Quality
    Control, because a coloring book has no manuscript."""

    sell_kindle: bool = False
    ai_text: AIDisclosure = AIDisclosure.NONE
    ai_images: AIDisclosure = AIDisclosure.NONE


@dataclass(frozen=True)
class ColoringFacts:
    """What a coloring book listing is checked against, from the book and its last made files."""

    title: str
    subtitle: str | None
    author: str
    style_labels: tuple[str, ...]  # e.g. ("Mandalas", "Geometric tiles")
    level: str  # easy / medium / detailed
    level_label: str
    designs: int
    trim_key: str
    paper: PaperType
    built: bool  # files made for the current details and designs
    build_passed: bool  # the file checks after making had no FAIL
    files_ok: bool  # every made file present and unchanged
    page_count: int = 0
    spine_width_in: float = 0.0
    competitors: tuple[CompetitorInfo, ...] = ()
    trademarks: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)
    kind: str = "coloring"  # coloring / puzzle / journal / why / lessons / facts / wyr / tracing
    type_counts: tuple[tuple[str, int], ...] = ()  # (page type key, pages of that type), puzzles and journals
    topics: tuple[str, ...] = ()  # page books: the topics of their pages, in order
    pictures: int = 0  # page books: AI pictures on the pages and the cover
    preset: str = ""  # designed journals: the ready-made journal it started from ("" for every other book)
    look: str = ""  # designed journals: the plants and colors
    own: object | None = None  # designed journals for the owner's own readers: their words (makers.designed.plans.Preset)
    bleed: bool = False  # the pages are printed to the edge
    ready_made: str = ""  # tracing books: the ready-made book it started from
    large_print: float = 0.0  # puzzle books: the smallest text in points when the made pages are large print, else 0

    @property
    def style_words(self) -> list[str]:
        return [s.split(" - ")[0].strip().lower() for s in self.style_labels]

    @property
    def counts(self) -> dict[str, int]:
        return dict(self.type_counts)


def _vocabulary(facts: ColoringFacts) -> str:
    """Words that describe this book honestly. Keywords and the description are compared with them."""
    if facts.kind == "puzzle":
        return _puzzle_vocabulary(facts)
    if facts.preset:
        return djl.vocabulary(facts)
    if facts.kind == "tracing":
        return trl.vocabulary(facts)
    if facts.kind == "journal":
        return _journal_vocabulary(facts)
    if facts.kind == "why":
        return _why_vocabulary(facts)
    if facts.kind in pbk.WORDS:
        return pbk.vocabulary(facts)
    words = ["coloring book", "coloring pages", "color", "colouring", "designs", "patterns", "relaxing",
             "relaxation", "calm", "mindful", "creative", "art", "activity", "hobby", "gift", "single sided",
             "one sided", "blank back", "paperback", "large", "pages", "adult", "adults", "grown ups", "teens",
             facts.level, facts.level_label]
    words += facts.style_labels
    styles = " ".join(facts.style_words)
    if "mandala" in styles:
        words += ["mandala", "mandalas", "flower", "floral", "circle", "symmetry", "meditation"]
    if "geometric" in styles:
        words += ["geometric", "geometry", "shapes", "tiles", "abstract", "mosaic", "kaleidoscope"]
    if "doodle" in styles:
        words += ["doodle", "doodles", "zen", "swirls", "abstract", "fun", "whimsical"]
    if "quilt" in styles:
        words += ["quilt", "quilts", "quilting", "blocks", "squares", "patchwork", "geometric"]
    if facts.level == "easy":
        words += ["easy", "simple", "bold", "big", "beginner", "beginners", "kids", "children", "seniors"]
    if facts.level == "detailed":
        words += ["detailed", "intricate", "advanced", "fine"]
    return " ".join(words)


def _puzzle_vocabulary(facts: ColoringFacts) -> str:
    words = ["puzzle book", "puzzles", "puzzle", "brain games", "brain", "activity book", "activity", "games",
             "answers", "solutions", "fun", "relaxing", "gift", "adults", "adult",
             "seniors", "teens", "kids", "children", "paperback", "pages", "travel", "mind", "challenge",
             facts.level, facts.level_label]
    if facts.large_print:
        words += ["large print", "large", "print", "low vision", "easy to read", "easy to see"]
    counts = facts.counts
    if counts.get("word_search"):
        words += ["word search", "word searches", "wordsearch", "word find", "word puzzles", "words", "themes"]
    if counts.get("sudoku"):
        words += ["sudoku", "number puzzles", "numbers", "logic", "9x9", "grid"]
    if counts.get("maze"):
        words += ["maze", "mazes", "labyrinth", "path"]
    if facts.level == "easy":
        words += ["easy", "beginner", "beginners", "simple"]
    if facts.level == "hard":
        words += ["hard", "difficult", "challenging", "expert"]
    if facts.level == "medium":
        words += ["medium", "moderate"]
    return " ".join(words)


def _journal_vocabulary(facts: ColoringFacts) -> str:
    words = ["journal", "notebook", "diary", "writing", "write", "notes", "pages", "paperback", "gift", "daily",
             "simple", "blank", "women", "men", "adults", "teens", "students", "school", "work", "home", "personal",
             facts.level, facts.level_label, "ruled", "rule"]
    counts = facts.counts
    if counts.get("lined"):
        words += ["lined", "lined journal", "lined notebook", "ruled", "college ruled", "wide ruled"]
    if counts.get("dotted"):
        words += ["dot grid", "dotted", "bullet", "dot journal", "dots"]
    if counts.get("grid"):
        words += ["graph paper", "grid", "squares", "quad ruled", "math", "engineering"]
    if counts.get("daily") or counts.get("weekly"):
        words += ["planner", "organizer", "schedule", "to do", "agenda", "productivity", "undated", "weekly",
                  "goals", "priorities"]
    if counts.get("gratitude"):
        words += ["gratitude", "gratitude journal", "mindfulness", "mindful", "self care", "happiness",
                  "positive", "reflection", "wellbeing"]
    return " ".join(words)


def _why_vocabulary(facts: ColoringFacts) -> str:
    words = ["why", "whys", "questions", "question", "answers", "answer", "kids", "children", "child", "facts",
             "fun facts", "trivia", "encyclopedia", "reference", "science", "nature", "world", "learn", "learning",
             "curious", "curiosity", "full color", "color", "colour", "pictures", "illustrated", "myths", "myth",
             "truth", "gift", "paperback", "boys", "girls", "school", "homeschool", "stem", "big", "amazing",
             "facts book", "how things work", facts.level_label]
    words += [t.lower() for t in facts.topics]
    words += {"young": ["toddlers", "preschool", "kindergarten", "early readers"],
              "teens": ["teens", "teen", "teenagers", "young adult", "tweens", "middle school", "high school"]
              }.get(facts.level, ["tweens", "middle grade", "elementary"])
    return " ".join(words)


def context_for(facts: ColoringFacts, data: ColoringListingData | None = None) -> ListingContext:
    """A listing context the shared checks understand. There are no chapters and no manuscript text."""
    build = BuildInfo(build_id=0, trim_key=facts.trim_key, paper=facts.paper, bleed=facts.bleed,
                      page_count=facts.page_count, spine_width_in=facts.spine_width_in,
                      has_interior=facts.built, has_cover_pdf=facts.built, has_epub=False, has_kindle_cover=False,
                      epub_size_bytes=0, files_ok=facts.files_ok, matches_version=facts.built) \
        if facts.page_count else None
    return ListingContext(
        version_title=facts.title, version_subtitle=facts.subtitle, book_type=None, chapter_titles=(),
        book_text=_vocabulary(facts), cover_author=facts.author, build=build,
        rights_basis=RightsBasis.OWN_ORIGINAL, ai_text=data.ai_text if data else AIDisclosure.NONE,
        ai_images=data.ai_images if data else AIDisclosure.NONE, ai_translation=AIDisclosure.NONE,
        competitors=facts.competitors, trademarks=facts.trademarks,
    )


# --- checks ---------------------------------------------------------------------------------------

def check_title(data: ColoringListingData, facts: ColoringFacts, rules: ListingRules) -> ListingCheck:
    name = ("Title and subtitle match the coloring book" if facts.kind == "coloring" else
            "Title and subtitle match the book")
    fails = []
    if data.title != " ".join(facts.title.split()):
        fails.append(f"Listing title '{data.title}' differs from the book's title '{facts.title}'")
    if (data.subtitle or None) != (" ".join((facts.subtitle or "").split()) or None):
        fails.append(f"Listing subtitle '{data.subtitle or ''}' differs from the book's subtitle "
                     f"'{facts.subtitle or ''}'")
    length = len(data.title) + len(data.subtitle or "")
    if length > rules.title_subtitle_max_chars:
        fails.append(f"Title and subtitle are {length} characters (limit in your rules: "
                     f"{rules.title_subtitle_max_chars})")
    for mark in [t for t in facts.trademarks if normalize(t) and re.search(
            r"(?<![\w])" + re.escape(normalize(t)) + r"(?![\w])", normalize(f"{data.title} {data.subtitle or ''}"))
            and (len(t) >= 5 or len(t.split()) > 1)]:
        fails.append(f"The title contains the trademark '{mark}'")
    note = check_first_note(data.title, data.subtitle)
    return _result(_m, "title_match", name, fails, [note] if note else [],
                   "Same title and subtitle as on the cover and the title page.",
                   "The title on KDP must match the book and its cover.")


def check_formats(data: ColoringListingData, facts: ColoringFacts, rules: ListingRules) -> ListingCheck:
    name = "Paperback specifications"
    page = maker_page(facts.kind)
    if data.sell_kindle:
        why = {"coloring": "Coloring books are sold as paperbacks only here: the pages are meant to be colored on "
                           "paper",
               "puzzle": "Puzzle books are sold as paperbacks only here: the puzzles are meant to be solved on "
                         "paper",
               "journal": "Journals and planners are sold as paperbacks only here: the pages are meant to be "
                          "written in",
               "tracing": "Tracing books are sold as paperbacks only here: the pages are meant to be written on",
               "why": "Why books are sold as paperbacks only here: their pages are laid out for print"}
        why = why.get(facts.kind) or (f"{WHAT[facts.kind][0].upper()}{WHAT[facts.kind][1:]} are sold as paperbacks "
                                      "only here: their pages are laid out for print")
        return _m("formats", name, CheckStatus.FAIL,
                  f"{why}, and this app makes no Kindle file for them. Untick the Kindle eBook.")
    if not data.sell_paperback:
        return _m("formats", name, CheckStatus.FAIL, "Tick 'Sell a paperback'.")
    if not facts.built or not facts.page_count:
        what = "designs" if facts.kind == "coloring" else "pages"
        return _m("formats", name, CheckStatus.NOT_EVALUABLE,
                  f"The book files are not made for the current {what}. Press 'Make the book files' on the "
                  f"{page} page first.")
    fails = []
    if not facts.files_ok:
        fails.append("The made files are missing or changed since they were made; make them again")
    if not facts.build_passed:
        fails.append(f"The file checks after making found a problem; see the {page} page")
    inside = {"coloring": f"Each of the {facts.designs} designs is on its own page with a blank back.",
              "puzzle": f"{facts.designs} puzzles, one on each page, with the answers at the back.",
              "journal": f"{facts.designs} pages to write in.",
              "tracing": f"{facts.designs} practice pages.",
              "why": f"{facts.designs} questions, each on its own full-color page with a picture."}
    inside = inside.get(facts.kind) or f"{facts.designs} {pbk.WORDS[facts.kind].items}, each on its own page."
    return _result(_m, "formats", name, fails, [],
                   f"Paperback: {facts.trim_key} in, {facts.paper.value.replace('_', ' ').lower()}, "
                   f"{'bleed' if facts.bleed else 'no bleed'} inside, {facts.page_count} pages, spine {facts.spine_width_in:.3f} in. {inside}")


def check_rights(data: ColoringListingData, facts: ColoringFacts, rules: ListingRules) -> ListingCheck:
    name = "Rights declaration checklist"
    missing = [label for key, label in rights_items(facts.kind) if not data.rights_checklist.get(key)]
    if missing:
        return _m("rights_checklist", name, CheckStatus.NOT_EVALUABLE,
                  f"Tick every item yourself ({len(missing)} left).", missing)
    return _m("rights_checklist", name, CheckStatus.PASS, "You ticked every rights item.")


def check_large_print(data: ColoringListingData, facts: ColoringFacts) -> list[ListingCheck]:
    """Puzzle books: "large print" may be said only of pages that were measured to be large print."""
    name = "Large print"
    places = (("title", data.title), ("subtitle", data.subtitle), ("description", description_text(data.description)),
              *((f"keyword '{k}'", k) for k in data.keywords))
    said = [f"The {where} says '{word}'" for where, text in places for word in lp.claims(text)]
    if facts.kind != "puzzle" or not (said or facts.large_print):
        return []
    if not facts.large_print:
        return [_m("large_print", name, CheckStatus.FAIL,
                   "The listing promises large print, but the made pages are not in large print. Choose large print on "
                   "the Puzzle book page and make the files again, or take these words out.", said)]
    giant = [f"The {where} says '{word}'" for where, text in places for word in lp.giant_claims(text)]
    if giant and facts.large_print < lp.GIANT_POINTS:
        return [_m("large_print", name, CheckStatus.WARNING,
                   f"Giant or extra large print usually means {lp.GIANT_POINTS} point or more; the smallest text in this "
                   f"book is {facts.large_print:g} point. 'Large print' is right.", giant)]
    return [_m("large_print", name, CheckStatus.PASS,
               f"Every letter and number inside is {facts.large_print:g} point or bigger, so you can tick KDP's "
               f"large-print box (it asks for {lp.KDP_POINTS} point).")]


def check_ai(data: ColoringListingData, facts: ColoringFacts, rules: ListingRules) -> ListingCheck:
    name = "AI disclosure checklist"
    items = ai_items(data.ai_text, data.ai_images)
    missing = [label for key, label in items if not data.ai_checklist.get(key)]
    if missing:
        return _m("ai_checklist", name, CheckStatus.NOT_EVALUABLE,
                  f"Tick every item yourself ({len(missing)} left).", missing)
    return _m("ai_checklist", name, CheckStatus.PASS,
              "You confirmed the AI answers you will give on KDP: " + " ".join(label for _, label in items))


def check_description_accuracy(data: ColoringListingData, facts: ColoringFacts,
                               rules: ListingRules) -> ListingCheck:
    name = "Description: matches the book"
    text = description_text(data.description)
    if not text:
        return _d("description_accuracy", name, CheckStatus.FAIL, "Write a book description.")
    if facts.kind == "puzzle":
        return _accuracy_result(data, *_puzzle_claims(text, facts))
    if facts.preset:
        fails, warns = djl.claims(SIZE_PHRASE.sub(" ", text), facts, _page_claim)
        if m := KINDLE_WORDS.search(text):
            fails.append(f"Mentions '{m.group(0)}', but this is a printed paperback")
        return _accuracy_result(data, fails, warns)
    if facts.kind == "tracing":
        fails, warns = trl.claims(SIZE_PHRASE.sub(" ", text), facts, _page_claim)
        if m := KINDLE_WORDS.search(text):
            fails.append(f"Mentions '{m.group(0)}', but this is a printed paperback")
        return _accuracy_result(data, fails, warns)
    if facts.kind == "journal":
        return _accuracy_result(data, *_journal_claims(text, facts))
    if facts.kind == "why":
        return _accuracy_result(data, *_why_claims(text, facts))
    if facts.kind in pbk.WORDS:
        fails, warns = pbk.claims(SIZE_PHRASE.sub(" ", text), facts, _page_claim)
        if m := KINDLE_WORDS.search(text):
            fails.append(f"Mentions '{m.group(0)}', but this is a printed paperback")
        return _accuracy_result(data, fails, warns)
    fails, warns = [], []
    for number, unit in DESIGN_CLAIM.findall(SIZE_PHRASE.sub(" ", text)):
        n, unit = int(number), unit.lower()
        if unit.startswith("page"):
            if not facts.page_count:
                warns.append(f"Says {n} pages; the files are not made yet, so the page count is unknown")
            elif n > facts.page_count:
                fails.append(f"Says {n} pages; the paperback has {facts.page_count}")
            elif n not in (facts.page_count, facts.designs):
                warns.append(f"Says {n} pages; the book has {facts.designs} designs on {facts.page_count} pages")
        elif n != facts.designs:
            fails.append(f"Says {n} {unit}; the book has {facts.designs} designs")
    if m := KINDLE_WORDS.search(text):
        fails.append(f"Mentions '{m.group(0)}', but this is a printed paperback")
    level_words = LEVEL_WORDS.get(facts.level)
    if level_words and (m := level_words.search(text)):
        warns.append(f"Says '{m.group(0)}', but the designs are at the {facts.level_label} level")
    styles = " ".join(facts.style_words)
    for style in ("mandala", "geometric", "doodle", "quilt"):
        if re.search(rf"\b{style}s?\b", text, re.I) and style not in styles:
            warns.append(f"Mentions {style} designs, but this book has none")
    return _accuracy_result(data, fails, warns)


def _page_claim(n: int, facts: ColoringFacts, unit: str, fails: list[str], warns: list[str]) -> None:
    if not facts.page_count:
        warns.append(f"Says {n} pages; the files are not made yet, so the page count is unknown")
    elif n > facts.page_count:
        fails.append(f"Says {n} pages; the paperback has {facts.page_count}")
    elif n not in (facts.page_count, facts.designs):
        warns.append(f"Says {n} pages; the book has {facts.designs} {unit} on {facts.page_count} pages")


def _puzzle_claims(text: str, facts: ColoringFacts) -> tuple[list[str], list[str]]:
    fails, warns = [], []
    counts = facts.counts
    for number, unit in PUZZLE_CLAIM.findall(SIZE_PHRASE.sub(" ", text)):
        n, unit = int(number), unit.lower()
        if unit.startswith("page"):
            _page_claim(n, facts, "puzzles", fails, warns)
        elif unit.startswith("puzzle"):
            if n != facts.designs:
                fails.append(f"Says {n} {unit}; the book has {facts.designs} puzzles")
        else:
            key = PUZZLE_UNITS.get(unit) or PUZZLE_UNITS.get(unit.replace(" ", ""))
            have = counts.get(key or "", 0)
            if key and n != have:
                fails.append(f"Says {n} {unit}; the book has {have}")
    if m := KINDLE_WORDS.search(text):
        fails.append(f"Mentions '{m.group(0)}', but this is a printed paperback")
    for pattern, key, what in ((r"sudokus?", "sudoku", "sudoku puzzles"), (r"mazes?", "maze", "mazes"),
                               (r"word ?search(?:es)?|word finds?", "word_search", "word searches")):
        if re.search(rf"\b(?:{pattern})\b", text, re.I) and not counts.get(key):
            warns.append(f"Mentions {what}, but this book has none")
    if facts.level == "easy" and (m := re.search(r"\b(expert|very hard|extremely hard)\b", text, re.I)):
        warns.append(f"Says '{m.group(0)}', but the puzzles are at the easy level")
    if facts.level == "hard" and (m := re.search(r"\b(for beginners|very easy|toddlers?)\b", text, re.I)):
        warns.append(f"Says '{m.group(0)}', but the puzzles are at the hard level")
    if re.search(r"\b(no|without) (the )?(answers|solutions)\b", text, re.I):
        warns.append("Says there are no answers, but the answers are at the back of the book")
    return fails, warns


def _journal_claims(text: str, facts: ColoringFacts) -> tuple[list[str], list[str]]:
    fails, warns = [], []
    counts = facts.counts
    for number, _unit in JOURNAL_CLAIM.findall(SIZE_PHRASE.sub(" ", text)):
        _page_claim(int(number), facts, "pages to write in", fails, warns)
    if m := KINDLE_WORDS.search(text):
        fails.append(f"Mentions '{m.group(0)}', but this is a printed paperback")
    for pattern, keys, what in ((r"planners?|schedules?", ("daily", "weekly"), "planner pages"),
                                (r"dot ?grid|dotted", ("dotted",), "dot grid pages"),
                                (r"graph paper|grid paper", ("grid",), "graph paper pages"),
                                (r"gratitude", ("gratitude",), "gratitude pages"),
                                (r"lined|ruled", ("lined",), "lined pages")):
        if re.search(rf"\b(?:{pattern})\b", text, re.I) and not any(counts.get(k) for k in keys):
            warns.append(f"Mentions {what}, but this book has none")
    if re.search(r"\b20\d\d\b", text) and (counts.get("daily") or counts.get("weekly")):
        warns.append("Mentions a year, but the planner pages have no printed dates")
    return fails, warns


WHY_CLAIM = re.compile(r"\b(\d{1,4})\+?\s+(?:[a-z-]+\s+){0,3}?(questions?|answers?|whys?|pages?)\b", re.I)
WHY_AGES = pbk.AGES


def _why_claims(text: str, facts: ColoringFacts) -> tuple[list[str], list[str]]:
    fails, warns = [], []
    for number, unit in WHY_CLAIM.findall(SIZE_PHRASE.sub(" ", text)):
        n, unit = int(number), unit.lower()
        if unit.startswith("page"):
            _page_claim(n, facts, "questions", fails, warns)
        elif n != facts.designs:
            fails.append(f"Says {n} {unit}; the book has {facts.designs} questions")
    if m := KINDLE_WORDS.search(text):
        fails.append(f"Mentions '{m.group(0)}', but this is a printed paperback")
    low, high = WHY_AGES.get(facts.level, (4, 12))
    for a, b in re.findall(r"\bages?\s+(\d{1,2})\s*(?:-|to|–)\s*(\d{1,2})\b", text, re.I):
        if int(a) < low - 1 or int(b) > high + 2:
            warns.append(f"Says ages {a}-{b}, but the answers are written for ages {low}-{high}")
    if re.search(r"\b(black and white|black & white|colou?ring pages?)\b", text, re.I):
        warns.append("Speaks of black-and-white or coloring pages, but the pages are printed in full color")
    return fails, warns


def _accuracy_result(data: ColoringListingData, fails: list[str], warns: list[str]) -> ListingCheck:
    name = "Description: matches the book"
    if fails:
        return _d("description_accuracy", name, CheckStatus.FAIL, "The description says something the book does "
                                                                  "not match.", fails + warns)
    if not data.description_confirmed:
        return _d("description_accuracy", name, CheckStatus.NOT_EVALUABLE,
                  "Confirm that you read the description and it describes this book accurately.", warns)
    if warns:
        return _d("description_accuracy", name, CheckStatus.WARNING, "You confirmed it; one point to look at.",
                  warns)
    return _d("description_accuracy", name, CheckStatus.PASS,
              "You confirmed it is accurate, and its numbers match the book.")


def _shared(check, data: ColoringListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    result = check(data, ctx, rules)
    # The shared checks speak of a manuscript; say "book" for a coloring book.
    return replace(result, detail=result.detail.replace("manuscript", "book"),
                   evidence=tuple(e.replace("manuscript", "book") for e in result.evidence))


def validate_coloring_listing(data: ColoringListingData, facts: ColoringFacts,
                              rules: ListingRules) -> list[ListingCheck]:
    ctx = context_for(facts, data)
    return [
        check_title(data, facts, rules),
        _shared(check_author, data, ctx, rules),
        _shared(check_keywords, data, ctx, rules),
        _shared(check_categories, data, ctx, rules),
        _shared(check_reading_age, data, ctx, rules),
        _shared(check_market, data, ctx, rules),
        check_formats(data, facts, rules),
        _shared(check_prices, data, ctx, rules),
        check_rights(data, facts, rules),
        check_ai(data, facts, rules),
        _shared(check_description_rules, data, ctx, rules),
        check_description_accuracy(data, facts, rules),
        *check_large_print(data, facts),
    ]


# --- first draft ------------------------------------------------------------------------------------

def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


PUZZLE_PLURALS = {"word_search": ("word search", "word searches"), "sudoku": ("sudoku puzzle", "sudoku puzzles"),
                  "maze": ("maze", "mazes")}
PUZZLE_LEVEL_PHRASES = {
    "easy": "Easy puzzles in clear print, a good choice for beginners and younger solvers.",
    "medium": "Medium puzzles that give a good challenge without being frustrating.",
    "hard": "Hard puzzles for experienced solvers who like a real challenge.",
}
JOURNAL_PAGE_WORDS = {"lined": "lined pages", "dotted": "dot grid pages", "grid": "graph paper pages",
                      "daily": "daily planner pages", "weekly": "weekly planner pages",
                      "gratitude": "gratitude journal pages"}


def _trim_words(facts: ColoringFacts) -> str:
    return facts.trim_key.replace("x", " x ")


def _puzzle_description(facts: ColoringFacts) -> str:
    parts = [f"{n} {PUZZLE_PLURALS[k][0 if n == 1 else 1]}" for k, n in facts.type_counts if n]
    items = [f"{facts.designs} puzzles: {_join(parts)}", "One puzzle on every page, numbered"]
    if facts.counts.get("word_search"):
        items.append("Word searches with themed word lists")
    if facts.large_print:
        items.insert(0, f"Large print: every letter, number and answer is {facts.large_print:g} point or bigger")
    items += ["All the answers at the back of the book",
              f"{facts.level_label.split(' - ')[0]} difficulty", f"{_trim_words(facts)} inch pages"]
    lis = "".join(f"<li>{html.escape(i)}</li>" for i in items)
    what = "large-print puzzles" if facts.large_print else "puzzles"
    return (f"<p>{html.escape(f'{facts.designs} {what} to solve, from {facts.author}.')}</p>"
            f"<p>{html.escape(PUZZLE_LEVEL_PHRASES.get(facts.level, ''))}</p>"
            f"<p><b>Inside this puzzle book:</b></p><ul>{lis}</ul>")


def _journal_description(facts: ColoringFacts) -> str:
    counts = facts.counts
    paper = "white" if facts.paper == PaperType.BW_WHITE else "cream"
    parts = [f"{n} {JOURNAL_PAGE_WORDS[k]}" for k, n in facts.type_counts if n]
    planner = bool(counts.get("daily") or counts.get("weekly"))
    items = [_join(parts)]
    if planner:
        items.append("Undated planner pages, so you can start on any day")
    if any(counts.get(k) for k in ("lined", "gratitude")):
        items.append(f"{facts.level_label.split(' - ')[0]} line spacing")
    items += [f"{_trim_words(facts)} inch, {paper} paper", "A 'This journal belongs to' page at the front"]
    lis = "".join(f"<li>{html.escape(i)}</li>" for i in items)
    what = "planner" if planner and not any(counts.get(k) for k in ("lined", "dotted", "grid", "gratitude")) \
        else "journal"
    return (f"<p>{html.escape(f'A simple {what} with {facts.designs} pages to fill, from {facts.author}.')}</p>"
            "<p>A clean, uncluttered layout with room to write, plan and reflect. It makes a thoughtful gift.</p>"
            f"<p><b>Inside:</b></p><ul>{lis}</ul>")


def _why_description(facts: ColoringFacts) -> str:
    low, high = WHY_AGES.get(facts.level, (8, 12))
    topics = list(dict.fromkeys(t for t in facts.topics if t))[:5]
    about = f" about {_join([t.lower() for t in topics])}" if topics else ""
    paper = "premium color" if facts.paper == PaperType.PREMIUM_COLOR_WHITE else "full color"
    items = [f"{facts.designs} questions{about}",
             "One question on every page, with a bright picture",
             f"Clear, friendly answers written for ages {low} to {high}",
             "A quick fact and a myth to bust on every page",
             f"{_trim_words(facts)} inch pages printed in {paper}",
             "A 'What's inside' list of every question"]
    lis = "".join(f"<li>{html.escape(i)}</li>" for i in items)
    return (f"<p>{html.escape(f'{facts.designs} big questions curious kids ask{about}, answered by {facts.author}.')}</p>"
            "<p>Every page asks one question and answers it in plain words, with a picture that helps it make "
            "sense.</p>"
            f"<p><b>Inside this book:</b></p><ul>{lis}</ul>")


def draft_description(facts: ColoringFacts) -> str:
    if facts.preset:
        return djl.description(facts)
    if facts.kind == "why":
        return _why_description(facts)
    if facts.kind in pbk.WORDS:
        return pbk.description(facts)
    if facts.kind == "tracing":
        return trl.description(facts)
    if facts.kind == "puzzle":
        return _puzzle_description(facts)
    if facts.kind == "journal":
        return _journal_description(facts)
    kinds = _join(facts.style_words)
    trim = facts.trim_key.replace("x", " x ")
    paper = "white" if facts.paper == PaperType.BW_WHITE else "cream"
    items = [f"{facts.designs} original designs: {kinds}",
             "Each design is printed on its own page with a blank back",
             f"Detail level: {facts.level_label.lower()}",
             f"Large {trim} inch pages on {paper} paper"]
    lis = "".join(f"<li>{html.escape(i)}</li>" for i in items)
    return (f"<p>{html.escape(f'{facts.designs} designs to color, with {kinds}, from {facts.author}.')}</p>"
            f"<p>{html.escape(LEVEL_PHRASES.get(facts.level, ''))}</p>"
            f"<p><b>Inside this coloring book:</b></p><ul>{lis}</ul>")


def _keywords_for_kind(facts: ColoringFacts) -> list[str]:
    if facts.preset:
        return djl.keywords(facts)
    if facts.kind == "tracing":
        return trl.keywords(facts)
    counts = facts.counts
    out: list[str] = []
    if facts.kind == "why":
        low, high = WHY_AGES.get(facts.level, (8, 12))
        who = pbk.readers(facts.level)
        out = [f"why book for {who}", f"questions and answers for {who} {low}-{high}", f"fun facts for curious {who}",
               f"{who} encyclopedia of big questions"]
        out += [f"{t.lower()} facts for {who}" for t in list(dict.fromkeys(facts.topics))[:2] if t]
        out += [f"science questions for {who}", f"gift for curious {who}"]
        return out
    if facts.kind in pbk.WORDS:
        return pbk.keywords(facts)
    if facts.kind == "puzzle":
        level = {"easy": "easy ", "medium": "", "hard": "hard "}.get(facts.level, "")
        if facts.large_print:
            for key, words in (("word_search", "word search"), ("sudoku", "sudoku"), ("maze", "maze")):
                if counts.get(key):
                    out.append(f"large print {words} book" if key == "maze" else f"large print {words} for adults")
            out.append("large print puzzle book for seniors")
        if len([n for n in counts.values() if n]) > 1:
            out.append("puzzle book for adults")
        if counts.get("word_search"):
            out += [f"{level}word search for adults", "word search puzzles with answers", "word find puzzle book"]
        if counts.get("sudoku"):
            out += [f"{level}sudoku puzzle book", "sudoku for adults"]
        if counts.get("maze"):
            out += ["maze book", "mazes for kids" if facts.level == "easy" else "mazes for adults"]
        out += ["brain games for adults", "puzzle book with answers", "activity book gift"]
    else:
        if counts.get("daily") or counts.get("weekly"):
            out += ["undated daily planner", "weekly planner notebook", "to do list planner"]
        if counts.get("gratitude"):
            out += ["gratitude journal", "daily gratitude journal", "mindfulness journal"]
        if counts.get("lined"):
            out += ["lined journal notebook", f"{facts.level} ruled notebook"]
        if counts.get("dotted"):
            out += ["dot grid notebook", "dotted journal"]
        if counts.get("grid"):
            out += ["graph paper notebook", "grid paper notebook"]
        out += ["journal to write in", "notebook gift"]
    return out


def draft_keywords(facts: ColoringFacts, rules: ListingRules) -> list[str]:
    if facts.kind != "coloring":
        seen, kept = set(), []
        for kw in _keywords_for_kind(facts):
            if normalize(kw) not in seen and len(kw) <= rules.keyword_max_chars:
                seen.add(normalize(kw))
                kept.append(kw)
        return kept[: rules.keyword_slots]
    out = []
    for style in facts.style_words:
        base = {"mandalas": "mandala", "geometric tiles": "geometric", "doodle patterns": "doodle",
                "quilt blocks": "quilt"}.get(style, style.split()[0].rstrip("s"))
        out.append(f"{base} coloring book")
    if facts.level == "easy":
        out += ["easy coloring book", "simple coloring pages", "bold coloring book for beginners"]
    elif facts.level == "detailed":
        out += ["detailed coloring book for adults", "intricate patterns coloring"]
    else:
        out += ["coloring book for adults", "relaxing coloring pages"]
    out += ["pattern coloring book", "relaxing coloring book", "coloring book gift"]
    seen, kept = set(), []
    for kw in out:
        if normalize(kw) not in seen and len(kw) <= rules.keyword_max_chars:
            seen.add(normalize(kw))
            kept.append(kw)
    return kept[: rules.keyword_slots]


COMPETITOR_WORDS = {
    "coloring": r"colou?ring",
    "puzzle": r"puzzle|word ?search|word find|sudoku|maze",
    "journal": r"journal|planner|notebook|diary|organi[sz]er",
    "tracing": r"trac(?:e|ing)|handwriting|pencil control|pre-?writing|learn to write|letter practice",
    "why": r"\bwhys?\b|questions?|answers?|encyclopedia|facts? for kids",
    **{kind: words.competitor for kind, words in pbk.WORDS.items()},
}


def _coloring_competitors(facts: ColoringFacts) -> list[CompetitorInfo]:
    pattern = COMPETITOR_WORDS[facts.kind]

    def is_same_kind(c: CompetitorInfo) -> bool:
        return bool(re.search(pattern, f"{c.title} {c.category or ''}", re.I))
    return [c for c in facts.competitors if is_same_kind(c)]


SUGGESTED_CATEGORIES = {
    "adult": ["Crafts, Hobbies & Home > Coloring Books for Grown-Ups > Patterns",
              "Crafts, Hobbies & Home > Coloring Books for Grown-Ups > Mandalas"],
    "kids": ["Children's Books > Activities, Crafts & Games > Activity Books > Coloring Books"],
    "puzzle": ["Humor & Entertainment > Puzzles & Games", "Humor & Entertainment > Puzzles & Games > Word Search"],
    "puzzle_sudoku": ["Humor & Entertainment > Puzzles & Games > Sudoku", "Humor & Entertainment > Puzzles & Games"],
    "puzzle_kids": ["Children's Books > Activities, Crafts & Games > Activity Books"],
    "journal": ["Self-Help > Journal Writing", "Self-Help > Personal Transformation"],
    "planner": ["Business & Money > Skills > Time Management", "Self-Help > Journal Writing"],
    "why": ["Children's Books > Education & Reference > Questions & Answers",
            "Children's Books > Science, Nature & How It Works",
            "Children's Books > Education & Reference > Encyclopedias"],
}
WHAT = {"coloring": "coloring books", "puzzle": "puzzle books", "journal": "journals and planners",
        "tracing": "tracing books", "why": "Why books", **{kind: words.what for kind, words in pbk.WORDS.items()}}


def _suggested(facts: ColoringFacts) -> list[str]:
    counts = facts.counts
    if facts.kind == "why":
        return SUGGESTED_CATEGORIES["why"]
    if facts.kind == "tracing":
        return trl.categories(facts)
    if facts.kind in pbk.WORDS:
        return pbk.categories(facts.kind, facts.level)
    if facts.kind == "puzzle":
        if facts.level == "easy" and counts.get("maze") and not (counts.get("word_search") or counts.get("sudoku")):
            return SUGGESTED_CATEGORIES["puzzle_kids"]
        if counts.get("sudoku") and not counts.get("word_search"):
            return SUGGESTED_CATEGORIES["puzzle_sudoku"]
        return SUGGESTED_CATEGORIES["puzzle"]
    if facts.preset:
        return djl.categories(facts)
    if facts.kind == "journal":
        return SUGGESTED_CATEGORIES["planner" if counts.get("daily") or counts.get("weekly") else "journal"]
    return SUGGESTED_CATEGORIES["kids" if facts.level == "easy" else "adult"]


def draft(facts: ColoringFacts, rules: ListingRules) -> Draft:
    notes = []
    data = ColoringListingData(title=facts.title, subtitle=facts.subtitle, author=facts.author,
                               marketplace=rules.marketplace, language=rules.language, sell_kindle=False,
                               sell_paperback=True)
    description = draft_description(facts)[: rules.description_max_chars]
    what = WHAT[facts.kind]
    if facts.kind == "coloring":
        notes.append("The description comes from the book itself: its design count, pattern styles, detail level, "
                     "trim size and paper. Read it and change anything you like.")
    else:
        notes.append("The description comes from the book itself: what is inside, how many, the level, the trim "
                     "size and paper. Read it and change anything you like.")
    keywords = draft_keywords(facts, rules)
    if facts.kind == "coloring":
        notes.append("Keywords are coloring-book phrases built from the book's pattern styles and detail level. "
                     "KDP allows up to 7; change them to the words your buyers would type.")
    else:
        notes.append(f"Keywords are phrases for {what} built from what is inside the book. KDP allows up to 7; "
                     "change them to the words your buyers would type.")
    competitors = _coloring_competitors(facts)
    research_cats = sorted({c.category for c in competitors if c.category})
    if research_cats:
        categories = research_cats[: rules.max_categories]
        notes.append(f"Categories come from {what} in your research. Check each one on KDP's category picker.")
    else:
        categories = _suggested(facts)[: rules.max_categories]
        notes.append(f"No {what} in your research, so the categories are common Amazon categories for {what}. "
                     "This app cannot see KDP's category list: pick the closest ones on KDP's category picker and "
                     "write your choices here.")
    price = None
    if facts.page_count:
        minimum = minimum_paperback_price(rules, facts.paper, facts.page_count, facts.trim_key)
        prices = [c.price_cents for c in competitors if c.price_cents and c.is_paperback is not False]
        mid = median_price(prices, rules.min_competitor_prices)
        if mid is not None:
            price = round(max(mid, minimum), 2)
            why = (f"the middle price of {len(prices)} {what} in your research (${mid:.2f}), not below KDP's "
                   "minimum.")
        else:
            # Full-color children's reference books sell higher.
            floor = 12.99 if facts.kind in PAGE_KINDS and pbk.is_color(facts.paper) else 6.99
            if facts.preset:  # an illustrated, guided journal is not priced like a plain notebook
                floor = 12.99 if pbk.is_color(facts.paper) else 9.99
            price = round(max(math.ceil(minimum + 2) - 0.01, floor), 2)
            why = (f"a starting point above KDP's minimum. Record a few {what} in the Market Scanner for a price "
                   "based on real books.")
        royalty = paperback_royalty(rules, price, facts.paper, facts.page_count, facts.trim_key)
        notes.append(f"Suggested paperback price: ${price:.2f} · KDP minimum about ${minimum:.2f} for "
                     f"{facts.page_count} pages · you earn about ${royalty:.2f} per sale. This is {why}")
    else:
        notes.append("Make the book files first, so the page count and the minimum price are known.")
    notes.append(low_content_note(facts.kind))
    update = {"description": description, "keywords": keywords, "categories": categories, "paperback_price": price}
    if facts.kind in PAGE_KINDS:
        low, high = WHY_AGES.get(facts.level, (8, 12))
        pictures = facts.kind == "why" or facts.pictures > 0
        update.update(reading_age_min=low, reading_age_max=high, ai_text=AIDisclosure.AI_GENERATED,
                      ai_images=AIDisclosure.AI_GENERATED if pictures else AIDisclosure.NONE)
        notes.append(f"Reading age {low} to {high} comes from the book's reading level. The AI answers start at "
                     "'AI-generated' for the text and the pictures; change them if that is not true of your book."
                     if pictures else
                     f"Reading age {low} to {high} comes from the book's reading level. The AI answers start at "
                     "'AI-generated' for the text and 'none' for the images, because the book has no pictures and "
                     "the app draws the cover with its own pattern code; change them if that is not true of your "
                     "book.")
    if facts.kind == "tracing":
        low, high = trl.preset(facts).ages
        update.update(reading_age_min=low, reading_age_max=high, ai_text=AIDisclosure.AI_GENERATED,
                      ai_images=AIDisclosure.AI_GENERATED)
        notes.append(f"Reading age {low} to {high} is the age these pages are made for. " + trl.AI_START)
    if facts.preset:
        update["ai_text"] = AIDisclosure.AI_GENERATED
        notes.append(djl.AI_START)
    data = data.model_copy(update=update)
    return Draft(listing=data, notes=notes + list(facts.notes))
