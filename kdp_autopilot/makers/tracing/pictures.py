"""The pictures of the tracing books, drawn by this app from simple shapes: nothing is traced, downloaded or made by a
picture tool, and no character or brand is in them.

Each picture is a function that draws on a square of about 100 x 100 (y down), in color for the covers. The pages
print the same drawing as black outlines on white, to color in. Shapes drawn later cover the earlier ones, so a head
simply goes on top of a body.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from functools import lru_cache

from kdp_autopilot.makers.tracing.ink import Pic, arc, bend, heart_points, star_points, turned

RED, ORANGE, YELLOW, GREEN, LEAF = "#ef5d5a", "#ffa94d", "#ffd75e", "#86cf7d", "#4fa467"
BLUE, SKY, PURPLE, PINK = "#4f8fd9", "#8fd0f5", "#b58be3", "#f9a8c6"
BROWN, TAN, CREAM, GREY, WHITE = "#b57f52", "#e9c79c", "#fff1d0", "#bcc5d0", "#ffffff"

Draw = Callable[[Pic], None]
_DRAW: dict[str, Draw] = {}


def _pic(name: str) -> Callable[[Draw], Draw]:
    def keep(fn: Draw) -> Draw:
        _DRAW[name] = fn
        return fn
    return keep


@lru_cache(maxsize=None)
def picture(name: str) -> Pic:
    pic = Pic()
    _DRAW[name](pic)
    return pic


def names() -> tuple[str, ...]:
    return tuple(_DRAW)


def tube(p: Pic, points: list, r: float, fill: str, w: float = 1.0) -> None:
    """A soft round tail or handle along a curve."""
    line = bend(points)
    left, right = [], []
    for k, (x, y) in enumerate(line):
        (ax, ay), (bx, by) = line[max(0, k - 1)], line[min(len(line) - 1, k + 1)]
        d = math.hypot(bx - ax, by - ay) or 1.0
        left.append((x - (by - ay) / d * r, y + (bx - ax) / d * r))
        right.append((x + (by - ay) / d * r, y - (bx - ax) / d * r))
    a = math.degrees(math.atan2(-(line[-1][1] - line[-2][1]), line[-1][0] - line[-2][0]))
    p.shape(left + arc(*line[-1], r, r, a - 90, a + 90, 20)[1:-1] + right[::-1], fill, w)


# ------------------------------------------------------------------------------------------ fruit and food

@_pic("apple")
def _(p: Pic) -> None:
    p.curve((50, 30), (51, 18), (57, 8), w=1.6)
    p.blob([(55, 17), (68, 6), (84, 8), (74, 21)], GREEN)
    p.blob([(50, 30), (66, 23), (84, 29), (92, 50), (84, 77), (65, 93), (50, 89), (35, 93), (16, 77), (8, 50), (16, 29),
            (34, 23)], RED)
    p.curve((21, 45), (24, 37), (31, 33), w=0.8)


@_pic("orange")
def _(p: Pic) -> None:
    p.oval(50, 56, 38, 37, ORANGE)
    p.blob([(52, 19), (66, 5), (86, 6), (72, 20)], GREEN)
    p.line((50, 21), (50, 12), w=1.4)
    p.shape(star_points(50, 24, 7, 0.45), LEAF, 0.8)
    for x, y in ((30, 50), (40, 68), (60, 74), (68, 52), (52, 48), (36, 82), (74, 68)):
        p.dot(x, y, 1.0)


@_pic("grapes")
def _(p: Pic) -> None:
    p.curve((50, 24), (49, 14), (56, 5), w=1.6)
    p.blob([(52, 16), (66, 6), (86, 10), (80, 22), (66, 24)], GREEN)
    for y, xs in ((32, (23, 41, 59, 77)), (47, (32, 50, 68)), (62, (32, 50, 68)), (77, (41, 59)), (91, (50,))):
        for x in xs:
            p.oval(x, y, 10.5, 10.5, PURPLE)


@_pic("watermelon")
def _(p: Pic) -> None:
    p.shape(arc(50, 30, 46, 46, 180, 360), LEAF)
    p.shape(arc(50, 30, 40, 39, 180, 360), CREAM, 0.8)
    p.shape(arc(50, 30, 36, 34, 180, 360), RED, 0.8)
    for x, y in ((30, 42), (44, 40), (58, 41), (71, 41), (37, 53), (51, 54), (64, 52)):
        p.blob([(x, y - 3.4), (x + 1.9, y + 1.4), (x, y + 3), (x - 1.9, y + 1.4)], "#33333b", 0.6)


@_pic("ice cream")
def _(p: Pic) -> None:
    p.shape([(27, 45), (73, 45), (50, 98)], TAN)
    for a, b in (((38, 46), (58, 79)), ((54, 46), (65, 64)), ((62, 46), (42, 79)), ((46, 46), (35, 64))):
        p.line(a, b, w=0.7)
    p.shape(arc(50, 30, 27, 26, -20, 200) + bend([(24.6, 39), (28, 49), (36, 45), (43, 52), (50, 46), (58, 52), (65, 45),
                                                  (72, 49), (75.4, 39)])[1:-1], PINK)
    p.oval(50, 4.5, 5.5, 5.5, RED)
    p.curve((36, 25), (40, 17), (47, 14), w=0.8)


@_pic("egg")
def _(p: Pic) -> None:
    # A chick looking out of its shell.
    p.oval(50, 40, 25, 25, YELLOW)
    p.curve((44, 17), (46, 8), (52, 5))
    p.curve((50, 15), (54, 9), (60, 9))
    p.eyes(50, 36, 20, 2.8)
    p.shape([(45, 43), (55, 43), (50, 51)], ORANGE)
    p.shape([(16, 54), (27, 64), (37, 52), (48, 64), (59, 52), (70, 64), (84, 54)] + arc(50, 57, 34, 40, 0, -180), CREAM)


@_pic("jam")
def _(p: Pic) -> None:
    p.box(20, 27, 60, 68, RED, 12)
    p.box(24, 6, 52, 16, YELLOW, 4)
    p.box(28, 20, 44, 9, GREY, 2)
    p.box(29, 47, 42, 28, CREAM, 4, 0.8)
    p.blob([(50, 72), (40, 60), (41, 54), (50, 56), (59, 54), (60, 60)], RED, 0.8)
    p.shape([(44, 55), (50, 58), (56, 55), (50, 50)], GREEN, 0.6)
    for x in (34, 44, 56, 66):
        p.line((x, 9), (x, 19), w=0.6)


# ------------------------------------------------------------------------------------------ things

@_pic("ball")
def _(p: Pic) -> None:
    p.oval(50, 50, 42, 42, WHITE)
    left = arc(50, 50, 42, 42, 122, 238)
    p.shape(left + bend([left[-1], (43, 50), left[0]])[1:-1], RED)
    right = arc(50, 50, 42, 42, -58, 58)
    p.shape(right + bend([right[-1], (57, 50), right[0]])[1:-1], BLUE)
    p.oval(50, 50, 6, 6, YELLOW)


@_pic("house")
def _(p: Pic) -> None:
    p.box(66, 12, 11, 24, BROWN)
    p.box(16, 46, 68, 49, CREAM)
    p.shape([(5, 48), (50, 8), (95, 48)], RED)
    p.box(42, 66, 17, 29, BROWN, 3)
    p.dot(55, 81, 1.4)
    for x in (22, 65):
        p.box(x, 57, 14, 14, SKY, 0, 0.9)
        p.line((x + 7, 57), (x + 7, 71), w=0.7)
        p.line((x, 64), (x + 14, 64), w=0.7)


@_pic("kite")
def _(p: Pic) -> None:
    p.shape([(50, 3), (80, 32), (50, 68), (20, 32)], ORANGE)
    p.line((50, 3), (50, 68), w=0.8)
    p.line((20, 32), (80, 32), w=0.8)
    p.curve((50, 68), (58, 76), (48, 84), (56, 92), (48, 98))
    for x, y, a in ((55, 76, 30), (51, 88, -30)):
        p.shape(turned([(x, y), (x - 8, y - 4), (x - 8, y + 4)], x, y, a), PINK, 0.8)
        p.shape(turned([(x, y), (x + 8, y - 4), (x + 8, y + 4)], x, y, a), PINK, 0.8)


@_pic("nest")
def _(p: Pic) -> None:
    for x, t in ((32, -12), (68, 12), (50, 0)):
        p.oval(x, 43, 13, 18, SKY, turn=t)
        p.dot(x - 3, 36, 1).dot(x + 4, 41, 1).dot(x + 1, 31, 1)
    p.blob([(6, 52), (28, 57), (50, 58), (72, 57), (94, 52), (86, 80), (62, 93), (38, 93), (14, 80)], BROWN)
    for a in (((14, 62), (40, 72), (66, 66)), ((34, 64), (60, 76), (84, 66)), ((20, 77), (44, 82), (72, 76)),
              ((34, 87), (52, 84), (70, 86))):
        p.curve(*a, w=0.8)
    p.line((8, 55), (1, 48), w=0.9)
    p.line((92, 55), (99, 49), w=0.9)


@_pic("empty nest")
def _(p: Pic) -> None:
    p.oval(50, 46, 43, 12, TAN)
    p.blob([(6, 47), (28, 56), (50, 58), (72, 56), (94, 47), (86, 78), (62, 91), (38, 91), (14, 78)], BROWN)
    for a in (((14, 60), (40, 71), (66, 65)), ((34, 63), (60, 75), (84, 64)), ((20, 75), (44, 81), (72, 75))):
        p.curve(*a, w=0.8)


@_pic("umbrella")
def _(p: Pic) -> None:
    p.line((50, 12), (50, 5), w=1.6)
    p.line((50, 40), (50, 82), w=1.6)
    p.arc(58, 82, 8, 9, 180, 340, 1.6)
    edge = []
    for k in range(4):
        x = 5 + 22.5 * k
        edge += arc(x + 11.25, 52, 11.25, 7, 180, 0)
    p.shape(arc(50, 52, 45, 40, 180, 0) + edge[::-1], PURPLE)
    p.curve((50, 12), (34, 28), (27.5, 52), w=0.8)
    p.curve((50, 12), (66, 28), (72.5, 52), w=0.8)
    p.line((50, 12), (50, 52), w=0.8)


@_pic("van")
def _(p: Pic) -> None:
    p.shape(bend([(5, 24), (6, 20), (11, 18)])[:-1] + [(62, 18), (76, 22), (88, 45), (96, 50), (96, 76), (5, 76)], BLUE)
    p.shape([(63, 27), (73, 29), (81, 46), (63, 46)], SKY, 0.9)
    p.line((56, 19), (56, 75), w=0.8)
    p.box(13, 27, 35, 20, CREAM, 2, 0.8)
    p.line((60, 54), (66, 54), w=1.0)
    p.oval(92, 59, 3, 4, YELLOW, 0.8)
    for x in (25, 75):
        p.oval(x, 77, 12, 12, "#5a5f6b")
        p.oval(x, 77, 5, 5, GREY, 0.9)


@_pic("xylophone")
def _(p: Pic) -> None:
    p.shape([(8, 32), (92, 45), (92, 53), (8, 40)], TAN, 0.9)
    p.shape([(8, 82), (92, 69), (92, 61), (8, 74)], TAN, 0.9)
    for k, c in enumerate((RED, ORANGE, YELLOW, GREEN, SKY, PURPLE)):
        x, h = 11 + k * 13.5, 66 - k * 6.4
        p.box(x, 57 - h / 2, 10.5, h, c, 3)
        p.dot(x + 5.2, 57 - h / 2 + 8, 1.0).dot(x + 5.2, 57 + h / 2 - 8, 1.0)
    p.line((46, 24), (82, 5), w=1.5)
    p.oval(44, 25, 5, 5, RED)
    p.line((62, 29), (97, 14), w=1.5)
    p.oval(60, 30, 5, 5, BLUE)


@_pic("yo-yo")
def _(p: Pic) -> None:
    p.curve((50, 34), (49, 20), (56, 8), w=0.9)
    p.oval(58, 6, 5, 4, WHITE, 1.0)
    p.oval(50, 63, 33, 33, RED)
    p.oval(50, 63, 24, 24, YELLOW, 0.9)
    p.shape(star_points(50, 64, 14, 0.5), WHITE, 0.9)


@_pic("car")
def _(p: Pic) -> None:
    p.blob([(20, 48), (30, 26), (44, 22), (62, 23), (76, 46)], RED)
    p.shape(round_body(3, 44, 94, 28), RED)
    p.shape([(31, 45), (37, 31), (48, 29), (48, 45)], SKY, 0.9)
    p.shape([(53, 45), (53, 29), (62, 30), (69, 45)], SKY, 0.9)
    p.line((53, 54), (59, 54), w=1.0)
    p.oval(91, 55, 4, 4, YELLOW, 0.8)
    for x in (24, 75):
        p.oval(x, 72, 12, 12, "#5a5f6b")
        p.oval(x, 72, 5, 5, GREY, 0.9)


def round_body(x: float, y: float, w: float, h: float) -> list:
    return (arc(x + w - 12, y + 12, 12, 12, 90, 0) + arc(x + w - 6, y + h - 6, 6, 6, 0, -90)
            + arc(x + 6, y + h - 6, 6, 6, -90, -180) + arc(x + 10, y + 10, 10, 10, 180, 90))


@_pic("hat")
def _(p: Pic) -> None:
    p.oval(50, 68, 47, 17, YELLOW)
    p.shape(arc(50, 60, 27, 36, 180, 0) + arc(50, 60, 27, 9, 0, -180), YELLOW)
    p.shape(arc(50, 60, 27, 9, 0, -180) + arc(50, 50, 26.5, 8.5, 180, 360), PINK, 0.9)
    p.oval(70, 58, 4.2, 4.2, RED, 0.8)
    for a in range(0, 360, 72):
        p.oval(70 + 6.6 * math.cos(math.radians(a)), 58 + 6.6 * math.sin(math.radians(a)), 3.4, 3.4, WHITE, 0.7)


@_pic("key")
def _(p: Pic) -> None:
    p.oval(50, 24, 20, 20, YELLOW)
    p.oval(50, 20, 8, 8, WHITE)
    p.box(45, 43, 10, 52, YELLOW, 2)
    p.box(55, 70, 13, 8, YELLOW, 1.5)
    p.box(55, 83, 17, 8, YELLOW, 1.5)
    p.box(41, 42, 18, 6, ORANGE, 2)


@_pic("net")
def _(p: Pic) -> None:
    p.shape(turned([(62, 30), (67, 30), (67, 98), (62, 98)], 64.5, 30, -42), BROWN)
    bag = bend([(6, 32), (10, 58), (26, 76), (44, 74), (58, 54), (64, 30)])
    p.shape(bag, WHITE)
    for a, b in (((12, 35), (40, 75)), ((22, 38), (54, 62)), ((35, 40), (61, 48)), ((58, 36), (24, 75)), ((46, 39), (14, 64)),
                 ((34, 40), (8, 50)), ((62, 41), (36, 77))):
        p.line(a, b, w=0.6)
    p.oval(35, 29, 31, 11, None, 2.0)


@_pic("quilt")
def _(p: Pic) -> None:
    p.box(8, 8, 84, 84, CREAM, 5)
    colors = (RED, SKY, YELLOW, GREEN, WHITE, PURPLE, ORANGE, PINK, SKY)
    for k, c in enumerate(colors):
        x, y = 14 + (k % 3) * 24, 14 + (k // 3) * 24
        p.box(x, y, 24, 24, c, 0, 0.9)
        cx, cy = x + 12, y + 12
        if k % 4 == 0:
            p.shape(heart_points(cx, cy, 7), WHITE, 0.8)
        elif k % 4 == 1:
            p.shape([(cx, cy - 9), (cx + 9, cy), (cx, cy + 9), (cx - 9, cy)], WHITE, 0.8)
        elif k % 4 == 2:
            p.shape(star_points(cx, cy + 0.5, 8.5), WHITE, 0.8)
        else:
            p.oval(cx, cy, 7, 7, WHITE, 0.8)


@_pic("train")
def _(p: Pic) -> None:
    for x, y, r in ((30, 8, 6), (41, 4, 5), (20, 12, 4)):
        p.oval(x, y, r * 1.2, r, WHITE, 0.9)
    p.shape([(16, 36), (16, 24), (12, 18), (28, 18), (24, 24), (24, 36)], "#5a5f6b")
    p.box(8, 36, 54, 32, RED, 6)
    p.box(56, 14, 36, 54, BLUE, 2)
    p.box(51, 8, 46, 9, YELLOW, 3)
    p.box(64, 24, 20, 18, SKY, 2, 0.9)
    p.arc(43, 36, 6, 7, 0, 180)
    p.box(4, 66, 92, 9, GREY, 2)
    for x, r in ((20, 11), (44, 11), (76, 14)):
        p.oval(x, 92 - r, r, r, ORANGE)
        p.oval(x, 92 - r, r * 0.35, r * 0.35, WHITE, 0.9)
    p.line((20, 81), (44, 81), w=1.4)
    p.line((0, 93.5), (100, 93.5), w=0.9)


@_pic("up arrow")
def _(p: Pic) -> None:
    p.shape([(50, 4), (88, 46), (66, 46), (66, 95), (34, 95), (34, 46), (12, 46)], GREEN, 1.2)
    p.eyes(50, 44, 17, 2.8)
    p.smile(50, 56, 8)


@_pic("violin")
def _(p: Pic) -> None:
    p.line((86, 12), (66, 98), w=1.8)
    p.curve((86, 12), (90, 13), (91, 18), w=0.9)
    p.line((90, 18), (71, 98), w=0.6)
    p.blob([(38, 38), (52, 41), (57, 50), (52, 60), (56, 66), (62, 80), (52, 95), (38, 97), (24, 95), (14, 80), (20, 66),
            (24, 60), (19, 50), (24, 41)], ORANGE)
    p.box(34, 12, 8, 54, BROWN, 1)
    p.oval(38, 9, 6.5, 6.5, BROWN)
    for y in (17, 24):
        p.line((29, y), (33, y), w=1.8)
        p.line((43, y), (47, y), w=1.8)
    p.box(29, 74, 18, 4.5, BROWN, 1, 0.9)
    p.box(33, 85, 10, 8, BROWN, 2, 0.8)
    for x in (36.5, 39.5):
        p.line((x, 14), (x, 85), w=0.5)
    p.curve((26, 64), (24, 68), (27, 73), (25, 77), w=0.8)
    p.curve((50, 64), (52, 68), (49, 73), (51, 77), w=0.8)


@_pic("yarn")
def _(p: Pic) -> None:
    p.oval(46, 48, 38, 38, PINK)
    for r in (31, 23, 15):
        p.arc(28, 66, r * 1.35, r * 1.35, -8, 96, 0.8)
    for r in (24, 14):
        p.arc(66, 24, r, r, 178, 292, 0.8)
    p.curve((62, 82), (78, 91), (90, 82), (95, 90), (86, 96), (70, 95))


@_pic("zipper")
def _(p: Pic) -> None:
    p.shape([(22, 5), (40, 5), (50, 52), (50, 96), (22, 96)], BLUE)
    p.shape([(78, 5), (60, 5), (50, 52), (50, 96), (78, 96)], BLUE)
    for k in range(6):
        p.box(38.5 + k * 1.7, 8 + 7 * k, 6, 3.6, GREY, 0.8, 0.7)
        p.box(55.5 - k * 1.7, 11.5 + 7 * k, 6, 3.6, GREY, 0.8, 0.7)
    for k in range(6):
        p.box(44.5 + (k % 2) * 4, 65 + k * 5, 6.5, 3.6, GREY, 0.8, 0.7)
    p.shape([(43, 48), (57, 48), (55, 61), (45, 61)], YELLOW)
    p.box(46, 57, 8, 17, YELLOW, 3)
    p.oval(50, 69, 1.9, 1.9, WHITE, 0.8)


# ------------------------------------------------------------------------------------------ animals

@_pic("cat")
def _(p: Pic) -> None:
    tube(p, [(66, 89), (86, 87), (92, 70), (85, 58), (91, 47)], 4, ORANGE)
    p.blob([(50, 48), (68, 60), (74, 84), (66, 95), (34, 95), (26, 84), (32, 60)], ORANGE)
    p.oval(39, 93, 8, 5, CREAM, 0.9).oval(61, 93, 8, 5, CREAM, 0.9)
    p.shape([(24, 26), (23, 3), (42, 13)], ORANGE)
    p.shape([(76, 26), (77, 3), (58, 13)], ORANGE)
    p.oval(50, 33, 29, 24, ORANGE)
    p.eyes(50, 31, 22, 3)
    p.shape([(46.5, 38), (53.5, 38), (50, 42)], PINK, 0.8)
    p.curve((50, 42), (46, 47), (41, 45), w=0.9)
    p.curve((50, 42), (54, 47), (59, 45), w=0.9)
    for s in (-1, 1):
        p.line((50 + s * 17, 40), (50 + s * 36, 36), w=0.7)
        p.line((50 + s * 17, 43), (50 + s * 36, 45), w=0.7)
    for x in (44, 50, 56):
        p.line((x, 11), (x, 17), w=0.9)


@_pic("dog")
def _(p: Pic) -> None:
    tube(p, [(66, 86), (82, 80), (90, 63)], 4.5, TAN)
    p.blob([(50, 52), (67, 62), (73, 84), (66, 95), (34, 95), (27, 84), (33, 62)], TAN)
    p.oval(39, 93, 8, 5, CREAM, 0.9).oval(61, 93, 8, 5, CREAM, 0.9)
    p.blob([(50, 8), (70, 14), (76, 34), (68, 52), (50, 58), (32, 52), (24, 34), (30, 14)], TAN)
    p.blob([(31, 13), (20, 15), (11, 34), (15, 52), (25, 50), (31, 32)], BROWN)
    p.blob([(69, 13), (80, 15), (89, 34), (85, 52), (75, 50), (69, 32)], BROWN)
    p.oval(50, 43, 15, 12, CREAM, 0.9)
    p.eyes(50, 28, 19, 3)
    p.blob([(43, 37), (50, 35), (57, 37), (50, 43)], "#33333b", 0.7)
    p.line((50, 42), (50, 47), w=0.9)
    p.arc(50, 45, 6, 5, 200, 340, 0.9)
    p.shape(arc(50, 49, 3.5, 6, 180, 360), PINK, 0.8)


@_pic("elephant")
def _(p: Pic) -> None:
    p.curve((93, 52), (98, 60), (95, 70), w=1.4)
    for x in (47, 76):
        p.box(x, 70, 14, 25, GREY, 3)
    p.blob([(38, 44), (55, 34), (78, 36), (93, 50), (93, 70), (82, 80), (52, 80), (38, 68)], GREY)
    p.oval(34, 42, 20, 20, GREY)
    upper = bend([(20, 40), (13, 44), (9, 37), (11, 27), (7, 17)])
    lower = bend([(-1, 20), (0, 34), (0, 50), (10, 60), (28, 60)])
    p.shape(upper + lower + [(34, 52), (30, 40)], GREY, 0)
    p.line(*upper, *lower)
    p.oval(51, 41, 14, 19, PINK)
    p.dot(28, 38, 2.8)
    p.arc(26, 47, 7, 6, 230, 320, 0.9)
    for x in (50, 54, 58, 79, 83, 87):
        p.arc(x, 95, 2, 3, 0, 180, 0.7)
    for x, y in ((3, 8), (9, 3), (15, 9)):
        p.blob([(x, y - 3), (x + 2, y + 1), (x, y + 3), (x - 2, y + 1)], SKY, 0.8)


@_pic("fish")
def _(p: Pic) -> None:
    p.blob([(68, 50), (88, 26), (96, 30), (90, 50), (96, 70), (88, 74)], ORANGE)
    p.blob([(36, 28), (48, 12), (64, 16), (62, 34)], ORANGE)
    p.blob([(6, 50), (22, 30), (46, 24), (68, 36), (76, 50), (68, 64), (46, 76), (22, 70)], YELLOW)
    p.curve((32, 28), (38, 50), (32, 72), w=0.9)
    p.oval(20, 45, 5, 5, WHITE, 0.9).dot(19, 45, 2.4)
    p.arc(10, 50, 8, 8, 290, 350, 0.9)
    p.blob([(46, 52), (58, 46), (60, 56), (50, 62)], ORANGE, 0.9)
    for x, y in ((52, 38), (62, 42), (66, 54)):
        p.arc(x, y, 4, 5, 90, 270, 0.7)
    for x, y, r in ((4, 26, 3.5), (9, 15, 2.6), (3, 7, 1.9)):
        p.oval(x, y, r, r, SKY, 0.8)


@_pic("goat")
def _(p: Pic) -> None:
    for x in (32, 42, 66, 76):
        p.box(x, 72, 7, 23, CREAM, 2)
        p.box(x, 90, 7, 5, "#5a5f6b", 1, 0.8)
    p.blob([(88, 48), (96, 40), (93, 54)], CREAM)
    p.blob([(28, 56), (44, 46), (74, 45), (90, 54), (88, 72), (70, 79), (42, 79), (28, 72)], CREAM)
    p.shape(bend([(31, 20), (38, 10), (48, 8)]) + bend([(48, 8), (42, 15), (37, 24)])[1:], GREY)
    p.shape(bend([(22, 19), (24, 8), (32, 2)]) + bend([(32, 2), (30, 11), (29, 21)])[1:], GREY)
    p.blob([(38, 28), (54, 25), (58, 32), (46, 36)], CREAM)
    p.blob([(20, 22), (34, 17), (43, 28), (42, 46), (32, 60), (20, 58), (9, 52), (8, 42)], CREAM)
    p.shape(bend([(18, 57), (17, 68), (23, 74), (28, 66), (28, 58)]), WHITE, 0.9)
    p.dot(25, 35, 2.8)
    p.dot(12, 45, 1.3)
    p.arc(16, 49, 7, 5, 230, 330, 0.9)


@_pic("jellyfish")
def _(p: Pic) -> None:
    for x, s in ((27, 1), (39, -1), (50, 1), (61, -1), (73, 1)):
        p.curve((x, 48), (x + 5 * s, 59), (x - 5 * s, 71), (x + 5 * s, 83), (x - 2 * s, 95), w=1.4)
    scallop: list = []
    for k in range(5):
        scallop += arc(18 + 16 * k, 46, 8, 7, 180, 360)
    p.shape(arc(50, 46, 40, 40, 0, 180) + scallop, PURPLE)
    p.eyes(50, 32, 26, 3)
    p.smile(50, 40, 9)
    p.oval(28, 21, 4, 3, WHITE, 0.8, -30)


@_pic("lion")
def _(p: Pic) -> None:
    mane = []
    for k in range(14):
        a = 2 * math.pi * k / 14
        mane += [(50 + 45 * math.sin(a), 50 - 45 * math.cos(a)),
                 (50 + 36 * math.sin(a + math.pi / 14), 50 - 36 * math.cos(a + math.pi / 14))]
    p.blob(mane, BROWN)
    p.oval(24, 27, 8, 8, YELLOW).oval(76, 27, 8, 8, YELLOW)
    p.oval(50, 52, 30, 29, YELLOW)
    p.eyes(50, 45, 24, 3.2)
    p.oval(43, 62, 9, 7.5, CREAM, 0.9).oval(57, 62, 9, 7.5, CREAM, 0.9)
    p.blob([(43, 53), (57, 53), (50, 60)], "#33333b", 0.7)
    p.arc(50, 66, 7, 6, 210, 330, 0.9)
    for s in (-1, 1):
        for y in (60, 64):
            p.dot(50 + s * 8, y, 0.9)


@_pic("penguin")
def _(p: Pic) -> None:
    p.oval(38, 93, 11, 5, ORANGE).oval(62, 93, 11, 5, ORANGE)
    p.blob([(24, 44), (12, 60), (10, 76), (22, 72), (28, 60)], BLUE)
    p.blob([(76, 44), (88, 60), (90, 76), (78, 72), (72, 60)], BLUE)
    p.blob([(50, 4), (70, 12), (78, 36), (79, 66), (68, 88), (50, 92), (32, 88), (21, 66), (22, 36), (30, 12)], BLUE)
    p.blob([(50, 24), (60, 18), (68, 28), (68, 40), (71, 62), (62, 82), (50, 86), (38, 82), (29, 62), (32, 40), (32, 28),
            (40, 18)], WHITE, 0.9)
    p.eyes(50, 30, 18, 3)
    p.shape([(43, 38), (57, 38), (50, 47)], ORANGE, 0.9)


@_pic("rabbit")
def _(p: Pic) -> None:
    for x, t in ((38, -8), (62, 8)):
        p.oval(x, 22, 8.5, 21, GREY, turn=t)
        p.oval(x, 24, 4, 14, PINK, 0.8, t)
    p.oval(76, 82, 8, 8, WHITE)
    p.blob([(50, 56), (68, 66), (74, 84), (66, 95), (34, 95), (26, 84), (32, 66)], GREY)
    p.oval(50, 82, 13, 12, WHITE, 0.9)
    p.oval(37, 94, 10, 4.5, WHITE, 0.9).oval(63, 94, 10, 4.5, WHITE, 0.9)
    p.oval(50, 49, 24, 20, GREY)
    p.eyes(50, 45, 20, 3)
    p.shape([(46.5, 51), (53.5, 51), (50, 55)], PINK, 0.8)
    p.line((50, 55), (50, 58), w=0.9)
    p.arc(50, 56, 6, 4.5, 200, 340, 0.9)
    for s in (-1, 1):
        p.line((50 + s * 13, 53), (50 + s * 30, 50), w=0.7)
        p.line((50 + s * 13, 56), (50 + s * 30, 58), w=0.7)


@_pic("turtle")
def _(p: Pic) -> None:
    p.shape([(84, 66), (96, 70), (84, 74)], GREEN)
    for x in (28, 68):
        p.box(x, 66, 14, 20, GREEN, 5)
    p.blob([(28, 62), (18, 60), (17, 44), (10, 34), (2, 40), (2, 52), (8, 66), (24, 74)], GREEN)
    p.oval(12, 42, 11, 11, GREEN)
    p.dot(9, 40, 2.6)
    p.arc(8, 44, 6, 5, 240, 330, 0.9)
    p.shape(arc(56, 68, 36, 40, 0, 180) + arc(56, 68, 36, 7, 180, 360), BROWN)
    p.shape([(47, 40), (65, 40), (72, 54), (56, 64), (40, 54)], TAN, 0.9)
    p.line((47, 40), (43, 31), w=0.9)
    p.line((65, 40), (69, 31), w=0.9)
    p.line((72, 54), (88, 53), w=0.9)
    p.line((40, 54), (24, 53), w=0.9)
    p.line((56, 64), (56, 74), w=0.9)


@_pic("whale")
def _(p: Pic) -> None:
    p.curve((40, 28), (40, 16), (30, 8), (22, 14), w=1.2)
    p.curve((40, 28), (40, 16), (50, 8), (58, 14), w=1.2)
    p.blob([(82, 54), (84, 38), (72, 26), (82, 24), (89, 32), (96, 22), (100, 28), (96, 44), (92, 60)], BLUE)
    body = bend([(4, 58), (12, 38), (36, 28), (60, 36), (76, 54), (90, 52)]) + bend([(92, 58), (84, 80), (56, 90), (22, 86),
                                                                                    (4, 58)])
    p.shape(body, BLUE)
    p.shape(bend([(4, 60), (24, 68), (52, 70), (74, 76)]) + bend([(74, 76), (54, 89), (22, 85), (4, 60)])[1:], WHITE, 0.9)
    for a in (((20, 68), (26, 84)), ((34, 70), (40, 87)), ((48, 71), (54, 87))):
        p.line(*a, w=0.7)
    p.dot(24, 53, 2.8)
    p.blob([(48, 64), (60, 66), (62, 80), (52, 78)], BLUE)


@_pic("zebra")
def _(p: Pic) -> None:
    for x in (36, 46, 70, 80):
        p.box(x, 66, 7, 29, WHITE, 2)
        p.box(x, 90, 7, 5, "#33333b", 1, 0.8)
        p.line((x, 76), (x + 7, 76), w=1.8)
        p.line((x, 83), (x + 7, 83), w=1.8)
    p.curve((90, 50), (98, 58), (96, 72), w=1.6)
    p.shape([(18, 30), (36, 20), (56, 48), (44, 64), (33, 60)], WHITE)
    mane = []
    for k in range(6):
        x, y = 27 + k * 5, 12 + k * 6.4
        mane += [(x + 7, y - 2), (x + 5.5, y + 4)]
    p.shape([(26, 20)] + mane + [(50, 48)], "#33333b", 0.8)
    p.blob([(33, 54), (50, 45), (76, 43), (91, 50), (91, 68), (76, 75), (48, 75), (34, 70)], WHITE)
    p.shape([(21, 20), (22, 7), (29, 15)], WHITE)
    p.blob([(24, 16), (34, 22), (32, 36), (18, 48), (6, 48), (4, 40), (12, 28)], WHITE)
    p.blob([(4, 40), (11, 38), (16, 48), (6, 49)], "#5a5f6b", 0.8)
    p.dot(22, 27, 2.6)
    for a, b in (((30, 34), (42, 28)), ((33, 42), (46, 36)), ((44, 52), (45, 68))):
        p.line(a, b, w=2.4)
    for x in (56, 65, 74, 83):
        p.curve((x, 44), (x - 3, 54), (x + 1, 63), w=2.4)
    p.line((16, 27), (22, 34), w=1.6)


@_pic("ant")
def _(p: Pic) -> None:
    for x, dx in ((44, -10), (52, 0), (60, 10)):
        p.line((x, 58), (x + dx * 0.6 - 2, 74), (x + dx - 5, 88), w=1.5)
        p.line((x, 58), (x + dx * 0.6 + 5, 73), (x + dx + 6, 88), w=1.5)
    p.oval(78, 50, 19, 15, RED)
    p.oval(52, 53, 11, 9.5, RED)
    p.oval(26, 47, 17, 16, RED)
    p.curve((20, 33), (16, 20), (6, 16), w=1.4)
    p.curve((29, 32), (31, 18), (40, 12), w=1.4)
    p.dot(6, 16, 2.4).dot(40, 12, 2.4)
    p.dot(20, 45, 2.7).dot(29, 45, 2.7)
    p.smile(24, 53, 6)
    p.arc(82, 50, 12, 10, 60, -60, 0.8)


@_pic("butterfly")
def _(p: Pic) -> None:
    for s in (1, -1):
        def m(x: float, s: int = s) -> float:
            return 50 + s * x
        p.blob([(m(3), 44), (m(18), 14), (m(38), 8), (m(47), 24), (m(38), 46), (m(20), 52)], PURPLE)
        p.blob([(m(3), 52), (m(22), 54), (m(38), 64), (m(34), 84), (m(18), 86), (m(6), 70)], PINK)
        p.oval(m(30), 27, 8, 8, YELLOW, 0.9)
        p.oval(m(17), 40, 4, 4, YELLOW, 0.9)
        p.oval(m(24), 70, 6, 6, YELLOW, 0.9)
        p.curve((50 + s, 27), (m(6), 16), (m(13), 9), w=1.2)
        p.dot(m(13), 9, 2)
    p.oval(50, 55, 5, 27, BROWN)
    p.oval(50, 28, 7, 7, BROWN)
    p.eyes(50, 27, 6, 1.3)


@_pic("duck")
def _(p: Pic) -> None:
    p.shape([(14, 27), (0, 33), (14, 39)], ORANGE)
    p.blob([(20, 40), (24, 56), (30, 64), (60, 54), (78, 54), (96, 44), (92, 70), (74, 84), (40, 86), (20, 76), (14, 60)],
           YELLOW)
    p.oval(29, 30, 19, 19, YELLOW)
    p.shape(arc(29, 30, 18.2, 18.2, 215, 330), YELLOW, 0)
    p.dot(23, 27, 2.8)
    p.blob([(46, 64), (62, 60), (78, 64), (70, 76), (54, 77)], ORANGE)
    for y, x0 in ((90, 6), (97, 18)):
        p.curve(*[(x0 + k * 9, y + (3 if k % 2 else -1)) for k in range(10 if y == 90 else 8)], w=1.0)


@_pic("frog")
def _(p: Pic) -> None:
    p.oval(50, 88, 46, 9, LEAF)
    p.blob([(24, 60), (6, 66), (8, 84), (30, 84)], GREEN)
    p.blob([(76, 60), (94, 66), (92, 84), (70, 84)], GREEN)
    p.blob([(50, 40), (74, 50), (78, 74), (66, 87), (34, 87), (22, 74), (26, 50)], GREEN)
    p.oval(50, 71, 16, 14, CREAM, 0.9)
    p.oval(32, 18, 11, 11, GREEN).oval(68, 18, 11, 11, GREEN)
    p.oval(50, 36, 35, 20, GREEN)
    p.oval(32, 18, 7, 7, WHITE, 0.9).oval(68, 18, 7, 7, WHITE, 0.9)
    p.dot(32, 19, 3.2).dot(68, 19, 3.2)
    p.arc(50, 34, 21, 13, 200, 340, 1.0)
    p.dot(46, 31, 0.9).dot(54, 31, 0.9)
    for x in (36, 64):
        p.curve((x, 70), (x - 2, 80), (x - 8, 89), w=0.9)
        p.curve((x, 70), (x + 2, 80), (x + 8, 89), w=0.9)


@_pic("beetle")
def _(p: Pic) -> None:
    for s in (-1, 1):
        for y, dy in ((44, -10), (58, 0), (72, 11)):
            p.line((50 + s * 22, y), (50 + s * 36, y + dy - 3), (50 + s * 42, y + dy + 7), w=1.5)
        p.curve((50 + s * 6, 14), (50 + s * 10, 6), (50 + s * 19, 3), w=1.2)
    p.oval(50, 22, 15, 13, "#5a5f6b")
    p.oval(50, 60, 28, 33, GREEN)
    p.line((50, 30), (50, 93), w=1.0)
    p.arc(50, 42, 24, 9, 200, 340, 1.0)
    for x, y in ((36, 60), (64, 60), (40, 77), (60, 77)):
        p.oval(x, y, 4.5, 4.5, LEAF, 0.8)
    p.oval(44, 19, 3.6, 3.6, WHITE, 0.8).oval(56, 19, 3.6, 3.6, WHITE, 0.8)
    p.dot(44, 19.5, 1.7).dot(56, 19.5, 1.7)


@_pic("monkey")
def _(p: Pic) -> None:
    tube(p, [(64, 86), (86, 88), (96, 74), (90, 60), (81, 65)], 3, BROWN)
    p.blob([(50, 54), (68, 64), (72, 84), (62, 95), (38, 95), (28, 84), (32, 64)], BROWN)
    p.oval(50, 80, 12, 12, TAN, 0.9)
    p.oval(20, 32, 11, 11, BROWN).oval(20, 32, 6, 6, TAN, 0.8)
    p.oval(80, 32, 11, 11, BROWN).oval(80, 32, 6, 6, TAN, 0.8)
    p.oval(50, 32, 28, 26, BROWN)
    p.blob([(50, 20), (60, 14), (70, 22), (68, 34), (71, 46), (60, 55), (50, 56), (40, 55), (29, 46), (32, 34), (30, 22),
            (40, 14)], TAN, 0.9)
    p.eyes(50, 29, 18, 3)
    p.dot(48, 39, 1).dot(52, 39, 1)
    p.arc(50, 42, 11, 7, 195, 345, 1.0)
    p.oval(38, 94, 11, 5, TAN, 0.9).oval(62, 94, 11, 5, TAN, 0.9)
    tube(p, [(33, 66), (22, 74), (19, 85)], 4, BROWN)


@_pic("owl")
def _(p: Pic) -> None:
    p.box(4, 85, 92, 8, BROWN, 4)
    p.shape([(26, 20), (22, 3), (42, 10)], BROWN)
    p.shape([(74, 20), (78, 3), (58, 10)], BROWN)
    p.blob([(50, 8), (72, 14), (80, 36), (78, 66), (66, 84), (50, 88), (34, 84), (22, 66), (20, 36), (28, 14)], BROWN)
    p.blob([(50, 50), (64, 56), (64, 74), (50, 84), (36, 74), (36, 56)], CREAM, 0.9)
    for y, xs in ((60, (43, 50, 57)), (67, (46.5, 53.5)), (74, (43, 50, 57))):
        for x in xs:
            p.arc(x, y, 3, 3, 180, 360, 0.8)
    p.oval(37, 32, 13, 13, CREAM).oval(63, 32, 13, 13, CREAM)
    p.oval(37, 32, 6.5, 6.5, YELLOW, 0.8).oval(63, 32, 6.5, 6.5, YELLOW, 0.8)
    p.dot(37, 32, 3.6).dot(63, 32, 3.6)
    p.shape([(45, 41), (55, 41), (50, 51)], ORANGE, 0.9)
    p.curve((22, 42), (32, 58), (26, 74), w=1.0)
    p.curve((78, 42), (68, 58), (74, 74), w=1.0)
    for x in (39, 43, 57, 61):
        p.oval(x, 87, 2.2, 4, ORANGE, 0.8)


@_pic("pig")
def _(p: Pic) -> None:
    for x in (30, 40, 68, 78):
        p.box(x, 72, 9, 20, PINK, 2)
        p.box(x, 87, 9, 5, "#5a5f6b", 1, 0.8)
    p.curve((90, 50), (97, 46), (97, 38), (91, 40), (94, 47), (100, 45), w=1.4)
    p.blob([(26, 54), (40, 38), (66, 34), (88, 44), (92, 62), (80, 78), (50, 81), (30, 76)], PINK)
    p.shape([(15, 30), (12, 14), (28, 21)], PINK)
    p.shape([(42, 28), (47, 13), (31, 20)], PINK)
    p.oval(28, 42, 22, 21, PINK)
    p.oval(24, 49, 10, 7.5, CREAM, 0.9)
    p.oval(20.5, 49, 1.6, 2.6, "#33333b", 0.5).oval(27.5, 49, 1.6, 2.6, "#33333b", 0.5)
    p.eyes(26, 36, 17, 2.7)
    p.arc(25, 56, 6, 4, 210, 330, 0.9)


@_pic("fox")
def _(p: Pic) -> None:
    p.blob([(66, 88), (86, 86), (98, 66), (92, 44), (84, 40), (80, 56), (68, 70)], ORANGE)
    p.blob([(92, 44), (84, 40), (81, 51), (87, 56), (94, 53)], WHITE, 0.9)
    p.blob([(46, 52), (62, 62), (70, 84), (62, 95), (30, 95), (22, 84), (30, 62)], ORANGE)
    p.blob([(46, 62), (54, 72), (52, 90), (46, 93), (40, 90), (38, 72)], WHITE, 0.9)
    p.shape([(16, 30), (12, 2), (36, 16)], ORANGE)
    p.shape([(76, 30), (80, 2), (56, 16)], ORANGE)
    p.shape([(20, 21), (18, 10), (28, 16)], "#5a5f6b", 0.8)
    p.shape([(72, 21), (74, 10), (64, 16)], "#5a5f6b", 0.8)
    p.blob([(46, 12), (68, 18), (80, 36), (62, 50), (46, 60), (30, 50), (12, 36), (24, 18)], ORANGE)
    p.shape(bend([(12, 37), (30, 36), (46, 48)]) + bend([(46, 60), (30, 51), (12, 37)]), WHITE, 0.9)
    p.shape(bend([(80, 37), (62, 36), (46, 48)]) + bend([(46, 60), (62, 51), (80, 37)]), WHITE, 0.9)
    p.eyes(46, 33, 26, 3)
    p.oval(46, 57, 5, 4, "#33333b", 0.6)


@_pic("queen")
def _(p: Pic) -> None:
    p.blob([(50, 20), (74, 26), (82, 52), (80, 76), (66, 84), (34, 84), (20, 76), (18, 52), (26, 26)], BROWN)
    p.shape(bend([(16, 98), (22, 82), (40, 76), (60, 76), (78, 82), (84, 98)]) + [(16, 98)], PURPLE)
    p.box(43, 66, 14, 14, TAN, 3)
    p.oval(50, 48, 22, 25, TAN)
    p.shape(bend([(28, 46), (34, 32), (50, 30), (66, 32), (72, 46)]) + bend([(72, 40), (64, 24), (50, 21), (36, 24), (28, 40)]),
            BROWN, 0.9)
    p.shape([(26, 26), (22, 4), (37, 14), (50, 1), (63, 14), (78, 4), (74, 26)], YELLOW)
    p.dot(22, 4, 2.2).dot(50, 1.5, 2.2).dot(78, 4, 2.2)
    for x, c in ((36, RED), (50, SKY), (64, RED)):
        p.oval(x, 20, 2.8, 2.8, c, 0.8)
    p.eyes(50, 47, 19, 2.8)
    p.arc(50, 53, 9, 7, 205, 335, 1.0)
    for k in range(5):
        p.oval(38 + k * 6, 80 + (2 if k in (1, 3) else 3.4 if k == 2 else 0), 2.6, 2.6, WHITE, 0.8)


# ------------------------------------------------------------------------------------------ nature

@_pic("moon")
def _(p: Pic) -> None:
    tips = 56.0  # both curves meet at these two points of the outer circle
    top = (48 + 42 * math.cos(math.radians(tips)), 50 - 42 * math.sin(math.radians(tips)))
    cx = 72.0
    r = math.hypot(top[0] - cx, top[1] - 50)
    a = math.degrees(math.atan2(50 - top[1], top[0] - cx))
    p.shape(arc(48, 50, 42, 42, tips, 360 - tips) + arc(cx, 50, r, r, 360 - a, a)[1:-1], YELLOW)
    p.dot(22, 44, 2.6)
    p.arc(22, 56, 8, 6, 230, 330, 0.9)
    for x, y, r in ((66, 38, 8), (86, 50, 8), (68, 66, 8)):
        p.shape(star_points(x, y, r), WHITE, 0.9)


@_pic("sun")
def _(p: Pic) -> None:
    for k in range(12):
        a = 2 * math.pi * k / 12
        ca, sa = math.cos(a), math.sin(a)
        p.shape([(50 + 30 * ca - 5 * sa, 50 + 30 * sa + 5 * ca), (50 + 47 * ca, 50 + 47 * sa),
                 (50 + 30 * ca + 5 * sa, 50 + 30 * sa - 5 * ca)], ORANGE)
    p.oval(50, 50, 27, 27, YELLOW)
    p.eyes(50, 46, 19, 2.8)
    p.smile(50, 56, 11)


@_pic("star")
def _(p: Pic) -> None:
    p.shape(star_points(50, 54, 49, 0.52), YELLOW, 1.2)
    p.eyes(50, 50, 18, 2.8)
    p.smile(50, 61, 9)


@_pic("leaf")
def _(p: Pic) -> None:
    p.shape(bend([(20, 82), (12, 52), (30, 22), (62, 10), (92, 8)]) + bend([(92, 8), (90, 38), (78, 70), (48, 88), (20, 82)])[1:],
            GREEN)
    p.curve((4, 97), (20, 82), (56, 46), (92, 8), w=1.4)
    for a, b in (((32, 70), (29, 46)), ((46, 57), (45, 28)), ((61, 41), (63, 19)), ((33, 69), (56, 76)), ((47, 55), (73, 60)),
                 ((62, 40), (84, 40))):
        p.line(a, b, w=0.8)


@_pic("rainbow")
def _(p: Pic) -> None:
    for k, c in enumerate((RED, ORANGE, YELLOW, GREEN, SKY)):
        r = 46 - k * 7
        p.shape(arc(50, 62, r, r, 180, 0), c)
    p.shape(arc(50, 62, 11, 11, 180, 0), WHITE)
    p.add(cloud(), -4, 46, 0.42)
    p.add(cloud(), 62, 46, 0.42)


def cloud() -> Pic:
    c = Pic()
    c.shape(arc(26, 58, 22, 20, 285, 110) + arc(48, 38, 25, 24, 165, 15) + arc(76, 56, 20, 21, 80, -90), SKY)
    return c


@_pic("cloud")
def _(p: Pic) -> None:
    p.add(cloud())


@_pic("flower")
def _(p: Pic) -> None:
    p.line((50, 50), (50, 97), w=2.0)
    p.blob([(50, 82), (62, 68), (80, 68), (68, 82)], GREEN)
    p.blob([(50, 90), (38, 76), (20, 76), (32, 90)], GREEN)
    for k in range(6):
        a = math.radians(60 * k + 30)
        p.oval(50 + 19 * math.cos(a), 32 + 19 * math.sin(a), 12, 12, PINK)
    p.oval(50, 32, 11, 11, YELLOW)


@_pic("tree")
def _(p: Pic) -> None:
    p.shape([(42, 97), (45, 60), (55, 60), (58, 97)], BROWN)
    p.shape(arc(28, 48, 20, 18, 300, 110) + arc(34, 26, 18, 18, 190, 60) + arc(60, 22, 20, 18, 130, 0)
            + arc(76, 44, 18, 19, 60, -110), GREEN)


@_pic("tree top")
def _(p: Pic) -> None:
    p.shape(arc(22, 60, 20, 18, 270, 110) + arc(32, 32, 20, 20, 190, 70) + arc(64, 28, 22, 20, 120, 0)
            + arc(80, 56, 18, 22, 60, -90), GREEN)


@_pic("grass")
def _(p: Pic) -> None:
    for x, h in ((20, 40), (35, 60), (50, 72), (65, 58), (80, 42)):
        p.shape(bend([(x - 6, 95), (x - 3, 95 - h * 0.6), (x + (x - 50) * 0.25, 95 - h)])
                + bend([(x + (x - 50) * 0.25, 95 - h), (x + 4, 95 - h * 0.55), (x + 6, 95)])[1:], GREEN)


@_pic("mountain")
def _(p: Pic) -> None:
    p.shape([(40, 92), (70, 32), (99, 92)], GREY)
    p.shape([(2, 92), (38, 10), (74, 92)], GREY)
    p.shape([(38, 10), (50, 37), (43, 32), (38, 41), (32, 32), (26.5, 36)], WHITE)


@_pic("puddle")
def _(p: Pic) -> None:
    p.blob([(8, 50), (24, 38), (48, 40), (70, 34), (92, 46), (90, 60), (66, 66), (44, 62), (20, 66)], SKY)
    p.arc(46, 52, 14, 5, 200, 340, 0.8)


# ------------------------------------------------------------------------------------------ helpers for the line pages

@_pic("caterpillar")
def _(p: Pic) -> None:
    for x in (14, 30, 46, 62):
        p.line((x - 3, 66), (x - 4, 74), w=1.2)
        p.line((x + 3, 66), (x + 4, 74), w=1.2)
    for x, y, c in ((12, 55, LEAF), (28, 50, GREEN), (45, 55, LEAF), (62, 50, GREEN)):
        p.oval(x, y, 11.5, 11.5, c)
    p.curve((76, 30), (74, 20), (68, 15), w=1.2)
    p.curve((86, 30), (89, 20), (96, 17), w=1.2)
    p.dot(68, 15, 2.2).dot(96, 17, 2.2)
    p.oval(81, 43, 16, 16, YELLOW)
    p.eyes(83, 40, 12, 2.4)
    p.smile(83, 47, 6)


@_pic("slide")
def _(p: Pic) -> None:
    p.line((12, 14), (12, 96), w=1.6)
    p.line((26, 14), (26, 96), w=1.6)
    for y in (30, 44, 58, 72, 86):
        p.line((12, y), (26, y), w=1.2)
    p.shape([(24, 18), (32, 18), (92, 84), (99, 84), (99, 93), (86, 93), (24, 27)], RED)


@_pic("bee")
def _(p: Pic) -> None:
    p.oval(44, 24, 12, 18, SKY, turn=-22)
    p.oval(62, 24, 12, 18, SKY, turn=22)
    p.shape([(82, 54), (95, 58), (82, 62)], "#33333b")
    p.oval(54, 57, 31, 22, YELLOW)
    for x, h in ((50, 21.7), (62, 21.0), (74, 16.4)):
        p.curve((x, 57 - h), (x + 5, 57), (x, 57 + h), w=3.0)
    p.oval(24, 55, 17, 17, YELLOW)
    p.curve((18, 39), (14, 28), (6, 26), w=1.2)
    p.curve((27, 38), (28, 27), (22, 20), w=1.2)
    p.dot(6, 26, 2.2).dot(22, 20, 2.2)
    p.dot(18, 52, 2.6).dot(28, 52, 2.6)
    p.smile(23, 60, 6)


@_pic("hive")
def _(p: Pic) -> None:
    for y, w in ((20, 20), (36, 32), (54, 40), (72, 36), (87, 26)):
        p.box(50 - w, y - 9.5, 2 * w, 19, YELLOW, 9.5)
    p.shape(arc(50, 72, 10, 12, 0, 180) + [(40, 82), (60, 82)], BROWN)


@_pic("boat")
def _(p: Pic) -> None:
    p.shape([(6, 68), (94, 68), (80, 92), (22, 92)], RED)
    p.line((48, 6), (48, 68), w=1.8)
    p.shape([(53, 10), (53, 60), (88, 60)], WHITE)
    p.shape([(43, 20), (43, 60), (16, 60)], YELLOW)
    p.oval(36, 80, 4, 4, WHITE, 0.9).oval(50, 80, 4, 4, WHITE, 0.9).oval(64, 80, 4, 4, WHITE, 0.9)


@_pic("island")
def _(p: Pic) -> None:
    p.shape(bend([(4, 92), (22, 74), (50, 68), (78, 74), (96, 92)]) + [(4, 92)], YELLOW)
    p.shape(bend([(46, 72), (47, 52), (55, 34)]) + bend([(60, 36), (54, 54), (55, 72)]), BROWN)
    for pts in ([(57, 36), (38, 22), (18, 32), (36, 32)], [(57, 36), (48, 12), (28, 8), (42, 24)],
                [(57, 36), (66, 10), (84, 12), (72, 24)], [(57, 36), (78, 24), (94, 38), (76, 36)]):
        p.blob(pts, GREEN)
    p.dot(55, 39, 2.6).dot(61, 39, 2.6)


@_pic("flag")
def _(p: Pic) -> None:
    p.line((24, 6), (24, 96), w=2.4)
    p.shape(bend([(26, 10), (44, 16), (62, 8), (88, 14)]) + bend([(88, 46), (62, 40), (44, 48), (26, 42)]), RED)
    p.dot(24, 5, 3)


@_pic("snail body")
def _(p: Pic) -> None:
    p.shape(bend([(98, 88), (70, 78), (40, 80), (27, 64), (26, 44), (14, 34), (4, 44), (6, 66), (16, 84), (38, 90), (98, 88)]), TAN)
    p.line((8, 38), (3, 20), w=1.3)
    p.line((16, 36), (20, 19), w=1.3)
    p.dot(3, 19, 2.6).dot(20, 18, 2.6)
    p.dot(12, 48, 2.2)
    p.arc(11, 53, 5, 5, 230, 330, 0.9)


@_pic("basket")
def _(p: Pic) -> None:
    tube(p, arc(50, 44, 34, 38, 0, 180, 30), 3, BROWN)
    p.shape([(10, 46), (90, 46), (80, 92), (20, 92)], TAN)
    p.box(6, 40, 88, 11, BROWN, 4)
    for y in (62, 73, 83):
        p.line((13 + (y - 50) * 0.22, y), (87 - (y - 50) * 0.22, y), w=0.8)
    for x in (30, 43, 57, 70):
        p.line((x, 51), (50 + (x - 50) * 0.78, 92), w=0.8)


@_pic("garage")
def _(p: Pic) -> None:
    p.box(12, 38, 76, 57, CREAM)
    p.shape([(4, 40), (50, 8), (96, 40)], BLUE)
    p.box(24, 52, 52, 43, GREY)
    for y in (62, 72, 82):
        p.line((24, y), (76, y), w=0.9)


@_pic("sheep")
def _(p: Pic) -> None:
    for x in (36, 46, 66, 76):
        p.box(x, 72, 7, 21, "#5a5f6b", 2)
    for k in range(11):
        t = 2 * math.pi * k / 11
        p.oval(58 + 27 * math.cos(t), 54 + 17 * math.sin(t), 9.5, 9.5, WHITE)
    p.oval(58, 54, 28, 18, WHITE, 0)
    for x, y in ((52, 48), (68, 46), (60, 60), (76, 58)):
        p.arc(x, y, 4, 4, 200, 380, 0.8)
    p.blob([(34, 36), (46, 30), (50, 38), (38, 44)], TAN)
    p.blob([(12, 34), (6, 28), (2, 36), (12, 42)], TAN)
    p.oval(23, 46, 15, 18, TAN)
    p.shape(arc(16, 30, 7, 7, 200, 30) + arc(28, 28, 8, 7, 160, -40), WHITE)
    p.eyes(22, 43, 12, 2.5)
    p.arc(21, 53, 6, 5, 215, 325, 0.9)


@_pic("lily pad")
def _(p: Pic) -> None:
    p.shape([(50, 52)] + arc(50, 52, 44, 18, 60, -240), GREEN)
    for a in (-20, -60, -90, -120, -160):
        p.line((50, 52), (50 + 30 * math.cos(math.radians(a)), 52 - 12 * math.sin(math.radians(a))), w=0.7)


@_pic("face")
def _(p: Pic) -> None:
    p.oval(50, 50, 45, 45, YELLOW)
    p.dot(34, 38, 4.4).dot(66, 38, 4.4)


@_pic("balloon")
def _(p: Pic) -> None:
    p.curve((50, 76), (56, 84), (46, 91), (52, 99))
    p.shape([(50, 70), (44, 78), (56, 78)], RED)
    p.blob([(50, 3), (74, 12), (80, 36), (68, 60), (50, 72), (32, 60), (20, 36), (26, 12)], RED)
    p.curve((32, 34), (34, 22), (42, 15), w=0.8)


@_pic("bubble wand")
def _(p: Pic) -> None:
    p.box(42, 48, 9, 48, PINK, 4)
    p.oval(46.5, 28, 22, 22, PINK)
    p.oval(46.5, 28, 14, 14, SKY)


@_pic("lamp")
def _(p: Pic) -> None:
    # A small traffic light.
    p.box(44, 78, 12, 19, GREY)
    p.box(28, 4, 44, 76, "#5a5f6b", 9)
    for y, c in ((18, RED), (42, YELLOW), (66, GREEN)):
        p.oval(50, y, 9.5, 9.5, c)


@_pic("gate")
def _(p: Pic) -> None:
    for x in (10, 82):
        p.box(x, 18, 9, 76, BROWN, 2)
    for y in (34, 54, 74):
        p.box(17, y, 67, 9, TAN)
    p.shape([(19, 76), (76, 32), (83, 38), (26, 83)], TAN)


@_pic("dog house")
def _(p: Pic) -> None:
    p.box(16, 46, 68, 48, TAN)
    p.shape([(5, 50), (50, 10), (95, 50)], RED)
    p.shape(arc(50, 72, 15, 16, 0, 180) + [(35, 94), (65, 94)], "#5a5f6b")


@_pic("treasure")
def _(p: Pic) -> None:
    p.shape(arc(50, 42, 42, 32, 180, 0), BROWN)
    p.box(8, 42, 84, 46, BROWN, 3)
    p.box(42, 36, 16, 20, YELLOW, 3)
    p.dot(50, 45, 2.6)
    p.line((24, 17), (24, 88), w=0.9)
    p.line((76, 17), (76, 88), w=0.9)


@_pic("shoe")
def _(p: Pic) -> None:
    p.shape(bend([(12, 26), (28, 32), (42, 24)]) + bend([(42, 24), (56, 44), (80, 52), (93, 64), (93, 78)]) + [(10, 78), (10, 40)],
            BLUE)
    p.box(7, 74, 89, 12, WHITE, 5)
    for a, b in (((46, 34), (56, 29)), ((52, 41), (62, 36)), ((60, 47), (69, 41))):
        p.line(a, b, w=1.4)
    p.shape(star_points(28, 58, 9), YELLOW, 0.8)


@_pic("ladybird")
def _(p: Pic) -> None:
    p.arc(50, 26, 16, 16, 0, 180)
    p.curve((42, 14), (38, 6), (30, 4), w=1.2)
    p.curve((58, 14), (62, 6), (70, 4), w=1.2)
    p.oval(50, 26, 18, 16, "#5a5f6b")
    p.oval(50, 58, 36, 34, RED)
    p.line((50, 24), (50, 92), w=1.1)
    for x, y in ((34, 46), (66, 46), (32, 68), (68, 68)):
        p.oval(x, y, 6, 6, "#33333b", 0.8)
    p.oval(43, 19, 3.6, 3.6, WHITE, 0.8).oval(57, 19, 3.6, 3.6, WHITE, 0.8)
    p.dot(43, 19, 1.6).dot(57, 19, 1.6)


@_pic("button")
def _(p: Pic) -> None:
    p.oval(50, 50, 42, 42, GREEN)
    p.oval(50, 50, 32, 32, None, 0.8)
    for x in (41, 59):
        for y in (41, 59):
            p.oval(x, y, 5, 5, WHITE, 0.9)


@_pic("present")
def _(p: Pic) -> None:
    p.box(12, 40, 76, 55, PURPLE)
    p.box(7, 28, 86, 16, PURPLE, 2)
    p.box(42, 28, 16, 67, YELLOW)
    p.blob([(50, 28), (36, 26), (24, 14), (34, 5), (46, 14)], YELLOW)
    p.blob([(50, 28), (64, 26), (76, 14), (66, 5), (54, 14)], YELLOW)


@_pic("robot")
def _(p: Pic) -> None:
    p.line((50, 14), (50, 5), w=1.4)
    p.oval(50, 4, 3.5, 3.5, RED, 0.9)
    p.box(28, 14, 44, 32, GREY, 5)
    p.box(22, 50, 56, 32, SKY, 5)
    p.box(8, 52, 12, 24, GREY, 5).box(80, 52, 12, 24, GREY, 5)
    p.box(32, 82, 13, 14, GREY, 3).box(55, 82, 13, 14, GREY, 3)
    p.oval(41, 27, 4.5, 4.5, WHITE, 0.9).oval(59, 27, 4.5, 4.5, WHITE, 0.9)
    p.dot(41, 27, 2).dot(59, 27, 2)
    p.box(39, 36, 22, 5, WHITE, 1, 0.9)
    for x in (38, 50, 62):
        p.oval(x, 66, 4, 4, YELLOW, 0.9)


@_pic("rocket")
def _(p: Pic) -> None:
    p.blob([(50, 98), (40, 82), (60, 82)], ORANGE)
    p.shape([(32, 52), (14, 78), (34, 76)], RED).shape([(68, 52), (86, 78), (66, 76)], RED)
    p.shape(bend([(50, 2), (66, 26), (70, 54), (64, 82)]) + bend([(36, 82), (30, 54), (34, 26), (50, 2)]), WHITE)
    p.shape(bend([(50, 2), (60, 14), (65.5, 27)]) + [(34.5, 27)] + bend([(34.5, 27), (40, 14), (50, 2)]), RED)
    p.oval(50, 44, 9.5, 9.5, SKY)


@_pic("teddy")
def _(p: Pic) -> None:
    p.oval(28, 15, 10, 10, BROWN).oval(72, 15, 10, 10, BROWN)
    p.oval(20, 60, 10, 15, BROWN, turn=30).oval(80, 60, 10, 15, BROWN, turn=-30)
    p.oval(32, 90, 14, 9, BROWN).oval(68, 90, 14, 9, BROWN)
    p.oval(50, 70, 26, 25, BROWN)
    p.oval(50, 73, 15, 14, TAN, 0.9)
    p.oval(50, 30, 28, 25, BROWN)
    p.oval(50, 38, 12, 9.5, TAN, 0.9)
    p.eyes(50, 26, 22, 2.9)
    p.oval(50, 34.5, 3.8, 2.8, "#33333b", 0.6)
    p.arc(50, 39, 5, 4, 200, 340, 0.9)


@_pic("trophy")
def _(p: Pic) -> None:
    tube(p, arc(25, 28, 14, 13, 60, 300, 40), 3, YELLOW)
    tube(p, arc(75, 28, 14, 13, 120, -120, 40), 3, YELLOW)
    p.box(44, 58, 12, 20, YELLOW)
    p.box(28, 78, 44, 16, BROWN, 3)
    p.shape([(24, 8), (76, 8)] + bend([(76, 8), (73, 38), (62, 56), (50, 62), (38, 56), (27, 38), (24, 8)])[1:-1], YELLOW)
    p.shape(star_points(50, 33, 13), WHITE, 0.9)


@_pic("pencil")
def _(p: Pic) -> None:
    pencil(p)


@_pic("pencil cheering")
def _(p: Pic) -> None:
    pencil(p, up=True)


def pencil(p: Pic, up: bool = False) -> None:
    """The books' own helper: a short fat pencil with a face, arms and feet."""
    p.curve((30, 50), (18, 44 if up else 58), (12, 28 if up else 66), w=1.8)
    p.curve((70, 50), (82, 44), (89, 27), w=1.8)
    p.oval(12, 26 if up else 68, 4.4, 4.4, WHITE)
    p.oval(90, 25, 4.4, 4.4, WHITE)
    p.line((42, 88), (40, 97), w=1.8)
    p.line((58, 88), (60, 97), w=1.8)
    p.oval(37, 98, 6.5, 3.6, BLUE).oval(63, 98, 6.5, 3.6, BLUE)
    p.shape([(30, 30), (50, 2), (70, 30)], TAN)
    p.shape([(43.6, 11), (50, 2), (56.4, 11), (50, 14)], "#33333b")
    p.shape([(30, 74)] + bend([(30, 30), (37, 25.5), (43.3, 30)]) + bend([(43.3, 30), (50, 25), (56.7, 30)])
            + bend([(56.7, 30), (63, 25.5), (70, 30)]) + [(70, 74)], YELLOW)
    p.line((43.3, 66), (43.3, 74), w=0.7)
    p.line((56.7, 66), (56.7, 74), w=0.7)
    p.box(29, 74, 42, 7, GREY, 1.5)
    p.shape([(30, 81), (70, 81)] + arc(50, 81, 20, 10, 0, -180), PINK)
    p.oval(42, 45, 6, 7, WHITE, 0.9).oval(58, 45, 6, 7, WHITE, 0.9)
    p.dot(43, 46, 3).dot(57, 46, 3)
    p.shape(arc(50, 55, 9, 9, 180, 360), RED, 1.0)


@_pic("snail")
def _(p: Pic) -> None:
    p.add(picture("snail body"))
    p.oval(62, 52, 27, 27, ORANGE)
    p.line(*spiral(62, 52, 27, 2.6), w=1.0)


def spiral(cx: float, cy: float, r: float, turns: float) -> list:
    """From the outside curling in, anticlockwise."""
    n = int(turns * 40)
    return [(cx + r * (1 - 0.92 * k / n) * math.cos(2 * math.pi * turns * k / n - math.pi / 2),
             cy - r * (1 - 0.92 * k / n) * math.sin(2 * math.pi * turns * k / n + math.pi / 2)) for k in range(n + 1)]


@_pic("bus")
def _(p: Pic) -> None:
    p.box(4, 20, 92, 56, YELLOW, 9)
    for x in (12, 30, 48):
        p.box(x, 29, 14, 16, SKY, 2, 0.9)
    p.box(69, 29, 18, 41, SKY, 2, 0.9)
    p.line((78, 29), (78, 70), w=0.8)
    p.line((4, 53), (69, 53), w=0.9)
    p.oval(9, 63, 2.6, 3.4, WHITE, 0.8)
    for x in (24, 58):
        p.oval(x, 77, 11, 11, "#5a5f6b")
        p.oval(x, 77, 4.5, 4.5, GREY, 0.9)


@_pic("bed")
def _(p: Pic) -> None:
    p.box(4, 18, 9, 74, BROWN, 3)
    p.box(87, 44, 9, 48, BROWN, 3)
    p.box(12, 62, 76, 16, WHITE)
    p.blob([(16, 62), (15, 48), (26, 45), (40, 48), (40, 62)], WHITE)
    p.shape([(38, 78)] + bend([(38, 60), (56, 52), (88, 55)]) + [(88, 78)], BLUE)
    for x, y in ((50, 64), (64, 70), (76, 62)):
        p.shape(star_points(x, y, 5), YELLOW, 0.7)


@_pic("cup")
def _(p: Pic) -> None:
    tube(p, arc(72, 56, 16, 16, -100, 100, 40), 4, RED)
    p.shape([(18, 32), (74, 32)] + bend([(74, 32), (72, 70), (62, 90), (46, 92), (30, 90), (20, 70), (18, 32)])[1:-1], RED)
    p.oval(46, 32, 28, 7, CREAM)
    for x in (36, 50):
        p.curve((x, 21), (x + 4, 15), (x - 2, 9), (x + 2, 2), w=1.1)


@_pic("sock")
def _(p: Pic) -> None:
    p.shape([(34, 8), (66, 8)] + bend([(66, 8), (66, 48), (60, 64), (40, 82), (22, 92), (10, 84), (12, 70), (28, 58), (34, 44),
                                       (34, 8)])[1:-1], SKY)
    p.box(31, 5, 38, 14, WHITE, 4)
    p.line((34, 29), (66, 29), w=1.0)
    p.line((34, 38), (66, 38), w=1.0)
    p.curve((62, 50), (52, 54), (50, 72), w=0.9)
    p.curve((20, 65), (28, 74), (25, 91), w=0.9)


@_pic("bell")
def _(p: Pic) -> None:
    p.oval(50, 10, 6, 6, None, 1.6)
    p.oval(50, 88, 8, 8, ORANGE)
    p.shape(bend([(10, 82), (24, 66), (27, 38), (38, 20), (50, 16), (62, 20), (73, 38), (76, 66), (90, 82)]), YELLOW)
    p.curve((22, 70), (50, 74), (78, 70), w=0.9)


@_pic("cake")
def _(p: Pic) -> None:
    for x in (34, 50, 66):
        p.box(x - 2.5, 20, 5, 22, SKY, 1, 0.9)
        p.blob([(x, 6), (x + 4, 14), (x, 19), (x - 4, 14)], ORANGE, 0.9)
    p.box(16, 42, 68, 46, PINK, 5)
    wave: list = []
    for k in range(4):
        wave += arc(24.5 + 17 * k, 54, 8.5, 9, 180, 360)
    p.shape([(16, 42), (84, 42), (84, 54)] + wave[::-1] + [(16, 54)], CREAM)
    p.box(6, 87, 88, 7, GREY, 3)
    for x in (28, 43, 58, 73):
        p.oval(x, 75, 3.4, 3.4, RED, 0.8)
