"""What the app itself can make for a planned book (a hint beside the owner's production feasibility rating).

The hint is shown as context and never scored: only the owner's own Production feasibility notes are scored.
"""

from __future__ import annotations

from kdp_autopilot.makers.designed.plans import preset_for
from kdp_autopilot.research.classify import mentions, product_group

PATTERN_WORDS = ("mandala", "pattern", "geometric", "doodle", "quilt", "tile", "abstract", "zentangle", "kaleidoscope")
PUZZLE_WORDS = ("word search", "wordsearch", "word find", "sudoku", "maze")


def feasibility_hints(product_type: str | None, subject: str | None) -> list[str]:
    """Plain lines on whether the app's makers can produce this kind of book. Empty when the kind is unknown."""
    kind = product_group(product_type)
    subject_text = (subject or "").strip()
    if kind == "coloring book":
        if not subject_text or mentions(subject_text, PATTERN_WORDS):
            return ["The app's Coloring book maker can make these pages: it draws mandalas, geometric tiles, "
                    "doodle patterns and quilt blocks"]
        return [f"The app's Coloring book maker draws patterns (mandalas, geometric tiles, doodles, quilt blocks), "
                f"not {subject_text}. Pages of {subject_text} would need line art from somewhere else"]
    if kind == "puzzle book":
        if mentions(f"{product_type} {subject_text}", ("crossword", "cryptogram", "kakuro", "nonogram", "logic")):
            return ["The app's Puzzle book maker makes word searches, sudoku and mazes only, so this kind of puzzle "
                    "would need another source"]
        return ["The app's Puzzle book maker makes word searches (with your own word lists), sudoku and mazes"]
    if kind in ("journal", "planner"):
        ready = preset_for(product_type, subject)
        more = (f". It has a ready-made designed journal for these readers: {ready.label.lower()}" if ready else
                ", and designed journals for nurses, new mothers, caregivers, long-term conditions and self-care")
        return ["The app's Journal and planner maker makes lined, dotted, grid, daily and weekly pages" + more]
    if kind == "sketchbook":
        return ["Blank pages can come from the Journal and planner maker; the app does not teach or draw art"]
    if kind == "picture book":
        return ["The app does not draw illustrations, so a picture book needs art from somewhere else. The text can "
                "be written on the Create a book page"]
    if kind == "activity book":
        if mentions(f"{product_type} {subject_text}", ("tracing", "handwriting", "pencil control", "letter", "alphabet",
                                                       "preschool", "number")):
            return ["The app's Tracing book maker makes lines, shapes, letters, numbers and first words to trace"]
        return ["Tracing pages can come from the Tracing book maker, and mazes and word searches from the Puzzle book "
                "maker. The app does not make other activity pages, such as dot to dot"]
    if kind in ("workbook", "cookbook"):
        return ["The text can be written on the Create a book page with Claude (copy and paste). "
                "The app makes no photos or diagrams"]
    return []
