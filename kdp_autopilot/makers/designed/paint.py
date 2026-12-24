"""Two ways to draw the flowers of ``flora``: painted like watercolor (a picture) and as ink lines (vector).

Watercolor: each shape lets some of the light through, like real pigment on paper, so overlapping leaves get
darker. The pigment pools at the edges, is cloudy inside and runs from one color into another. On a dark cover
the same shapes are painted opaque. Everything is plain numpy and Pillow on this computer; no AI and no pictures
from anywhere else.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from kdp_autopilot.makers.designed.flora import Shape

NOISE = 512
LIGHT = np.array([0.99, 0.965, 0.92], dtype=np.float32)  # under the paint on a dark cover


def rgb(colour: str) -> tuple[float, float, float]:
    return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))  # type: ignore[return-value]


@lru_cache(maxsize=1)
def _noise() -> tuple[np.ndarray, np.ndarray]:
    """Two seamless noise tiles, -1 to 1: soft clouds and fine grain."""
    rng = np.random.default_rng(20261224)
    base = rng.normal(size=(NOISE, NOISE))

    def tile(*sigmas: tuple[float, float]) -> np.ndarray:
        total = sum(w * (f := ndimage.gaussian_filter(base if k == 0 else np.roll(base, 137 * k, (0, 1)), s,
                                                      mode="wrap")) / f.std() for k, (s, w) in enumerate(sigmas))
        return np.clip(total / (2.2 * total.std()), -1, 1).astype(np.float32)

    return tile((26, 1.0), (11, 0.6), (5, 0.3)), tile((1.1, 1.0), (2.4, 0.7))


def _tile(noise: np.ndarray, x0: int, y0: int, w: int, h: int, step: float, shift: int) -> np.ndarray:
    ix = ((np.arange(x0, x0 + w) * step).astype(np.int64) + shift * 31) % NOISE
    iy = ((np.arange(y0, y0 + h) * step).astype(np.int64) + shift * 57) % NOISE
    return noise[np.ix_(iy, ix)]


class Painter:
    """A sheet ``width`` x ``height`` points at ``dpi``, painted shape by shape."""

    def __init__(self, width: float, height: float, dpi: float, paper: str, colors: dict[str, str], *,
                 opaque: bool = False):
        self.scale = dpi / 72
        self.size = (int(math.ceil(width * self.scale - 1e-6)), int(math.ceil(height * self.scale - 1e-6)))
        self.paper = np.array(rgb(paper), dtype=np.float32)
        self.canvas = np.empty((self.size[1], self.size[0], 3), dtype=np.float32)
        self.canvas[:] = self.paper
        self.opaque = opaque
        self.colors = {k: np.array(rgb(v), dtype=np.float32) for k, v in colors.items()}
        self.colors["paper"] = self.paper

    def _mask(self, points, x0: int, y0: int, w: int, h: int, *, lines=None, width: float = 1.0) -> np.ndarray:
        up = 3
        image = Image.new("L", (w * up, h * up), 0)
        draw = ImageDraw.Draw(image)
        s = self.scale

        def at(points):
            return [((x * s - x0) * up, (y * s - y0) * up) for x, y in points]

        if lines is None:
            draw.polygon(at(points), fill=255)
        else:
            for line in lines:
                draw.line(at(line), fill=255, width=max(int(round(width * s * up)), 1), joint="curve")
        return np.asarray(image.resize((w, h), Image.Resampling.BOX), dtype=np.float32) / 255

    def paint(self, shapes: list[Shape], strength: float = 1.0) -> "Painter":
        for number, shape in enumerate(shapes):
            self._one(shape, number, strength)
        return self

    def _one(self, shape: Shape, number: int, amount: float) -> None:
        s = self.scale
        xs, ys = [p[0] * s for p in shape.points], [p[1] * s for p in shape.points]
        pad = 3
        x0, y0 = max(int(min(xs)) - pad, 0), max(int(min(ys)) - pad, 0)
        x1, y1 = min(int(max(xs)) + pad + 1, self.size[0]), min(int(max(ys)) + pad + 1, self.size[1])
        w, h = x1 - x0, y1 - y0
        if w <= 0 or h <= 0:
            return
        mask = self._mask(shape.points, x0, y0, w, h)
        if not mask.any():
            return
        patch = self.canvas[y0:y1, x0:x1]
        if shape.cover and not self.opaque:
            keep = (mask * shape.cover)[..., None]
            patch *= 1 - keep
            patch += keep * self.paper
        if shape.strength <= 0:
            if self.opaque:
                patch += (LIGHT - patch) * (mask * shape.cover)[..., None]
            return
        cloud, grain = _noise()
        step = 1.9 / s if s < 1.9 else 1.0 * (300 / 72) / s
        n1 = _tile(cloud, x0, y0, w, h, step, number)
        n2 = _tile(grain, x0, y0, w, h, step, number)
        # How far along the shape each point is, 0 at its base and 1 at its tip.
        ax, ay = shape.a[0] * s, shape.a[1] * s
        dx, dy = shape.b[0] * s - ax, shape.b[1] * s - ay
        size = max(dx * dx + dy * dy, 1e-6)
        along = ((np.arange(x0, x1, dtype=np.float32) - ax) * dx)[None, :] \
            + ((np.arange(y0, y1, dtype=np.float32) - ay) * dy)[:, None]
        along = np.clip(along / size, 0, 1)
        soft = max(0.75 * s, 0.6)
        blurred = ndimage.gaussian_filter(mask, soft)
        rim = np.clip(mask - blurred, 0, 0.5) * 2  # pigment that dried at the edge
        density = 0.62 + 0.3 * n1 + 0.09 * n2 + 0.55 * rim
        if shape.fade > 0:
            density *= (1 - shape.fade) + shape.fade * 1.5 * along
        elif shape.fade < 0:
            density *= (1 + shape.fade) - shape.fade * 1.5 * (1 - along)
        density *= shape.strength * amount
        if shape.veins and s > 0.8:
            veins = self._mask((), x0, y0, w, h, lines=shape.veins, width=0.34)
            density += ndimage.gaussian_filter(veins, 0.22 * s) * 0.42 * shape.strength * amount
        density = np.maximum(density, 0.02)
        first = self.colors.get(shape.role, self.colors["leaf"])
        second = self.colors.get(shape.mix, first) if shape.mix else first
        blend = np.clip(along * 0.75 + 0.42 * n1, 0, 1)[..., None]
        m = mask[..., None]
        ink = np.log(np.maximum(first, 0.02)) * (1 - blend) + np.log(np.maximum(second, 0.02)) * blend
        painted = np.exp(ink * density[..., None])
        if self.opaque:  # body color: the same picture as on light paper, laid over the dark ground
            hide = m * 0.97
            patch *= 1 - hide
            patch += LIGHT * painted * hide
        else:
            patch *= 1 - m + m * painted

    def wash(self, colour: str, cx: float, cy: float, rx: float, ry: float, strength: float, number: int = 0) -> None:
        """A soft cloud of color behind the plants."""
        s = self.scale
        x0, x1 = max(int((cx - 1.6 * rx) * s), 0), min(int((cx + 1.6 * rx) * s), self.size[0])
        y0, y1 = max(int((cy - 1.6 * ry) * s), 0), min(int((cy + 1.6 * ry) * s), self.size[1])
        if x1 <= x0 or y1 <= y0:
            return
        cloud, _ = _noise()
        n1 = _tile(cloud, x0, y0, x1 - x0, y1 - y0, 1.6 / s, number + 5)
        n2 = _tile(cloud, x0, y0, x1 - x0, y1 - y0, 4.2 / s, number + 11)
        gx = ((np.arange(x0, x1, dtype=np.float32) / s - cx) / rx)[None, :]
        gy = ((np.arange(y0, y1, dtype=np.float32) / s - cy) / ry)[:, None]
        d = np.sqrt(gx * gx + gy * gy) + 0.32 * n1 + 0.1 * n2
        amount = np.clip((1.05 - d) / 0.8, 0, 1)
        amount = (amount * amount * (3 - 2 * amount) * (0.8 + 0.3 * n2) * strength)[..., None]
        tone = np.array(rgb(colour), dtype=np.float32)
        patch = self.canvas[y0:y1, x0:x1]
        if self.opaque:
            patch += (tone - patch) * np.clip(amount, 0, 1)
        else:
            patch *= np.exp(np.log(np.maximum(tone, 0.02)) * np.clip(amount, 0, 2))

    def image(self) -> Image.Image:
        return Image.fromarray(np.uint8(np.clip(self.canvas, 0, 1) * 255 + 0.5), "RGB")


# ------------------------------------------------------------------------------------------ ink

INK_FILL = {"leaf": 0.93, "leaf2": 0.86, "leaf3": 0.9, "stem": 0.45, "petal": 1.0, "petal2": 0.9, "petal3": 1.0,
            "center": 0.72, "anther": 0.25, "berry": 0.62, "paper": 1.0}
INK_LINE = 0.28  # grey of the outlines
INK_WIDTH = 0.55  # points


def ink_pdf(canvas, shapes: list[Shape], height: float) -> None:
    """Draw the shapes as grey line art on a ReportLab canvas (or form) ``height`` points high."""
    canvas.saveState()
    canvas.setLineJoin(1)
    canvas.setLineCap(1)
    for shape in shapes:
        path = canvas.beginPath()
        first, *rest = shape.points
        path.moveTo(first[0], height - first[1])
        for x, y in rest:
            path.lineTo(x, height - y)
        path.close()
        canvas.setFillGray(INK_FILL.get(shape.role, 0.93))
        canvas.setStrokeGray(INK_LINE)
        canvas.setLineWidth(INK_WIDTH * max(shape.line, 0.1))
        canvas.drawPath(path, stroke=1 if shape.line > 0 else 0, fill=1)
        canvas.setLineWidth(INK_WIDTH * 0.5)
        canvas.setStrokeGray(0.45)
        for vein in shape.veins:
            path = canvas.beginPath()
            path.moveTo(vein[0][0], height - vein[0][1])
            for x, y in vein[1:]:
                path.lineTo(x, height - y)
            canvas.drawPath(path, stroke=1, fill=0)
    canvas.restoreState()


def ink_image(shapes: list[Shape], width: float, height: float, width_px: int) -> Image.Image:
    """The same line art as a picture, for the screen."""
    up = 3
    s = width_px / width * up
    image = Image.new("L", (int(round(width * s)), int(round(height * s))), 255)
    draw = ImageDraw.Draw(image)
    for shape in shapes:
        pts = [(x * s, y * s) for x, y in shape.points]
        draw.polygon(pts, fill=int(255 * INK_FILL.get(shape.role, 0.93)))
        if shape.line > 0:
            draw.line([*pts, pts[0]], fill=int(255 * INK_LINE), width=max(int(round(INK_WIDTH * shape.line * s)), 1),
                      joint="curve")
        for vein in shape.veins:
            draw.line([(x * s, y * s) for x, y in vein], fill=115, width=max(int(round(INK_WIDTH * 0.5 * s)), 1))
    return image.resize((width_px, int(round(height * width_px / width))), Image.Resampling.LANCZOS)
