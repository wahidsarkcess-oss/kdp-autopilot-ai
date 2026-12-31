"""Puzzle book print interior: word search, sudoku and maze pages with the answers at the back.

Interior layout (paperback, no bleed, printed on both sides):

1. title page (with a small maze drawn from the title)
2. copyright page and how to play
3. puzzle 1, 4. puzzle 2, ... one puzzle per page, each with its number
then "Answers": the solutions, four to a page (two on small trims), in puzzle order,
then "Notes" pages to reach an even page count and the paper's minimum.

A large-print book (v0.30) has the same order. All of its text is at least 18 point and black, in a plain letter; the
word searches have fewer and bigger squares, the mazes wider paths, and the answers two rows to a page: one word
search in a row, or two sudoku or mazes side by side. See ``makers.large_print`` for the standard.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers import puzzles as pz
from kdp_autopilot.makers import large_print as lp
from kdp_autopilot.makers import wordlists
from kdp_autopilot.makers.drawing import Item, Line, Rect, Text, fit_size, text_width
from kdp_autopilot.makers.layout import (
    BookText,
    PageFn,
    live_size,
    notes_page,
    paragraph,
    render_pages,
    text_page,
    title_lines,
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
    large: bool = False  # large print

    @property
    def kinds(self) -> tuple[str, ...]:
        return tuple(p.kind for p in self.pages)


def answers_per_page(width_pt: float) -> int:
    return 4 if width_pt >= 5.5 * 72 else 2


def large_answer_pages(kinds: Sequence[str]) -> list[list[list[int]]]:
    """Large print: pages of two rows, a row being one word search or up to two sudoku or mazes, in puzzle order."""
    rows: list[list[int]] = []
    for i, kind in enumerate(kinds):
        if kind != "word_search" and rows and len(rows[-1]) == 1 and kinds[rows[-1][0]] != "word_search":
            rows[-1].append(i)
        else:
            rows.append([i])
    return [rows[i:i + 2] for i in range(0, len(rows), 2)]


def layout_counts(spec: KdpSpec, trim: TrimSize, kinds: Sequence[str], paper: PaperType,
                  large: bool = False) -> tuple[int, int, int]:
    """(total pages, answer pages, notes pages added) for a book with puzzles of these kinds, in order."""
    puzzles = len(kinds)
    minimum = spec.paper[paper].min_pages
    # The live width barely changes with the page count (only the gutter grows), so two passes settle it.
    total = FRONT_PAGES + puzzles
    for _ in range(3):
        w, _ = live_size(spec, trim, max(total, minimum))
        answer_pages = (len(large_answer_pages(kinds)) if large else
                        math.ceil(puzzles / answers_per_page(w)) if puzzles else 0)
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


def draw_sudoku(sd: pz.Sudoku, w: float, h: float, *, solved: bool, note: str | None = None,
                large: bool = False) -> list[Item]:
    items: list[Item] = []
    note_h = (32 if large else 18) if note else 0
    side = min(w, h - note_h)
    cell = side / 9
    x0 = (w - side) / 2
    for k in range(10):
        thick = k % 3 == 0
        lw = max(side / 180, 1.2) if thick else max(side / 600, 0.45)
        if large:
            lw = max(side / 150, 2.2) if thick else max(side / 420, 0.9)
        items.append(Line(x0 + k * cell, 0, x0 + k * cell, side, lw))
        items.append(Line(x0, k * cell, x0 + side, k * cell, lw))
    size = max(cell * 0.6, lp.POINTS) if large else cell * 0.58
    filled = 0.0 if large else 0.45  # gray numbers are hard to read with low vision
    for i, given in enumerate(sd.puzzle):
        r, c = divmod(i, 9)
        value, gray, style = (given, 0.0, "bold") if given else ((sd.solution[i], filled, "regular") if solved
                                                                  else (0, 0, ""))
        if value:
            items.append(Text(x0 + (c + 0.5) * cell, (r + 0.5) * cell + size * 0.36, str(value), size, style,
                              "center", gray))
    if note and large:
        items.append(Text(w / 2, side + 26, note, lp.POINTS, "regular", "center"))
    elif note:
        items.append(Text(w / 2, side + 14, note, min(9.5, w / 40), "italic", "center"))
    return items


def draw_maze(mz: pz.Maze, w: float, h: float, *, solved: bool, labels: bool = True,
              large: bool = False) -> list[Item]:
    items: list[Item] = []
    if labels:
        label_h = _maze_label(large)
        cell = min(w / mz.cols, (h - 2 * label_h) / mz.rows)
    else:  # half a square above and below, for the answer line through the openings
        cell = min(w / mz.cols, h / (mz.rows + 1))
        label_h = cell / 2
    mw, mh = cell * mz.cols, cell * mz.rows
    x0, y0 = (w - mw) / 2, label_h + (h - 2 * label_h - mh) / 2
    lw = max(min(cell / 9, 3.0), 1.4) if large else max(min(cell / 9, 2.0), 0.5)
    if solved:
        pts = [(x0 + (mz.entrance + 0.5) * cell, y0 - cell * 0.3)]
        pts += [(x0 + (c + 0.5) * cell, y0 + (r + 0.5) * cell) for r, c in mz.path]
        pts.append((x0 + (mz.exit + 0.5) * cell, y0 + mh + cell * 0.3))
        for (ax, ay), (bx, by) in itertools.pairwise(pts):
            items.append(Line(ax, ay, bx, by, cell * 0.32, 0.45 if large else 0.6, None, True))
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
        size = 20 if large else min(11, max(label_h * 0.7, 7))
        for word, column, y in (("Start", mz.entrance, y0 - 5), ("Finish", mz.exit, y0 + mh + size + 3)):
            half = len(word) * size * 0.36  # a little more than half the word's width
            x = min(max(x0 + (column + 0.5) * cell, half), w - half)
            items.append(Text(x, y, word, size, "bold", "center"))
    return items


def _maze_label(large: bool) -> float:
    """Room for "Start" above a maze and for "Finish" below it."""
    return 28.0 if large else 16.0


PAD = 2.0  # keeps the half of every line width that sits outside a shape inside the box


def head_height(large: bool) -> float:
    """The room for the puzzle number and the kind of puzzle at the top of its page."""
    return 66.0 if large else 56.0


def page_maze_shape(level: str, w: float, h: float, large: bool = False) -> tuple[int, int]:
    """Columns and rows of the mazes of a book with this live page size. The answers must use the same numbers: another
    number of rows makes another maze (before v0.30 the answers worked it out from their own, smaller box)."""
    return pz.maze_shape(level, w - 2 * PAD, h - head_height(large) - 2 * PAD - 2 * _maze_label(large), large)


def draw_puzzle(page: PuzzlePage, level: str, w: float, h: float, family: FontFamily, *, maze: tuple[int, int],
                solved: bool = False, custom: tuple[str, ...] = (), compact: bool = False,
                large: bool = False) -> list[Item]:
    """One puzzle (or its answer when ``solved``) filling a ``w`` x ``h`` box. ``maze`` is the book's maze shape."""
    return [_move(i, PAD, PAD) for i in _draw_puzzle(page, level, w - 2 * PAD, h - 2 * PAD, family, maze=maze,
                                                      solved=solved, custom=custom, compact=compact, large=large)]


def _draw_puzzle(page: PuzzlePage, level: str, w: float, h: float, family: FontFamily, *, maze: tuple[int, int],
                 solved: bool, custom: tuple[str, ...], compact: bool, large: bool) -> list[Item]:
    if page.kind == "word_search":
        ws = pz.word_search(page.seed, level, words_for(page, custom), large)
        note = None if compact else pz.word_search_level(level, large).note
        if large:
            return draw_large_word_search(ws, w, h, family, solved=solved, note=note)
        return draw_word_search(ws, w, h, family, solved=solved, word_list=not compact, note=note)
    if page.kind == "sudoku":
        note = None if compact else "Every row, column and 3 x 3 box holds 1 to 9 once."
        return draw_sudoku(pz.sudoku(page.seed, level), w, h, solved=solved, note=note, large=large)
    if page.kind == "maze":
        return draw_maze(pz.maze(page.seed, level, *maze), w, h, solved=solved, labels=not compact, large=large)
    raise ValueError(f"Unknown puzzle type '{page.kind}'")


def puzzle_page(number: int, page: PuzzlePage, level: str, family: FontFamily, custom: tuple[str, ...],
                large: bool = False) -> PageFn:
    def draw(w: float, h: float) -> list[Item]:
        if large:
            items: list[Item] = [Text(w / 2, 26, f"Puzzle {number}", 28, "display", "center"),
                                 Text(w / 2, 50, subtitle_for(page, level).replace("  -  ", ": "), lp.POINTS, "regular",
                                      "center")]
        else:
            items = [Text(w / 2, 22, f"Puzzle {number}", 20, "display", "center"),
                     Text(w / 2, 40, subtitle_for(page, level), 11, "italic", "center")]
        top = head_height(large)
        items += [_move(i, 0, top) for i in draw_puzzle(page, level, w, h - top, family, custom=custom, large=large,
                                                        maze=page_maze_shape(level, w, h, large))]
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
            art = draw_puzzle(page, level, cw, ch - 20, family, solved=True, custom=custom, compact=True,
                              maze=page_maze_shape(level, w, h))
            items += [_move(i, x, y + 20) for i in art]
        return items

    return draw


def _loop(x1: float, y1: float, x2: float, y2: float, radius: float) -> list[Item]:
    """A closed line around two points, like a word circled with a pen."""
    turn = math.atan2(y2 - y1, x2 - x1)
    points = [(cx + radius * math.cos(a), cy + radius * math.sin(a))
              for cx, cy, start in ((x2, y2, turn - math.pi / 2), (x1, y1, turn + math.pi / 2))
              for a in (start + math.pi * k / 10 for k in range(11))]
    return [Line(*a, *b, 1.0, 0.3, None, True) for a, b in itertools.pairwise([*points, points[0]])]


def draw_large_word_search(ws: pz.WordSearch, w: float, h: float, family: FontFamily, *, solved: bool,
                           note: str | None = None) -> list[Item]:
    """The grid as big as the page allows, then the words in 20 point. The answer is the grid alone."""
    items: list[Item] = []
    size, line_h, gap = 20.0, 27.0, 26.0
    words = [word.capitalize() for word in ws.words]
    widest = max(text_width(word, size, "regular", family) for word in words)
    cols = 1 if solved else max(min(int((w + gap) / (widest + gap)), 3), 1)
    rows = math.ceil(len(words) / cols)
    below = 0 if solved else 12 + rows * line_h + (32 if note else 0)
    side = min(w, h - below)
    cell = side / ws.size
    x0 = (w - side) / 2
    items.append(Rect(x0, 0, side, side, 2.0))
    found: set[tuple[int, int]] = set()
    if solved:
        loops: list[Item] = []
        for word, r, c, dr, dc in ws.placements:
            last = len(word) - 1
            found |= {(r + dr * k, c + dc * k) for k in range(len(word))}
            ends = (x0 + (c + 0.5) * cell, (r + 0.5) * cell, x0 + (c + dc * last + 0.5) * cell,
                    (r + dr * last + 0.5) * cell)
            items.append(Line(*ends, cell * 0.76, 0.87, None, True))
            loops += _loop(*ends, cell * 0.38)
        items += loops  # a line around every word, so words that cross can still be told apart
    letter = max(min(cell * 0.64, 30.0), lp.POINTS)
    for r, row in enumerate(ws.grid):
        for c, ch in enumerate(row):
            items.append(Text(x0 + (c + 0.5) * cell, (r + 0.5) * cell + letter * 0.345, ch, letter,
                              "bold" if (r, c) in found else "regular", "center"))
    if solved:
        return items
    col_w = min(widest + gap, (w + gap) / cols)
    left = (w - (col_w * cols - gap)) / 2
    for k, word in enumerate(words):
        col, row = divmod(k, rows)
        items.append(Text(left + col * col_w, side + 12 + 20 + row * line_h, word, size))
    if note:
        items.append(Text(w / 2, side + 12 + rows * line_h + 26, note, lp.POINTS, "regular", "center"))
    return items


def large_answers_page(rows: list[list[int]], content: PuzzleContent, family: FontFamily, heading: bool) -> PageFn:
    def draw(w: float, h: float) -> list[Item]:
        items: list[Item] = []
        top = 46 if heading else 0
        if heading:
            items.append(Text(w / 2, 26, "Answers", 28, "display", "center"))
        gap = 22
        ch = (h - top - gap) / 2
        maze = page_maze_shape(content.level, w, h, True)
        for r, row in enumerate(rows):
            y = top + r * (ch + gap)
            if content.pages[row[0]].kind == "word_search":  # its number stands beside it, so the grid can be bigger
                items += [Text(0, y + 22, "Puzzle", 22, "bold"), Text(0, y + 50, str(row[0] + 1), 28, "bold")]
                boxes = [((w - ch) / 2 if (w - ch) / 2 >= 84 else w - ch, y, ch, ch)]
            else:
                cw = (w - gap) / 2
                left = 0 if len(row) == 2 else (w - cw) / 2
                boxes = [(left + k * (cw + gap), y + 30, cw, ch - 30) for k in range(len(row))]
                items += [Text(bx + cw / 2, y + 20, f"Puzzle {i + 1}", 20, "bold", "center")
                          for i, (bx, *_) in zip(row, boxes)]
            for i, (bx, by, bw, bh) in zip(row, boxes):
                art = draw_puzzle(content.pages[i], content.level, bw, bh, family, solved=True, compact=True, large=True,
                                  custom=content.custom_words, maze=maze)
                items += [_move(item, bx, by) for item in art]
        return items

    return draw


def _move(item: Item, dx: float, dy: float) -> Item:
    from kdp_autopilot.makers.drawing import shift

    return shift(item, dx, dy)


def title_decoration(title: str, family: FontFamily, content: PuzzleContent | None = None):
    """A small puzzle for the title page: a maze, or a solved word search in a book that holds nothing else."""
    seed = sum(ord(ch) * (i + 1) for i, ch in enumerate(title)) or 1
    if content is not None and set(content.kinds) == {"word_search"}:
        words = words_for(content.pages[0], content.custom_words)

        def grid(w: float, h: float) -> list[Item]:
            return draw_word_search(pz.word_search(seed, "easy", words, True), w, h, family, solved=True, word_list=False)

        return grid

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


def large_title_page(book: BookText, family: FontFamily, content: PuzzleContent | None = None) -> PageFn:
    maze = title_decoration(book.title, family, content)

    def centered(text: str, y: float, w: float, size: float, style: str) -> tuple[list[Item], float]:
        return paragraph(text, 0, y, w, size, family, style=style, leading=1.25, align="center")

    def draw(w: float, h: float) -> list[Item]:
        lines, size = title_lines(book.title, w, 46, 24, 3, "display", family)
        items: list[Item] = []
        y = h * 0.12
        for line in lines:
            items.append(Text(w / 2, y, line, size, "display", "center"))
            y += size * 1.2
        if book.subtitle:
            more, y = centered(book.subtitle, y + 6, w, 20 if len(book.subtitle) < 120 else lp.POINTS, "regular")
            items += more
        if not lp.claims(book.title, book.subtitle):
            items.append(Text(w / 2, y + 12, "Large print", 22, "bold", "center"))
            y += 32
        author, _ = centered(book.author, 0, w, 22 if len(book.author) < 60 else lp.POINTS, "regular")
        first = h - 6 - author[-1].y
        items += [_move(i, 0, first) for i in author]
        room = first - 40 - y - 10
        side = min(w * 0.7, room)
        if side > 60:
            items += [_move(i, (w - side) / 2, y + 10 + (room - side) / 2) for i in maze(side, side)]
        return items

    return draw


def large_how_to_page(content: PuzzleContent, family: FontFamily) -> PageFn:
    book = content.book
    size = lp.POINTS
    blocks: list[tuple[str, float, str]] = [
        ("bold", 26, "How to play"), *(("regular", size, HOW_TO[k]) for k in dict.fromkeys(content.kinds)),
        ("regular", size, "The answers to every puzzle are at the back of the book."),
        ("bold", size, f"Copyright (c) {book.year} {book.copyright_holder}. All rights reserved."),
        ("regular", size, "Please don't copy or share any part of this book without written permission."),
    ]
    return text_page(blocks, family, start=0.0, leading=1.3)


# ------------------------------------------------------------------------------------------ the book

def build_pages(content: PuzzleContent, spec: KdpSpec, trim: TrimSize, paper: PaperType,
                family: FontFamily) -> tuple[list[PageFn], int, list[str]]:
    if not content.pages:
        raise ValueError("The book has no puzzles.")
    large = content.large
    total, answer_pages, padding = layout_counts(spec, trim, content.kinds, paper, large)
    pages: list[PageFn] = ([large_title_page(content.book, family, content), large_how_to_page(content, family)] if large else
                           [title_page(content.book, family, title_decoration(content.book.title, family, content)),
                            how_to_page(content, family)])
    for k, page in enumerate(content.pages, start=1):
        pages.append(puzzle_page(k, page, content.level, family, content.custom_words, large))
    if large:
        for a, rows in enumerate(large_answer_pages(content.kinds)):
            pages.append(large_answers_page(rows, content, family, a == 0))
    else:
        w, _ = live_size(spec, trim, total)
        per = answers_per_page(w)
        for a in range(answer_pages):
            chunk = list(content.pages[a * per:(a + 1) * per])
            pages.append(answers_page(a * per + 1, chunk, content.level, family, content.custom_words, per, a == 0))
    pages += [notes_page(family, large=large)] * padding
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
