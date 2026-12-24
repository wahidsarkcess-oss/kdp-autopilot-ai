"""Flowers, leaves and stems for the designed journals: shapes only, no color and no files.

Every plant is built here from curves and a random seed, so all the artwork is the app's own. A drawing is a list
of ``Shape`` (a closed outline with a color role, its veins and how it is shaded) in back-to-front order.
``paint`` turns the same list into a watercolor picture (color paper) or into ink lines (black-and-white paper).

Coordinates are points (1/72 inch), y pointing down.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, replace

Point = tuple[float, float]

# Color roles. A theme gives each one its color.
LEAF, LEAF2, LEAF3, STEM = "leaf", "leaf2", "leaf3", "stem"
PETAL, PETAL2, PETAL3 = "petal", "petal2", "petal3"
CENTER, ANTHER, BERRY = "center", "anther", "berry"


@dataclass(frozen=True)
class Shape:
    points: tuple[Point, ...]
    role: str
    mix: str | None = None  # a second role the color runs into, from ``a`` (base) to ``b`` (tip)
    a: Point = (0.0, 0.0)
    b: Point = (1.0, 0.0)
    strength: float = 1.0  # how much pigment
    fade: float = 0.0  # 0: even; 1: nearly clear at the base, full at the tip; -1 the other way round
    veins: tuple[tuple[Point, ...], ...] = ()
    cover: float = 0.0  # how much of what is under it is hidden (petals over leaves)
    line: float = 1.0  # outline weight in the ink version


# ------------------------------------------------------------------------------------------ geometry

def _rot(p: Point, angle: float) -> Point:
    c, s = math.cos(angle), math.sin(angle)
    return p[0] * c - p[1] * s, p[0] * s + p[1] * c


def place(points, x: float, y: float, angle: float, squash: float = 1.0, tilt: float = 0.0) -> tuple[Point, ...]:
    """Turn by ``angle``, flatten across ``tilt`` by ``squash`` (a flower seen from the side) and move to (x, y)."""
    out = []
    for p in points:
        q = _rot(p, angle)
        if squash != 1.0:
            q = _rot(q, -tilt)
            q = _rot((q[0], q[1] * squash), tilt)
        out.append((q[0] + x, q[1] + y))
    return tuple(out)


def curve(points: list[Point], steps: int = 10) -> list[Point]:
    """A smooth line through the points (Catmull-Rom)."""
    if len(points) < 3:
        (x0, y0), (x1, y1) = points[0], points[-1]
        return [(x0 + (x1 - x0) * k / steps, y0 + (y1 - y0) * k / steps) for k in range(steps + 1)]
    pts = [points[0], *points, points[-1]]
    out: list[Point] = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1:i + 3]
        for k in range(steps):
            t = k / steps
            out.append(tuple(0.5 * ((2 * p1[d]) + (-p0[d] + p2[d]) * t
                                    + (2 * p0[d] - 5 * p1[d] + 4 * p2[d] - p3[d]) * t * t
                                    + (-p0[d] + 3 * p1[d] - 3 * p2[d] + p3[d]) * t ** 3) for d in (0, 1)))
    out.append(points[-1])
    return out


def heading(line: list[Point], i: int) -> float:
    a, b = line[max(i - 1, 0)], line[min(i + 1, len(line) - 1)]
    return math.atan2(b[1] - a[1], b[0] - a[0])


def ribbon(line: list[Point], w0: float, w1: float, role: str = STEM, strength: float = 1.0) -> Shape:
    """A stem: a line that goes from ``w0`` wide to ``w1`` wide."""
    left, right = [], []
    n = max(len(line) - 1, 1)
    for i, (x, y) in enumerate(line):
        a = heading(line, i) + math.pi / 2
        half = (w0 + (w1 - w0) * i / n) / 2
        left.append((x + math.cos(a) * half, y + math.sin(a) * half))
        right.append((x - math.cos(a) * half, y - math.sin(a) * half))
    return Shape(tuple(left + right[::-1]), role, a=line[0], b=line[-1], strength=strength, line=0.55)


def disc(x: float, y: float, r: float, role: str, *, strength: float = 1.0, cover: float = 0.0, n: int = 30,
         rng: random.Random | None = None, mix: str | None = None, line: float = 0.8) -> Shape:
    p1, p2 = (rng.uniform(0, 6.28), rng.uniform(0, 6.28)) if rng else (0.0, 0.0)
    amp = 0.045 if rng else 0.0
    wobble = [1 + amp * (math.sin(4 * math.pi * k / n + p1) + 0.6 * math.sin(6 * math.pi * k / n + p2))
              for k in range(n)]
    pts = tuple((x + r * wobble[k] * math.cos(2 * math.pi * k / n), y + r * wobble[k] * math.sin(2 * math.pi * k / n))
                for k in range(n))
    return Shape(pts, role, mix, (x, y - r), (x, y + r), strength, 0.0, (), cover, line)


def leaf(x: float, y: float, angle: float, length: float, width: float, rng: random.Random, *, role: str = LEAF,
         mix: str | None = LEAF2, shape: str = "ovate", bend: float | None = None, strength: float = 1.0,
         veins: bool = True, fade: float = 0.35, cover: float = 0.0) -> Shape:
    """One leaf growing from (x, y). ``shape``: ovate (pointed), lance (narrow), round (silver dollar), oar."""
    bend = rng.uniform(-0.22, 0.22) if bend is None else bend
    n = 22

    def mid(t: float) -> Point:
        a = bend * t
        return length * t * math.cos(a), length * t * math.sin(a)

    def half(t: float) -> float:
        if shape == "round":
            v = math.sqrt(max(0.0, 1 - (2 * t - 1) ** 2)) * (0.93 + 0.12 * t)
        elif shape == "lance":
            v = math.sin(math.pi * t ** 0.72) ** 0.9
        elif shape == "oar":
            v = math.sin(math.pi * min(t, 1) ** 1.5) ** 0.75
        else:
            v = math.sin(math.pi * t ** 0.62) * (1 - 0.18 * t)
        return max(v, 0.0) * width / 2

    top, low = [], []
    phase, amp = rng.uniform(0, 6.28), rng.uniform(0.02, 0.05) * width
    for k in range(n + 1):
        t = k / n
        mx, my = mid(t)
        a = bend * t * 2 + math.pi / 2
        w1 = half(t) + amp * math.sin(9 * t + phase) * math.sin(math.pi * t)
        w2 = half(t) * rng.uniform(0.985, 1.015) + amp * math.sin(8 * t + phase + 2) * math.sin(math.pi * t)
        top.append((mx + math.cos(a) * w1, my + math.sin(a) * w1))
        low.append((mx - math.cos(a) * w2, my - math.sin(a) * w2))
    outline = place(top + low[::-1], x, y, angle)
    lines = []
    if veins:
        lines.append(place([mid(k / 10) for k in range(10)], x, y, angle))
        if shape in ("ovate", "round", "oar") and width > 7:
            for t in (0.25, 0.42, 0.59, 0.74):
                mx, my = mid(t)
                for side in (1, -1):
                    r = half(min(t + 0.14, 1)) * 0.74
                    tip = mid(min(t + 0.17, 1))
                    a = bend * t * 2 + side * math.pi / 2
                    lines.append(place([(mx, my), (tip[0] + math.cos(a) * r, tip[1] + math.sin(a) * r)], x, y, angle))
    tip = place([mid(1.0)], x, y, angle)[0]
    return Shape(outline, role, mix, (x, y), tip, strength * rng.uniform(0.82, 1.12), fade, tuple(lines), cover)


# ------------------------------------------------------------------------------------------ flowers

def _petal(length: float, width: float, rng: random.Random, notch: float, ripple: float, narrow: float) -> list[Point]:
    """A petal growing along +x from (0, 0)."""
    n = 48
    shift = rng.uniform(-0.25, 0.25)
    p1, p2 = rng.uniform(0, 6.28), rng.uniform(0, 6.28)
    out = []
    for k in range(n):
        phi = 2 * math.pi * k / n
        base = 0.5 - 0.5 * math.cos(phi)  # 0 at the base, 1 at the tip
        x = length * base
        y = width / 2 * math.sin(phi) * (narrow + (1.28 - narrow) * base)
        tipness = max(0.0, base - 0.45) / 0.55
        x -= length * notch * math.exp(-(((phi - math.pi - shift) / 0.4) ** 2))
        x += length * ripple * tipness * math.sin(5 * phi + p1)
        y += width * ripple * tipness * math.sin(4 * phi + p2)
        out.append((x, y))
    return out


def _petal_shape(x: float, y: float, angle: float, length: float, width: float, rng: random.Random, *, role: str,
                 mix: str | None, squash: float, tilt: float, start: float = 0.0, notch: float = 0.1,
                 ripple: float = 0.02, narrow: float = 0.55, strength: float = 1.0, fade: float = 0.55,
                 cover: float = 0.94, veins: int = 3) -> Shape:
    pts = [(px + start, py) for px, py in _petal(length, width, rng, notch, ripple, narrow)]
    lines = []
    for k in range(veins):
        s = 0.0 if veins == 1 else (k / (veins - 1) - 0.5) * 2
        lines.append(place([(start + length * t, s * width * 0.3 * t ** 1.2) for t in (0.12, 0.3, 0.48, 0.66)],
                           x, y, angle, squash, tilt))
    tip = place([(start + length, 0)], x, y, angle, squash, tilt)[0]
    return Shape(place(pts, x, y, angle, squash, tilt), role, mix, (x, y), tip, strength * rng.uniform(0.85, 1.12),
                 fade, tuple(lines), cover)


def _stamens(x: float, y: float, r: float, rng: random.Random, squash: float, tilt: float, count: int) -> list[Shape]:
    out: list[Shape] = []
    for k in range(count):
        a = 2 * math.pi * k / count + rng.uniform(-0.15, 0.15)
        d = r * rng.uniform(0.62, 1.12)
        (x1, y1), = place([(d, 0)], x, y, a, squash, tilt)
        out.append(replace(ribbon([(x, y), ((x + x1) / 2 + rng.uniform(-0.3, 0.3), (y + y1) / 2), (x1, y1)],
                                  max(r * 0.05, 0.25), max(r * 0.04, 0.2), CENTER, 0.75), line=0.3))
        out.append(disc(x1, y1, r * rng.uniform(0.085, 0.13), ANTHER, n=8, strength=1.1, line=0.45))
    out.append(disc(x, y, r * 0.3, CENTER, strength=1.05, cover=0.5, rng=rng, mix=LEAF2))
    return out


def wild_rose(x: float, y: float, r: float, rng: random.Random, *, squash: float | None = None,
              roles: tuple[str, str] = (PETAL, PETAL2)) -> list[Shape]:
    """An open five-petal flower with a ring of stamens."""
    squash = rng.uniform(0.76, 0.97) if squash is None else squash
    tilt, turn = rng.uniform(0, math.pi), rng.uniform(0, math.pi)
    order = [0, 2, 4, 1, 3]
    out = [_petal_shape(x, y, turn + k * 2 * math.pi / 5 + rng.uniform(-0.08, 0.08), r * rng.uniform(0.94, 1.06),
                        r * rng.uniform(1.0, 1.14), rng, role=roles[0], mix=roles[1], squash=squash, tilt=tilt,
                        notch=rng.uniform(0.06, 0.15), ripple=0.022, narrow=0.42) for k in order]
    return out + _stamens(x, y, r * 0.36, rng, squash, tilt, 16)


def garden_rose(x: float, y: float, r: float, rng: random.Random, *, squash: float | None = None,
                roles: tuple[str, str] = (PETAL, PETAL2)) -> list[Shape]:
    """A full, many-petalled flower: rings of petals getting smaller and deeper toward the middle."""
    squash = rng.uniform(0.84, 0.98) if squash is None else squash
    tilt, turn = rng.uniform(0, math.pi), rng.uniform(0, math.pi)
    out: list[Shape] = []
    rings = ((7, 1.0, 0.86, 0.62), (6, 0.78, 0.76, 0.8), (6, 0.58, 0.62, 0.98), (5, 0.4, 0.46, 1.16),
             (4, 0.25, 0.32, 1.32))
    for ring, (count, reach, wide, deep) in enumerate(rings):
        for k in range(count):
            a = turn + ring * 0.55 + k * 2 * math.pi / count + rng.uniform(-0.12, 0.12)
            out.append(_petal_shape(x, y, a, r * reach * rng.uniform(0.94, 1.05), r * wide * rng.uniform(0.92, 1.08),
                                    rng, role=roles[0], mix=roles[1], squash=squash, tilt=tilt,
                                    notch=rng.uniform(0.02, 0.09), ripple=0.028, narrow=0.62, strength=deep,
                                    fade=-0.45, cover=0.96, veins=0 if ring > 1 else 3))
    out.append(disc(x, y, r * 0.085, roles[1], strength=1.35, cover=0.6, rng=rng))
    return out


def daisy(x: float, y: float, r: float, rng: random.Random, *, squash: float | None = None, petals: int = 15,
          roles: tuple[str, str] = (PETAL3, PETAL)) -> list[Shape]:
    squash = rng.uniform(0.68, 0.95) if squash is None else squash
    tilt, turn = rng.uniform(0, math.pi), rng.uniform(0, math.pi)
    order = list(range(0, petals, 2)) + list(range(1, petals, 2))
    out = [_petal_shape(x, y, turn + k * 2 * math.pi / petals + rng.uniform(-0.05, 0.05), r * rng.uniform(0.78, 0.9),
                        r * 0.33, rng, role=roles[0], mix=roles[1], squash=squash, tilt=tilt, start=r * 0.14,
                        notch=0.03, ripple=0.008, narrow=0.6, fade=0.2, veins=1) for k in order]
    out.append(disc(x, y, r * 0.27, CENTER, strength=1.1, cover=0.97, rng=rng, mix=ANTHER))
    for _ in range(16):
        a, d = rng.uniform(0, 6.28), r * 0.22 * math.sqrt(rng.random())
        out.append(disc(x + d * math.cos(a), y + d * math.sin(a), r * 0.026, ANTHER, n=6, line=0.3))
    return out


def poppy(x: float, y: float, r: float, rng: random.Random, *, squash: float | None = None,
          roles: tuple[str, str] = (PETAL, PETAL2)) -> list[Shape]:
    squash = rng.uniform(0.72, 0.94) if squash is None else squash
    tilt, turn = rng.uniform(0, math.pi), rng.uniform(0, math.pi)
    out = [_petal_shape(x, y, turn + a + rng.uniform(-0.1, 0.1), r * rng.uniform(0.96, 1.05), r * w, rng,
                        role=roles[0], mix=roles[1], squash=squash, tilt=tilt, notch=0.05, ripple=0.035, narrow=0.62,
                        strength=s, fade=0.3, veins=5)
           for a, w, s in ((0, 1.5, 0.85), (math.pi, 1.5, 0.85), (math.pi / 2, 1.32, 1.0), (-math.pi / 2, 1.32, 1.0))]
    return out + _stamens(x, y, r * 0.34, rng, squash, tilt, 22)


def bud(x: float, y: float, angle: float, size: float, rng: random.Random, *,
        roles: tuple[str, str] = (PETAL, PETAL2)) -> list[Shape]:
    """A half-open flower at the end of a stem, facing ``angle``."""
    out = [_petal_shape(x, y, angle + a, size * s, size * 0.62, rng, role=roles[0], mix=roles[1], squash=1, tilt=0,
                        notch=0.02, ripple=0.012, narrow=0.8, strength=d, fade=-0.35, veins=1)
           for a, s, d in ((-0.3, 0.95, 0.85), (0.3, 0.95, 0.85), (0.0, 1.0, 1.1))]
    for a in (-0.62, 0.62, 0.0):
        out.append(leaf(x - math.cos(angle) * size * 0.08, y - math.sin(angle) * size * 0.08, angle + a, size * 0.55,
                        size * 0.24, rng, shape="lance", veins=False, cover=0.85, bend=-a * 0.5))
    return out


# ------------------------------------------------------------------------------------------ stems with leaves

def _along(line: list[Point], count: int, start: float, end: float):
    for k in range(count):
        t = start + (end - start) * k / max(count - 1, 1)
        i = min(int(t * (len(line) - 1)), len(line) - 1)
        yield k, t, line[i], heading(line, i)


def arc(x: float, y: float, angle: float, length: float, bend: float) -> list[Point]:
    """A stem line from (x, y) starting toward ``angle`` and turning by ``bend`` radians along the way."""
    pts, a, steps = [(x, y)], angle, 24
    for _ in range(steps):
        a += bend / steps
        x, y = x + math.cos(a) * length / steps, y + math.sin(a) * length / steps
        pts.append((x, y))
    return pts


def leafy(line: list[Point], rng: random.Random, *, count: int, length: float, width: float, shape: str = "ovate",
          spread: float = 0.85, taper: float = 0.45, start: float = 0.14, role: str = LEAF, mix: str | None = LEAF2,
          paired: bool = False, stem: float = 1.3, strength: float = 1.0, tip: bool = True) -> list[Shape]:
    out = [ribbon(line, stem, stem * 0.35)]
    for k, t, (x, y), a in _along(line, count, start, 0.95):
        size = 1 - (1 - taper) * t
        sides = (1, -1) if paired else ((1,) if k % 2 else (-1,))
        for side in sides:
            out.append(leaf(x, y, a + side * spread * rng.uniform(0.82, 1.18), length * size * rng.uniform(0.86, 1.12),
                            width * size * rng.uniform(0.88, 1.1), rng, shape=shape, role=role, mix=mix,
                            strength=strength))
    if tip:
        out.append(leaf(*line[-1], heading(line, len(line) - 1), length * taper * 1.05, width * taper, rng,
                        shape=shape, role=role, mix=mix, strength=strength))
    return out


def eucalyptus(line, rng, size: float, **kw) -> list[Shape]:
    n = max(int(_length(line) / (size * 0.62)), 4)
    return leafy(line, rng, count=n, length=size, width=size * 0.86, shape="round", spread=1.12, paired=True,
                 taper=0.45, stem=max(size * 0.065, 0.7), **kw)


def willow(line, rng, size: float, **kw) -> list[Shape]:
    n = max(int(_length(line) / (size * 0.3)), 5)
    return leafy(line, rng, count=n, length=size, width=size * 0.24, shape="lance", spread=0.62, taper=0.5,
                 stem=max(size * 0.05, 0.7), **kw)


def rose_leaves(line, rng, size: float, **kw) -> list[Shape]:
    n = max(int(_length(line) / (size * 0.55)), 3)
    return leafy(line, rng, count=n, length=size, width=size * 0.52, shape="ovate", spread=0.8, taper=0.55,
                 stem=max(size * 0.055, 0.7), **kw)


def fern(line, rng, size: float, *, role: str = LEAF2, mix: str | None = LEAF, strength: float = 0.9) -> list[Shape]:
    n = max(int(_length(line) / (size * 0.24)), 8)
    out = [ribbon(line, max(size * 0.05, 0.7), 0.35)]
    for _, t, (x, y), a in _along(line, n, 0.1, 0.98):
        reach = size * math.sin(math.pi * (0.18 + 0.8 * t)) ** 0.8
        for side in (1, -1):
            out.append(leaf(x, y, a + side * 0.98, reach * rng.uniform(0.9, 1.08), size * 0.13, rng, shape="lance",
                            role=role, mix=mix, strength=strength, veins=False, bend=-side * 0.3))
    return out


def lavender(line, rng, size: float) -> list[Shape]:
    """A lavender spike: small flowers in rings up the last part of the stem."""
    out = [ribbon(line, max(size * 0.09, 0.6), max(size * 0.05, 0.4))]
    for _, t, (x, y), a in _along(line, 3, 0.1, 0.4):
        for side in (1, -1):
            out.append(leaf(x, y, a + side * 0.45, size * 2.2, size * 0.32, rng, shape="lance", role=LEAF2, mix=LEAF,
                            veins=False, bend=side * 0.2))
    rings = max(int(_length(line) * 0.42 / (size * 0.62)), 6)
    for k, t, (x, y), a in _along(line, rings, 0.54, 1.0):
        s = size * (1.05 - 0.5 * k / rings) * rng.uniform(0.9, 1.08)
        for off in (-1.0, 1.0, -0.42, 0.42, 0.0):
            out.append(leaf(x, y, a + off * 0.95, s * (1.05 - 0.16 * abs(off)), s * 0.5, rng, shape="oar",
                            role=PETAL if off else PETAL2, mix=PETAL2 if off else PETAL, veins=False, fade=0.1,
                            strength=0.95, cover=0.35, bend=0.0))
    return out


def berries(line, rng, size: float, count: int = 7) -> list[Shape]:
    out = [ribbon(line, max(size * 0.2, 0.7), 0.45)]
    for k, t, (x, y), a in _along(line, count, 0.35, 1.0):
        side = 1 if k % 2 else -1
        d = size * rng.uniform(1.5, 2.3) * (1.15 - 0.6 * t)
        bx, by = x + math.cos(a + side * 0.8) * d, y + math.sin(a + side * 0.8) * d
        out.append(ribbon([(x, y), ((x + bx) / 2, (y + by) / 2), (bx, by)], 0.6, 0.45))
        r = size * rng.uniform(0.42, 0.55)
        out.append(disc(bx, by, r, BERRY, cover=0.9, rng=rng, mix=PETAL2, strength=1.05))
        out.append(disc(bx - r * 0.3, by - r * 0.32, r * 0.2, "paper", n=8, cover=0.75, strength=0.0, line=0.0))
    return out


def grass(line, rng, size: float) -> list[Shape]:
    """A seed head of grass or wheat."""
    out = [ribbon(line, max(size * 0.1, 0.6), 0.4, STEM)]
    n = max(int(_length(line) * 0.42 / (size * 0.42)), 6)
    for k, t, (x, y), a in _along(line, n, 0.58, 1.0):
        for side in (1, -1):
            out.append(leaf(x, y, a + side * 0.42, size * (1 - 0.35 * k / n), size * 0.36, rng, shape="lance",
                            role=CENTER, mix=LEAF3, veins=False, fade=0.1, cover=0.3))
    return out


def _length(line: list[Point]) -> float:
    return sum(math.dist(a, b) for a, b in zip(line, line[1:]))


def moved(shapes: list[Shape], dx: float, dy: float) -> list[Shape]:
    def m(points):
        return tuple((x + dx, y + dy) for x, y in points)

    return [replace(s, points=m(s.points), a=m([s.a])[0], b=m([s.b])[0], veins=tuple(m(v) for v in s.veins))
            for s in shapes]


def mirrored(shapes: list[Shape], width: float) -> list[Shape]:
    """The same drawing seen in a mirror (for a left-hand page)."""
    def m(points):
        return tuple((width - x, y) for x, y in points)

    return [replace(s, points=m(s.points), a=m([s.a])[0], b=m([s.b])[0], veins=tuple(m(v) for v in s.veins))
            for s in shapes]


def extent(shapes: list[Shape]) -> tuple[float, float, float, float]:
    xs = [x for s in shapes for x, _ in s.points]
    ys = [y for s in shapes for _, y in s.points]
    return min(xs), min(ys), max(xs), max(ys)
