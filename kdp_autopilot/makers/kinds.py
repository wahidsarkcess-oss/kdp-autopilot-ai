"""The kinds of book made on their own pages: coloring books, puzzle books, journals or planners, and Why books.

All are stored in the ``coloring_books`` table (its ``kind`` column says which) and go through the same
steps: make the files, write the KDP listing, approve with the owner password, publish by hand, record sales.
This registry holds what differs: the words used on screen, the page types, the levels and the sizes offered.
"""

from __future__ import annotations

from dataclasses import dataclass

from kdp_autopilot.domain.enums import PaperType

COLORING, PUZZLE, JOURNAL, WHY = "coloring", "puzzle", "journal", "why"


@dataclass(frozen=True)
class KindInfo:
    key: str
    label: str  # "Puzzle book"
    plural: str  # "Puzzle books"
    page_key: str  # menu page where the owner makes this kind
    item: str  # one page of content: "design", "puzzle", "page"
    items: str
    level_word: str  # what the level choice is called on screen
    styles: tuple[tuple[str, str], ...]  # (key, label) of the page types
    levels: tuple[tuple[str, str], ...]
    trims: tuple[str, ...]
    papers: tuple[PaperType, ...]
    min_count: int
    max_count: int
    default_count: int
    default_level: str
    default_styles: tuple[str, ...]
    default_cover_style: str
    low_content: bool  # KDP's "low-content book" (journals, planners, notebooks)

    @property
    def style_labels(self) -> dict[str, str]:
        return dict(self.styles)

    @property
    def level_labels(self) -> dict[str, str]:
        return dict(self.levels)


_BW = (PaperType.BW_WHITE, PaperType.BW_CREAM)

KINDS: dict[str, KindInfo] = {
    COLORING: KindInfo(
        COLORING, "Coloring book", "Coloring books", "coloring-book", "design", "designs", "Detail level",
        (("mandala", "Mandalas"), ("geometric", "Geometric tiles"), ("doodle", "Doodle patterns"),
         ("quilt", "Quilt blocks")),
        (("easy", "Easy - big shapes and bold lines (children)"),
         ("medium", "Medium - more detail (teens and adults)"),
         ("detailed", "Detailed - fine lines and small shapes (adults)")),
        ("8.5x11", "8x10", "8.5x8.5", "8.25x8.25", "6x9"), _BW, 1, 100, 30, "medium", ("mandala",), "mandala",
        False),
    PUZZLE: KindInfo(
        PUZZLE, "Puzzle book", "Puzzle books", "puzzle-book", "puzzle", "puzzles", "Difficulty",
        (("word_search", "Word search"), ("sudoku", "Sudoku"), ("maze", "Mazes")),
        (("easy", "Easy - for beginners and children"), ("medium", "Medium - a good challenge"),
         ("hard", "Hard - for puzzle fans")),
        ("8.5x11", "8x10", "6x9"), _BW, 1, 200, 50, "medium", ("word_search",), "geometric", False),
    JOURNAL: KindInfo(
        JOURNAL, "Journal or planner", "Journals and planners", "journal-maker", "page", "pages", "Line spacing",
        (("lined", "Lined pages"), ("dotted", "Dot grid pages"), ("grid", "Graph paper (squares)"),
         ("daily", "Daily planner"), ("weekly", "Weekly planner"), ("gratitude", "Gratitude journal")),
        (("wide", "Wide - big spaces, easy to write in"), ("college", "College - the usual size"),
         ("narrow", "Narrow - more lines on a page")),
        ("6x9", "5.5x8.5", "7x10", "8x10", "8.5x11"), _BW, 22, 400, 120, "college", ("lined",), "doodle", True),
    # Full-color question-and-answer pages: the app lays out the words, the owner brings the pictures.
    WHY: KindInfo(
        WHY, "Why book", "Why books", "why-book", "question", "questions", "Reading age",
        (("question", "Question pages"),),
        (("young", "Ages 4-7 - short answers and big words"), ("older", "Ages 8-12 - fuller answers")),
        ("8.5x11", "8x10"), (PaperType.STANDARD_COLOR_WHITE, PaperType.PREMIUM_COLOR_WHITE), 1, 120, 35,
        "older", ("question",), "collage", False),
}
KIND_KEYS = tuple(KINDS)
# Colored pattern styles a cover can use (drawn by the coloring pattern engine).
COVER_STYLES = (("mandala", "Mandalas"), ("geometric", "Geometric tiles"), ("doodle", "Doodle patterns"),
                ("quilt", "Quilt blocks"))


def get_kind(key: str | None) -> KindInfo:
    try:
        return KINDS[key or COLORING]
    except KeyError:
        raise ValueError(f"Unknown book kind '{key}'") from None
