"""A tiny vector scene for line art, with a PDF renderer (ReportLab) and a picture renderer (Pillow).

Coordinates are points (1/72 inch) measured from the top-left corner of the
design area, y pointing down. Every item is an outline only: nothing is
filled, so the art prints as black lines on white paper.

Item types:

* ``Path``   - a polyline; closed paths are outlines of shapes.
* ``Circle`` - a circle outline.
* ``Clip``   - items drawn only inside a closed polygon (used to cut a
  pattern to its frame or to one region of a doodle page).

Each item carries a ``weight`` that multiplies the page's base line width, so
outlines can be a little heavier than the details inside them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Union

from PIL import Image, ImageChops, ImageDraw

Point = tuple[float, float]


@dataclass(frozen=True)
class Path:
    points: tuple[Point, ...]
    closed: bool = True
    weight: float = 1.0


@dataclass(frozen=True)
class Circle:
    cx: float
    cy: float
    r: float
    weight: float = 1.0


@dataclass(frozen=True)
class Clip:
    polygon: tuple[Point, ...]
    items: tuple["Item", ...]


Item = Union[Path, Circle, Clip]


@dataclass
class Scene:
    """One design: its size in points and the items to draw."""

    width: float
    height: float
    items: list[Item] = field(default_factory=list)

    def add(self, item: Item) -> None:
        self.items.append(item)

    def extend(self, items: Iterable[Item]) -> None:
        self.items.extend(items)


# ------------------------------------------------------------------------------------ helpers

def polygon(points: Iterable[Point], weight: float = 1.0) -> Path:
    return Path(tuple((float(x), float(y)) for x, y in points), True, weight)


def line(a: Point, b: Point, weight: float = 1.0) -> Path:
    return Path(((float(a[0]), float(a[1])), (float(b[0]), float(b[1]))), False, weight)


def rect(x: float, y: float, w: float, h: float) -> tuple[Point, ...]:
    return ((x, y), (x + w, y), (x + w, y + h), (x, y + h))


def regular_polygon(cx: float, cy: float, r: float, sides: int, rotation: float = 0.0) -> tuple[Point, ...]:
    return tuple((cx + r * math.cos(rotation + 2 * math.pi * i / sides),
                  cy + r * math.sin(rotation + 2 * math.pi * i / sides)) for i in range(sides))


def count_items(items: Iterable[Item]) -> int:
    total = 0
    for item in items:
        total += count_items(item.items) if isinstance(item, Clip) else 1
    return total


def bounds(items: Iterable[Item]) -> tuple[float, float, float, float] | None:
    """(min x, min y, max x, max y) of everything that can show (clipped items are limited by their clip)."""
    xs: list[float] = []
    ys: list[float] = []
    for item in items:
        if isinstance(item, Path):
            xs += [p[0] for p in item.points]
            ys += [p[1] for p in item.points]
        elif isinstance(item, Circle):
            xs += [item.cx - item.r, item.cx + item.r]
            ys += [item.cy - item.r, item.cy + item.r]
        elif item.items:
            xs += [p[0] for p in item.polygon]
            ys += [p[1] for p in item.polygon]
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


# ------------------------------------------------------------------------------------ PDF output

def draw_pdf(canvas, scene: Scene, x: float, y: float, line_width: float,
             colour: tuple[float, float, float] = (0, 0, 0)) -> None:
    """Draw ``scene`` on a ReportLab canvas with the design's top-left corner at PDF point (x, y_top).

    ``y`` is the PDF y of the design's bottom edge (PDF measures from the bottom). ``colour`` is the lines' red, green
    and blue, 0 to 1: black on the pages, the cover's own dark color on a cover.
    """
    top = y + scene.height

    def tx(p: Point) -> tuple[float, float]:
        return x + p[0], top - p[1]

    def draw(items: Iterable[Item]) -> None:
        for item in items:
            if isinstance(item, Clip):
                canvas.saveState()
                clip = canvas.beginPath()
                first, *rest = item.polygon
                clip.moveTo(*tx(first))
                for p in rest:
                    clip.lineTo(*tx(p))
                clip.close()
                canvas.clipPath(clip, stroke=0, fill=0)
                draw(item.items)
                canvas.restoreState()
                continue
            canvas.setLineWidth(line_width * item.weight)
            if isinstance(item, Circle):
                cx, cy = tx((item.cx, item.cy))
                canvas.circle(cx, cy, item.r, stroke=1, fill=0)
                continue
            path = canvas.beginPath()
            first, *rest = item.points
            path.moveTo(*tx(first))
            for p in rest:
                path.lineTo(*tx(p))
            if item.closed:
                path.close()
            canvas.drawPath(path, stroke=1, fill=0)

    canvas.saveState()
    canvas.setStrokeColorRGB(*colour)
    canvas.setLineJoin(1)  # round joins and caps keep thick lines clean at corners
    canvas.setLineCap(1)
    draw(scene.items)
    canvas.restoreState()


# ------------------------------------------------------------------------------------ picture output

def _draw_raster(draw: ImageDraw.ImageDraw, items: Iterable[Item], scale: float, line_width: float,
                 size: tuple[int, int], target: Image.Image) -> None:
    for item in items:
        if isinstance(item, Clip):
            layer = Image.new("L", size, 255)
            _draw_raster(ImageDraw.Draw(layer), item.items, scale, line_width, size, layer)
            mask = Image.new("L", size, 0)
            ImageDraw.Draw(mask).polygon([(p[0] * scale, p[1] * scale) for p in item.polygon], fill=255)
            # Keep the layer's dark lines only inside the clip polygon.
            clipped = ImageChops.lighter(layer, ImageChops.invert(mask))
            target.paste(ImageChops.darker(target, clipped))
            continue
        width = max(1, int(round(line_width * item.weight * scale)))
        if isinstance(item, Circle):
            r = item.r * scale
            cx, cy = item.cx * scale, item.cy * scale
            draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=0, width=width)
            continue
        pts = [(p[0] * scale, p[1] * scale) for p in item.points]
        if item.closed:
            pts = pts + [pts[0], pts[1] if len(pts) > 1 else pts[0]]
        draw.line(pts, fill=0, width=width, joint="curve")
        if width >= 3:
            # Round caps, so thick lines meet without notches.
            rad = width / 2
            for px, py in (pts[0], pts[-1]) if not item.closed else ():
                draw.ellipse((px - rad, py - rad, px + rad, py + rad), fill=0)


def render_image(scene: Scene, width_px: int, line_width: float, supersample: int = 2) -> Image.Image:
    """Black line art on white as a greyscale picture ``width_px`` wide (anti-aliased by supersampling)."""
    scale = width_px / scene.width * supersample
    size = (max(1, int(round(scene.width * scale))), max(1, int(round(scene.height * scale))))
    image = Image.new("L", size, 255)
    _draw_raster(ImageDraw.Draw(image), scene.items, scale, line_width, size, image)
    if supersample > 1:
        image = image.resize((width_px, max(1, int(round(scene.height * width_px / scene.width)))),
                             Image.Resampling.LANCZOS)
    return image
