"""The front covers: what each layout looks like.

A layout draws on a board whose (0, 0) is the top-left corner of the front cover at its trimmed size ``w`` x ``h``
points. It also fills ``bleed`` points beyond the top, right and bottom edges, which KDP cuts off. Words stay
``SAFE`` points or more inside the trimmed edge.

Titles are drawn as big as their room allows, because most buyers first see a cover about two centimetres wide.
"""

from __future__ import annotations

import io
import math
import random
from collections.abc import Callable
from dataclasses import dataclass, field

from PIL import Image, ImageOps

from kdp_autopilot.makers import puzzles as pz
from kdp_autopilot.makers import wordlists
from kdp_autopilot.makers.covers import art
from kdp_autopilot.makers.covers.board import Block, Board, fit, light, mix, readable, spaced_fit, width_of
from kdp_autopilot.makers.covers.colors import ColorSet
from kdp_autopilot.makers.tracing.ink import arc, bend, round_rect, star_points

BIG_PRINT = 0.80  # one cover picture fills this share of the front cover's width
SAFE = 30.0  # points from the trimmed edge to the nearest word (KDP asks for 9)


@dataclass(frozen=True)
class Job:
    """Everything a cover is made from."""

    title: str
    subtitle: str | None
    author: str
    back_text: str
    kind: str  # coloring / puzzle / journal / why / lessons / facts / wyr / written
    layout: str
    colors: ColorSet
    seed: int = 1
    styles: tuple[str, ...] = ()
    level: str = "medium"
    pages: tuple[tuple[str, int, str | None], ...] = ()  # (style, seed, word list) of the book's pages
    custom_words: tuple[str, ...] = ()
    pictures: tuple[bytes, ...] = field(default=(), repr=False)  # page books: the owner's pictures
    own_picture: bool = False  # page books: ``pictures`` is one picture made for the cover
    large_print: bool = False  # puzzle books: the pages are in large print, and the cover says so

    @property
    def easy(self) -> bool:
        return self.level in ("easy", "young")

    @property
    def face(self) -> str:
        if self.kind == "puzzle":
            return "round" if self.easy else "slab"
        if self.kind == "coloring":
            return "round" if self.easy else "serif"
        if self.kind in ("journal", "written"):
            return "serif"
        return "round"


# ------------------------------------------------------------------------------------------ words

def split_title(title: str) -> tuple[str, str]:
    """"Name: the rest" as a big and a smaller part. A title without a colon is all big."""
    first, colon, rest = title.partition(":")
    if colon and len(first.split()) >= 1 and rest.strip() and len(first) >= 4:
        return first.strip(), rest.strip()
    return title.strip(), ""


@dataclass(frozen=True)
class Stack:
    """The title (one or two parts) and subtitle, fitted together into one room."""

    parts: tuple[tuple[str, Block, float], ...]  # (role, block, space above it)

    @property
    def height(self) -> float:
        return sum(gap + b.height for _, b, gap in self.parts)


def stack(job: Job, width: float, height: float, biggest: float, *, face: str | None = None, sub: str | None = None,
          max_lines: int = 4, leading: float = 1.06, upper: bool = False, rule: float = 0.0) -> Stack:
    """Fit title and subtitle in a room. The title gets as much of it as it can; a long subtitle gives way to it."""
    face = face or job.face
    sub = sub or ("text-italic" if face == "serif" else "sans-bold")
    main, rest = split_title(job.title)
    if len(main) > 48:
        max_lines = max(max_lines, 6)
    sub_size = max(17.5 * min(width / 500, 1.25), 10.0)
    for share in (1.0, 0.8, 0.64, 0.52):
        under: Block | None = None
        if job.subtitle:
            under = fit(job.subtitle, sub, width * 0.94, height * 0.3 * share, sub_size * 1.25 * share,
                        max(sub_size * 0.8 * share, 7.5), max_lines=3, leading=1.3)
        space = (under.height + max(under.size * 1.25, min(biggest, height * 0.3) * 0.3 * share) if under else 0) + rule
        second: Block | None = None
        room = height - space
        if rest:
            second = fit(rest, face, width, room * 0.36, biggest * 0.5, 12 * share, max_lines=3, leading=leading + 0.04,
                         upper=upper)
            room -= second.height + second.size * 0.75
        first = fit(main, face, width, room, biggest, 14, max_lines=max_lines, leading=leading, upper=upper)
        if under is None or under.size <= first.size * 0.62:
            break
    if second and second.size > first.size * 0.72:
        second = fit(rest, face, width, height * 0.36, first.size * 0.72, 7, max_lines=3, leading=leading + 0.04, upper=upper)
    parts = [("title", first, 0.0)]
    if second:
        parts.append(("title2", second, first.tail + second.size * 0.55))
    if under:
        above = parts[-1][1]
        parts.append(("sub", under, above.tail + max(under.size * 0.95, above.size * 0.3) + rule))
    return Stack(tuple(parts))


def draw_stack(b: Board, x: float, top: float, s: Stack, title: str, under: str, *, align: str = "center",
               second: str | None = None, **effects) -> float:
    """Draw it with the title in one color and the subtitle in another. Returns the last baseline."""
    y = top
    for role, block, gap in s.parts:
        y += gap
        extra = effects if role != "sub" else {}
        if role == "title2" and extra:
            extra = {k: v * 0.62 if isinstance(v, float) else v for k, v in extra.items()}
        colour = {"title": title, "title2": second or title, "sub": under}[role]
        y = b.block(x, y, block, colour, align=align, **extra)
    return y


def rule_between(s: Stack) -> float | None:
    """Where a small ornament goes: the middle of the space above the subtitle, from the top of the stack."""
    y = 0.0
    above = 0.0
    for role, block, gap in s.parts:
        if role == "sub":
            return y + above + (gap - above - block.size * 0.1) / 2
        y += gap + block.height
        above = block.tail
    return None


def ornament(b: Board, x: float, y: float, colour: str, scale: float = 1.0) -> None:
    for side in (-1, 1):
        b.path([(x + side * 12 * scale, y), (x + side * 46 * scale, y)], colour, 1.1 * scale)
        b.shape([(x + side * 5 * scale, y), (x + side * 9 * scale, y - 2.6 * scale), (x + side * 15 * scale, y),
                 (x + side * 9 * scale, y + 2.6 * scale)], colour)
    b.disc(x, y, 2.2 * scale, colour)


def author_line(b: Board, job: Job, x: float, y: float, width: float, size: float, colour: str, *, face: str = "sans-bold",
                spacing: float = 0.12, align: str = "center") -> None:
    text, face, size, gap = spaced_fit(job.author.upper(), face, size, spacing, width)
    b.words(x, y, text, face, size, colour, align=align, spacing=gap)


def ground(b: Board, w: float, h: float, bleed: float, colour: str) -> None:
    b.rect(0, -bleed, w + bleed, h + 2 * bleed, colour)


def label(b: Board, x: float, y: float, w: float, h: float, colors: ColorSet, *, notch: float = 16.0, soft: float = 14.0
          ) -> None:
    """A paper label with curved-in corners and a fine double line."""
    def outline(inset: float) -> list[tuple[float, float]]:
        x0, y0, x1, y1, r = x + inset, y + inset, x + w - inset, y + h - inset, notch
        return [*arc(x0, y0, r, r, 0, -90), *arc(x0, y1, r, r, 90, 0), *arc(x1, y1, r, r, 180, 90),
                *arc(x1, y0, r, r, 270, 180)]

    b.shadow(x + 4, y + 4, w - 8, h - 8, notch, soft, 0.34)
    b.shape(outline(0), colors.paper)
    b.shape(outline(7), None, colors.ink, 1.6)
    b.shape(outline(11), None, mix(colors.ink, colors.paper, 0.45), 0.7)


def badge(b: Board, x: float, y: float, r: float, colors: ColorSet, big: str, small: str, *, turn: float = -9.0) -> None:
    ink = readable(colors.accent, colors.ink, colors.ground, least=4.5)
    with b.at(x, y, turn):
        with b.faint(0.22):
            b.shape(star_points(2, 5, r, 0.9, 18), "#0c0c18")
        b.shape(star_points(0, 0, r, 0.9, 18), colors.accent)
        b.disc(0, 0, r * 0.78, None, ink, r * 0.022)
        size = min(r * 0.72, r * 1.2 / max(width_of(big, "round", 1), 0.1))
        b.words(0, size * 0.18, big, "round", size, ink)
        text, face, s, gap = spaced_fit(small.upper(), "sans-bold", r * 0.225, 0.04, r * 1.28, 4)
        b.words(0, r * 0.45, text, face, s, ink, spacing=gap)


# ------------------------------------------------------------------------------------------ coloring books

def _sample(job: Job, style: str | None = None) -> tuple[str, int]:
    return style or (job.styles[0] if job.styles else "mandala"), job.seed


def _half_colored(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    """The book's own design, colored on the left and still waiting on the right, with the pencils at work."""
    c = job.colors
    ground(b, w, h, bleed, c.ground)
    face_top = h * 0.052
    s = stack(job, w - 2 * SAFE - w * 0.03, h * 0.285, w * 0.158, max_lines=3)
    style, seed = _sample(job)
    line = c.line if light(c.ground) < 0.35 else mix(c.ink, "#000000", 0.2)
    split = [(w * 0.60, -bleed), (w * 0.52, h * 0.3), (w * 0.60, h * 0.5), (w * 0.47, h * 0.68), (w * 0.56, h * 0.86),
             (w * 0.46, h + bleed)]
    colored = [(-1, -bleed), *bend(split, steps=12), (-1, h + bleed)]
    foot = min(h * 0.925, h - SAFE * 1.8)
    if style == "mandala":
        d = min(w * 0.94, h * 0.68)
        x, y = (w - d) / 2, h * 0.372 + d * 0.012
        with b.faint(0.08):
            b.disc(w / 2, y + d / 2, d * 0.545, "#ffffff")
        b.disc(w / 2, y + d / 2, d * 0.508, c.paper)
        with b.inside(colored):
            art.design(b, x, y, d, d, style, seed, job.level, c, pixels=int(d * px), paper=c.paper, line=line)
        art.design(b, x, y, d, d, style, seed, job.level, c, pixels=0, line=line, colored=False)
    else:
        top = h * 0.375
        area = [(0, h + bleed), (0, top), *art.wave(0, w + bleed, top, h * 0.018, 1.0), (w + bleed, h + bleed)]
        with b.inside(area):
            b.rect(0, top - h * 0.04, w + bleed, h, c.paper)
            box = (-w * 0.12, top - h * 0.1, w * 1.24 + bleed, h * 0.86)
            with b.inside(colored):
                art.design(b, *box, style, seed, job.level, c, pixels=int(box[2] * px), line=line)
            art.design(b, *box, style, seed, job.level, c, pixels=0, line=line, colored=False)
        b.path(art.wave(0, w + bleed, top, h * 0.018, 1.0), c.accent, h * 0.008)
    pens = sorted(c.art[:5], key=light)
    for k, (tx, ty, turn) in enumerate(((w * 0.60, h * 0.60, 24), (w * 0.655, h * 0.70, 13), (w * 0.63, h * 0.795, 3))):
        thick = w * 0.052
        with b.faint(0.2):
            art.pencil(b, tx + 4, ty + 8, w * 0.7, thick, turn, "#0c0c18")
        art.pencil(b, tx, ty, w * 0.7, thick, turn, pens[(k * 2 + 1) % len(pens)])
    band = [(0, foot), *art.wave(0, w + bleed, foot, -h * 0.012, 0.5), (w + bleed, h + bleed), (0, h + bleed)]
    b.shape(band, c.ground)
    dark = light(c.ground) < 0.35
    top = face_top + max(0.0, (h * 0.285 - s.height) * 0.4)
    draw_stack(b, w / 2, top, s, c.title, mix(c.title, c.accent, 0.35) if dark else c.title)
    author_line(b, job, w / 2, h - SAFE * 0.98, w * 0.8, w * 0.027, c.title)


def _framed(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    """A design colored in from edge to edge, with the title on a paper label."""
    c = job.colors
    ground(b, w, h, bleed, c.ground)
    style, seed = _sample(job)
    line = c.line if light(c.ground) < 0.35 else mix(c.ink, "#000000", 0.2)
    if style == "mandala":
        d = math.hypot(w + bleed, h + 2 * bleed) * 1.015
        art.design(b, (w - d) / 2, (h - d) / 2, d, d, style, seed, job.level, c, pixels=int(d * px), line=line,
                   weight=1.1)
    else:
        over = w * 0.3 if style == "quilt" else 8.0  # quilt blocks stop short of their frame, so it lies outside
        wide, tall = w + bleed + 2 * over, h + 2 * bleed + 2 * over
        art.design(b, -over, -bleed - over, wide, tall, style, seed, job.level, c, pixels=int(wide * px), line=line,
                   weight=1.1)
    _on_label(b, job, w, h, face=job.face)


def _on_label(b: Board, job: Job, w: float, h: float, *, face: str, upper: bool = False) -> None:
    c = job.colors
    lw, most = w * 0.85, h * 0.52
    s = stack(job, lw - w * 0.11, most - h * 0.13, w * 0.155, face=face, upper=upper, rule=h * 0.022, max_lines=4)
    lh = min(max(s.height + h * 0.165, h * 0.27), most)
    x, y = (w - lw) / 2, h * 0.47 - lh / 2
    label(b, x, y, lw, lh, c, notch=w * 0.034)
    foot = h * 0.062
    top = y + (lh - foot - s.height) / 2 + h * 0.006
    accent = readable(c.paper, c.accent2, c.accent, c.ink, least=2.4)
    draw_stack(b, w / 2, top, s, c.ink, mix(c.ink, c.paper, 0.12))
    between = rule_between(s)
    if between is not None:
        ornament(b, w / 2, top + between, accent, w / 520)
    author_line(b, job, w / 2, y + lh - h * 0.036, lw * 0.8, w * 0.0235, mix(c.ink, c.paper, 0.08))


def _window(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    """A light cover: the colored design seen through an arch, the title large underneath."""
    c = job.colors
    paper = mix(c.paper, c.accent, 0.07)
    ground(b, w, h, bleed, paper)
    style, seed = _sample(job)
    line = c.line if light(c.ground) < 0.35 else mix(c.ink, "#000000", 0.2)
    aw, top, base = w * 0.70, h * 0.065, h * 0.56
    x = (w - aw) / 2
    r = aw / 2
    def arch(grow: float) -> list[tuple[float, float]]:
        return [(x - grow, base + grow), *arc(w / 2, top + r, r + grow, r + grow, 180, 0), (x + aw + grow, base + grow)]
    b.shape(arch(w * 0.03), None, mix(c.ink, paper, 0.35), 1.4)
    b.shape(arch(w * 0.014), c.ground if light(c.ground) < 0.35 else c.accent)
    with b.inside(arch(0)):
        side = max(aw, base - top) * (1.1 if style == "mandala" else 1.0)
        side *= 1.3 if style == "quilt" else 1.0
        cx, cy = w / 2, (top + base) / 2
        b.rect(x, top, aw, base - top, c.paper)
        if style == "mandala":
            side *= 1.12
        art.design(b, cx - side / 2, cy - side / 2, side, side, style, seed, job.level, c, pixels=int(side * px), line=line)
    s = stack(job, w - 2 * SAFE - w * 0.06, h * 0.265, w * 0.14, max_lines=3, rule=h * 0.018)
    y = h * 0.60 + max(0.0, (h * 0.265 - s.height) * 0.45)
    draw_stack(b, w / 2, y, s, c.ink, mix(c.ink, paper, 0.15))
    between = rule_between(s)
    if between is not None:
        ornament(b, w / 2, y + between, readable(paper, c.accent2, c.accent, least=2.2), w / 480)
    author_line(b, job, w / 2, h - SAFE * 1.2, w * 0.8, w * 0.026, c.ink)


# ------------------------------------------------------------------------------------------ puzzle books

_KINDS = {"word_search": "word_search", "sudoku": "sudoku", "maze": "maze"}


def _puzzle_pages(job: Job) -> list[tuple[str, int, str | None]]:
    """Up to three of the book's puzzles, one of each type first."""
    pages = list(job.pages) or [(job.styles[0] if job.styles else "word_search", job.seed, None)]
    shift = job.seed % len(pages)  # "New picture" shows other puzzles of the book
    pages = pages[shift:] + pages[:shift]
    out: list[tuple[str, int, str | None]] = []
    for style in job.styles or (pages[0][0],):
        out += [p for p in pages if p[0] == style][:1]
    out += [p for p in pages if p not in out]
    return out[:3]


def draw_board(b: Board, job: Job, page: tuple[str, int, str | None], side: float, easy: bool = True) -> None:
    """One puzzle of the book on a white square of paper from (0, 0), drawn large enough to read on a small cover."""
    kind, seed, theme = page
    pad = side * 0.055
    with b.at(pad, pad):
        inner = side - 2 * pad
        if kind == "sudoku":
            art.sudoku(b, inner, pz.sudoku(seed, job.level), job.colors)
        elif kind == "maze":
            cells = {"easy": 11, "medium": 15, "hard": 19}.get(job.level, 13)
            art.maze(b, inner, inner, pz.maze(seed, job.level, cells, cells), job.colors)
        else:
            words = pz.theme_words(theme or wordlists.THEME_KEYS[0], job.custom_words)
            art.word_search(b, inner, pz.word_search(seed, "easy" if easy else job.level, words, job.large_print),
                            job.colors)


def _card(b: Board, job: Job, page, cx: float, cy: float, side: float, turn: float) -> None:
    with b.at(cx, cy, turn), b.at(-side / 2, -side / 2):
        b.shadow(0, 0, side, side, side * 0.03, side * 0.045, 0.4)
        b.rect(0, 0, side, side, "#ffffff", r=side * 0.03)
        draw_board(b, job, page, side)


def _count_badge(job: Job) -> tuple[str, str]:
    count = len(job.pages)
    kinds = {p[0] for p in job.pages}
    if kinds == {"maze"}:
        return str(count), "maze" if count == 1 else "mazes"
    return str(count), "puzzle" if count == 1 else "puzzles"


def _large_print_band(b: Board, job: Job, w: float, h: float, bleed: float) -> float:
    """"LARGE PRINT" across the top of the cover. Returns how far it comes down."""
    if not job.large_print:
        return 0.0
    c = job.colors
    low = max(h * 0.082, SAFE * 1.9)
    b.rect(0, -bleed, w + bleed, low + bleed, c.accent)
    ink = readable(c.accent, c.ink, c.ground, "#ffffff", least=4.5)
    text, face, size, gap = spaced_fit("LARGE PRINT", "sans-bold", min(w * 0.068, low * 0.62), 0.08, w - 2 * SAFE, 4)
    b.words(w / 2, max(low * 0.5 + size * 0.36, SAFE * 0.55 + size * 0.72), text, face, size, ink, spacing=gap)
    return low


def _puzzle_words(b: Board, job: Job, w: float, h: float, room: float, bleed: float) -> None:
    c = job.colors
    band = _large_print_band(b, job, w, h, bleed)
    if band:
        room -= band - h * 0.02
    s = stack(job, w - 2 * SAFE - w * 0.02, room, w * 0.17, max_lines=3, upper=job.face == "slab", leading=1.1)
    top = (band + h * 0.03 if band else h * 0.05) + max(0.0, (room - s.height) * 0.42)
    dark = light(c.ground) < 0.35
    big = s.parts[0][1].size
    drop = mix(c.ground, "#000000", 0.45) if dark else mix(c.ground, c.ink, 0.28)
    draw_stack(b, w / 2, top, s, c.title, c.accent if dark else c.ink, second=c.accent if dark else c.accent,
               drop=drop, drop_by=big * 0.055)


def _rays(b: Board, job: Job, w: float, h: float, bleed: float, cy: float) -> None:
    c = job.colors
    ground(b, w, h, bleed, c.ground)
    with b.inside([(0, -bleed), (w + bleed, -bleed), (w + bleed, h + bleed), (0, h + bleed)]):
        art.sunburst(b, w / 2, cy, h * 1.2, 18, mix(c.ground, "#ffffff", 0.075 if light(c.ground) < 0.35 else 0.45), 0.09)


def _big_puzzle(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    """One of the book's own puzzles, large, started with a pencil."""
    c = job.colors
    _rays(b, job, w, h, bleed, h * 0.68)
    page = _puzzle_pages(job)[0]
    side = min(w * 0.86, h * 0.6)
    _card(b, job, page, w * 0.5, h * 0.675, side, -5)
    _foot(b, job, w, h, bleed)
    thick = w * 0.058
    with b.faint(0.25):
        art.writing_pencil(b, w * 0.60 + 5, h * 0.735 + 9, w * 0.62, thick, 28, c)
    art.writing_pencil(b, w * 0.60, h * 0.735, w * 0.62, thick, 28, c)
    _puzzle_words(b, job, w, h, h * 0.29, bleed)
    badge(b, w * 0.145, h * 0.845, w * 0.118, c, *_count_badge(job))


def _foot(b: Board, job: Job, w: float, h: float, bleed: float) -> None:
    c = job.colors
    top = min(h * 0.935, h - SAFE * 1.6)
    b.shape([(0, top), *art.wave(0, w + bleed, top, -h * 0.01, 0.5), (w + bleed, h + bleed), (0, h + bleed)],
            mix(c.ground, "#000000", 0.28) if light(c.ground) < 0.35 else c.ink)
    author_line(b, job, w / 2, h - SAFE * 0.72, w * 0.62, w * 0.027,
                readable(c.ink, c.title, c.paper) if light(c.ground) >= 0.35 else c.title)


def _puzzle_cards(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    """Three of the book's puzzles on cards."""
    c = job.colors
    _rays(b, job, w, h, bleed, h * 0.66)
    pages = _puzzle_pages(job)
    while len(pages) < 3:
        pages.append(pages[-1])
    side = min(w * 0.56, h * 0.42)
    _card(b, job, pages[1], w * 0.255, h * 0.575, side, -11)
    _card(b, job, pages[2], w * 0.765, h * 0.60, side, 10)
    _card(b, job, pages[0], w * 0.5, h * 0.715, side * 1.06, -2)
    _foot(b, job, w, h, bleed)
    _puzzle_words(b, job, w, h, h * 0.29, bleed)
    badge(b, w * 0.86, h * 0.86, w * 0.105, c, *_count_badge(job), turn=8)


def _tile_wall(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    """The whole cover as a wall of letter, number or maze tiles, with the title on a label."""
    c = job.colors
    ground(b, w, h, bleed, c.ground)
    rng = random.Random(f"wall:{job.seed}")
    styles = job.styles or ("word_search",)
    if styles == ("maze",):
        cols = 15 if job.easy else 21
        cell = (w + bleed) / cols
        rows = math.ceil((h + 2 * bleed) / cell) + 1
        mz = pz.maze(job.seed, "medium", cols, rows)
        with b.at(0, -bleed - cell / 2):
            art.maze(b, w + bleed, cell * rows, mz, c, wall=mix(c.ground, "#ffffff", 0.72) if light(c.ground) < 0.35
                     else c.ink, start=False)
    else:
        size = (w + bleed) / 9.0
        pool = "ABCDEFGHIKLMNOPRSTUW" if "word_search" in styles else ""
        pool += "123456789" * (2 if "word_search" in styles else 1) if "sudoku" in styles else ""
        pool = pool or "ABCDEFGHIKLMNOPRSTUW"
        y, last = -bleed - size * 0.35, ""
        while y < h + bleed:
            x = 0.0
            while x < w + bleed - 1:
                fill = rng.choice([k for k in c.art if k != last])
                last = fill
                b.rect(x + size * 0.04, y + size * 0.04, size * 0.92, size * 0.92, mix(fill, "#000000", 0.22),
                       r=size * 0.13)
                b.rect(x + size * 0.04, y + size * 0.02, size * 0.92, size * 0.86, fill, r=size * 0.13)
                b.words(x + size / 2, y + size * 0.66, rng.choice(pool), "round" if job.easy else "slab", size * 0.56,
                        readable(fill, c.ink, "#ffffff", least=3.0))
                x += size
            y += size
    _on_label(b, job, w, h, face=job.face, upper=job.face == "slab")
    _large_print_band(b, job, w, h, bleed)
    badge(b, w * 0.84, h * 0.79, w * 0.112, c, *_count_badge(job), turn=8)


# ------------------------------------------------------------------------------------------ journals and written books

def _calm_words(b: Board, job: Job, w: float, h: float, top: float, room: float, *, title: str, under: str,
                biggest: float = 0.16, accent: str | None = None, face: str | None = None) -> float:
    s = stack(job, w - 2 * SAFE - w * 0.07, room, w * biggest, max_lines=4, rule=h * 0.024, face=face)
    y = top + max(0.0, (room - s.height) * 0.45)
    end = draw_stack(b, w / 2, y, s, title, under)
    between = rule_between(s)
    if between is not None and accent:
        ornament(b, w / 2, y + between, accent, w / 460)
    return end


def _horizon(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    c = job.colors
    dark = light(c.ground) < 0.35
    ground(b, w, h, bleed, c.ground)
    b.fade(0, h * 0.06, w + bleed, h * 0.6, c.ground, mix(c.ground, c.accent if dark else "#ffffff", 0.42))
    art.hills(b, 0, w + bleed, h * 0.44, h + bleed, c, job.seed)
    _calm_words(b, job, w, h, h * 0.07, h * 0.36, title=c.title, under=mix(c.title, c.accent, 0.25) if dark else c.title,
                accent=c.accent)
    author_line(b, job, w / 2, h - SAFE * 1.2, w * 0.8, w * 0.029,
                "#ffffff" if dark else readable(mix(c.ground, c.ink, 0.72), c.paper, "#ffffff"))


def _lined_label(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    c = job.colors
    dark = light(c.ground) < 0.35
    ground(b, w, h, bleed, c.ground)
    with b.inside([(0, -bleed), (w + bleed, -bleed), (w + bleed, h + bleed), (0, h + bleed)]):
        bands = [mix(c.ground, a, 0.62 if dark else 0.85) for a in c.art[:5]]
        rng = random.Random(f"bands:{job.seed}")
        rng.shuffle(bands)
        knots = [rng.uniform(-0.7, 0.7) for _ in range(6)]
        count = 22
        gap = (h + 2 * bleed) / (count - 6)
        for k in range(count):
            y = -bleed - 3 * gap + gap * k
            sway = 1.0 + 0.35 * math.sin(k * 0.55)
            pts = [(-10 + (w + bleed + 20) * t / 5, y + gap * 1.9 * knots[t] * sway) for t in range(6)]
            line = bend(pts, steps=16)
            b.shape([*line, (w + bleed + 10, y + 4 * gap), (-10, y + 4 * gap)], bands[k % len(bands)])
            b.path(line, mix(bands[k % len(bands)], "#ffffff", 0.32), w * 0.0042)
    _on_label(b, job, w, h, face=job.face)


LEAF_THEMES = {"bright": "bluebell", "pastel": "lavender", "ocean": "bluebell", "sunset": "wildrose", "forest": "eucalyptus",
               "plum": "lavender", "midnight": "meadow", "custom": "eucalyptus"}


def _leaves(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    """Painted plants in two corners (the plants of the designed journals) around the title."""
    from kdp_autopilot.makers.designed.paint import Painter
    from kdp_autopilot.makers.designed.themes import corner, get_theme

    c = job.colors
    dark = light(c.ground) < 0.35
    theme = get_theme(LEAF_THEMES.get(c.key, "eucalyptus"))
    rng = random.Random(f"cover-leaves:{job.seed}")
    width, height = w + bleed, h + 2 * bleed
    sheet = Painter(width, height, px * 72, c.ground, theme.colors, opaque=dark)
    u = min(width, height * 0.72)
    sheet.paint(corner(theme, rng, width + 2, -2, u * 0.62, (-1, 1), blooms=4, big=0.3, reach_out=0.62))
    sheet.paint(corner(theme, rng, -2, height + 2, u * 0.62, (1, -1), blooms=4, big=0.3, reach_out=0.62))
    b.picture(sheet.image(), 0, -bleed, width, height)
    end = _calm_words(b, job, w, h, h * 0.33, h * 0.32, title=c.title, under=mix(c.title, c.accent, 0.2), biggest=0.145,
                      accent=c.accent)
    author_line(b, job, w / 2, max(h * 0.70, end + w * 0.09), w * 0.6, w * 0.027,
                readable(c.ground, c.accent, c.title, least=3.0))


def _shapes(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    c = job.colors
    dark = light(c.ground) < 0.35
    ground(b, w, h, bleed, c.ground)
    size = (w + bleed) / 5
    rows = 3 if h / w < 1.4 else 4
    top = h - SAFE * 2.1 - size * rows
    art.tiles(b, 0, top, w + bleed, top + size * rows - 1, size, c, job.seed)
    b.rect(0, top + size * rows, w + bleed, h, c.ground)
    b.rect(0, top - w * 0.013, w + bleed, w * 0.013, c.accent)
    _calm_words(b, job, w, h, h * 0.055, top - h * 0.095, title=c.title, under=mix(c.title, c.accent, 0.3) if dark else c.title,
                accent=c.accent)
    author_line(b, job, w / 2, h - SAFE * 0.82, w * 0.8, w * 0.028, c.title)


def _arches(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    c = job.colors
    dark = light(c.ground) < 0.35
    ground(b, w, h, bleed, c.ground)
    rng = random.Random(f"arches:{job.seed}")
    bows = [k for k in c.art if abs(light(k) - light(c.ground)) > 0.06][:6]
    rng.shuffle(bows)
    r = min(w * 0.44, h * 0.30)
    side = 0.13 if rng.random() < 0.5 else 0.87
    b.disc(w * side, h * 0.515, w * 0.058, c.accent)
    floor = h * 0.905
    art.rainbow(b, w / 2, floor, r, bows[:5])
    b.rect(0, floor, w + bleed, h, c.ground)
    b.rect(w * 0.04, floor, w * 0.92, h * 0.004, c.accent, r=h * 0.002)
    for x, y, s in ((1 - side, 0.53, 0.018), (1 - side + (0.06 if side > 0.5 else -0.06), 0.59, 0.011), (0.055, 0.68, 0.012),
                    (0.945, 0.70, 0.012)):
        art.star(b, w * x, h * y, w * s * 1.6, c.accent, 0.3, 4)
    _calm_words(b, job, w, h, h * 0.065, h * 0.38, title=c.title, under=mix(c.title, c.accent, 0.3) if dark else c.title,
                accent=c.accent)
    author_line(b, job, w / 2, h - SAFE * 1.1, w * 0.8, w * 0.028, c.title)


def _bold(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    """Very large type at the left with one block of color: for guides and how-to books."""
    c = job.colors
    dark = light(c.ground) < 0.35
    ground(b, w, h, bleed, c.ground)
    rng = random.Random(f"bold:{job.seed}")
    b.rect(SAFE * 1.15, h * 0.075, w * 0.14, h * 0.0115, c.accent)
    s = stack(job, w - 2.3 * SAFE, h * 0.41, w * 0.2, face="slab", sub="sans", max_lines=5, leading=1.12)
    end = draw_stack(b, SAFE * 1.15, h * 0.115, s, c.title, mix(c.title, c.ground, 0.1), align="left", second=c.accent if dark else c.ink)
    cx = w * rng.uniform(0.74, 0.86)
    room = h * 0.93 - (end + h * 0.045)  # the rings start under the words
    r = min(w * 0.52, room * 0.72)
    with b.inside([(0, end + h * 0.03), (w + bleed, end + h * 0.03), (w + bleed, h * 0.93), (0, h * 0.93)]):
        for k, colour in enumerate((c.accent, c.ground, c.accent2, c.ground, c.accent)):
            b.disc(cx, h * 0.93 - room + r, r * (1 - 0.2 * k), colour)
    b.rect(0, h * 0.93, w + bleed, h * 0.07 + bleed, c.ground)
    author_line(b, job, SAFE * 1.15, h - SAFE * 0.95, w * 0.8, w * 0.033, c.title, align="left", spacing=0.08)


# ------------------------------------------------------------------------------------------ page books

HELPERS = {"why": ("rocket", "sun", "fish", "cloud", "butterfly", "apple"),
           "lessons": ("tree", "sun", "flower", "bird", "heart", "house"),
           "facts": ("fox", "rocket", "fish", "tree", "bee", "sun"),
           "wyr": ("dog", "ice cream", "elephant", "cake", "frog", "boat")}


def _helpers(kind: str) -> list[str]:
    from kdp_autopilot.makers.tracing.pictures import names

    have = set(names())
    chosen = [n for n in HELPERS.get(kind, HELPERS["why"]) if n in have]
    return chosen + [n for n in ("lion", "star", "cat", "ladybug", "snail", "duck") if n in have][:6 - len(chosen)]


def _doodle(b: Board, kind: str, k: int, x: float, y: float, r: float, c: ColorSet, line: str) -> None:
    fills = [a for a in c.art if light(a) > 0.2] or list(c.art)
    fill = fills[k % len(fills)]
    width = max(r * 0.09, 1.2)
    if kind == "why":
        b.words(x, y + r * 0.8, "?", "round", r * 2.5, fill, edge=line, edge_width=width)
    elif kind == "lessons":
        (art.heart if k % 2 else art.star)(b, x, y, r, fill, *((line, width) if k % 2 else ()))
    elif kind == "facts":
        (art.bulb if k % 2 else art.bolt)(b, x, y, r * (0.8 if k % 2 else 1.1), fill, line, width)
    else:
        art.bubble(b, x, y, r * 2.3, r * 1.7, fill, line, width, -1 if k % 2 else 1)
        b.words(x, y + r * 0.42, "?" if k % 2 else "!", "round", r * 1.25, readable(fill, line, "#ffffff", least=3))


def _photos(b: Board, job: Job, w: float, h: float, bleed: float, px: float) -> None:
    """Big playful words, and the book's own pictures as prints lying below them."""
    c = job.colors
    dark = light(c.ground) < 0.35
    ground(b, w, h, bleed, c.ground)
    line = c.line if dark else mix(c.ink, "#000000", 0.15)
    with b.inside([(0, -bleed), (w + bleed, -bleed), (w + bleed, h + bleed), (0, h + bleed)]):
        art.sunburst(b, w / 2, h * 0.66, h * 1.2, 16, mix(c.ground, "#ffffff", 0.08 if dark else 0.42), 0.12)
    top, bottom = h * 0.372, h * 0.922
    pictures = [_opened(p) for p in job.pictures[:6]]
    n = len(pictures) or 6
    turns = (-4, 3.5, 3, -3.5, -2.5, 4)
    if job.own_picture and pictures:
        bw, bh = w * BIG_PRINT, bottom - top
        _print(b, pictures[0], w / 2, (top + bottom) / 2, bw, bh, -1.5, px)
    else:
        cols, rows = {1: (1, 1), 2: (1, 2), 3: (2, 2), 4: (2, 2), 5: (2, 3), 6: (2, 3)}[n]
        ch = (bottom - top) / rows
        cw = min(w * 0.455, ch * 1.66) if cols == 2 else min(w * 0.72, ch * 1.5)
        for k in range(n):
            r, col = divmod(k, cols)
            alone = cols == 2 and k == n - 1 and n % 2
            cx = w / 2 if cols == 1 or alone else w / 2 + (col - 0.5) * (cw + w * 0.02)
            cy = top + ch * (r + 0.5)
            if pictures:
                _print(b, pictures[k], cx, cy, cw, ch * 0.96, turns[k], px)
            else:
                _picture_card(b, job, k, cx, cy, cw, ch * 0.96, turns[k])
    spots = ((0.075, 0.43, 0.036), (0.925, 0.41, 0.034), (0.5, 0.375, 0.026), (0.06, 0.70, 0.03), (0.945, 0.68, 0.032),
             (0.075, 0.90, 0.028), (0.92, 0.91, 0.03))
    for k, (x, y, r) in enumerate(spots):
        _doodle(b, job.kind, k, w * x, h * y, w * r, c, line)
    s = stack(job, w - 2 * SAFE - w * 0.03, h * 0.285, w * 0.19, max_lines=3, leading=1.02)
    y = h * 0.05 + max(0.0, (h * 0.285 - s.height) * 0.42)
    big = s.parts[0][1].size
    fill = c.accent if dark else c.accent
    draw_stack(b, w / 2, y, s, fill if dark else c.title, c.title, second="#ffffff" if dark else c.accent,
               edge=line if dark else "#ffffff", edge_width=big * 0.055, drop=line if dark else mix(c.ground, c.ink, 0.3),
               drop_by=big * 0.05)
    author_line(b, job, w / 2, h - SAFE * 0.85, w * 0.7, w * 0.028, c.title)


def _opened(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as source:
        source.load()
        return source.convert("RGB")


def _print(b: Board, image: Image.Image, cx: float, cy: float, w: float, h: float, turn: float, px: float) -> None:
    rim = min(w, h) * 0.045
    iw, ih = w - 2 * rim, h - 2 * rim
    size = (max(1, min(int(iw * px), image.width * 2)), max(1, min(int(ih * px), image.height * 2)))
    size = (size[0], max(1, round(size[0] * ih / iw)))
    fitted = ImageOps.fit(image, size, Image.Resampling.LANCZOS)
    with b.at(cx, cy, turn), b.at(-w / 2, -h / 2):
        b.shadow(0, 0, w, h, rim, rim * 1.3, 0.36)
        b.rect(0, 0, w, h, "#ffffff", r=rim)
        with b.inside(round_rect(rim, rim, iw, ih, rim * 0.7)):
            b.picture(fitted, rim, rim, iw, ih)


def _picture_card(b: Board, job: Job, k: int, cx: float, cy: float, w: float, h: float, turn: float) -> None:
    """Until the book has pictures of its own: one of the app's small drawings on a colored card."""
    from kdp_autopilot.makers.tracing.ink import Disc, Shape, place
    from kdp_autopilot.makers.tracing.pictures import picture

    names = _helpers(job.kind)
    rim = min(w, h) * 0.05
    with b.at(cx, cy, turn), b.at(-w / 2, -h / 2):
        b.shadow(0, 0, w, h, rim, rim * 1.3, 0.36)
        b.rect(0, 0, w, h, "#ffffff", r=rim)
        b.rect(rim, rim, w - 2 * rim, h - 2 * rim, mix(job.colors.art[k % len(job.colors.art)], "#ffffff", 0.25), r=rim * 0.7)
        side = h * 0.70
        for op in place(picture(names[k % len(names)]), (w - side * 1.3) / 2, (h - side) / 2, side * 1.3, side,
                        line=h * 0.014, color=True):
            if isinstance(op, Shape):
                b.shape(op.points, op.fill, op.stroke if op.width else None, op.width, closed=op.closed)
            elif isinstance(op, Disc):
                b.disc(op.x, op.y, op.r, op.fill)


# ------------------------------------------------------------------------------------------ which layouts there are

Draw = Callable[[Board, Job, float, float, float, float], None]


@dataclass(frozen=True)
class Layout:
    key: str
    label: str
    draw: Draw


_COLORING = (Layout("half-colored", "Half colored, with pencils", _half_colored),
             Layout("framed", "Full pattern with a label", _framed),
             Layout("window", "Light, with an arched window", _window))
_PUZZLE = (Layout("big-puzzle", "One big puzzle", _big_puzzle), Layout("cards", "Three puzzle cards", _puzzle_cards),
           Layout("tile-wall", "Wall of tiles with a label", _tile_wall))
_CALM = (Layout("horizon", "Sun over the hills", _horizon), Layout("waves", "Soft waves with a label", _lined_label),
         Layout("leaves", "Painted flowers", _leaves), Layout("shapes", "Colorful tiles", _shapes),
         Layout("arches", "Rainbow arches", _arches))
_PAGE = (Layout("photos", "Your pictures as prints", _photos),)
_WRITTEN = (*_CALM[:4], Layout("bold", "Very large words", _bold))

LAYOUTS: dict[str, tuple[Layout, ...]] = {
    "coloring": _COLORING, "puzzle": _PUZZLE, "journal": _CALM, "why": _PAGE, "lessons": _PAGE, "facts": _PAGE,
    "wyr": _PAGE, "written": _WRITTEN}


def layouts_for(kind: str) -> dict[str, str]:
    return {layout.key: layout.label for layout in LAYOUTS.get(kind, ())}


def get_layout(kind: str, key: str) -> Layout:
    for layout in LAYOUTS.get(kind, ()):
        if layout.key == key:
            return layout
    raise ValueError(f"Unknown cover design '{key}'")


__all__ = ["BIG_PRINT", "Job", "LAYOUTS", "Layout", "SAFE", "draw_board", "get_layout", "layouts_for", "split_title"]
