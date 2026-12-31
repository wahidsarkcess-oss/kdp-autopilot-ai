"""Artwork without flowers for the designed journals: the height lines of a map, ridges and a compass ring.

Not every reader wants flowers on the cover. These drawings take the same places on a page as the plants of
``themes`` (a corner, an edge, the foot of the page, a ring around the title), so every page and cover layout works
with them. They are made of the same ``Shape`` list, so ``paint`` prints them in color or as ink lines.
"""

from __future__ import annotations

import math
import random
from dataclasses import replace

from kdp_autopilot.makers.designed import flora as fl
from kdp_autopilot.makers.designed.flora import BERRY, CENTER, LEAF, LEAF2, LEAF3, PETAL, PETAL3, STEM, Point, Shape


class _Land:
    """One hill seen from above: every height line has the same bumps, a little softer further out."""

    def __init__(self, rng: random.Random):
        self.waves = [(k, rng.uniform(0, 6.28), rng.uniform(0.6, 1.0) / k) for k in (2, 3, 5)]

    def bump(self, a: float) -> float:
        return sum(size * math.sin(k * a + phase) for k, phase, size in self.waves)

    def line(self, x: float, y: float, r: float, rough: float, start: float, end: float, *, tall: float = 1.0,
             n: int = 72) -> list[Point]:
        out = []
        for i in range(n + 1):
            a = start + (end - start) * i / n
            k = r * (1 + rough * self.bump(a))
            out.append((x + k * math.cos(a), y + k * tall * math.sin(a)))
        return out


def _stroke(line: list[Point], width: float, role: str, strength: float = 1.0) -> Shape:
    return replace(fl.ribbon(line, width, width, role, strength), line=0.0)


def _dot(x: float, y: float, r: float, role: str = CENTER) -> Shape:
    return replace(fl.disc(x, y, r, role, n=16), line=0.0)


def _diamond(x: float, y: float, r: float, role: str = CENTER, tall: float = 1.5) -> Shape:
    return Shape(((x, y - r * tall), (x + r, y), (x, y + r * tall), (x - r, y)), role, a=(x, y - r), b=(x, y + r),
                 cover=1.0, line=0.6)


def _hill(rng: random.Random, x: float, y: float, reach: float, start: float, end: float, rings: int) -> list[Shape]:
    """Height lines around (x, y) between two directions, with a soft wash of color at the top of the hill."""
    land = _Land(rng)
    out: list[Shape] = []
    for k, (size, role, strength) in enumerate(((0.78, LEAF3, 0.45), (0.52, LEAF, 0.5), (0.27, PETAL, 0.6))):
        edge = land.line(x, y, reach * size, 0.12, start, end)
        out.append(Shape(tuple([(x, y), *edge]), role, a=(x, y), b=edge[len(edge) // 2], strength=strength, line=0.0))
    for k in range(rings):
        r = reach * (0.16 + 0.84 * k / max(rings - 1, 1))
        main = k % 3 == 2
        out.append(_stroke(land.line(x, y, r, 0.12, start, end), 1.35 if main else 0.6, STEM if main else BERRY,
                           0.95 if main else 0.8))
    return out


def corner(theme, rng: random.Random, x: float, y: float, reach: float, toward: tuple[float, float], *,
           blooms: int = 3, big: float = 0.3, reach_out: float = 0.8) -> list[Shape]:
    sx, sy = toward
    start = math.atan2(0, sx) if sx > 0 else math.pi
    end = math.atan2(sy, 0)
    if sx < 0 and sy < 0:
        end = 1.5 * math.pi
    pad = 0.12 * (1 if end > start else -1)
    size = reach * (0.93 if reach > 200 else 0.8 * rng.uniform(0.85, 1.0))  # smaller on a page than on a cover
    out = _hill(rng, x, y, size, start - pad, end + pad, 6 + blooms)
    a = start + (end - start) * rng.uniform(0.42, 0.58)
    return [*out, _diamond(x + math.cos(a) * reach * 0.3, y + math.sin(a) * reach * 0.3, reach * 0.045)]


def sprig(theme, rng: random.Random, x: float, y: float, angle: float, length: float, *, bend: float = 0.3,
          bloom: float = 0.13, which: int = 0) -> list[Shape]:
    """A small hill at the edge, with a dotted trail running into the page."""
    out = _hill(rng, x, y, length * 0.62, angle - 1.75, angle + 1.75, 5)
    trail = fl.arc(x, y, angle, length, bend)
    first = int(len(trail) * 0.7)
    spots = [trail[min(first + i * max((len(trail) - 1 - first) // 4, 1), len(trail) - 1)] for i in range(5)]
    out += [_dot(px, py, 1.15, STEM) for px, py in spots]
    return out


def vine(theme, rng: random.Random, x: float, y0: float, y1: float, sway: float) -> list[Shape]:
    """Three lines down the outside edge, like the edge of a map, with a marker here and there."""
    phase, out = rng.uniform(0, 6.28), []
    n = 90
    for k, (shift, width, role) in enumerate(((3.5, 1.4, STEM), (-1.5, 0.6, BERRY), (-6.0, 0.6, BERRY))):
        line = [(x + shift + sway * 0.55 * math.sin(6.5 * i / n + phase + 0.16 * k), y0 + (y1 - y0) * i / n)
                for i in range(n + 1)]
        out.append(_stroke(line, width, role, 0.95 if k == 0 else 0.8))
        if k == 1:
            marks = line
    for i, t in enumerate((0.09, 0.3, 0.5, 0.7, 0.91)):
        px, py = marks[int(t * n)]
        out.append(_diamond(px, py + rng.uniform(-8, 8), 3.6 if i % 2 else 5.2, PETAL if i % 2 else CENTER))
    for i in range(6):
        px, py = marks[int((0.16 + 0.135 * i) * n)]
        out.append(_dot(px - 7.5, py, 0.95, STEM))
    return out


def meadow(theme, rng: random.Random, width: float, bottom: float, height: float) -> list[Shape]:
    """Ridges one behind the other, high at the sides and low in the middle."""
    out: list[Shape] = []
    layers = ((1.0, LEAF3, 0.5), (0.84, PETAL3, 0.8), (0.7, LEAF, 0.7), (0.52, PETAL, 0.75), (0.36, LEAF2, 0.85))
    n = 120
    for k, (tall, role, strength) in enumerate(layers):
        p = [rng.uniform(0, 6.28) for _ in range(4)]
        edge = []
        for i in range(n + 1):
            t = i / n
            side = 0.42 + 0.58 * abs(2 * t - 1) ** 1.3
            rough = 0.72 + 0.16 * math.sin(5.1 * t + p[0]) + 0.08 * abs(math.sin(13 * t + p[1])) \
                + 0.025 * math.sin(37 * t + p[2]) + 0.015 * math.sin(71 * t + p[3])
            edge.append((-6 + (width + 12) * t, bottom + 4 - height * tall * side * rough))
        out.append(Shape(tuple([(-6, bottom + 6), *edge, (width + 6, bottom + 6)]), role, None, (0, bottom - height),
                         (0, bottom), strength, -0.55, (), 0.94, 0.0))
        out.append(_stroke(edge, 0.7, STEM if k % 2 == 0 else BERRY, 0.85))
    if height < 150:  # the foot of a page: no room for a sun between the words
        return out
    return [fl.disc(width * rng.uniform(0.17, 0.25), bottom - height * 0.98, height * 0.1, CENTER, n=36), *out]


def wreath(theme, rng: random.Random, cx: float, cy: float, rx: float, ry: float, *, weight: float = 1.0) -> list[Shape]:
    """A compass ring: height lines all the way round, small marks, and four pointers."""
    land = _Land(rng)
    tall = ry / rx
    out: list[Shape] = []
    outer = land.line(cx, cy, rx * 1.13, 0.028, 0, 2 * math.pi, tall=tall, n=140)
    inner = land.line(cx, cy, rx * 0.93, 0.028, 0, 2 * math.pi, tall=tall, n=140)
    out.append(Shape(tuple(outer + inner[::-1]), LEAF3, LEAF, (cx, cy - ry), (cx, cy + ry), 0.55, 0.0, (), 0.0, 0.0))
    for k, size in enumerate((0.9, 0.95, 1.0, 1.05, 1.1, 1.16)):
        main = k in (1, 4)
        out.append(_stroke(land.line(cx, cy, rx * size, 0.028, 0, 2 * math.pi, tall=tall, n=140),
                           (1.5 if main else 0.6) * weight, STEM if main else BERRY, 0.95 if main else 0.8))
    for i in range(24):
        if i % 6:
            a = math.pi * i / 12
            out.append(_dot(cx + rx * 1.225 * math.cos(a), cy + ry * 1.225 * math.sin(a), 1.25 if i % 3 else 2.0,
                            CENTER if i % 3 == 0 else STEM))
    for i in range(4):
        a = math.pi * i / 2
        x, y = cx + rx * 1.03 * math.cos(a), cy + ry * 1.03 * math.sin(a)
        long, wide = rx * 0.17 * weight, rx * 0.055 * weight
        c, s = math.cos(a), math.sin(a)
        for side, role in ((1, LEAF2), (-1, CENTER)):
            points = ((x + c * long, y + s * long), (x - s * wide * side, y + c * wide * side), (x - c * long, y - s * long))
            out.append(Shape(points, role, a=points[0], b=points[2], cover=1.0, line=0.8))
    return out
