"""The looks a designed journal can have: which plants, which colors, and the arrangements around a page.

Every arrangement is drawn for a right-hand page (the binding on the left). A left-hand page shows the same
picture mirrored, so the plants always grow from the outside edge and never disappear into the binding.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, replace

from kdp_autopilot.makers.designed import flora as fl
from kdp_autopilot.makers.designed import lines
from kdp_autopilot.makers.designed.flora import PETAL, PETAL2, PETAL3, Shape


@dataclass(frozen=True)
class Theme:
    key: str
    label: str
    about: str  # one line for the owner
    colors: dict[str, str]  # color role -> color
    tint: str  # the paper color printed on the page
    ink: str  # words
    accent: str  # headings
    accent2: str  # second heading color
    soft: str  # light panels
    soft2: str
    rule: str  # lines to write on
    deep: str  # the dark cover
    flowers: tuple[str, ...]  # biggest first
    greens: tuple[str, ...]
    extras: tuple[str, ...]
    plain: bool = False  # no flowers: height lines and ridges (makers.designed.lines)


THEMES: dict[str, Theme] = {t.key: t for t in (
    Theme("wildrose", "Wild rose - blush pink and sage", "Roses and round eucalyptus leaves",
          {"leaf": "#9db398", "leaf2": "#64836c", "leaf3": "#c9cda6", "stem": "#86926f", "petal": "#f0bfba",
           "petal2": "#cd7078", "petal3": "#f8e6de", "center": "#d9a94f", "anther": "#8f6030", "berry": "#b9606a"},
          "#fdf7f1", "#4a4340", "#a4525c", "#5b7762", "#f8e7e3", "#e9efe5", "#c9b3a9", "#3f5548",
          ("garden_rose", "wild_rose", "bud"), ("eucalyptus", "rose_leaves", "willow"), ("berries",)),
    Theme("lavender", "Lavender - violet and silver green", "Lavender spikes and small violet flowers",
          {"leaf": "#a7b6a3", "leaf2": "#6d8474", "leaf3": "#cfd3bd", "stem": "#8b967c", "petal": "#c0b0de",
           "petal2": "#7b66ae", "petal3": "#eee6f6", "center": "#e0b95e", "anther": "#8a6a3a", "berry": "#7a64a6"},
          "#faf7fb", "#433f4c", "#66529a", "#5f7667", "#ece5f4", "#e8eee6", "#b9b0c6", "#40355c",
          ("wild_rose", "daisy", "wild_rose"), ("willow", "fern", "eucalyptus"), ("lavender", "lavender")),
    Theme("meadow", "Golden meadow - ochre, terracotta and olive", "Poppies, daisies and wheat",
          {"leaf": "#a9ab7c", "leaf2": "#6d7747", "leaf3": "#d6cf9d", "stem": "#8a8a55", "petal": "#eda878",
           "petal2": "#c25f36", "petal3": "#fbeccb", "center": "#dfa73d", "anther": "#6e4420", "berry": "#b5542f"},
          "#fdf8ec", "#493f33", "#a94e28", "#6c7440", "#fbead2", "#eeeed8", "#c8b795", "#5a3a26",
          ("poppy", "daisy", "daisy"), ("willow", "rose_leaves", "fern"), ("grass", "grass")),
    Theme("eucalyptus", "Eucalyptus - calm greens", "Leaves only, with a few cream flowers. Suits everyone",
          {"leaf": "#9dbcb0", "leaf2": "#4e7d72", "leaf3": "#cddac3", "stem": "#7f9079", "petal": "#f6eedb",
           "petal2": "#dcc9a0", "petal3": "#fbf6ea", "center": "#cfa14c", "anther": "#87632f", "berry": "#7fa08f"},
          "#f7faf6", "#3a4643", "#2f6a60", "#8a6d35", "#e3eee8", "#f3eddd", "#aec0b8", "#23463f",
          ("daisy", "wild_rose"), ("eucalyptus", "willow", "eucalyptus"), ("fern", "berries")),
    Theme("bluebell", "Forget-me-not - soft blues", "Small blue flowers with yellow hearts and fine leaves",
          {"leaf": "#9eb5a0", "leaf2": "#5e8071", "leaf3": "#cbd6b9", "stem": "#83937a", "petal": "#a9c6ea",
           "petal2": "#4f7cbb", "petal3": "#e6f0fa", "center": "#e9bf4e", "anther": "#94702f", "berry": "#5b80b5"},
          "#f6f9fc", "#38424f", "#2f5f98", "#557567", "#e2ecf7", "#e7efe8", "#adbccd", "#22406a",
          ("wild_rose", "wild_rose", "daisy"), ("rose_leaves", "fern", "willow"), ("berries",)),
    Theme("harbor", "Map lines - navy and brass (no flowers)", "Height lines from a map and a compass ring, no flowers",
          {"leaf": "#a9c1d3", "leaf2": "#3f6c91", "leaf3": "#cfdde6", "stem": "#27496b", "petal": "#8fb3cc",
           "petal2": "#3f6c91", "petal3": "#dfe9ef", "center": "#c8963e", "anther": "#27496b", "berry": "#7596af"},
          "#f7f9fa", "#2e3a46", "#244a70", "#8a6426", "#e4ecf2", "#f3ecdf", "#aebcc8", "#1b3350", (), (), (), True),
    Theme("ridge", "Map lines - forest and stone (no flowers)", "Height lines and ridges in green and brown, no flowers",
          {"leaf": "#a8b89c", "leaf2": "#4c6b50", "leaf3": "#d5dcc9", "stem": "#3b553f", "petal": "#c0ad8c",
           "petal2": "#8a6a43", "petal3": "#e9e2d2", "center": "#b9722f", "anther": "#3b553f", "berry": "#86977f"},
          "#faf9f4", "#363c34", "#3b5a40", "#8a5a2b", "#e8ede1", "#f2eadb", "#b9bcab", "#24392b", (), (), (), True),
    Theme("graphite", "Map lines - charcoal and copper (no flowers)", "Height lines in gray with copper marks, no flowers",
          {"leaf": "#b9bec4", "leaf2": "#565e67", "leaf3": "#dadde0", "stem": "#3d444c", "petal": "#d9b49c",
           "petal2": "#a85f36", "petal3": "#ebe6e2", "center": "#b5673a", "anther": "#3d444c", "berry": "#8d949b"},
          "#faf9f8", "#33373c", "#3d444c", "#9a5227", "#ebedef", "#f5e9e1", "#b9bcc0", "#282d33", (), (), (), True),
)}
THEME_LABELS = {k: t.label for k, t in THEMES.items()}
DEFAULT_THEME = "wildrose"


def get_theme(key: str | None) -> Theme:
    try:
        return THEMES[key or DEFAULT_THEME]
    except KeyError:
        raise ValueError(f"Unknown journal look '{key}'") from None


# ------------------------------------------------------------------------------------------ plants by name

def flower(name: str, x: float, y: float, r: float, rng: random.Random) -> list[Shape]:
    if name == "bud":
        return fl.bud(x, y, rng.uniform(0, 6.28), r * 0.9, rng)
    if name == "daisy":
        return fl.daisy(x, y, r, rng, roles=(PETAL3, PETAL))
    return getattr(fl, name)(x, y, r, rng, roles=(PETAL, PETAL2))


GREEN_SIZE = {"eucalyptus": 0.17, "willow": 0.27, "rose_leaves": 0.25, "fern": 0.19}


def green(name: str, line, rng: random.Random, length: float) -> list[Shape]:
    return getattr(fl, name)(line, rng, length * GREEN_SIZE[name])


def extra(name: str, line, rng: random.Random, length: float) -> list[Shape]:
    if name in GREEN_SIZE:
        return green(name, line, rng, length)
    size = {"berries": 0.085, "lavender": 0.075, "grass": 0.085}[name]
    return getattr(fl, name)(line, rng, length * size)


# ------------------------------------------------------------------------------------------ arrangements

def corner(theme: Theme, rng: random.Random, x: float, y: float, reach: float, toward: tuple[float, float], *,
           blooms: int = 3, big: float = 0.3, reach_out: float = 0.8) -> list[Shape]:
    """A spray growing from the corner (x, y) along both edges. ``toward`` is (-1 or 1, -1 or 1): into the page."""
    if theme.plain:
        return lines.corner(theme, rng, x, y, reach, toward, blooms=blooms, big=big, reach_out=reach_out)
    sx, sy = toward

    def angle(a: float) -> float:  # 0 runs along the top or bottom edge, pi/2 along the side
        return math.atan2(sy * math.sin(a), sx * math.cos(a))

    turn = sx * sy
    out: list[Shape] = []
    g = theme.greens
    plan = [(0.1, 1.0, g[0], -0.3), (1.46, 1.0, g[0 if len(g) < 3 else 2], 0.3), (0.36, 0.74, g[1], -0.35),
            (1.2, 0.76, g[1], 0.35), (0.78, 0.6, g[0], 0.15)]
    ox, oy = x + sx * reach * 0.06, y + sy * reach * 0.06
    for a, long, name, bend in plan:
        length = reach * long * rng.uniform(0.92, 1.06)
        line = fl.arc(ox, oy, angle(a + rng.uniform(-0.05, 0.05)), length, bend * turn)
        out += green(name, line, rng, length)
    for k, name in enumerate(theme.extras):
        length = reach * reach_out * rng.uniform(0.95, 1.07)
        line = fl.arc(ox, oy, angle((0.56, 1.2)[k % 2] + rng.uniform(-0.06, 0.06)), length, (-0.2, 0.2)[k % 2] * turn)
        out += extra(name, line, rng, length)
    spots = [(0.2, 0.2, big), (0.52, 0.13, big * 0.68), (0.13, 0.52, big * 0.62), (0.4, 0.4, big * 0.42)][:blooms]
    names = [theme.flowers[k % len(theme.flowers)] for k in range(len(spots))]
    for (fx, fy, r), name in reversed(list(zip(spots, names))):
        out += flower(name, x + sx * reach * fx * rng.uniform(0.94, 1.06), y + sy * reach * fy * rng.uniform(0.94, 1.06),
                      reach * r, rng)
    return out


def sprig(theme: Theme, rng: random.Random, x: float, y: float, angle: float, length: float, *, bend: float = 0.3,
          bloom: float = 0.13, which: int = 0) -> list[Shape]:
    """Two stems and a small flower."""
    if theme.plain:
        return lines.sprig(theme, rng, x, y, angle, length, bend=bend, bloom=bloom, which=which)
    g = theme.greens
    out = green(g[which % len(g)], fl.arc(x, y, angle, length, bend), rng, length)
    out += green(g[(which + 1) % len(g)], fl.arc(x, y, angle + 0.42, length * 0.62, bend), rng, length * 0.7)
    if bloom:
        out += flower(theme.flowers[-1] if theme.flowers[-1] != "bud" else "wild_rose",
                      x + math.cos(angle) * length * 0.12, y + math.sin(angle) * length * 0.12, length * bloom, rng)
    return out


def vine(theme: Theme, rng: random.Random, x: float, y0: float, y1: float, sway: float) -> list[Shape]:
    """Two climbing stems along the outside edge, one from the top and one from the bottom."""
    if theme.plain:
        return lines.vine(theme, rng, x, y0, y1, sway)
    height = y1 - y0
    size = _calm(height, 688)
    out: list[Shape] = []
    ends = []
    names = [g for g in theme.greens if g != "fern"]
    for start, end, name, phase in ((y0, y0 + height * 0.6, names[0], 0.4),
                                    (y1, y1 - height * 0.52, names[1], 2.2)):
        n = 6
        line = fl.curve([(x + sway * math.sin(k * 1.35 + phase) * (0.6 + 0.4 * k / n), start + (end - start) * k / n)
                         for k in range(n + 1)], 12)
        long = size * (0.15 if name == "eucalyptus" else 0.17)
        out += green(name, line, rng, long)
        ends.append(line)
    for line, t, r, which in ((ends[0], 0.1, 0.036, 0), (ends[0], 0.27, 0.022, 1), (ends[0], 0.7, 0.021, 1),
                              (ends[1], 0.14, 0.034, 0), (ends[1], 0.33, 0.021, 1), (ends[1], 0.86, 0.019, 2)):
        px, py = line[int(t * (len(line) - 1))]
        name = theme.flowers[which % len(theme.flowers)]
        out += flower("wild_rose" if name == "bud" else name, px + rng.uniform(-3, 3), py, size * r, rng)
    return out


def meadow(theme: Theme, rng: random.Random, width: float, bottom: float, height: float) -> list[Shape]:
    """Plants growing up from the bottom edge, taller at the sides and low in the middle: a pale row behind a
    stronger one."""
    if theme.plain:
        return lines.meadow(theme, rng, width, bottom, height)
    out: list[Shape] = []
    tops = []
    names = [g for g in theme.greens if g not in ("eucalyptus", "fern")] or list(theme.greens)
    for layer, (count, deep) in enumerate(((19, 0.42), (15, 1.0))):
        for k in sorted(range(count), key=lambda _: rng.random()):
            t = (k + (0.5 if layer else 0.15)) / count
            tall = height * (0.4 + 0.6 * abs(2 * t - 1) ** 1.25) * rng.uniform(0.72, 1.1) * (1.0 if layer else 1.12)
            lean = (0.5 - t) * 0.7 + rng.uniform(-0.28, 0.28)
            line = fl.arc(width * t + rng.uniform(-7, 7), bottom + 5, -math.pi / 2 - lean * 0.35, tall, lean)
            if layer and k % 4 == 1:
                tops.append((line, height * rng.uniform(0.15, 0.24), theme.flowers[(k // 4) % len(theme.flowers)]))
                new = green("willow", line, rng, tall * 0.9)
            elif k % 4 == 3:
                new = extra("willow" if theme.extras[k % len(theme.extras)] == "fern" else theme.extras[k % len(theme.extras)],
                            line, rng, tall * 0.95)
            else:
                new = green(names[k % len(names)], line, rng, tall * rng.uniform(0.75, 1.0))
            out += faded(new, deep)
    for line, r, name in tops:
        out += flower("wild_rose" if name == "bud" else name, *line[-1], r, rng)
    return out


def faded(shapes: list[Shape], amount: float) -> list[Shape]:
    """The same shapes in thinner paint (and thinner lines in the ink version)."""
    if amount == 1.0:
        return shapes
    return [replace(s, strength=s.strength * amount, line=s.line * (0.45 + 0.55 * amount)) for s in shapes]


def wreath(theme: Theme, rng: random.Random, cx: float, cy: float, rx: float, ry: float, *, weight: float = 1.0,
           ) -> list[Shape]:
    """A ring of stems with flowers at the lower left and upper right."""
    if theme.plain:
        return lines.wreath(theme, rng, cx, cy, rx, ry, weight=weight)
    out: list[Shape] = []

    def at(a: float, k: float = 1.0) -> tuple[float, float]:
        return cx + rx * k * math.cos(a), cy + ry * k * math.sin(a)

    size = (rx + ry) / 2
    for group, (start, end) in enumerate(((0.8, 2.5), (2.32, 4.05), (3.95, 5.65), (5.45, 7.2))):
        steps = 26
        for k, name in enumerate((theme.greens[0], theme.greens[1])):
            line = [at(start + (end - start) * i / steps, 1.0 + (0.05 if k else -0.03)) for i in range(steps + 1)]
            out += green(name, line, rng, size * (0.82 if name == "eucalyptus" else 0.72) * weight)
        a = end + 0.05
        x, y = at(a - 0.35)
        length = size * 0.42
        out += extra(theme.extras[group % len(theme.extras)], fl.arc(x, y, a + math.pi / 2 - 0.35, length, 0.5), rng,
                     length * 1.25)
    for base, scale in ((2.42, 1.0), (-0.74, 0.86)):
        for d, r, name in ((-0.36, 0.17, 1), (0.36, 0.18, 2), (0.62, 0.1, 1), (-0.6, 0.095, 2), (0.0, 0.26, 0)):
            pick = theme.flowers[name % len(theme.flowers)]
            x, y = at(base + d, 1.0 + (0.03 if name else 0))
            out += flower("wild_rose" if pick == "bud" and r > 0.12 else pick, x, y, size * r * scale * weight, rng)
    return out


def _calm(size: float, usual: float) -> float:
    """Plants grow more slowly than the page: the margins of a big book are no wider than those of a small one."""
    return size if size <= usual else usual + (size - usual) * 0.3


ARRANGEMENTS = ("corner", "opposite", "vine", "meadow", "quiet", "letter", "title")


def arrange(theme: Theme, name: str, width: float, height: float, seed: int, *, bleed: float = 9.0) -> list[Shape]:
    """The plants of one page background, for a right-hand page ``width`` x ``height`` points (bleed included)."""
    rng = random.Random(f"{theme.key}:{name}:{seed}")
    full = min(width, height * 0.72)
    u = _calm(full, 441)
    if name == "corner":
        out = corner(theme, rng, width + 2, -2, u * 0.33, (-1, 1))
        return out + sprig(theme, rng, -4, height + 3, -0.5, u * 0.22, bend=-0.35, bloom=0.0)
    if name == "opposite":
        out = corner(theme, rng, width + 2, height + 2, u * 0.27, (-1, -1))
        return out + sprig(theme, rng, width + 4, -4, 2.62, u * 0.24, bend=-0.35, bloom=0.0, which=1)
    if name == "vine":
        return vine(theme, rng, width - bleed - 8, -10, height + 12, 7)
    if name == "meadow":
        return meadow(theme, rng, width, height, u * 0.22)
    if name == "quiet":
        return sprig(theme, rng, width + 3, -3, 2.5, u * 0.26, bend=0.2, bloom=0.24)
    if name == "letter":
        return (corner(theme, rng, width + 2, -2, u * 0.36, (-1, 1))
                + corner(theme, rng, width + 2, height + 2, u * 0.3, (-1, -1), blooms=2)
                + sprig(theme, rng, -4, height + 3, -0.5, u * 0.3, bend=-0.35, bloom=0.16, which=1))
    if name == "title":
        r = full * 0.375
        return wreath(theme, rng, (width - bleed) / 2, height * 0.42, r, r * 1.06)
    raise ValueError(f"Unknown arrangement '{name}'")
