"""The app's own alphabet: upright print letters ("ball and stick" manuscript), kept as pen strokes.

A font only knows the outline of a letter. A child needs to know where to start, which way to go and in which order,
so every letter, number and sign here is a list of strokes, and each stroke is a list of runs from corner to corner
in the direction the pencil moves. The same strokes make the dotted letters, the big model with its numbers and
arrows, and the round lettering of the headings and covers. No font file is used and nothing is copied from one.

The strokes follow how plain print is usually taught (University of Utah Reading Clinic letter formation; New Zealand
Ministry of Education, Teaching Handwriting 2025): start at the top, down before up, left before right, and round
letters go anticlockwise. Schools differ in a few letters, which the books say on their page for grown-ups.

Units: capital letters are 1 high, small letters 0.5, tails reach -0.5. y points UP here, as on a ruled line.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from kdp_autopilot.makers.tracing.ink import (
    BLACK,
    WHITE,
    Disc,
    Op,
    Point,
    Shape,
    along,
    length,
    spaced,
)

Run = list[Point]
Stroke = list[Run]


@dataclass(frozen=True)
class Glyph:
    width: float
    strokes: tuple[Stroke, ...]


def _arc(cx: float, cy: float, rx: float, ry: float, start: float, end: float) -> Run:
    n = max(3, math.ceil(abs(end - start) / 5))
    return [(cx + rx * math.cos(math.radians(start + (end - start) * k / n)),
             cy + ry * math.sin(math.radians(start + (end - start) * k / n))) for k in range(n + 1)]


def _go(*points: Point) -> Stroke:
    """Straight runs from point to point."""
    return [[a, b] for a, b in zip(points, points[1:])]


def _curve(*points: Point) -> Run:
    from kdp_autopilot.makers.tracing.ink import bend

    return bend(points, steps=12)


def _dot(x: float, y: float) -> Stroke:
    return [[(x, y), (x, y)]]


R = 0.25  # the round part of the small letters is a circle this big
_BOWL_LEFT = _arc(R, R, R, R, 32, 360)  # c-curve, round to the right-hand side
_S_BIG = _arc(0.31, 0.755, 0.29, 0.245, 28, 270)[:-1] + _arc(0.31, 0.255, 0.31, 0.255, 90, -152)
_S_SMALL = _arc(0.175, 0.3775, 0.155, 0.1225, 28, 270)[:-1] + _arc(0.175, 0.1275, 0.17, 0.1275, 90, -152)


def _bezier(a: Point, b: Point, c: Point, d: Point, n: int = 16) -> Run:
    return [tuple((1 - t) ** 3 * p + 3 * (1 - t) ** 2 * t * q + 3 * (1 - t) * t * t * r + t ** 3 * s  # type: ignore
                  for p, q, r, s in zip(a, b, c, d)) for t in (k / n for k in range(n + 1))]


def _hump(x: float, r: float) -> Stroke:
    """From the baseline back up the stem at ``x``, over a hill and down."""
    return [[(x, 0.0), (x, 0.5 - r)], _arc(x + r, 0.5 - r, r, r, 180, 0), [(x + 2 * r, 0.5 - r), (x + 2 * r, 0.0)]]


GLYPHS: dict[str, Glyph] = {
    # --- small letters
    "a": Glyph(0.5, ([_BOWL_LEFT, [(0.5, R), (0.5, 0.5)], [(0.5, 0.5), (0.5, 0.0)]],)),
    "b": Glyph(0.5, ([[(0, 1), (0, 0)], [(0, 0), (0, R)], _arc(R, R, R, R, 180, -150)],)),
    "c": Glyph(0.44, ([_arc(R, R, R, R, 42, 318)],)),
    "d": Glyph(0.5, ([_BOWL_LEFT, [(0.5, R), (0.5, 1)], [(0.5, 1), (0.5, 0)]],)),
    "e": Glyph(0.5, ([[(0.01, R), (0.5, R)], _arc(R, R, R, R, 0, 318)],)),
    "f": Glyph(0.36, ([_arc(0.27, 0.83, 0.15, 0.17, 35, 180), [(0.12, 0.83), (0.12, 0)]], _go((0, 0.5), (0.3, 0.5)))),
    "g": Glyph(0.5, ([_BOWL_LEFT, [(0.5, R), (0.5, 0.5)], [(0.5, 0.5), (0.5, -0.26)],
                      _arc(0.26, -0.26, 0.24, 0.24, 0, -140)],)),
    "h": Glyph(0.46, ([[(0, 1), (0, 0)], *_hump(0, 0.23)],)),
    "i": Glyph(0.0, (_go((0, 0.5), (0, 0)), _dot(0, 0.74))),
    "j": Glyph(0.22, ([[(0.22, 0.5), (0.22, -0.3)], _arc(0.02, -0.3, 0.2, 0.2, 0, -125)], _dot(0.22, 0.74))),
    "k": Glyph(0.42, (_go((0, 1), (0, 0)), _go((0.38, 0.5), (0.02, 0.23), (0.42, 0)))),
    "l": Glyph(0.0, (_go((0, 1), (0, 0)),)),
    "m": Glyph(0.72, ([[(0, 0.5), (0, 0)], *_hump(0, 0.18), *_hump(0.36, 0.18)],)),
    "n": Glyph(0.46, ([[(0, 0.5), (0, 0)], *_hump(0, 0.23)],)),
    "o": Glyph(0.5, ([_arc(R, R, R, R, 90, 450)],)),
    "p": Glyph(0.5, ([[(0, 0.5), (0, -0.5)], [(0, -0.5), (0, R)], _arc(R, R, R, R, 180, -150)],)),
    "q": Glyph(0.5, ([_BOWL_LEFT, [(0.5, R), (0.5, 0.5)], [(0.5, 0.5), (0.5, -0.5)]],)),
    "r": Glyph(0.32, ([[(0, 0.5), (0, 0)], [(0, 0), (0, 0.28)], _arc(0.2, 0.28, 0.2, 0.22, 180, 52)],)),
    "s": Glyph(0.36, ([_S_SMALL],)),
    "t": Glyph(0.32, (_go((0.15, 0.86), (0.15, 0)), _go((0, 0.5), (0.31, 0.5)))),
    "u": Glyph(0.46, ([[(0, 0.5), (0, 0.23)], _arc(0.23, 0.23, 0.23, 0.23, 180, 360), [(0.46, 0.23), (0.46, 0.5)],
                       [(0.46, 0.5), (0.46, 0)]],)),
    "v": Glyph(0.44, (_go((0, 0.5), (0.22, 0), (0.44, 0.5)),)),
    "w": Glyph(0.68, (_go((0, 0.5), (0.17, 0), (0.34, 0.5), (0.51, 0), (0.68, 0.5)),)),
    "x": Glyph(0.42, (_go((0, 0.5), (0.42, 0)), _go((0.42, 0.5), (0, 0)))),
    "y": Glyph(0.46, (_go((0, 0.5), (0.23, 0)), _go((0.46, 0.5), (0, -0.5)))),
    "z": Glyph(0.4, (_go((0, 0.5), (0.4, 0.5), (0, 0), (0.4, 0)),)),
    # --- capital letters
    "A": Glyph(0.8, (_go((0.4, 1), (0, 0)), _go((0.4, 1), (0.8, 0)), _go((0.15, 0.37), (0.65, 0.37)))),
    "B": Glyph(0.58, (_go((0, 1), (0, 0)),
                      [[(0, 1), (0.28, 1)], _arc(0.28, 0.76, 0.24, 0.24, 90, -90), [(0.28, 0.52), (0, 0.52)]],
                      [[(0, 0.52), (0.31, 0.52)], _arc(0.31, 0.26, 0.27, 0.26, 90, -90), [(0.31, 0), (0, 0)]])),
    "C": Glyph(0.78, ([_arc(0.47, 0.5, 0.47, 0.5, 48, 312)],)),
    "D": Glyph(0.68, (_go((0, 1), (0, 0)),
                      [[(0, 1), (0.2, 1)], _arc(0.2, 0.5, 0.48, 0.5, 90, -90), [(0.2, 0), (0, 0)]])),
    "E": Glyph(0.54, (_go((0, 1), (0, 0)), _go((0, 1), (0.54, 1)), _go((0, 0.52), (0.44, 0.52)),
                      _go((0, 0), (0.54, 0)))),
    "F": Glyph(0.54, (_go((0, 1), (0, 0)), _go((0, 1), (0.54, 1)), _go((0, 0.52), (0.44, 0.52)))),
    "G": Glyph(0.88, ([_arc(0.47, 0.5, 0.47, 0.5, 48, 352)], _go((0.93, 0.43), (0.55, 0.43)))),
    "H": Glyph(0.66, (_go((0, 1), (0, 0)), _go((0.66, 1), (0.66, 0)), _go((0, 0.5), (0.66, 0.5)))),
    "I": Glyph(0.4, (_go((0.2, 1), (0.2, 0)), _go((0, 1), (0.4, 1)), _go((0, 0), (0.4, 0)))),
    "J": Glyph(0.5, ([[(0.5, 1), (0.5, 0.26)], _arc(0.25, 0.26, 0.25, 0.26, 0, -180)],)),
    "K": Glyph(0.6, (_go((0, 1), (0, 0)), _go((0.56, 1), (0.02, 0.46)), _go((0.12, 0.55), (0.6, 0)))),
    "L": Glyph(0.5, (_go((0, 1), (0, 0)), _go((0, 0), (0.5, 0)))),
    "M": Glyph(0.84, (_go((0, 1), (0, 0)), _go((0, 1), (0.42, 0.2), (0.84, 1)), _go((0.84, 1), (0.84, 0)))),
    "N": Glyph(0.68, (_go((0, 1), (0, 0)), _go((0, 1), (0.68, 0)), _go((0.68, 0), (0.68, 1)))),
    "O": Glyph(0.94, ([_arc(0.47, 0.5, 0.47, 0.5, 90, 450)],)),
    "P": Glyph(0.55, (_go((0, 1), (0, 0)),
                      [[(0, 1), (0.28, 1)], _arc(0.28, 0.74, 0.27, 0.26, 90, -90), [(0.28, 0.48), (0, 0.48)]])),
    "Q": Glyph(0.96, ([_arc(0.47, 0.5, 0.47, 0.5, 90, 450)], _go((0.58, 0.3), (0.94, -0.06)))),
    "R": Glyph(0.58, (_go((0, 1), (0, 0)),
                      [[(0, 1), (0.28, 1)], _arc(0.28, 0.75, 0.26, 0.25, 90, -90), [(0.28, 0.5), (0, 0.5)]],
                      _go((0.22, 0.5), (0.58, 0)))),
    "S": Glyph(0.63, ([_S_BIG],)),
    "T": Glyph(0.7, (_go((0, 1), (0.7, 1)), _go((0.35, 1), (0.35, 0)))),
    "U": Glyph(0.66, ([[(0, 1), (0, 0.33)], _arc(0.33, 0.33, 0.33, 0.33, 180, 360), [(0.66, 0.33), (0.66, 1)]],)),
    "V": Glyph(0.72, (_go((0, 1), (0.36, 0), (0.72, 1)),)),
    "W": Glyph(1.04, (_go((0, 1), (0.26, 0), (0.52, 1), (0.78, 0), (1.04, 1)),)),
    "X": Glyph(0.66, (_go((0, 1), (0.66, 0)), _go((0.66, 1), (0, 0)))),
    "Y": Glyph(0.68, (_go((0, 1), (0.34, 0.5)), _go((0.68, 1), (0.34, 0.5)), _go((0.34, 0.5), (0.34, 0)))),
    "Z": Glyph(0.64, (_go((0, 1), (0.64, 1), (0, 0), (0.64, 0)),)),
    # --- numbers
    "0": Glyph(0.6, ([_arc(0.3, 0.5, 0.3, 0.5, 90, 450)],)),
    "1": Glyph(0.0, (_go((0, 1), (0, 0)),)),
    "2": Glyph(0.58, ([_arc(0.29, 0.73, 0.26, 0.27, 168, -18)
                       + _bezier((0.537, 0.647), (0.48, 0.46), (0.2, 0.22), (0.0, 0.0))[1:], [(0, 0), (0.58, 0)]],)),
    "3": Glyph(0.56, ([_arc(0.25, 0.765, 0.24, 0.235, 150, -90), _arc(0.25, 0.265, 0.3, 0.265, 90, -150)],)),
    "4": Glyph(0.62, (_go((0.1, 1), (0.0, 0.38), (0.62, 0.38)), _go((0.46, 1), (0.46, 0)))),
    "5": Glyph(0.56, ([[(0.07, 1), (0.03, 0.51)], _arc(0.26, 0.31, 0.3, 0.31, 140, -145)], _go((0.07, 1), (0.52, 1)))),
    "6": Glyph(0.56, ([_bezier((0.44, 1.0), (0.18, 0.84), (0.0, 0.58), (0.0, 0.28))
                       + _arc(0.28, 0.28, 0.28, 0.28, 180, 535)[1:]],)),
    "7": Glyph(0.56, (_go((0, 1), (0.56, 1), (0.14, 0)),)),
    "8": Glyph(0.54, ([_arc(0.27, 0.765, 0.23, 0.235, 25, 270)[:-1] + _arc(0.27, 0.265, 0.27, 0.265, 90, -270)[:-1]
                       + _arc(0.27, 0.765, 0.23, 0.235, 270, 385)],)),
    "9": Glyph(0.52, ([_arc(0.26, 0.73, 0.26, 0.27, 20, 360), [(0.52, 0.73), (0.52, 0)]],)),
    # --- signs, for headings only
    "!": Glyph(0.0, (_go((0, 1), (0, 0.33)), _dot(0, 0.02))),
    "?": Glyph(0.46, ([_curve((0.0, 0.8), (0.08, 0.95), (0.24, 1.0), (0.42, 0.91), (0.46, 0.74), (0.36, 0.57),
                              (0.24, 0.46), (0.22, 0.32))], _dot(0.22, 0.02))),
    ".": Glyph(0.0, (_dot(0, 0.02),)),
    ",": Glyph(0.06, (_go((0.06, 0.05), (0, -0.12)),)),
    "'": Glyph(0.0, (_go((0, 1), (0, 0.8)),)),
    "-": Glyph(0.3, (_go((0, 0.36), (0.3, 0.36)),)),
    ":": Glyph(0.0, (_dot(0, 0.42), _dot(0, 0.04))),
    "&": Glyph(0.72, ([_curve((0.72, 0.0), (0.46, 0.3), (0.2, 0.66), (0.17, 0.86), (0.31, 1.0), (0.46, 0.87),
                              (0.4, 0.68), (0.16, 0.48), (0.02, 0.27), (0.09, 0.06), (0.29, 0.0), (0.5, 0.1),
                              (0.66, 0.42))],)),
    "+": Glyph(0.4, (_go((0.2, 0.6), (0.2, 0.2)), _go((0, 0.4), (0.4, 0.4)))),
    "/": Glyph(0.4, (_go((0.4, 1), (0, 0)),)),
}
_SAME = {"\u2019": "'", "\u2018": "'", "\u2013": "-", "\u2014": "-"}
SPACE = 0.42
LETTER_GAP = 0.2
CAPITALS, SMALL = "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz"
# Pairs that would look too far apart with one even gap.
_KERN = {"To": -0.12, "Tr": -0.1, "Ta": -0.12, "Wo": -0.05, "Yo": -0.12, "Tu": -0.08, "AT": -0.1, "Wi": -0.02,
         "fi": -0.02, "ry": -0.05, "rs": -0.03, "ra": -0.06, "rd": -0.06, "ro": -0.06, "rc": -0.06, "ty": -0.04,
         "ve": -0.05, "vi": -0.02, "wo": -0.04, "Fi": -0.04, "Le": -0.02, "AV": -0.12, "ke": -0.03, "ko": -0.03}


def glyph(char: str) -> Glyph | None:
    return GLYPHS.get(_SAME.get(char, char))


def can_write(text: str) -> bool:
    """Whether every character of the text is in the app's own alphabet."""
    return all(c.isspace() or glyph(c) is not None for c in text)


def _advance(char: str, after: str) -> float:
    if char.isspace():
        return SPACE
    g = glyph(char)
    return (g.width if g else 0.5) + LETTER_GAP + _KERN.get(char + after, 0.0)


def text_width(text: str, height: float) -> float:
    if not text:
        return 0.0
    last = 0.0 if text[-1].isspace() else LETTER_GAP
    return (sum(_advance(c, n) for c, n in zip(text, text[1:] + " ")) - last) * height


def pen(text: str, x: float, y: float, height: float) -> list[tuple[str, list[Stroke]]]:
    """Every letter with its strokes on the page: baseline ``y``, capitals ``height`` tall, first letter at ``x``."""
    out = []
    for char, after in zip(text, text[1:] + " "):
        g = glyph(char)
        if g is not None:
            out.append((char, [[[(x + px * height, y - py * height) for px, py in run] for run in stroke]
                               for stroke in g.strokes]))
        x += _advance(char, after) * height
    return out


# ------------------------------------------------------------------------------------------ ways to show letters

def solid(text: str, x: float, y: float, height: float, weight: float = 0.13, *, align: str = "left",
          fill: str = BLACK, outline: str | None = None, edge: float = 0.0) -> list[Op]:
    """Round lettering: the strokes drawn with a thick round pen, with an outline when ``outline`` is given."""
    x -= {"left": 0.0, "center": 0.5, "right": 1.0}[align] * text_width(text, height)
    layers = [(outline, weight * height + 2 * edge)] if outline and edge else []
    layers.append((fill, weight * height))
    letters = pen(text, x, y, height)
    ops: list[Op] = []
    for color, width in layers:
        for _, strokes in letters:
            for stroke in strokes:
                points = [p for run in stroke for p in run]
                if length(points) < 1e-6:  # the dot of an i
                    ops.append(Disc(points[0][0], points[0][1], width * 0.58, color))
                else:
                    ops.append(Shape(tuple(points), False, width, None, color))
    return ops


def dotted(strokes: list[Stroke], step: float, r: float, *, gray: str = "#6e6e6e", keep: int = 1) -> list[Op]:
    """Evenly spaced dots along every stroke, with one on each corner. Where the pencil goes back over its own line
    the dots are printed once. ``keep`` 2 leaves out every other dot, and so on."""
    placed: list[Point] = []
    ops: list[Op] = []
    for stroke in strokes:
        for run in stroke:
            if length(run) < 1e-6:
                ops.append(Disc(run[0][0], run[0][1], r * 1.9, gray))
                continue
            for x, y in spaced(run, step * keep):
                if all(math.dist((x, y), p) > step * 0.55 for p in placed):
                    placed.append((x, y))
                    ops.append(Disc(x, y, r, gray))
    return ops


def starts(strokes: list[Stroke], r: float, *, numbers: bool = True, apart: float = 2.15) -> list[tuple[Point, int]]:
    """Where each stroke's start dot goes: on the start itself, or a little further along the stroke when another
    start dot is already there (the two sides of an A)."""
    out: list[tuple[Point, int]] = []
    for number, stroke in enumerate(strokes, 1):
        points = [p for run in stroke for p in run]
        total, d = length(points), 0.0
        spot = points[0]
        while d < total * 0.6 and any(math.dist(spot, other) < r * apart for other, _ in out):
            d += r * 0.1
            spot = along(points, d)[:2]
        out.append((spot, number))
    return out


def arrow(x: float, y: float, angle: float, size: float, fill: str = BLACK) -> Shape:
    """A small filled arrowhead with its middle at (x, y)."""
    tip = (x + math.cos(angle) * size * 0.6, y + math.sin(angle) * size * 0.6)
    back = [(x + math.cos(angle + turn) * size * 0.72, y + math.sin(angle + turn) * size * 0.72) for turn in (2.45, -2.45)]
    notch = (x - math.cos(angle) * size * 0.22, y - math.sin(angle) * size * 0.22)
    return Shape((tip, back[0], notch, back[1]), True, 0.0, fill)


def start_dot(x: float, y: float, r: float, number: int | None = None) -> list[Op]:
    from kdp_autopilot.makers.tracing.ink import Word

    ops: list[Op] = [Disc(x, y, r)]
    if number is not None:
        ops.append(Word(x, y + r * 0.52, str(number), r * 1.45, "bold", "center", WHITE))
    return ops


def model(char: str, x: float, y: float, height: float, *, weight: float = 0.15) -> list[Op]:
    """The big hollow letter: a road to run a finger or a pencil along, with a dashed middle line, a numbered start
    dot for each stroke and arrows that show the way."""
    strokes = [s for _, found in pen(char, x, y, height) for s in found]
    ops: list[Op] = []
    for color, width in ((BLACK, weight * height), (WHITE, weight * height - 4.0)):
        for stroke in strokes:
            points = [p for run in stroke for p in run]
            if length(points) < 1e-6:
                ops.append(Disc(points[0][0], points[0][1], width * 0.62, color))
            else:
                ops.append(Shape(tuple(points), False, width, None, color))
    r = weight * height * 0.33
    marks = starts(strokes, r)
    taken: list[Point] = [m for m, _ in marks]
    walked: list[Point] = []
    arrows: list[Op] = []
    dash: list[Op] = []
    for stroke in strokes:
        for run in stroke:
            total = length(run)
            if total < 1e-6:
                continue
            fresh = [p for p in spaced(run, height * 0.05) if all(math.dist(p, q) > height * 0.045 for q in walked)]
            if len(fresh) > 2:
                dash.append(Shape(tuple(run), False, 1.3, None, "#8a8a8a", (1.5, 5.0)))
            count = max(1, round(total / (height * 0.62)))
            for k in range(count):
                # The best free spot near the middle of each part of the run: clear of dots, arrows and old lines.
                best = None
                for shift in (0.55, 0.65, 0.45, 0.75, 0.35, 0.85, 0.25):
                    px, py, angle = along(run, total * (k + shift) / count)
                    if (all(math.dist((px, py), q) > r * 2.1 for q in taken)
                            and all(math.dist((px, py), q) > height * 0.045 for q in walked)):
                        best = (px, py, angle)
                        break
                if best:
                    taken.append(best[:2])
                    arrows.append(arrow(*best, weight * height * 0.42))
            walked += spaced(run, height * 0.03)
    ops += dash + arrows
    for (px, py), number in marks:
        ops += start_dot(px, py, r, number)
    return ops
