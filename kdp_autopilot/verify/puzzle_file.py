"""The print PDF of a puzzle book, solved from what is printed on its pages.

The maker of the book knows its own answers, so asking it again would prove nothing. This check forgets how the book was
made. It reads the letters, numbers and lines on the pages, solves every puzzle again and compares the result with the
answer pages at the back:

* a word search: every word of the printed list stands in the printed grid, once; the answer page shows the same grid
  and marks exactly those words;
* a sudoku: the printed numbers allow one solution only, and the answer page prints it;
* a maze: there is one way from the opening at the top to the one at the bottom, and the line on the answer page follows
  it through the same walls.
"""

from __future__ import annotations

import ctypes
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from kdp_autopilot.verify.contents import Book, FileReport
from kdp_autopilot.verify.model import ANSWERS, BLOCKER, Problem

_NAME = "The print PDF"


@dataclass
class Sheet:
    """One page: its characters (centre, baseline, size) and its straight lines (ends, width, grey)."""

    number: int
    text: str = ""
    chars: list[tuple[float, float, float, str]] = field(default_factory=list)
    lines: list[tuple[float, float, float, float, float, int]] = field(default_factory=list)


@dataclass
class Grid:
    rows: list[str]
    left: float  # centre of the first column
    top: float  # baseline of the first row
    cell: float
    size: float


def _read(path: Path) -> list[Sheet]:
    import pypdfium2.raw as raw

    from kdp_autopilot.production.page_images import _LOCK, _open

    out = []
    with _LOCK:
        doc = _open(path)
        try:
            for index in range(len(doc)):
                page = doc[index]
                sheet, text = Sheet(index + 1), page.get_textpage()
                sheet.text = text.get_text_range().replace("\r\n", "\n")
                box = [ctypes.c_double() for _ in range(4)]
                x, y = ctypes.c_double(), ctypes.c_double()
                for i in range(text.count_chars()):
                    ch = chr(raw.FPDFText_GetUnicode(text, i))
                    if ch.isspace() or not raw.FPDFText_GetCharBox(text, i, *box) or not raw.FPDFText_GetCharOrigin(text, i, x, y):
                        continue
                    sheet.chars.append(((box[0].value + box[1].value) / 2, y.value, raw.FPDFText_GetFontSize(text, i), ch))
                for thing in page.get_objects(filter=(raw.FPDF_PAGEOBJ_PATH,), max_depth=2):
                    if raw.FPDFPath_CountSegments(thing) != 2:
                        continue
                    ends = []
                    px, py = ctypes.c_float(), ctypes.c_float()
                    matrix = thing.get_matrix()
                    for k in range(2):
                        raw.FPDFPathSegment_GetPoint(raw.FPDFPath_GetPathSegment(thing, k), px, py)
                        ends += [matrix.a * px.value + matrix.c * py.value + matrix.e, matrix.b * px.value + matrix.d * py.value + matrix.f]
                    width = ctypes.c_float()
                    raw.FPDFPageObj_GetStrokeWidth(thing, width)
                    shade = [ctypes.c_uint() for _ in range(4)]
                    raw.FPDFPageObj_GetStrokeColor(thing, *shade)
                    sheet.lines.append((*ends, width.value * (abs(matrix.a) or 1), shade[0].value))
                text.close()
                page.close()
                out.append(sheet)
        finally:
            doc.close()
    return out


# --- word searches --------------------------------------------------------------------------------------------------------

def _grids(sheet: Sheet, wanted: str) -> list[Grid]:
    """Square blocks of evenly spaced single letters (or numbers)."""
    rows: dict[tuple[int, int], list] = defaultdict(list)
    for x, y, size, ch in sheet.chars:
        if re.fullmatch(wanted, ch):
            rows[round(y * 2), round(size * 4)].append((x, y, size, ch))
    runs = []
    for found in rows.values():
        found.sort()
        run = [found[0]]
        steps: list[float] = []
        for item in found[1:]:
            step = item[0] - run[-1][0]
            if steps and abs(step - steps[0]) > 0.35 * steps[0]:
                runs.append(run)
                run, steps = [item], []
            else:
                run.append(item)
                steps.append(step)
        runs.append(run)
    runs = [r for r in runs if len(r) >= 6 and (r[-1][0] - r[0][0]) / (len(r) - 1) > r[0][2] * 0.7]
    runs.sort(key=lambda r: (-r[0][1], r[0][0]))
    grids: list[list] = []
    for run in runs:
        cell = (run[-1][0] - run[0][0]) / (len(run) - 1)
        for block in grids:
            last = block[-1]
            if len(last) == len(run) and abs(last[0][0] - run[0][0]) < cell * 0.5 and abs(last[0][1] - run[0][1] - cell) < cell * 0.25:
                block.append(run)
                break
        else:
            grids.append([run])
    out = []
    for block in grids:
        if len(block) == len(block[0]):
            cell = (block[0][0][1] - block[-1][0][1]) / (len(block) - 1)
            middle = sum(r[0][0] for r in block) / len(block)
            out.append(Grid(["".join(c[3] for c in r) for r in block], middle, block[0][0][1], cell, block[0][0][2]))
    return sorted(out, key=lambda g: (-round(g.top / 40), g.left))


_WAYS = [(a, b) for a in (-1, 0, 1) for b in (-1, 0, 1) if a or b]


def places(rows: list[str], word: str) -> set[frozenset[tuple[int, int]]]:
    """Every place where a word stands in the grid (a word that reads the same backwards counts once)."""
    n, out = len(rows), set()
    for r in range(n):
        for c in range(n):
            if rows[r][c] != word[0]:
                continue
            for dr, dc in _WAYS:
                cells = [(r + dr * k, c + dc * k) for k in range(len(word))]
                if all(0 <= a < n and 0 <= b < n for a, b in (cells[0], cells[-1])) and all(rows[a][b] == ch for (a, b), ch in zip(cells, word, strict=True)):
                    out.add(frozenset(cells))
    return out


def _word_list(sheet: Sheet, grid: Grid) -> list[str]:
    """The words printed under the grid (a line with small words in it is the hint, not the list)."""
    below = grid.top - grid.cell * (len(grid.rows) - 0.4)
    lines: dict[int, list] = defaultdict(list)
    for x, y, size, ch in sheet.chars:
        if y < below:
            lines[round(y)].append((x, size, ch))
    out: list[str] = []
    for y in sorted(lines, reverse=True):
        row, words, before = sorted(lines[y]), [], None
        for x, size, ch in row:
            if before is None or x - before > size * 1.1 or (ch.isupper() and words and words[-1][-1].islower()):
                words.append(ch)
            else:
                words[-1] += ch
            before = x
        if words and all(w[0].isupper() and w.isalpha() for w in words):
            out += words
    return [w.upper() for w in out]


def _marked(sheet: Sheet, grid: Grid) -> list[str]:
    """The words that the thick grey lines of an answer cover."""
    n, out = len(grid.rows), []
    middle = grid.top + grid.size * 0.35  # from the baseline to the middle of a letter
    for x1, y1, x2, y2, width, shade in sheet.lines:
        if shade < 150 or not 0.5 * grid.cell < width < grid.cell:
            continue
        a, b = ((round((middle - y) / grid.cell), round((x - grid.left) / grid.cell)) for x, y in ((x1, y1), (x2, y2)))
        if not all(0 <= v < n for v in (*a, *b)):
            continue
        length = max(abs(a[0] - b[0]), abs(a[1] - b[1]))
        step = ((b[0] > a[0]) - (b[0] < a[0]), (b[1] > a[1]) - (b[1] < a[1]))
        out.append("".join(grid.rows[a[0] + step[0] * k][a[1] + step[1] * k] for k in range(length + 1)))
    return out


def _word_search(sheet: Sheet, grid: Grid, answer: tuple[Sheet, Grid] | None) -> tuple[list[str], int]:
    words, wrong = _word_list(sheet, grid), []
    if not words:
        return ["No list of words is printed under the grid."], 0
    for w in words:
        found = len(places(grid.rows, w))
        if found != 1:
            wrong.append(f"'{w}' is not in the grid." if not found else f"'{w}' stands in the grid {found} times.")
    if len(set(words)) != len(words):
        wrong.append("A word is printed twice in the list.")
    if answer is None:
        return [*wrong, "Its answer is not at the back of the book."], len(words)
    if answer[1].rows != grid.rows:
        wrong.append("The answer page shows another grid.")
    marked = _marked(*answer)
    want = sorted(min(w, w[::-1]) for w in words)
    if sorted(min(w, w[::-1]) for w in marked) != want:
        wrong.append("The answer page does not mark exactly the words of the list.")
    return wrong, len(words)


# --- sudoku ---------------------------------------------------------------------------------------------------------------

@dataclass
class Square:
    left: float
    bottom: float
    side: float


def _squares(sheet: Sheet) -> list[Square]:
    """The frames of the sudokus: twenty lines each."""
    tall = [x for x in sheet.lines if abs(x[0] - x[2]) < 0.5 and abs(x[1] - x[3]) > 60]
    groups: dict[tuple[int, int], list] = defaultdict(list)
    for x in tall:
        groups[round(min(x[1], x[3])), round(abs(x[1] - x[3]))].append(x[0])
    out = []
    for (bottom, side), xs in groups.items():
        xs = sorted(set(round(v, 1) for v in xs))
        while len(xs) >= 10:
            if abs(xs[9] - xs[0] - side) < 2:
                out.append(Square(xs[0], bottom, side))
                xs = xs[10:]
            else:
                xs = xs[1:]
    return sorted(out, key=lambda s: (-round(s.bottom / 40), s.left))


def _numbers(sheet: Sheet, square: Square) -> list[int]:
    cell, out = square.side / 9, [0] * 81
    for x, y, size, ch in sheet.chars:
        c, r = int((x - square.left) // cell), int((square.bottom + square.side - (y + size * 0.35)) // cell)
        if ch.isdigit() and 0 <= r < 9 and 0 <= c < 9 and square.left <= x <= square.left + square.side:
            out[r * 9 + c] = int(ch)
    return out


def _sudoku(sheet: Sheet, square: Square, answer: tuple[Sheet, Square] | None) -> list[str]:
    from kdp_autopilot.makers.puzzles import count_solutions

    given = _numbers(sheet, square)
    ways = count_solutions(list(given)) if any(given) else 2
    wrong = [] if ways == 1 else ["It has no solution."] if not ways else ["It has more than one solution."]
    if answer is None:
        return [*wrong, "Its answer is not at the back of the book."]
    full = _numbers(*answer)
    sets = [[r * 9 + c for c in range(9)] for r in range(9)] + [[r * 9 + c for r in range(9)] for c in range(9)]
    sets += [[(b // 3 * 3 + k // 3) * 9 + b % 3 * 3 + k % 3 for k in range(9)] for b in range(9)]
    if any(sorted(full[i] for i in group) != list(range(1, 10)) for group in sets):
        wrong.append("The printed answer breaks the rules of a sudoku.")
    elif any(g and g != f for g, f in zip(given, full, strict=True)):
        wrong.append("The printed answer belongs to another puzzle.")
    return wrong


# --- mazes ----------------------------------------------------------------------------------------------------------------

@dataclass
class Walls:
    left: float
    top: float
    cell: float
    cols: int
    rows: int
    walls: frozenset  # (row, col, "e" or "s"): a wall at the right of or under a square; row -1 is the top edge
    way: list[tuple[int, int]]  # the squares that the grey line goes through


def _mazes(sheet: Sheet) -> list[Walls]:
    dark = [x for x in sheet.lines if x[5] < 60]
    sides = sorted((x for x in dark if abs(x[0] - x[2]) < 0.5), key=lambda x: -abs(x[1] - x[3]))
    if not sides:
        return []
    out, used = [], []
    longest = abs(sides[0][1] - sides[0][3])
    long = [x for x in sides if abs(x[1] - x[3]) > longest * 0.7]
    long.sort(key=lambda x: (-round(max(x[1], x[3]) / 40), x[0]))
    for a, b in zip(long[::2], long[1::2], strict=False):
        left, right, low, high = a[0], b[0], min(a[1], a[3]), max(a[1], a[3])
        if right - left < 30 or any(abs(u - left) < 1 and abs(v - high) < 1 for u, v in used):
            continue
        used.append((left, high))
        inside = [x for x in sheet.lines if left - 3 <= (x[0] + x[2]) / 2 <= right + 3 and low - 40 <= (x[1] + x[3]) / 2 <= high + 40]
        short = [x for x in inside if x[5] < 60 and x is not a and x is not b]
        if not short:
            continue
        cell = min(max(abs(x[0] - x[2]), abs(x[1] - x[3])) for x in short)
        cols, rows = round((right - left) / cell), round((high - low) / cell)
        walls = set()
        for x1, y1, x2, y2, *_ in short:
            c, r = (min(x1, x2) - left) / cell, (high - max(y1, y2)) / cell
            walls.add((round(r) - 1, round(c), "s") if abs(y1 - y2) < 0.5 else (round(r), round(c) - 1, "e"))
        way: list[tuple[int, int]] = []
        for x1, y1, x2, y2, _, shade in inside:
            if shade < 60:
                continue
            for x, y in ((x1, y1), (x2, y2)):
                spot = int((high - y) // cell), int((x - left) // cell)
                if 0 <= spot[0] < rows and 0 <= spot[1] < cols and (not way or way[-1] != spot):
                    way.append(spot)
        out.append(Walls(left, high, cell, cols, rows, frozenset(walls), way))
    return out


def _open_ways(m: Walls) -> tuple[list[int], list[int], list[tuple[int, int]] | None, bool]:
    """(openings at the top, at the bottom, the way between them, whether it is the only one)."""
    top = [c for c in range(m.cols) if (-1, c, "s") not in m.walls]
    bottom = [c for c in range(m.cols) if (m.rows - 1, c, "s") not in m.walls]
    if len(top) != 1 or len(bottom) != 1:
        return top, bottom, None, False

    def next_to(r: int, c: int):
        if c + 1 < m.cols and (r, c, "e") not in m.walls:
            yield r, c + 1
        if c and (r, c - 1, "e") not in m.walls:
            yield r, c - 1
        if r + 1 < m.rows and (r, c, "s") not in m.walls:
            yield r + 1, c
        if r and (r - 1, c, "s") not in m.walls:
            yield r - 1, c
    start, goal = (0, top[0]), (m.rows - 1, bottom[0])
    came, todo, loops = {start: None}, [start], 0
    while todo:
        spot = todo.pop()
        for n in next_to(*spot):
            if n not in came:
                came[n] = spot
                todo.append(n)
            elif came[spot] != n:
                loops += 1
    if goal not in came:
        return top, bottom, None, False
    way, spot = [], goal
    while spot is not None:
        way.append(spot)
        spot = came[spot]
    return top, bottom, way[::-1], loops == 0


def _maze(maze: Walls, answer: Walls | None) -> list[str]:
    top, bottom, way, only = _open_ways(maze)
    if way is None:
        return ["There is no way through it."] if top and bottom else ["It has no opening."]
    wrong = [] if only else ["More than one way leads through it."]
    if answer is None:
        return [*wrong, "Its answer is not at the back of the book."]
    if (answer.cols, answer.rows, answer.walls) != (maze.cols, maze.rows, maze.walls):
        return [*wrong, "The answer page shows another maze."]
    if answer.way != way:
        wrong.append("The line on the answer page is not the way through.")
    return wrong


# --- the book -------------------------------------------------------------------------------------------------------------

_LABEL = re.compile(r"\bPuzzle\s+(\d{1,3})\b")


def check(path: Path, kinds: tuple[str, ...]) -> FileReport:
    """``kinds`` is what each puzzle of the book should be; everything else is read from the file."""
    book = Book("puzzles", _NAME)
    try:
        sheets = _read(path)
    except Exception as exc:  # noqa: BLE001
        return book.broken(str(exc)[:200])
    first_answers = next((s.number for s in sheets if re.search(r"^\s*Answers\s*$", s.text, re.M)), len(sheets) + 1)
    pages: dict[int, Sheet] = {}
    answers: dict[tuple[str, int], tuple] = {}
    for sheet in sheets[2:]:
        labels = [int(x) for x in _LABEL.findall(sheet.text)]
        if sheet.number < first_answers:
            if labels:
                pages.setdefault(labels[0], sheet)
            continue
        of = defaultdict(list)
        for n in sorted(labels):
            if 1 <= n <= len(kinds):
                of[kinds[n - 1]].append(n)
        shown = {"word_search": _grids(sheet, "[A-Z]") if of["word_search"] else [], "sudoku": _squares(sheet) if of["sudoku"] else [],
                 "maze": _mazes(sheet) if of["maze"] else []}
        for kind, numbers in of.items():
            for n, thing in zip(numbers, shown.get(kind, ()), strict=False):
                answers[kind, n] = (sheet, thing)
    counts, bad, words = defaultdict(int), [], 0
    for n, kind in enumerate(kinds, 1):
        sheet, answer = pages.get(n), answers.get((kind, n))
        counts[kind] += 1
        if sheet is None:
            wrong = ["Its page is missing."]
        elif kind == "word_search":
            grids = _grids(sheet, "[A-Z]")
            wrong, some = _word_search(sheet, grids[0], answer) if grids else (["Its grid can't be read."], 0)
            words += some
        elif kind == "sudoku":
            squares = _squares(sheet)
            wrong = _sudoku(sheet, squares[0], answer) if squares else ["Its frame can't be read."]
        else:
            mazes = _mazes(sheet)
            wrong = _maze(mazes[0], answer[1] if answer else None) if mazes else ["Its walls can't be read."]
        if wrong:
            bad.append(Problem("puzzle_wrong", ANSWERS, BLOCKER, f"Puzzle {n}: {wrong[0]}", "The buyer can't solve it, or finds the wrong answer.", "Make the book's files again.",
                               page=sheet.number if sheet else None, items=tuple(wrong), mark=f"puzzle {n}"))
    names = {"word_search": "word search", "sudoku": "sudoku", "maze": "maze"}
    of = {k: [p for p in bad if kinds[int(p.mark.split()[1]) - 1] == k] for k in counts}
    for kind, total in counts.items():
        right = total - len(of[kind])
        more = f"; {words} listed words were searched for in the grids" if kind == "word_search" else ""
        book.line(f"{names.get(kind, kind).capitalize()} puzzles and their answers", f"{right} of {total} were solved from the printed page and match the answer at the back{more}.", of[kind])
    return FileReport("puzzles", tuple(book.lines), tuple(book.problems), ("How hard or how nice a puzzle is, only a person can say.",),
                      {"pages": len(sheets), "puzzles": len(kinds), "right": len(kinds) - len(bad), "words": words})
