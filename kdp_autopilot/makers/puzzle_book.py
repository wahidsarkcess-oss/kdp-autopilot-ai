"""Puzzle book print interior: word search, sudoku and maze pages with the answers at the back.

Interior layout (paperback, no bleed, printed on both sides):

1. title page (with a small maze drawn from the title)
2. copyright page and how to play
3. puzzle 1, 4. puzzle 2, ... one puzzle per page, each with its number
then "Answers": the solutions, four to a page (two on small trims), in puzzle order,
then "Notes" pages to reach an even page count and the paper's minimum.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from pathlib import Path

from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers import puzzles as pz
from kdp_autopilot.makers import wordlists
from kdp_autopilot.makers.drawing import Item, Line, Rect, Text, fit_size
from kdp_autopilot.makers.layout import (
    BookText,
    PageFn,
    live_size,
    notes_page,
    render_pages,
    text_page,
    title_page,
)
from kdp_autopilot.production.fonts import FontFamily
from kdp_autopilot.production.kdp_specs import KdpSpec, TrimSize

FRONT_PAGES = 2  # title, copyright and how to play
TYPE_LABELS = {"word_search": "Word search", "sudoku": "Sudoku", "maze": "Maze"}
HOW_TO = {
    "word_search": "Word search: find every word from the list in the grid of letters and circle it. Words go "
                   "in straight lines.",
    "sudoku": "Sudoku: fill the empty squares so that every row, every column and every 3 x 3 box holds the "
              "numbers 1 to 9 once each. Each puzzle has one answer.",
    "maze": "Mazes: start at the opening at the top and find the one path to the opening at the bottom.",
}


@dataclass(frozen=True)
class PuzzlePage:
    kind: str  # word_search / sudoku / maze
    seed: int
    theme: str | None = None  # word search only


@dataclass(frozen=True)
class PuzzleContent:
    book: BookText
    level: str
    pages: tuple[PuzzlePage, ...]
    custom_words: tuple[str, ...] = ()


def answers_per_page(width_pt: float) -> int:
    return 4 if width_pt >= 5.5 * 72 else 2


def layout_counts(spec: KdpSpec, trim: TrimSize, puzzles: int, paper: PaperType) -> tuple[int, int, int]:
    """(total pages, answer pages, notes pages added) for a book with ``puzzles`` puzzles."""
    minimum = spec.paper[paper].min_pages
    # The live width barely changes with the page count (only the gutter grows), so two passes settle it.
    total = FRONT_PAGES + puzzles
    for _ in range(3):
        w, _ = live_size(spec, trim, max(total, minimum))
        answer_pages = math.ceil(puzzles / answers_per_page(w)) if puzzles else 0
        pages = FRONT_PAGES + puzzles + answer_pages
        padding = max(minimum - pages, 0)
        if (pages + padding) % 2:
            padding += 1
        total = pages + padding
    return total, answer_pages, padding


# ------------------------------------------------------------------------------------------ one puzzle

def words_for(page: PuzzlePage, custom: tuple[str, ...]) -> tuple[str, ...]:
    return pz.theme_words(page.theme or wordlists.THEME_KEYS[0], custom)


def subtitle_for(page: PuzzlePage, level: str) -> str:
    label = TYPE_LABELS[page.kind]
    if page.kind == "word_search":
        return f"{label}  -  {wordlists.theme_label(page.theme or wordlists.THEME_KEYS[0])}"
    return f"{label}  -  {level.capitalize()}"


def draw_word_search(ws: pz.WordSearch, w: float, h: float, family: FontFamily, *, solved: bool,
                     word_list: bool = True, note: str | None = None) -> list[Item]:
    items: list[Item] = []
    n = ws.size
    cols = 3 if w > 300 else 2
    rows_needed = math.ceil(len(ws.words) / cols)
    list_size = max(min(w / 30, 12), 8)
    list_h = (rows_needed * list_size * 1.5 + list_size) if word_list else 0
    note_h = 16 if note else 0
    side = min(w, h - list_h - note_h - 6)
    cell = side / n
    x0 = (w - side) / 2
    items.append(Rect(x0, 0, side, side, 1.0))
    if solved:
        for word, r, c, dr, dc in ws.placements:
            x1, y1 = x0 + (c + 0.5) * cell, (r + 0.5) * cell
            x2, y2 = x0 + (c + dc * (len(word) - 1) + 0.5) * cell, (r + dr * (len(word) - 1) + 0.5) * cell
            items.append(Line(x1, y1, x2, y2, cell * 0.72, 0.82, None, True))
    size = cell * 0.56
    for r, row in enumerate(ws.grid):
        for c, ch in enumerate(row):
            items.append(Text(x0 + (c + 0.5) * cell, (r + 0.5) * cell + size * 0.36, ch, size, "regular", "center"))
    y = side + 6
    if word_list:
        col_w = side / cols
        for k, word in enumerate(ws.words):
            col, row = divmod(k, rows_needed)
            tsize = fit_size(word.capitalize(), list_size, 6, col_w - 8, "regular", family)
            items.append(Text(x0 + col * col_w + 4, y + list_size * 1.2 + row * list_size * 1.5, word.capitalize(),
                              tsize))
        y += list_h
    if note:
        items.append(Text(w / 2, y + 10, note, fit_size(note, 9.5, 6, w, "italic", family), "italic", "center"))
    return items


def draw_sudoku(sd: pz.Sudoku, w: float, h: float, *, solved: bool, note: str | None = None) -> list[Item]:
    items: list[Item] = []
    note_h = 18 if note else 0
    side = min(w, h - note_h)
    cell = side / 9
    x0 = (w - side) / 2
    for k in range(10):
        thick = k % 3 == 0
        lw = max(side / 180, 1.2) if thick else max(side / 600, 0.45)
        items.append(Line(x0 + k * cell, 0, x0 + k * cell, side, lw))
        items.append(Line(x0, k * cell, x0 + side, k * cell, lw))
    size = cell * 0.58
    for i, given in enumerate(sd.puzzle):
        r, c = divmod(i, 9)
        value, gray, style = (given, 0.0, "bold") if given else ((sd.solution[i], 0.45, "regular") if solved
                                                                  else (0, 0, ""))
        if value:
            items.append(Text(x0 + (c + 0.5) * cell, (r + 0.5) * cell + size * 0.36, str(value), size, style,
                              "center", gray))
    if note:
        items.append(Text(w / 2, side + 14, note, min(9.5, w / 40), "italic", "center"))
    return items


def draw_maze(mz: pz.Maze, w: float, h: float, *, solved: bool, labels: bool = True) -> list[Item]:
    items: list[Item] = []
    if labels:
        label_h = 16
        cell = min(w / mz.cols, (h - 2 * label_h) / mz.rows)
    else:  # half a square above and below, for the answer line through the openings
        cell = min(w / mz.cols, h / (mz.rows + 1))
        label_h = cell / 2
    mw, mh = cell * mz.cols, cell * mz.rows
    x0, y0 = (w - mw) / 2, label_h + (h - 2 * label_h - mh) / 2
    lw = max(min(cell / 9, 2.0), 0.5)
    if solved:
        pts = [(x0 + (mz.entrance + 0.5) * cell, y0 - cell * 0.3)]
        pts += [(x0 + (c + 0.5) * cell, y0 + (r + 0.5) * cell) for r, c in mz.path]
        pts.append((x0 + (mz.exit + 0.5) * cell, y0 + mh + cell * 0.3))
        for (ax, ay), (bx, by) in itertools.pairwise(pts):
            items.append(Line(ax, ay, bx, by, cell * 0.32, 0.6, None, True))
    # Outer walls with the two openings.
    for c in range(mz.cols):
        if c != mz.entrance:
            items.append(Line(x0 + c * cell, y0, x0 + (c + 1) * cell, y0, lw, 0.0, None, True))
        if c != mz.exit:
            items.append(Line(x0 + c * cell, y0 + mh, x0 + (c + 1) * cell, y0 + mh, lw, 0.0, None, True))
    items.append(Line(x0, y0, x0, y0 + mh, lw, 0.0, None, True))
    items.append(Line(x0 + mw, y0, x0 + mw, y0 + mh, lw, 0.0, None, True))
    for r in range(mz.rows):
        for c in range(mz.cols):
            i = r * mz.cols + c
            x, y = x0 + c * cell, y0 + r * cell
            if c < mz.cols - 1 and mz.east[i]:
                items.append(Line(x + cell, y, x + cell, y + cell, lw, 0.0, None, True))
            if r < mz.rows - 1 and mz.south[i]:
                items.append(Line(x, y + cell, x + cell, y + cell, lw, 0.0, None, True))
    if labels:
        size = min(11, max(label_h * 0.7, 7))
        for word, column, y in (("Start", mz.entrance, y0 - 5), ("Finish", mz.exit, y0 + mh + size + 3)):
            half = len(word) * size * 0.36  # a little more than half the word's width
            x = min(max(x0 + (column + 0.5) * cell, half), w - half)
            items.append(Text(x, y, word, size, "bold", "center"))
    return items


def draw_puzzle(page: PuzzlePage, level: str, w: float, h: float, family: FontFamily, *, solved: bool = False,
                custom: tuple[str, ...] = (), compact: bool = False) -> list[Item]:
    """One puzzle (or its answer when ``solved``) filling a ``w`` x ``h`` box."""
    pad = 2.0  # keeps the half of every line width that sits outside a shape inside the box
    return [_move(i, pad, pad) for i in _draw_puzzle(page, level, w - 2 * pad, h - 2 * pad, family, solved=solved,
                                                      custom=custom, compact=compact)]


def _draw_puzzle(page: PuzzlePage, level: str, w: float, h: float, family: FontFamily, *, solved: bool,
                 custom: tuple[str, ...], compact: bool) -> list[Item]:
    if page.kind == "word_search":
        ws = pz.word_search(page.seed, level, words_for(page, custom))
        note = None if compact else pz.WORD_SEARCH_LEVELS[level].note
        return draw_word_search(ws, w, h, family, solved=solved, word_list=not compact, note=note)
    if page.kind == "sudoku":
        note = None if compact else "Every row, column and 3 x 3 box holds 1 to 9 once."
        return draw_sudoku(pz.sudoku(page.seed, level), w, h, solved=solved, note=note)
    if page.kind == "maze":
        cols, rows = pz.maze_shape(level, w, h - (0 if compact else 32))
        return draw_maze(pz.maze(page.seed, level, cols, rows), w, h, solved=solved, labels=not compact)
    raise ValueError(f"Unknown puzzle type '{page.kind}'")


def puzzle_page(number: int, page: PuzzlePage, level: str, family: FontFamily, custom: tuple[str, ...]) -> PageFn:
    def draw(w: float, h: float) -> list[Item]:
        items: list[Item] = [Text(w / 2, 22, f"Puzzle {number}", 20, "display", "center"),
                             Text(w / 2, 40, subtitle_for(page, level), 11, "italic", "center")]
        top = 56
        items += [_move(i, 0, top) for i in draw_puzzle(page, level, w, h - top, family, custom=custom)]
        return items

    return draw


def answers_page(first: int, pages: list[PuzzlePage], level: str, family: FontFamily, custom: tuple[str, ...],
                 per_page: int, heading: bool) -> PageFn:
    def draw(w: float, h: float) -> list[Item]:
        items: list[Item] = []
        top = 34 if heading else 0
        if heading:
            items.append(Text(w / 2, 22, "Answers", 20, "display", "center"))
        cols = 2 if per_page == 4 else 1
        rows = 2
        gap = 16
        cw, ch = (w - gap * (cols - 1)) / cols, (h - top - gap * (rows - 1)) / rows
        for k, page in enumerate(pages):
            r, c = divmod(k, cols)
            x, y = c * (cw + gap), top + r * (ch + gap)
            items.append(Text(x + cw / 2, y + 12, f"Puzzle {first + k}", 11, "bold", "center"))
            art = draw_puzzle(page, level, cw, ch - 20, family, solved=True, custom=custom, compact=True)
            items += [_move(i, x, y + 20) for i in art]
        return items

    return draw


def _move(item: Item, dx: float, dy: float) -> Item:
    from kdp_autopilot.makers.drawing import shift

    return shift(item, dx, dy)


def title_decoration(title: str, family: FontFamily):
    seed = sum(ord(ch) * (i + 1) for i, ch in enumerate(title)) or 1

    def draw(w: float, h: float) -> list[Item]:
        cols, rows = 9, 9
        return draw_maze(pz.maze(seed, "easy", cols, rows), w, h, solved=False, labels=False)

    return draw


def how_to_page(content: PuzzleContent, family: FontFamily) -> PageFn:
    book = content.book
    kinds = list(dict.fromkeys(p.kind for p in content.pages))
    blocks: list[tuple[str, float, str]] = [
        ("bold", 11, f"Copyright (c) {book.year} {book.copyright_holder}. All rights reserved."),
        ("regular", 9.5, "No part of this book may be copied or shared in any form without written permission "
                         "from the copyright holder, except for solving the puzzles for personal use."),
        ("bold", 13, "How to play"),
    ]
    blocks += [("regular", 10.5, HOW_TO[k]) for k in kinds]
    blocks.append(("regular", 10.5, "The answers to every puzzle are at the back of the book."))
    return text_page(blocks, family, start=0.1)


# ------------------------------------------------------------------------------------------ the book

def build_pages(content: PuzzleContent, spec: KdpSpec, trim: TrimSize, paper: PaperType,
                family: FontFamily) -> tuple[list[PageFn], int, list[str]]:
    if not content.pages:
        raise ValueError("The book has no puzzles.")
    total, answer_pages, padding = layout_counts(spec, trim, len(content.pages), paper)
    w, _ = live_size(spec, trim, total)
    per = answers_per_page(w)
    pages: list[PageFn] = [title_page(content.book, family, title_decoration(content.book.title, family)),
                           how_to_page(content, family)]
    for k, page in enumerate(content.pages, start=1):
        pages.append(puzzle_page(k, page, content.level, family, content.custom_words))
    for a in range(answer_pages):
        chunk = list(content.pages[a * per:(a + 1) * per])
        pages.append(answers_page(a * per + 1, chunk, content.level, family, content.custom_words, per, a == 0))
    pages += [notes_page(family)] * padding
    notes = []
    if padding:
        notes.append(f"{padding} Notes page(s) were added at the end to make an even page count of at least "
                     f"{spec.paper[paper].min_pages} pages.")
    assert len(pages) == total
    return pages, padding, notes


def render_interior(path: Path, content: PuzzleContent, spec: KdpSpec, *, trim: TrimSize, paper: PaperType,
                    family: FontFamily):
    pages, padding, notes = build_pages(content, spec, trim, paper, family)
    return render_pages(path, content.book, spec, trim=trim, paper=paper, family=family, pages=pages,
                        creator="KDP Autopilot AI puzzle book maker", padded_pages=padding, notes=notes)
