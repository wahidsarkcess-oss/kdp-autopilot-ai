"""Pattern engine: coloring-page designs drawn by code, with no AI and no downloads.

Every design is made from a style, a seed and a level:

* the same three always give the same design (the seed drives Python's own
  ``random.Random``, never the global random state), so a page can be stored
  as two small numbers and drawn again at any size;
* a different seed gives a different design.

Rules every style follows so the pages work for coloring:

* outlines only, nothing filled, so the art prints as black lines on white;
* every line ends on another line or on the design's frame, so each area is
  closed and can be colored without the color "leaking";
* areas are kept big enough for the level (bigger and fewer for Easy);
* nothing is drawn outside the design area.

Styles: mandalas, geometric tiles, doodle patterns and quilt blocks.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Callable

from kdp_autopilot.coloring.scene import Circle, Clip, Item, Path, Point, Scene, line, polygon, rect, regular_polygon

ENGINE_VERSION = 1  # bump when a change would redraw stored seeds differently
TAU = 2 * math.pi


@dataclass(frozen=True)
class Level:
    key: str
    label: str
    line_width: float  # points
    cell: float  # typical tile size in points
    min_band: float  # thinnest mandala ring in points
    rings: tuple[int, int]
    regions: tuple[int, int]  # doodle regions
    quilt_columns: int
    spacing: float  # doodle fill spacing in points


LEVELS: tuple[Level, ...] = (
    Level("easy", "Easy - big shapes and bold lines (children)", 2.6, 92.0, 30.0, (3, 4), (5, 7), 3, 30.0),
    Level("medium", "Medium - more detail (teens and adults)", 1.6, 58.0, 17.0, (5, 6), (8, 11), 4, 18.0),
    Level("detailed", "Detailed - fine lines and small shapes (adults)", 1.05, 44.0, 11.0, (7, 9), (12, 16), 5,
          13.5),
)


def get_level(key: str) -> Level:
    for level in LEVELS:
        if level.key == key:
            return level
    raise ValueError(f"Unknown level '{key}'")


# ======================================================================================= mandala

def _polar(cx: float, cy: float, r: float, angle: float) -> Point:
    return cx + r * math.cos(angle), cy + r * math.sin(angle)


def _petal(cx: float, cy: float, angle: float, inner: float, outer: float, half: float,
           profile: Callable[[float], float], steps: int = 22) -> Path:
    """A closed petal between radius ``inner`` (base) and ``outer`` (tip), ``half`` radians either side."""
    left, right = [], []
    for i in range(steps + 1):
        t = i / steps
        r = inner + (outer - inner) * t
        h = half * profile(t)
        left.append(_polar(cx, cy, r, angle - h))
        right.append(_polar(cx, cy, r, angle + h))
    points = left + right[::-1]
    return polygon(points)


def _pointed(t: float) -> float:
    return math.sqrt(max(0.0, 1 - t ** 1.7))


def _rounded(t: float) -> float:
    return math.sqrt(max(0.0, 1 - t ** 3.2))


def _lens(t: float) -> float:
    return math.sin(math.pi * t) ** 0.85


def _circle_path(cx: float, cy: float, r: float, weight: float = 1.0) -> Circle:
    return Circle(cx, cy, r, weight)


def _band_motif(rng: random.Random, cx: float, cy: float, a: float, b: float, count: int, offset: float,
                motif: str, level: Level) -> list[Item]:
    items: list[Item] = []
    step = TAU / count
    thick = b - a
    for j in range(count):
        angle = offset + j * step
        if motif == "petals":
            items.append(_petal(cx, cy, angle, a, b, step / 2, _pointed))
            if thick >= 2.4 * level.min_band:
                items.append(_petal(cx, cy, angle, a, a + thick * 0.62, step / 2 * 0.5, _pointed))
        elif motif == "round_petals":
            items.append(_petal(cx, cy, angle, a, b, step / 2, _rounded))
            if thick >= 2.4 * level.min_band:
                items.append(_petal(cx, cy, angle, a, a + thick * 0.55, step / 2 * 0.55, _rounded))
        elif motif == "leaves":
            items.append(_petal(cx, cy, angle, a, b, step / 2 * 0.92, _lens))
            items.append(line(_polar(cx, cy, a, angle), _polar(cx, cy, b, angle)))
        elif motif == "lenses":
            items.append(_petal(cx, cy, angle, a, b, step / 2, _lens))
            if thick >= 2.4 * level.min_band:
                items.append(_petal(cx, cy, angle, a + thick * 0.22, b - thick * 0.22, step / 2 * 0.42, _lens))
        elif motif == "circles":
            mid = (a + b) / 2
            r = min(thick / 2, mid * math.sin(step / 2)) * 0.92
            x, y = _polar(cx, cy, mid, angle)
            items.append(_circle_path(x, y, r))
            if r >= 2 * level.min_band * 0.9:
                items.append(_circle_path(x, y, r * 0.5))
        elif motif == "spokes":
            items.append(line(_polar(cx, cy, a, angle), _polar(cx, cy, b, angle)))
            mid = (a + b) / 2
            r = min(thick, mid * step) * 0.28
            if r >= level.min_band * 0.45:
                x, y = _polar(cx, cy, mid, angle + step / 2)
                items.append(_circle_path(x, y, r))
    if motif == "zigzag":
        points = []
        for j in range(count):
            angle = offset + j * step
            points.append(_polar(cx, cy, a, angle))
            points.append(_polar(cx, cy, b, angle + step / 2))
        items.append(polygon(points))
        if thick >= 2.2 * level.min_band:
            inner = []
            for j in range(count):
                angle = offset + j * step
                inner.append(_polar(cx, cy, a, angle))
                inner.append(_polar(cx, cy, a + thick * 0.5, angle + step / 2))
            items.append(polygon(inner))
    return items


MOTIFS = ("petals", "round_petals", "leaves", "lenses", "circles", "spokes", "zigzag")


def mandala(width: float, height: float, rng: random.Random, level: Level) -> Scene:
    scene = Scene(width, height)
    lw = level.line_width
    cx, cy = width / 2, height / 2
    radius = min(width, height) / 2 - lw * 2
    symmetry = rng.choice((6, 8) if level.key == "easy" else (6, 8, 10, 12))
    rings = rng.randint(*level.rings)
    center = radius * {"easy": 0.2, "medium": 0.14, "detailed": 0.1}[level.key]
    while rings > 1 and (radius - center) / rings < level.min_band * 1.4:
        rings -= 1
    weights = [rng.uniform(0.75, 1.3) for _ in range(rings)]
    total = sum(weights)
    edges = [center]
    for w in weights:
        edges.append(edges[-1] + (radius - center) * w / total)
    edges[-1] = radius

    # Centre: a small flower inside the first circle.
    core = center * 0.38
    scene.add(_circle_path(cx, cy, core, 1.1))
    for j in range(symmetry):
        scene.add(_petal(cx, cy, j * TAU / symmetry, core, center, math.pi / symmetry, _rounded))
    scene.add(_circle_path(cx, cy, center, 1.25))

    previous = None
    offset = 0.0
    for i in range(rings):
        a, b = edges[i], edges[i + 1]
        # Repeat count: a multiple of the symmetry, with each motif wide enough to color.
        options = [m for m in (1, 2, 3, 4) if TAU * b / (symmetry * m) >= level.cell * 0.55]
        multiple = rng.choice(options[:2] if level.key == "easy" else options) if options else 1
        count = symmetry * multiple
        motif = rng.choice([m for m in MOTIFS if m != previous])
        previous = motif
        offset = offset + (TAU / count / 2 if rng.random() < 0.6 else 0.0)
        scene.extend(_band_motif(rng, cx, cy, a, b, count, offset, motif, level))
        scene.add(_circle_path(cx, cy, b, 1.25 if i < rings - 1 else 1.5))
    return scene


# ======================================================================================= geometric

def _frame(width: float, height: float, lw: float) -> tuple[Point, ...]:
    inset = lw
    return rect(inset, inset, width - 2 * inset, height - 2 * inset)


def _hexagons(width: float, height: float, rng: random.Random, s: float, level: Level) -> list[Item]:
    items: list[Item] = []
    r = s * 0.75
    variant = rng.choice(("nested", "star", "cube"))
    dx, dy = math.sqrt(3) * r, 1.5 * r
    row = 0
    y = -r
    while y < height + r:
        x = -dx + (dx / 2 if row % 2 else 0)
        while x < width + dx:
            outer = regular_polygon(x, y, r, 6, math.pi / 6)
            items.append(polygon(outer))
            if variant == "nested":
                inner = regular_polygon(x, y, r * 0.55, 6, math.pi / 6)
                items.append(polygon(inner))
                if r * 0.55 > level.min_band * 1.6:
                    items.append(polygon(regular_polygon(x, y, r * 0.22, 6, math.pi / 6)))
            elif variant == "star":
                for k in range(3):
                    items.append(line(outer[k], outer[k + 3]))
                if r > level.min_band * 3:
                    items.append(polygon(regular_polygon(x, y, r * 0.45, 6, 0)))
            else:  # cube: three rhombi
                for k in (1, 3, 5):
                    items.append(line((x, y), outer[k]))
            x += dx
        y += dy
        row += 1
    return items


def _truchet(width: float, height: float, rng: random.Random, s: float, level: Level) -> list[Item]:
    items: list[Item] = []
    double = level.key != "easy" and rng.random() < 0.7
    radii = (s / 3, 2 * s / 3) if double else (s / 2,)
    steps = 16
    cols, rows = int(width // s) + 2, int(height // s) + 2
    for i in range(cols):
        for j in range(rows):
            x0, y0 = i * s, j * s
            flip = rng.random() < 0.5
            corners = (((x0, y0), 0.0), ((x0 + s, y0 + s), math.pi)) if flip else \
                (((x0 + s, y0), math.pi / 2), ((x0, y0 + s), -math.pi / 2))
            for (cx, cy), start in corners:
                for r in radii:
                    pts = tuple((cx + r * math.cos(start + (math.pi / 2) * k / steps),
                                 cy + r * math.sin(start + (math.pi / 2) * k / steps)) for k in range(steps + 1))
                    items.append(Path(pts, False))
    return items


def _circles(width: float, height: float, rng: random.Random, s: float, level: Level) -> list[Item]:
    items: list[Item] = []
    overlap = level.key != "easy" and rng.random() < 0.6
    r = s * (1.3 if overlap else 0.5)
    dx = r if overlap else 2 * r
    dy = dx * math.sqrt(3) / 2
    row = 0
    y = -r
    while y < height + 2 * r:
        x = -2 * r + (dx / 2 if row % 2 else 0)
        while x < width + 2 * r:
            items.append(_circle_path(x, y, r))
            if not overlap and r * 0.5 >= level.min_band:
                items.append(_circle_path(x, y, r * 0.5))
            x += dx
        y += dy
        row += 1
    return items


def _diamonds(width: float, height: float, rng: random.Random, s: float, level: Level) -> list[Item]:
    """A square grid turned 45 degrees, with a small shape in the middle of each diamond."""
    items: list[Item] = []
    d = s * math.sqrt(2)  # distance between parallel lines, measured along x
    reach = width + height + 2 * d
    k = -math.ceil(reach / d) * d
    while k <= reach:
        # Lines x + y = k and x - y = k.
        items.append(line((k + d, -d), (k - height - d, height + d)))
        items.append(line((k - d, -d), (k + height + d, height + d)))
        k += d
    inner = rng.choice(("circle", "diamond"))
    m = -int(reach / d) - 1
    while m * d <= reach:
        n = -int(reach / d) - 1
        while n * d <= reach:
            x, y = (m + n + 1) * d / 2, (m - n) * d / 2
            if -d < x < width + d and -d < y < height + d:
                if inner == "circle":
                    items.append(_circle_path(x, y, s * 0.3))
                else:
                    items.append(polygon(regular_polygon(x, y, d * 0.24, 4, 0)))
            n += 1
        m += 1
    return items


def _triangles(width: float, height: float, rng: random.Random, s: float, level: Level) -> list[Item]:
    items: list[Item] = []
    h = s * math.sqrt(3) / 2
    rows = int(height // h) + 2
    for j in range(-1, rows):
        y0, y1 = j * h, (j + 1) * h
        shift = (s / 2) if j % 2 else 0.0
        i = -2
        while (i * s / 2) < width + s:
            x = i * s / 2 + shift
            if i % 2 == 0:
                tri = ((x, y1), (x + s / 2, y0), (x + s, y1))
            else:
                tri = ((x, y0), (x + s / 2, y1), (x + s, y0))
            items.append(polygon(tri))
            if s * 0.5 > level.min_band * 1.2:
                gx = sum(p[0] for p in tri) / 3
                gy = sum(p[1] for p in tri) / 3
                items.append(polygon(tuple((gx + (px - gx) * 0.5, gy + (py - gy) * 0.5) for px, py in tri)))
            i += 1
    return items


def _inscribed_squares(width: float, height: float, rng: random.Random, s: float, level: Level) -> list[Item]:
    items: list[Item] = []
    depth = {"easy": 2, "medium": 3, "detailed": 4}[level.key]
    for i in range(int(width // s) + 2):
        for j in range(int(height // s) + 2):
            x0, y0 = i * s, j * s
            square = ((x0, y0), (x0 + s, y0), (x0 + s, y0 + s), (x0, y0 + s))
            items.append(polygon(square))
            shape = square
            for _ in range(depth):
                shape = tuple(((shape[k][0] + shape[(k + 1) % 4][0]) / 2, (shape[k][1] + shape[(k + 1) % 4][1]) / 2)
                              for k in range(4))
                items.append(polygon(shape))
    return items


GEOMETRIC_VARIANTS = {
    "hexagons": _hexagons, "truchet": _truchet, "circles": _circles, "diamonds": _diamonds,
    "triangles": _triangles, "squares": _inscribed_squares,
}


def geometric(width: float, height: float, rng: random.Random, level: Level) -> Scene:
    scene = Scene(width, height)
    frame = _frame(width, height, level.line_width)
    variant = rng.choice(sorted(GEOMETRIC_VARIANTS))
    s = level.cell * rng.uniform(0.9, 1.15)
    scene.add(Clip(frame, tuple(GEOMETRIC_VARIANTS[variant](width, height, rng, s, level))))
    scene.add(polygon(frame, 1.5))
    return scene


# ======================================================================================= doodle

def _area(poly: tuple[Point, ...]) -> float:
    return abs(sum(poly[i][0] * poly[(i + 1) % len(poly)][1] - poly[(i + 1) % len(poly)][0] * poly[i][1]
                   for i in range(len(poly)))) / 2


def _centroid(poly: tuple[Point, ...]) -> Point:
    return sum(p[0] for p in poly) / len(poly), sum(p[1] for p in poly) / len(poly)


def _split(poly: tuple[Point, ...], point: Point, angle: float) -> tuple[tuple[Point, ...], tuple[Point, ...]]:
    """Cut a convex polygon by the line through ``point`` at ``angle``."""
    nx, ny = -math.sin(angle), math.cos(angle)

    def side(p: Point) -> float:
        return (p[0] - point[0]) * nx + (p[1] - point[1]) * ny

    left: list[Point] = []
    right: list[Point] = []
    for i, a in enumerate(poly):
        b = poly[(i + 1) % len(poly)]
        sa, sb = side(a), side(b)
        (left if sa >= 0 else right).append(a)
        if (sa >= 0) != (sb >= 0):
            t = sa / (sa - sb)
            cross = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            left.append(cross)
            right.append(cross)
    return tuple(left), tuple(right)


def _min_width(poly: tuple[Point, ...]) -> float:
    """Smallest width of a convex polygon over its edge directions."""
    best = math.inf
    for i in range(len(poly)):
        a, b = poly[i], poly[(i + 1) % len(poly)]
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length < 1e-6:
            continue
        nx, ny = -(b[1] - a[1]) / length, (b[0] - a[0]) / length
        proj = [(p[0] - a[0]) * nx + (p[1] - a[1]) * ny for p in poly]
        best = min(best, max(proj) - min(proj))
    return best


def _regions(width: float, height: float, rng: random.Random, level: Level, frame: tuple[Point, ...]):
    target = rng.randint(*level.regions)
    regions = [frame]
    min_area = width * height / (target * 3.2)
    min_width = level.spacing * 2.6
    tries = 0
    while len(regions) < target and tries < 400:
        tries += 1
        regions.sort(key=_area)
        poly = regions[-1]
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        cx, cy = _centroid(poly)
        cx += rng.uniform(-0.2, 0.2) * (max(xs) - min(xs))
        cy += rng.uniform(-0.2, 0.2) * (max(ys) - min(ys))
        across = 0.0 if (max(ys) - min(ys)) > (max(xs) - min(xs)) else math.pi / 2
        angle = across + rng.uniform(-0.5, 0.5)
        a, b = _split(poly, (cx, cy), angle)
        if len(a) < 3 or len(b) < 3:
            continue
        if min(_area(a), _area(b)) < min_area or min(_min_width(a), _min_width(b)) < min_width:
            continue
        regions[-1:] = [a, b]
    return regions


def _fill(poly: tuple[Point, ...], rng: random.Random, level: Level, kind: str) -> list[Item]:
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    d = level.spacing * rng.uniform(0.9, 1.25)
    items: list[Item] = []
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    reach = math.hypot(x1 - x0, y1 - y0) / 2 + d

    def parallel(angle: float) -> None:
        ux, uy = math.cos(angle), math.sin(angle)
        nx, ny = -uy, ux
        k = -reach
        while k <= reach:
            px, py = cx + nx * k, cy + ny * k
            items.append(line((px - ux * reach, py - uy * reach), (px + ux * reach, py + uy * reach)))
            k += d

    if kind == "stripes":
        parallel(rng.uniform(0, math.pi))
    elif kind == "grid":
        a = rng.choice((0.0, math.pi / 4))
        parallel(a)
        parallel(a + math.pi / 2)
    elif kind == "waves":
        amp = d * 0.35
        y = y0 - d
        while y < y1 + d:
            pts = tuple((x, y + amp * math.sin((x - x0) / d * math.pi)) for x in
                        [x0 - d + k * d / 6 for k in range(int((x1 - x0 + 2 * d) / (d / 6)) + 2)])
            items.append(Path(pts, False))
            y += d
    elif kind == "zigzag":
        y = y0 - d
        while y < y1 + d:
            pts, x, up = [], x0 - d, True
            while x < x1 + d:
                pts.append((x, y + (0 if up else d * 0.6)))
                x += d * 0.6
                up = not up
            items.append(Path(tuple(pts), False))
            y += d
    elif kind == "scales":
        r = d * 0.8
        row = 0
        y = y0 - r
        while y < y1 + r:
            x = x0 - 2 * r + (r if row % 2 else 0)
            while x < x1 + 2 * r:
                pts = tuple((x + r + r * math.cos(math.pi - math.pi * k / 14), y + r * math.sin(math.pi * k / 14))
                            for k in range(15))
                items.append(Path(pts, False))
                x += 2 * r
            items.append(line((x0 - 2 * r, y), (x1 + 2 * r, y)))
            y += r
            row += 1
    elif kind == "dots":
        r = d * 0.42
        row = 0
        y = y0
        while y < y1 + 2 * r:
            x = x0 + (d * 0.75 if row % 2 else 0)
            while x < x1 + 2 * r:
                items.append(_circle_path(x, y, r))
                x += d * 1.5
            y += d * 1.3
            row += 1
    elif kind == "bricks":
        row = 0
        y = y0
        while y < y1 + d:
            items.append(line((x0 - d, y), (x1 + d, y)))
            x = x0 + (d if row % 2 else 0)
            while x < x1 + d:
                items.append(line((x, y), (x, y + d)))
                x += 2 * d
            y += d
            row += 1
    elif kind == "concentric":
        gx, gy = _centroid(poly)
        rings = max(1, int(_min_width(poly) / 2 / d))
        for k in range(1, rings + 1):
            f = 1 - k / (rings + 1)
            items.append(polygon(tuple((gx + (px - gx) * f, gy + (py - gy) * f) for px, py in poly)))
    return items


FILLS = ("stripes", "grid", "waves", "zigzag", "scales", "dots", "bricks", "concentric")


def doodle(width: float, height: float, rng: random.Random, level: Level) -> Scene:
    scene = Scene(width, height)
    frame = _frame(width, height, level.line_width)
    regions = _regions(width, height, rng, level, frame)
    last = None
    for poly in regions:
        kind = rng.choice([f for f in FILLS if f != last])
        last = kind
        if level.key == "easy" and rng.random() < 0.25:
            kind = "plain"
        fill = _fill(poly, rng, level, kind) if kind != "plain" else []
        if fill:
            scene.add(Clip(poly, tuple(fill)))
        scene.add(polygon(poly, 1.45))
    scene.add(polygon(frame, 1.6))
    return scene


# ======================================================================================= quilt

def _quilt_block(x: float, y: float, s: float, kind: str, rng: random.Random) -> list[Item]:
    items: list[Item] = [polygon(rect(x, y, s, s), 1.3)]
    h = s / 2
    t = s / 3
    if kind == "hst":
        for i in range(2):
            for j in range(2):
                cx, cy = x + i * h, y + j * h
                items.append(polygon(rect(cx, cy, h, h)))
                if rng.random() < 0.5:
                    items.append(line((cx, cy), (cx + h, cy + h)))
                else:
                    items.append(line((cx + h, cy), (cx, cy + h)))
    elif kind == "pinwheel":
        items += [line((x + h, y), (x + h, y + s)), line((x, y + h), (x + s, y + h))]
        items += [line((x, y), (x + h, y + h)), line((x + s, y), (x + h, y + h)),
                  line((x + h, y + h), (x + s, y + s)), line((x + h, y + h), (x, y + s))]
        items += [line((x + h, y), (x + s, y + h)), line((x + s, y + h), (x + h, y + s)),
                  line((x + h, y + s), (x, y + h)), line((x, y + h), (x + h, y))]
    elif kind == "hourglass":
        items += [line((x, y), (x + s, y + s)), line((x + s, y), (x, y + s))]
        items.append(polygon(((x + h, y + s * 0.2), (x + s * 0.8, y + h), (x + h, y + s * 0.8), (x + s * 0.2, y + h))))
    elif kind == "star":
        for k in (1, 2):
            items += [line((x + k * t, y), (x + k * t, y + s)), line((x, y + k * t), (x + s, y + k * t))]
        # Star points: a triangle in each side square.
        items += [polygon(((x + t, y + t), (x + 1.5 * t, y), (x + 2 * t, y + t))),
                  polygon(((x + t, y + 2 * t), (x + 1.5 * t, y + s), (x + 2 * t, y + 2 * t))),
                  polygon(((x + t, y + t), (x, y + 1.5 * t), (x + t, y + 2 * t))),
                  polygon(((x + 2 * t, y + t), (x + s, y + 1.5 * t), (x + 2 * t, y + 2 * t)))]
        items.append(polygon(regular_polygon(x + 1.5 * t, y + 1.5 * t, t * 0.5, 4, 0)))
    elif kind == "log_cabin":
        step = s / 8
        for k in range(1, 4):
            items.append(polygon(rect(x + k * step, y + k * step, s - 2 * k * step, s - 2 * k * step)))
        items += [line((x, y), (x + step * 3, y + step * 3)), line((x + s, y + s), (x + s - step * 3, y + s - step * 3))]
    elif kind == "geese":
        rows = 3
        gh = s / rows
        for k in range(rows):
            yy = y + k * gh
            items.append(line((x, yy), (x + s, yy)))
            items.append(polygon(((x, yy + gh), (x + h, yy), (x + s, yy + gh))))
    elif kind == "churn_dash":
        for k in (1, 2):
            items += [line((x + k * t, y), (x + k * t, y + s)), line((x, y + k * t), (x + s, y + k * t))]
        for cx, cy, d in ((x, y, 1), (x + 2 * t, y + 2 * t, 1), (x + 2 * t, y, -1), (x, y + 2 * t, -1)):
            items.append(line((cx, cy), (cx + t, cy + t)) if d == 1 else line((cx + t, cy), (cx, cy + t)))
        items += [line((x + t, y + t / 2), (x + 2 * t, y + t / 2)), line((x + t, y + 2.5 * t), (x + 2 * t, y + 2.5 * t)),
                  line((x + t / 2, y + t), (x + t / 2, y + 2 * t)), line((x + 2.5 * t, y + t), (x + 2.5 * t, y + 2 * t))]
    elif kind == "circle":
        items.append(_circle_path(x + h, y + h, h * 0.92))
        items.append(_circle_path(x + h, y + h, h * 0.45))
        items += [line((x, y), (x + s * 0.175, y + s * 0.175)), line((x + s, y), (x + s * 0.825, y + s * 0.175)),
                  line((x, y + s), (x + s * 0.175, y + s * 0.825)), line((x + s, y + s), (x + s * 0.825, y + s * 0.825))]
    return items


QUILT_BLOCKS = ("hst", "pinwheel", "hourglass", "star", "log_cabin", "geese", "churn_dash", "circle")


def quilt(width: float, height: float, rng: random.Random, level: Level) -> Scene:
    scene = Scene(width, height)
    lw = level.line_width
    cols = level.quilt_columns
    s = (width - 2 * lw) / cols
    rows = max(1, int((height - 2 * lw) // s))
    top = (height - rows * s) / 2
    palette = rng.sample(QUILT_BLOCKS, k=min(len(QUILT_BLOCKS), rng.randint(2, 4)))
    pattern = rng.random() < 0.5  # alternate blocks like a checkerboard, or scatter them
    for i in range(cols):
        for j in range(rows):
            kind = palette[(i + j) % len(palette)] if pattern else rng.choice(palette)
            scene.extend(_quilt_block(lw + i * s, top + j * s, s, kind, rng))
    scene.add(polygon(rect(lw, top, cols * s, rows * s), 1.6))
    return scene


# ======================================================================================= public API

@dataclass(frozen=True)
class Style:
    key: str
    label: str
    draw: Callable[[float, float, random.Random, Level], Scene]


STYLES: tuple[Style, ...] = (
    Style("mandala", "Mandalas", mandala),
    Style("geometric", "Geometric tiles", geometric),
    Style("doodle", "Doodle patterns", doodle),
    Style("quilt", "Quilt blocks", quilt),
)
STYLE_KEYS = tuple(s.key for s in STYLES)


def get_style(key: str) -> Style:
    for style in STYLES:
        if style.key == key:
            return style
    raise ValueError(f"Unknown pattern style '{key}'")


def draw_design(style: str, seed: int, level: str, width: float, height: float) -> Scene:
    """The design for one page, ``width`` x ``height`` points. Same arguments, same design."""
    if width < 72 or height < 72:
        raise ValueError("A design needs at least 1 x 1 inch")
    rng = random.Random(f"{ENGINE_VERSION}:{style}:{level}:{int(seed)}")
    return get_style(style).draw(float(width), float(height), rng, get_level(level))


def new_seed(rng: random.Random | None = None) -> int:
    return (rng or random.SystemRandom()).randint(1, 2_000_000_000)
