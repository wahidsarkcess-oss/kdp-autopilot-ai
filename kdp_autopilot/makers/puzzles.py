"""Puzzle generators: word search, sudoku and mazes. No AI and no internet: each puzzle is worked out by the
app from a seed number, so the same seed always gives the same puzzle and its answer.

* **Word search** - words from a built-in theme list (or the owner's own words) are hidden in a letter grid.
  Every word is checked to appear exactly once, so the answer key is never wrong.
* **Sudoku** - a full 9 x 9 grid is made, then numbers are taken away one by one while the puzzle still has
  exactly one solution (checked by a solver after every step).
* **Maze** - a "perfect" maze (exactly one path between any two squares) made by a depth-first walk; the
  answer is the one path from the entrance at the top to the exit at the bottom.
"""

from __future__ import annotations

import random
import string
from collections import deque
from dataclasses import dataclass
from functools import lru_cache

from kdp_autopilot.makers import wordlists

PUZZLE_VERSION = 1

ALL_DIRECTIONS = ((0, 1), (1, 0), (1, 1), (-1, 1), (0, -1), (-1, 0), (-1, -1), (1, -1))


# ------------------------------------------------------------------------------------------ word search

@dataclass(frozen=True)
class WordSearchLevel:
    size: int
    words: int
    directions: tuple[tuple[int, int], ...]
    note: str


WORD_SEARCH_LEVELS = {
    "easy": WordSearchLevel(11, 10, ((0, 1), (1, 0)), "Words go across (left to right) and down."),
    "medium": WordSearchLevel(13, 14, ((0, 1), (1, 0), (1, 1), (-1, 1)),
                              "Words go across, down and on the diagonal."),
    "hard": WordSearchLevel(15, 18, ALL_DIRECTIONS, "Words go in every direction, also backwards."),
}


# Large print: fewer, bigger squares, so the letters, the word list and the title all stay at 18 point or more.
LARGE_WORD_SEARCH_LEVELS = {
    "easy": WordSearchLevel(10, 10, ((0, 1), (1, 0)), WORD_SEARCH_LEVELS["easy"].note),
    "medium": WordSearchLevel(12, 12, ((0, 1), (1, 0), (1, 1), (-1, 1)), WORD_SEARCH_LEVELS["medium"].note),
    "hard": WordSearchLevel(13, 15, ALL_DIRECTIONS, WORD_SEARCH_LEVELS["hard"].note),
}


def word_search_level(level: str, large: bool = False) -> WordSearchLevel:
    return (LARGE_WORD_SEARCH_LEVELS if large else WORD_SEARCH_LEVELS)[level]


@dataclass(frozen=True)
class WordSearch:
    size: int
    grid: tuple[str, ...]  # one string per row
    words: tuple[str, ...]  # the hidden words, A to Z
    placements: tuple[tuple[str, int, int, int, int], ...]  # word, row, column, row step, column step


def _occurrences(grid: list[list[str]], word: str) -> int:
    n = len(grid)
    found = 0
    for r in range(n):
        for c in range(n):
            if grid[r][c] != word[0]:
                continue
            for dr, dc in ALL_DIRECTIONS:
                er, ec = r + dr * (len(word) - 1), c + dc * (len(word) - 1)
                if not (0 <= er < n and 0 <= ec < n):
                    continue
                if all(grid[r + dr * k][c + dc * k] == word[k] for k in range(len(word))):
                    found += 1
    # A word that reads the same backwards (a palindrome) is found twice in the same place.
    return found // 2 if word == word[::-1] else found


def _pick_words(pool: list[str], count: int, size: int, rng: random.Random) -> list[str]:
    candidates = [w for w in dict.fromkeys(pool) if 3 <= len(w) <= size]
    rng.shuffle(candidates)
    # Longer words first make a better grid, then shorter ones fill the gaps.
    chosen: list[str] = []
    for word in candidates:
        if len(chosen) >= count:
            break
        if any(word in other or other in word for other in chosen):
            continue  # one word inside another would be found twice
        chosen.append(word)
    return sorted(chosen, key=len, reverse=True)


@lru_cache(maxsize=512)
def word_search(seed: int, level: str, words: tuple[str, ...], large: bool = False) -> WordSearch:
    """A word search with up to the level's number of words from ``words``."""
    spec = word_search_level(level, large)
    n = spec.size
    for attempt in range(40):
        rng = random.Random(f"wordsearch:{seed}:{level}:{attempt}" + (":large" if large else ""))
        wanted = _pick_words(list(words), spec.words, n, rng)
        if not wanted:
            break  # every word is longer than the grid is wide
        grid = [[""] * n for _ in range(n)]
        placed: list[tuple[str, int, int, int, int]] = []
        for word in wanted:
            spots = []
            for dr, dc in spec.directions:
                for r in range(n):
                    for c in range(n):
                        er, ec = r + dr * (len(word) - 1), c + dc * (len(word) - 1)
                        if not (0 <= er < n and 0 <= ec < n):
                            continue
                        overlap = 0
                        for k, ch in enumerate(word):
                            cell = grid[r + dr * k][c + dc * k]
                            if cell and cell != ch:
                                break
                            overlap += cell == ch
                        else:
                            spots.append((overlap, rng.random(), r, c, dr, dc))
            if not spots:
                continue
            # Prefer spots that share letters with words already placed, so the grid is not just loose words.
            spots.sort(key=lambda s: (-min(s[0], 2), s[1]))
            _, _, r, c, dr, dc = spots[0] if rng.random() < 0.5 else rng.choice(spots[: max(len(spots) // 3, 1)])
            for k, ch in enumerate(word):
                grid[r + dr * k][c + dc * k] = ch
            placed.append((word, r, c, dr, dc))
        if len(placed) < min(len(wanted), 4):
            continue
        letters = "".join(w for w, *_ in placed)
        free = [(r, c) for r in range(n) for c in range(n) if not grid[r][c]]
        for _ in range(30):
            for r, c in free:
                # Fill letters come mostly from the hidden words, so the words do not stand out.
                grid[r][c] = rng.choice(letters) if rng.random() < 0.55 else rng.choice(string.ascii_uppercase)
            if all(_occurrences(grid, w) == 1 for w, *_ in placed):
                break
        else:
            continue
        return WordSearch(n, tuple("".join(row) for row in grid), tuple(sorted(w for w, *_ in placed)),
                          tuple(placed))
    raise ValueError("Could not make a word search from these words. Try more or shorter words.")


def theme_words(theme: str, custom: tuple[str, ...] = ()) -> tuple[str, ...]:
    if theme == wordlists.CUSTOM or theme.startswith(wordlists.OWN_LIST):
        return wordlists.own_words(theme, tuple(custom))
    return wordlists.words_of(theme)


# ------------------------------------------------------------------------------------------ sudoku

SUDOKU_GIVENS = {"easy": 40, "medium": 33, "hard": 28}
_ALL = 0x3FE  # bits 1..9


def _box(r: int, c: int) -> int:
    return (r // 3) * 3 + c // 3


def count_solutions(grid: list[int], limit: int = 2) -> int:
    """How many solutions a sudoku (81 numbers, 0 = empty) has, counting no further than ``limit``."""
    rows, cols, boxes = [0] * 9, [0] * 9, [0] * 9
    empty = []
    for i, v in enumerate(grid):
        r, c = divmod(i, 9)
        if v:
            bit = 1 << v
            if rows[r] & bit or cols[c] & bit or boxes[_box(r, c)] & bit:
                return 0
            rows[r] |= bit
            cols[c] |= bit
            boxes[_box(r, c)] |= bit
        else:
            empty.append(i)
    found = 0

    def solve() -> bool:
        nonlocal found
        best, best_free, best_count = -1, 0, 10
        for idx in empty:
            if grid[idx]:
                continue
            r, c = divmod(idx, 9)
            free = _ALL & ~(rows[r] | cols[c] | boxes[_box(r, c)])
            count = bin(free).count("1")
            if count < best_count:
                best, best_free, best_count = idx, free, count
                if count <= 1:
                    break
        if best < 0:
            found += 1
            return found >= limit
        if best_count == 0:
            return False
        r, c = divmod(best, 9)
        b = _box(r, c)
        free = best_free
        while free:
            bit = free & -free
            free ^= bit
            grid[best] = bit.bit_length() - 1
            rows[r] |= bit
            cols[c] |= bit
            boxes[b] |= bit
            if solve():
                grid[best] = 0
                rows[r] ^= bit
                cols[c] ^= bit
                boxes[b] ^= bit
                return True
            grid[best] = 0
            rows[r] ^= bit
            cols[c] ^= bit
            boxes[b] ^= bit
        return False

    grid = list(grid)
    solve()
    return found


def _full_grid(rng: random.Random) -> list[int]:
    grid = [0] * 81

    def fill(i: int) -> bool:
        if i == 81:
            return True
        r, c = divmod(i, 9)
        used = set(grid[r * 9:(r + 1) * 9]) | {grid[k * 9 + c] for k in range(9)}
        br, bc = (r // 3) * 3, (c // 3) * 3
        used |= {grid[(br + y) * 9 + bc + x] for y in range(3) for x in range(3)}
        options = [v for v in range(1, 10) if v not in used]
        rng.shuffle(options)
        for v in options:
            grid[i] = v
            if fill(i + 1):
                return True
        grid[i] = 0
        return False

    fill(0)
    return grid


@dataclass(frozen=True)
class Sudoku:
    puzzle: tuple[int, ...]  # 81 numbers, 0 = empty square
    solution: tuple[int, ...]

    @property
    def givens(self) -> int:
        return sum(1 for v in self.puzzle if v)


@lru_cache(maxsize=512)
def sudoku(seed: int, level: str) -> Sudoku:
    rng = random.Random(f"sudoku:{seed}:{level}")
    solution = _full_grid(rng)
    puzzle = list(solution)
    target = SUDOKU_GIVENS[level]
    order = list(range(81))
    rng.shuffle(order)
    givens = 81
    for idx in order:
        if givens <= target:
            break
        # Take away a pair of squares opposite each other, so the puzzle looks balanced.
        pair = {idx, 80 - idx}
        saved = {i: puzzle[i] for i in pair}
        if not all(saved.values()):
            continue
        for i in pair:
            puzzle[i] = 0
        if count_solutions(puzzle) != 1:
            for i, v in saved.items():
                puzzle[i] = v
        else:
            givens -= len(pair)
    return Sudoku(tuple(puzzle), tuple(solution))


# ------------------------------------------------------------------------------------------ maze

MAZE_COLUMNS = {"easy": 10, "medium": 16, "hard": 24}
LARGE_MAZE_COLUMNS = {"easy": 9, "medium": 13, "hard": 18}  # large print: wide paths and thick walls


@dataclass(frozen=True)
class Maze:
    cols: int
    rows: int
    east: tuple[bool, ...]  # wall on the right of each square (row by row)
    south: tuple[bool, ...]  # wall below each square
    entrance: int  # column of the opening in the top wall
    exit: int  # column of the opening in the bottom wall
    path: tuple[tuple[int, int], ...]  # (row, column) squares from the entrance to the exit


def maze_shape(level: str, width: float, height: float, large: bool = False) -> tuple[int, int]:
    cols = (LARGE_MAZE_COLUMNS if large else MAZE_COLUMNS)[level]
    rows = max(int(round(cols * height / width)), 4)
    return cols, rows


@lru_cache(maxsize=512)
def maze(seed: int, level: str, cols: int, rows: int) -> Maze:
    rng = random.Random(f"maze:{seed}:{level}:{cols}x{rows}")
    east = [True] * (cols * rows)
    south = [True] * (cols * rows)
    seen = [False] * (cols * rows)
    start = rng.randrange(cols)
    stack = [start]
    seen[start] = True
    while stack:
        cell = stack[-1]
        r, c = divmod(cell, cols)
        options = []
        for dr, dc in ((0, 1), (1, 0), (0, -1), (-1, 0)):
            nr, nc = r + dr, c + dc
            if 0 <= nr < rows and 0 <= nc < cols and not seen[nr * cols + nc]:
                options.append((nr, nc, dr, dc))
        if not options:
            stack.pop()
            continue
        nr, nc, dr, dc = rng.choice(options)
        nxt = nr * cols + nc
        if dc == 1:
            east[cell] = False
        elif dc == -1:
            east[nxt] = False
        elif dr == 1:
            south[cell] = False
        else:
            south[nxt] = False
        seen[nxt] = True
        stack.append(nxt)
    entrance, exit_ = rng.randrange(cols), rng.randrange(cols)

    # The answer: the only path from the entrance square to the exit square.
    def neighbours(cell: int):
        r, c = divmod(cell, cols)
        if c + 1 < cols and not east[cell]:
            yield cell + 1
        if c > 0 and not east[cell - 1]:
            yield cell - 1
        if r + 1 < rows and not south[cell]:
            yield cell + cols
        if r > 0 and not south[cell - cols]:
            yield cell - cols

    goal = (rows - 1) * cols + exit_
    came = {entrance: -1}
    queue = deque([entrance])
    while queue:
        cell = queue.popleft()
        if cell == goal:
            break
        for nxt in neighbours(cell):
            if nxt not in came:
                came[nxt] = cell
                queue.append(nxt)
    path = []
    cell = goal
    while cell != -1:
        path.append(divmod(cell, cols))
        cell = came[cell]
    return Maze(cols, rows, tuple(east), tuple(south), entrance, exit_, tuple(reversed(path)))
