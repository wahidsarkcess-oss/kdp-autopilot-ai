"""The page designs: one for each family of books. ``classic`` is the design of every book made before v0.37."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Layout:
    key: str
    label: str
    hint: str
    chapter_word: str  # printed above a chapter's title ("Chapter 3"); "" prints only the title
    indent: bool = False  # paragraphs start with an indent and stand close together (stories)
    justify: bool = True
    opener: str = "center"  # center (a story), left (a guide), band (a course book)
    drop: float = 0.16  # how far down the page a chapter starts
    running_heads: bool = True
    contents: bool = True
    sub_contents: bool = False  # the parts of a chapter are listed in the contents too
    spacing: float = 1.35  # line spacing used when the owner has not chosen one
    size: float = 11.0
    font: str = "lora"
    trim: str = "6x9"
    answer_line: float = 0.3  # inches between writing lines
    accent: str = "#1f5f8b"  # only used in a colour book
    picture_book: bool = False
    figure_word: str = "Figure"
    scene_break: str = "*   *   *"


LAYOUTS: dict[str, Layout] = {x.key: x for x in (
    Layout("classic", "Classic", "The plain design of books made before version 0.37.", ""),
    Layout("novel", "Novel", "Indented paragraphs, quiet chapter openings, names at the top of the page.", "Chapter", indent=True,
           opener="center", drop=0.2, spacing=1.38, trim="5.5x8.5"),
    Layout("stories", "Short stories", "Like a novel, with only the name of each story above it.", "", indent=True, opener="center",
           drop=0.2, spacing=1.38, trim="5.5x8.5"),
    Layout("nonfiction", "Non-fiction", "Clear headings, boxes for tips and warnings, chapter names at the top.", "Chapter",
           opener="left", drop=0.1, justify=False, spacing=1.4),
    Layout("textbook", "Course book", "Unit bands, numbered figures, roomy questions and key terms.", "Unit", opener="band", drop=0.0,
           justify=False, sub_contents=True, spacing=1.4, trim="7x10", accent="#1f5f8b"),
    Layout("workbook", "Workbook", "Large clear type, writing lines, tick boxes and space to work.", "", opener="band", drop=0.0,
           justify=False, spacing=1.45, size=12.0, font="fira", trim="8.5x11", answer_line=0.34, accent="#3a6b4f"),
    Layout("reference", "Reference", "Entries that are easy to find, with the section at the top of the page.", "", opener="left",
           drop=0.04, justify=False, spacing=1.32, size=10.5, sub_contents=False),
    Layout("childrens", "Picture book", "A picture on the left, a few large words on the right.", "", justify=False, running_heads=False,
           contents=False, spacing=1.5, size=20.0, font="fira", trim="8.5x8.5", picture_book=True),
)}


def get(key: str | None) -> Layout:
    return LAYOUTS.get(key or "classic", LAYOUTS["classic"])
