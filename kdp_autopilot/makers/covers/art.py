"""The pictures on the covers: the book's own designs, colored in; its own puzzles; hills, tiles and small doodles.

Everything is drawn by the app from numbers. Nothing is copied from another book or fetched from anywhere.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from kdp_autopilot.coloring.patterns import draw_design, get_level
from kdp_autopilot.coloring.scene import Clip, Scene, render_image
from kdp_autopilot.coloring.scene import draw_pdf as draw_scene
from kdp_autopilot.makers import puzzles as pz
from kdp_autopilot.makers.covers.board import Board, light, mix
from kdp_autopilot.makers.covers.colors import ColorSet
from kdp_autopilot.makers.tracing.ink import arc, bend, star_points

TAU = 2 * math.pi


def _rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def wave(x0: float, x1: float, y: float, rise: float, turns: float, phase: float = 0.0, steps: int = 60
         ) -> list[tuple[float, float]]:
    return [(x0 + (x1 - x0) * k / steps, y - rise * math.sin(phase + turns * TAU * k / steps)) for k in range(steps + 1)]


def sunburst(b: Board, cx: float, cy: float, r: float, rays: int, fill: str, start: float = 0.0) -> None:
    for k in range(rays):
        a = start + TAU * k / rays
        half = TAU / rays / 4
        b.shape([(cx, cy), (cx + r * math.cos(a - half), cy + r * math.sin(a - half)),
                 (cx + r * math.cos(a + half), cy + r * math.sin(a + half))], fill)


def star(b: Board, x: float, y: float, r: float, fill: str, inner: float = 0.45, points: int = 5) -> None:
    b.shape(star_points(x, y, r, inner, points), fill)


# ------------------------------------------------------------------------------------------ a coloring design, colored

@lru_cache(maxsize=6)
def _filled(style: str, seed: int, level: str, width: float, height: float, colours: tuple[str, ...], paper: str,
            pixels: int) -> Image.Image:
    """The color under the lines of a design: one color for shapes that belong together, a little darker at their edges
    like colored pencil. Only the color; the lines are drawn over it as vectors."""
    scene = draw_design(style, seed, level, width, height)
    lw = get_level(level).line_width
    art = np.asarray(render_image(scene, pixels, max(lw, 1.5), supersample=1), dtype=np.float32)
    white = art > 150
    labels, count = ndimage.label(white)
    if not count:
        return Image.new("RGB", (labels.shape[1], labels.shape[0]), paper)
    h, w = labels.shape
    index = np.arange(1, count + 1)
    centres = np.asarray(ndimage.center_of_mass(white, labels, index))
    areas = np.bincount(labels.ravel(), minlength=count + 1)[1:].astype(np.float64)
    rng = random.Random(f"cover-color:{style}:{seed}")
    order = list(colours)
    rng.shuffle(order)
    table = np.zeros((count + 1, 3), dtype=np.float32)
    keys: list[tuple]
    if style == "mandala":
        ring = np.round(np.hypot(centres[:, 0] - h / 2, centres[:, 1] - w / 2) / (min(h, w) / 2 * 0.016)).astype(int)
        keys = [(int(r),) for r in ring]
    elif style == "doodle":
        owner = Image.new("I", (w, h), 0)
        paint = ImageDraw.Draw(owner)
        s = w / width
        for k, item in enumerate((i for i in scene.items if isinstance(i, Clip)), start=1):
            paint.polygon([(x * s, y * s) for x, y in item.polygon], fill=k)
        owner_of = np.asarray(owner)
        spot = np.clip(centres.astype(int), 0, (h - 1, w - 1))
        keys = [(int(owner_of[y, x]), int(round(math.log(a + 1) * 1.6)), k % 2)
                for k, ((y, x), a) in enumerate(zip(spot, areas))]
    else:
        # Shapes of one size share a color, and every second row of them another, so the tiles make a pattern.
        size = np.round(np.log(areas + 1) * 3).astype(int)
        cell = math.sqrt(float(np.median(areas))) * (4.0 if style == "quilt" else 2.0)
        checker = ((centres[:, 0] // cell).astype(int) + (centres[:, 1] // cell).astype(int)) % 2
        keys = [(int(a), int(c)) for a, c in zip(size, checker)]
    chosen: dict[tuple, str] = {}
    near: dict[int, list[str]] = {}
    for turn, key in enumerate(sorted(set(keys))):
        group = near.setdefault(key[0] if style == "doodle" else 0, [])
        options = [c for c in order if c not in group[-2:]] or order
        used = [list(chosen.values()).count(c) for c in options]  # every color gets its turn
        colour = options[used.index(min(used))] if turn % 4 else options[rng.randrange(len(options))]
        chosen[key] = colour
        group.append(colour)
    for k, key in enumerate(keys, start=1):
        table[k] = _rgb(chosen[key])
    edge = np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]])
    edge = edge[edge > 0]
    if style == "mandala" and edge.size:  # the page around the mandala stays clear
        table[np.bincount(edge).argmax()] = _rgb(paper)
    inside = ndimage.distance_transform_edt(white).astype(np.float32)
    _, (iy, ix) = ndimage.distance_transform_edt(~white, return_indices=True)
    out = table[labels[iy, ix]]
    scale = w / width  # pixels in a point
    shade = 1 - 0.17 * np.exp(-inside / (3.2 * scale))
    grain = np.random.default_rng(seed % 2 ** 32).normal(0, 1, (h // 2 + 1, w // 2 + 1)).astype(np.float32)
    grain = ndimage.gaussian_filter1d(grain, 1.4, axis=1).repeat(2, 0).repeat(2, 1)[:h, :w]
    out *= (shade * (1 + 0.022 * grain))[..., None]
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")


def scene_lines(b: Board, scene: Scene, line_width: float, colour: str) -> None:
    draw_scene(b.canvas, scene, 0, -scene.height, line_width, tuple(c / 255 for c in _rgb(colour)))


def design(b: Board, x: float, y: float, width: float, height: float, style: str, seed: int, level: str, colors: ColorSet,
           *, pixels: int, paper: str | None = None, line: str | None = None, colored: bool = True,
           weight: float = 1.0) -> None:
    """One design of the coloring book, ``width`` x ``height`` points, colored in or as plain lines. It is drawn at the
    size asked for, so its shapes are as big as in the book."""
    paper = paper or colors.paper
    if colored:
        under = _filled(style, seed, level, width, height, colors.art, paper, pixels)
        if style == "mandala":
            with b.inside(arc(x + width / 2, y + height / 2, min(width, height) / 2 - 1)):
                b.picture(under, x, y, width, height)
        else:
            b.picture(under, x, y, width, height)
    scene = draw_design(style, seed, level, width, height)
    with b.at(x, y):
        scene_lines(b, scene, max(get_level(level).line_width, 1.2) * weight, line or colors.line)


def pencil(b: Board, x: float, y: float, length: float, thick: float, turn: float, colour: str) -> None:
    """A colored pencil with its tip at (x, y), pointing left and turned by degrees."""
    wood, dark = "#f0d2a4", mix(colour, "#000000", 0.28)
    with b.at(x, y, turn):
        t = thick / 2
        cone = thick * 1.45
        b.shape([(cone, -t), (length, -t), (length, t), (cone, t)], colour)
        b.shape([(cone, -t), (length, -t), (length, -t * 0.36), (cone, -t * 0.36)], mix(colour, "#ffffff", 0.3))
        b.shape([(cone, t * 0.36), (length, t * 0.36), (length, t), (cone, t)], dark)
        scallop = [(0.0, 0.0), (cone, -t)]
        for k in range(3):
            top = -t + k * 2 * t / 3
            scallop += [(cone + thick * 0.24 * math.sin(math.pi * j / 8), top + 2 * t / 3 * j / 8) for j in range(9)]
        scallop.append((cone, t))
        b.shape(scallop, wood)
        b.shape([(0, 0), (cone * 0.36, -t * 0.36), (cone * 0.42, 0), (cone * 0.36, t * 0.36)], colour)


# ------------------------------------------------------------------------------------------ puzzles

def _spots(ws: pz.WordSearch) -> list[tuple[str, int, int, int, int]]:
    """Found words that don't share a square, longest first, so the colored marks stay clear."""
    used: set[tuple[int, int]] = set()
    out = []
    for word, r, c, dr, dc in sorted(ws.placements, key=lambda p: -len(p[0])):
        cells = {(r + dr * k, c + dc * k) for k in range(len(word))}
        around = {(a + i, d + j) for a, d in cells for i in (-1, 0, 1) for j in (-1, 0, 1)}
        if not around & used:
            out.append((word, r, c, dr, dc))
            used |= cells
    return out


def word_search(b: Board, side: float, ws: pz.WordSearch, colors: ColorSet, *, rows: int | None = None) -> None:
    """The puzzle in a ``side`` wide square from (0, 0), some of its words marked as if with colored pens."""
    n = ws.size
    cell = side / n
    inks = [c for c in colors.art if 0.12 < light(c) < 0.8] or list(colors.art)
    for k, (word, r, c, dr, dc) in enumerate(_spots(ws)[:7]):
        x1, y1 = (c + 0.5) * cell, (r + 0.5) * cell
        x2, y2 = x1 + dc * (len(word) - 1) * cell, y1 + dr * (len(word) - 1) * cell
        b.path([(x1, y1), (x2, y2)], mix(inks[k % len(inks)], "#ffffff", 0.35), cell * 0.84)
    size = cell * 0.62
    for r, row in enumerate(ws.grid):
        for c, ch in enumerate(row):
            b.words((c + 0.5) * cell, (r + 0.5) * cell + size * 0.35, ch, "sans-bold", size, "#23232e")


def sudoku(b: Board, side: float, sd: pz.Sudoku, colors: ColorSet) -> None:
    cell = side / 9
    tint = mix(colors.accent, "#ffffff", 0.72)
    for r in range(3):
        for c in range(3):
            if (r + c) % 2:
                b.rect(c * 3 * cell, r * 3 * cell, 3 * cell, 3 * cell, tint)
    for k in range(10):
        width = side / 110 if k % 3 == 0 else side / 420
        b.path([(k * cell, 0), (k * cell, side)], "#23232e", width)
        b.path([(0, k * cell), (side, k * cell)], "#23232e", width)
    size = cell * 0.68
    pens = [c for c in colors.art if light(c) < 0.42] or [colors.ink]
    empty = 0
    for i, given in enumerate(sd.puzzle):
        r, c = divmod(i, 9)
        x, y = (c + 0.5) * cell, (r + 0.5) * cell + size * 0.35
        if given:
            b.words(x, y, str(given), "sans-bold", size, "#23232e")
        else:
            empty += 1
            if empty % 5 == 2:  # a few answers written in, as if the reader has started
                b.words(x, y, str(sd.solution[i]), "sans-italic", size, pens[empty // 5 % len(pens)])


def maze(b: Board, width: float, height: float, mz: pz.Maze, colors: ColorSet, *, wall: str = "#23232e",
         start: bool = True) -> None:
    """The maze fitted into the box, with the first part of its way drawn in."""
    cell = min(width / mz.cols, height / mz.rows)
    x0, y0 = (width - cell * mz.cols) / 2, (height - cell * mz.rows) / 2
    lw = max(cell / 6.5, 1.2)

    def at(r: float, c: float) -> tuple[float, float]:
        return x0 + (c + 0.5) * cell, y0 + (r + 0.5) * cell

    way = [at(-0.75, mz.entrance), *(at(r, c) for r, c in mz.path[:max(6, int(len(mz.path) * 0.42))])]
    b.path(way, mix(colors.accent2, "#ffffff", 0.1), cell * 0.42)
    w, h = cell * mz.cols, cell * mz.rows
    runs = [((x0, y0), (x0, y0 + h)), ((x0 + w, y0), (x0 + w, y0 + h))]
    for c in range(mz.cols):
        if c != mz.entrance:
            runs.append(((x0 + c * cell, y0), (x0 + (c + 1) * cell, y0)))
        if c != mz.exit:
            runs.append(((x0 + c * cell, y0 + h), (x0 + (c + 1) * cell, y0 + h)))
    for r in range(mz.rows):
        for c in range(mz.cols):
            x, y = x0 + c * cell, y0 + r * cell
            if c < mz.cols - 1 and mz.east[r * mz.cols + c]:
                runs.append(((x + cell, y), (x + cell, y + cell)))
            if r < mz.rows - 1 and mz.south[r * mz.cols + c]:
                runs.append(((x, y + cell), (x + cell, y + cell)))
    for a, z in runs:
        b.path([a, z], wall, lw)
    if start:
        x, y = way[-1]
        b.disc(x, y, cell * 0.34, colors.accent2, "#ffffff", cell * 0.09)


def writing_pencil(b: Board, x: float, y: float, length: float, thick: float, turn: float, colors: ColorSet) -> None:
    """A yellow pencil with an eraser, tip at (x, y)."""
    pencil(b, x, y, length, thick, turn, "#ffc53d" if colors.key != "midnight" else colors.accent)
    with b.at(x, y, turn):
        t = thick / 2
        b.rect(length, -t, thick * 0.55, thick, "#c9ced8")
        b.path([(length + thick * 0.18, -t), (length + thick * 0.18, t)], "#9aa1b0", thick * 0.05)
        b.path([(length + thick * 0.36, -t), (length + thick * 0.36, t)], "#9aa1b0", thick * 0.05)
        b.rect(length + thick * 0.55, -t, thick * 0.75, thick, "#ff8fa0", r=thick * 0.28)
        b.shape([(0, 0), (thick * 0.52, -t * 0.36), (thick * 0.6, 0), (thick * 0.52, t * 0.36)], "#33333d")


# ------------------------------------------------------------------------------------------ calm pictures for journals

def hills(b: Board, x0: float, x1: float, top: float, bottom: float, colors: ColorSet, seed: int, *, layers: int = 6
          ) -> None:
    """A sun over rows of hills, lightest at the back."""
    rng = random.Random(f"hills:{seed}")
    width, height = x1 - x0, bottom - top
    dark = light(colors.ground) < 0.35
    near = mix(colors.ground, "#000000", 0.25) if dark else mix(colors.ground, colors.ink, 0.72)
    far = mix(colors.far or colors.accent2, colors.accent, 0.18)
    sx, r = x0 + width * rng.uniform(0.3, 0.7), min(width * 0.17, height * 0.3)
    sy = top + height * 0.2
    for k in range(4, 0, -1):
        with b.faint(0.10):
            b.disc(sx, sy, r * (1 + 0.32 * k), colors.accent)
    b.disc(sx, sy, r, colors.accent)
    for k in range(layers):
        t = k / (layers - 1)
        y = top + height * (0.2 + 0.68 * t)
        rise = height * (0.105 - 0.045 * t)
        phase, turns = rng.uniform(0, TAU), rng.uniform(0.55, 1.15)
        line = [(x, yy - rise * 0.35 * math.sin(phase * 2 + (x - x0) / width * TAU * turns * 2.3))
                for x, yy in wave(x0, x1, y, rise, turns, phase)]
        tone = mix(far, near, 0.04 + 0.96 * t ** 0.85)
        b.shape([*line, (x1, bottom), (x0, bottom)], tone)


def tiles(b: Board, x0: float, y0: float, x1: float, y1: float, size: float, colors: ColorSet, seed: int) -> None:
    """Rows of simple shapes: quarter circles, half circles, leaves, dots and triangles."""
    rng = random.Random(f"tiles:{seed}")
    cols, rows = math.ceil((x1 - x0) / size), math.ceil((y1 - y0) / size)
    last: tuple[str, str] | None = None
    for r in range(rows):
        for c in range(cols):
            while True:
                back, front = rng.sample(colors.art, 2)
                if abs(light(back) - light(front)) > 0.12 and (back, front) != last:
                    break
            last = (back, front)
            x, y, s = x0 + c * size, y0 + r * size, size
            b.rect(x, y, s + 0.6, s + 0.6, back)
            kind = rng.choice(("quarter", "quarter", "leaf", "half", "dot", "triangle", "rings"))
            turn = rng.randrange(4) * 90
            with b.at(x + s / 2, y + s / 2, turn):
                h = s / 2
                if kind == "quarter":
                    b.shape([(-h, -h), *arc(-h, -h, s, s, 0, -90)], front)
                elif kind == "leaf":
                    b.shape([*arc(-h, h, s, s, 90, 0), *arc(h, -h, s, s, 270, 180)], front)
                elif kind == "half":
                    b.shape(arc(-h, 0, h, h, -90, 90), front)
                    b.shape(arc(0, 0, h, h, -90, 90), mix(front, back, 0.45))
                elif kind == "dot":
                    b.disc(0, 0, h * 0.62, front)
                elif kind == "triangle":
                    b.shape([(-h, -h), (h, -h), (-h, h)], front)
                else:
                    for k, ring in enumerate((1.0, 0.72, 0.44)):
                        b.shape([(-h, h), *arc(-h, h, s * ring, s * ring, 90, 0)], front if k % 2 == 0 else back)


def rainbow(b: Board, cx: float, base: float, r: float, colors: Sequence[str], gap: float = 0.05) -> None:
    """Arches inside each other, standing on ``base``."""
    step = r / (len(colors) + 0.9)
    for k, colour in enumerate(colors):
        mid = r - step * (k + 0.5)
        b.canvas.saveState()
        b.canvas.setLineCap(0)
        b.path([(cx - mid, base), *arc(cx, base - r * 0.35, mid, mid, 180, 0), (cx + mid, base)], colour,
               step * (1 - gap * 2.4))
        b.canvas.restoreState()


def loops(b: Board, w: float, h: float, bleed: float, colour: str, seed: int, width: float, count: int = 9) -> None:
    """Flowing lines side by side, like the grain of wood."""
    rng = random.Random(f"loops:{seed}")
    knots = [(rng.uniform(0.0, 1.0), rng.uniform(-0.06, 0.06)) for _ in range(5)]
    for k in range(count):
        y = h * k / (count - 1)
        pts = [(-bleed + (w + 2 * bleed) * t / 4, y + h * knots[t][1] * (1 + 0.5 * math.sin(k * 0.9))) for t in range(5)]
        b.path(bend(pts, steps=14), colour, width)


# ------------------------------------------------------------------------------------------ small doodles

def bulb(b: Board, x: float, y: float, r: float, fill: str, line: str, width: float) -> None:
    glass = [*arc(x, y, r, r, 235, -55), (x + r * 0.34, y + r * 1.25), (x - r * 0.34, y + r * 1.25)]
    b.shape(glass, fill, line, width)
    b.rect(x - r * 0.36, y + r * 1.2, r * 0.72, r * 0.42, "#d6dae3", line, width, r=r * 0.12)
    b.path([(x - r * 0.24, y + r * 1.41), (x + r * 0.24, y + r * 1.41)], line, width * 0.7)
    b.path([(x - r * 0.3, y + r * 0.1), (x - r * 0.12, y + r * 0.42), (x, y + r * 0.12), (x + r * 0.12, y + r * 0.42),
            (x + r * 0.3, y + r * 0.1)], line, width * 0.8)


def bubble(b: Board, x: float, y: float, w: float, h: float, fill: str, line: str, width: float, tail: int = 1) -> None:
    """A speech bubble around (x, y); its tail points down to the right (1) or left (-1)."""
    oval = arc(x, y, w / 2, h / 2)
    b.shape([(x + tail * w * 0.12, y + h * 0.4), (x + tail * w * 0.42, y + h * 0.72), (x + tail * w * 0.34, y + h * 0.3)],
            fill, line, width)
    b.shape(oval, fill, line, width)
    b.shape([(x + tail * w * 0.14, y + h * 0.36), (x + tail * w * 0.36, y + h * 0.58), (x + tail * w * 0.32, y + h * 0.28)],
            fill)


def bolt(b: Board, x: float, y: float, r: float, fill: str, line: str, width: float) -> None:
    b.shape([(x + r * 0.25, y - r), (x - r * 0.55, y + r * 0.15), (x - r * 0.05, y + r * 0.15), (x - r * 0.25, y + r),
             (x + r * 0.55, y - r * 0.2), (x + r * 0.05, y - r * 0.2)], fill, line, width)


def heart(b: Board, x: float, y: float, r: float, fill: str, line: str, width: float) -> None:
    from kdp_autopilot.makers.tracing.ink import heart_points

    b.shape(heart_points(x, y, r), fill, line, width)
