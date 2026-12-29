"""The board a cover is drawn on, and its lettering.

Everything is drawn as vectors on one ReportLab page, in points from the top-left corner with y pointing down, and
turned into a picture once at the end. The small preview on screen, the front cover file and the printed cover are so
the same drawing. Painted parts (plants, the colors inside a coloring design) are placed on it as pictures.
"""

from __future__ import annotations

import io
import math
from collections.abc import Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from kdp_autopilot.production.fonts import FONT_DIR, FIRA, LORA, register_reportlab

Point = tuple[float, float]

# The lettering. All of these are free fonts under the SIL Open Font License (each license is in assets/fonts): it
# allows books printed with them to be sold.
FACES: dict[str, Path] = {
    "serif": FONT_DIR / "DMSerifDisplay-Regular.ttf",
    "serif-italic": FONT_DIR / "DMSerifDisplay-Italic.ttf",
    "slab": FONT_DIR / "AlfaSlabOne-Regular.ttf",
    "round": FONT_DIR / "LilitaOne-Regular.ttf",
    "sans": FIRA.regular, "sans-bold": FIRA.bold, "sans-italic": FIRA.italic,
    "text": LORA.regular, "text-bold": LORA.bold, "text-italic": LORA.italic,
}
# Used for the whole line when a letter is missing from the lettering, for example the Twi letters ɛ and ɔ.
PLAIN = {"serif": "sans-bold", "serif-italic": "sans-italic", "slab": "sans-bold", "round": "sans-bold",
         "text": "sans", "text-bold": "sans-bold", "text-italic": "sans-italic"}


@lru_cache(maxsize=None)
def _letters(face: str) -> frozenset[int]:
    return frozenset(pdfmetrics.getFont(name_of(face)).face.charToGlyph)


def name_of(face: str) -> str:
    name = f"KDP-cover-{face}"
    if name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(name, str(FACES[face])))
    return name


def face_for(face: str, text: str) -> str:
    """The lettering asked for, or the plain face that has every letter of the text."""
    have = _letters(face)
    if all(ord(c) in have for c in text if not c.isspace()):
        return face
    return PLAIN.get(face, "sans-bold")


@lru_cache(maxsize=None)
def cap_height(face: str) -> float:
    """Height of a capital letter for a size of 1."""
    value = getattr(pdfmetrics.getFont(name_of(face)).face, "capHeight", 700) or 700
    return min(max(value / 1000, 0.6), 0.8)


def width_of(text: str, face: str, size: float, spacing: float = 0.0) -> float:
    return pdfmetrics.stringWidth(text, name_of(face), size) + spacing * max(len(text) - 1, 0)


# ------------------------------------------------------------------------------------------ fitting words

@dataclass(frozen=True)
class Block:
    """Lines of one size that fit their room."""

    lines: tuple[str, ...]
    face: str
    size: float
    leading: float  # line distance for a size of 1
    whole: bool = True  # False when the words had to be broken to fit

    @property
    def step(self) -> float:
        return self.size * self.leading

    @property
    def height(self) -> float:
        """From the top of the first line's capitals to the last baseline."""
        return self.size * cap_height(self.face) + self.step * (len(self.lines) - 1) if self.lines else 0.0

    @property
    def tail(self) -> float:
        """Room the last line's descenders need."""
        return self.size * 0.24 if self.lines and any(c in "gjpqyQ,;" for c in self.lines[-1]) else 0.0

    @property
    def width(self) -> float:
        return max((width_of(line, self.face, self.size) for line in self.lines), default=0.0)


SMALL_WORDS = {"a", "an", "the", "of", "to", "for", "and", "in", "on", "my", "with", "or", "&"}


def balanced(words: Sequence[str], count: int, face: str) -> list[str]:
    """The words on ``count`` lines, as even as possible, with little words kept off the ends of lines."""
    n = len(words)
    widths = [width_of(w, face, 100) for w in words]
    space = width_of(" ", face, 100)
    prefix = [0.0]
    for w in widths:
        prefix.append(prefix[-1] + w)

    def line(i: int, j: int) -> float:
        return prefix[j] - prefix[i] + space * (j - i - 1)

    target = (prefix[-1] + space * (n - count)) / count
    best: list[list[tuple[float, int]]] = [[(math.inf, 0)] * (n + 1) for _ in range(count + 1)]
    best[0][0] = (0.0, 0)
    for k in range(1, count + 1):
        for j in range(k, n + 1):
            for i in range(k - 1, j):
                before = best[k - 1][i][0]
                if before == math.inf:
                    continue
                cost = before + (line(i, j) - target) ** 2
                if j < n and words[j - 1].lower() in SMALL_WORDS:
                    cost += (target * 0.22) ** 2
                if cost < best[k][j][0]:
                    best[k][j] = (cost, i)
    out, j = [], n
    for k in range(count, 0, -1):
        i = best[k][j][1]
        out.append(" ".join(words[i:j]))
        j = i
    return out[::-1]


def fit(text: str, face: str, width: float, height: float, biggest: float, smallest: float, *, max_lines: int = 4,
        leading: float = 1.06, upper: bool = False) -> Block:
    """The words as big as they go in the room, on lines of even length."""
    text = " ".join(text.split())
    if upper:
        text = text.upper()
    if not text:
        return Block((), face, smallest, leading)
    face = face_for(face, text)
    words = text.split()
    top: Block | None = None
    for count in range(1, min(max_lines, len(words)) + 1):
        lines = balanced(words, count, face)
        wide = max(width_of(line, face, 1) for line in lines)
        size = min(biggest, width / wide, height / (cap_height(face) + leading * (count - 1) + 0.2))
        if top is None or size > top.size * 1.04:  # one more line only when it makes the words clearly bigger
            top = Block(tuple(lines), face, size, leading)
    assert top is not None
    if top.size >= smallest:
        return top
    # Very long words or titles: smaller type on as many lines as fit, and only then broken words.
    size = smallest
    while size > 4:
        lines = _wrapped(words, face, size, width)
        if lines and size * (cap_height(face) + leading * (len(lines) - 1) + 0.2) <= height:
            return Block(tuple(lines), face, size, leading)
        size *= 0.94
    rows = int(max(1, (height / 4 - cap_height(face)) // leading + 1))
    return Block(tuple(_wrapped(words, face, 4, width, broken=True)[:rows]), face, 4, leading, whole=False)


def _wrapped(words: Sequence[str], face: str, size: float, width: float, broken: bool = False) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in words:
        if width_of(word, face, size) > width:
            if not broken:
                return []
            while word and width_of(word, face, size) > width:
                cut = max(1, int(len(word) * width / width_of(word, face, size)) - 1)
                lines += [current] if current else []
                current = ""
                lines.append(word[:cut])
                word = word[cut:]
        trial = f"{current} {word}".strip()
        if width_of(trial, face, size) <= width:
            current = trial
        else:
            lines.append(current)
            current = word
    return lines + ([current] if current else [])


def paragraphs(text: str, face: str, size: float, width: float) -> list[list[str]]:
    return [_wrapped(p.split(), face, size, width, broken=True) for p in text.split("\n") if p.strip()]


# ------------------------------------------------------------------------------------------ colors

def mix(a: str, b: str, amount: float) -> str:
    """``a`` with some of ``b`` in it (0 is all a, 1 is all b)."""
    return "#" + "".join(f"{round(int(a[i:i + 2], 16) * (1 - amount) + int(b[i:i + 2], 16) * amount):02x}"
                         for i in (1, 3, 5))


def light(colour: str) -> float:
    """How light a color looks, 0 to 1 (WCAG relative luminance)."""
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(int(colour[i:i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def readable(on: str, *choices: str, least: float = 4.5) -> str:
    """The first of these colors that reads well on ``on``; black or white when none does."""
    for colour in choices:
        if contrast(on, colour) >= least:
            return colour
    return max(("#ffffff", "#16161a"), key=lambda c: contrast(on, c))


# ------------------------------------------------------------------------------------------ the board

class Board:
    """A ReportLab page with (0, 0) at the top-left corner."""

    def __init__(self, width: float, height: float) -> None:
        self.width, self.height = width, height
        self.alpha = 1.0
        self.buffer = io.BytesIO()
        self.canvas = Canvas(self.buffer, pagesize=(width, height), pageCompression=1, invariant=1,
                             initialFontName=name_of("sans"))
        self.canvas.setLineJoin(1)
        self.canvas.setLineCap(1)
        self.canvas.translate(0, height)

    def finish(self) -> bytes:
        self.canvas.showPage()
        self.canvas.save()
        return self.buffer.getvalue()

    # -- places

    @contextmanager
    def at(self, x: float, y: float, turn: float = 0.0, scale: float = 1.0):
        """Draw with (x, y) as the new corner, turned by degrees (clockwise)."""
        self.canvas.saveState()
        self.canvas.translate(x, -y)
        if turn:
            self.canvas.rotate(-turn)
        if scale != 1.0:
            self.canvas.scale(scale, scale)
        try:
            yield self
        finally:
            self.canvas.restoreState()

    @contextmanager
    def inside(self, points: Iterable[Point]):
        self.canvas.saveState()
        self.canvas.clipPath(self._path(points, True), stroke=0, fill=0)
        try:
            yield self
        finally:
            self.canvas.restoreState()

    @contextmanager
    def faint(self, alpha: float):
        """Draw see-through (0 is invisible, 1 is solid)."""
        before, self.alpha = self.alpha, self.alpha * alpha
        try:
            yield self
        finally:
            self.alpha = before

    def _fill(self, colour: str) -> None:
        self.canvas.setFillColor(HexColor(colour), alpha=self.alpha)

    def _line(self, colour: str, width: float) -> None:
        self.canvas.setStrokeColor(HexColor(colour), alpha=self.alpha)
        self.canvas.setLineWidth(width)

    # -- shapes

    def _path(self, points: Iterable[Point], closed: bool):
        path = self.canvas.beginPath()
        for k, (x, y) in enumerate(points):
            (path.lineTo if k else path.moveTo)(x, -y)
        if closed:
            path.close()
        return path

    def shape(self, points: Iterable[Point], fill: str | None = None, line: str | None = None, width: float = 1.0,
              closed: bool = True) -> None:
        if fill:
            self._fill(fill)
        if line:
            self._line(line, width)
        self.canvas.drawPath(self._path(points, closed), stroke=1 if line else 0, fill=1 if fill else 0)

    def path(self, points: Iterable[Point], line: str, width: float) -> None:
        self.shape(points, None, line, width, closed=False)

    def rect(self, x: float, y: float, w: float, h: float, fill: str | None = None, line: str | None = None,
             width: float = 1.0, r: float = 0.0) -> None:
        if fill:
            self._fill(fill)
        if line:
            self._line(line, width)
        kinds = dict(stroke=1 if line else 0, fill=1 if fill else 0)
        if r:
            self.canvas.roundRect(x, -y - h, w, h, min(r, w / 2, h / 2), **kinds)
        else:
            self.canvas.rect(x, -y - h, w, h, **kinds)

    def fade(self, x: float, y: float, w: float, h: float, top: str, bottom: str) -> None:
        """A box that runs evenly from one color at its top to another at its foot."""
        self.canvas.saveState()
        self.canvas.clipPath(self._path([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True), stroke=0, fill=0)
        self.canvas.linearGradient(x, -y, x, -y - h, (HexColor(top), HexColor(bottom)))
        self.canvas.restoreState()

    def disc(self, x: float, y: float, r: float, fill: str | None = None, line: str | None = None,
             width: float = 1.0) -> None:
        if fill:
            self._fill(fill)
        if line:
            self._line(line, width)
        self.canvas.circle(x, -y, r, stroke=1 if line else 0, fill=1 if fill else 0)

    def shadow(self, x: float, y: float, w: float, h: float, r: float, soft: float, strength: float = 0.28) -> None:
        """A soft shadow under a card: a few see-through layers."""
        layers = 7
        with self.faint(1 - (1 - strength) ** (1 / layers)):
            for k in range(layers):
                grow = soft * (0.5 - k / layers)
                self.rect(x - grow, y - grow + soft * 0.45, w + 2 * grow, h + 2 * grow, "#0c0c18", r=max(r + grow, 1))

    def picture(self, image: Image.Image, x: float, y: float, w: float, h: float) -> None:
        self.canvas.drawImage(ImageReader(image), x, -y - h, w, h, mask="auto" if image.mode == "RGBA" else None)

    # -- words

    def words(self, x: float, y: float, text: str, face: str, size: float, fill: str, *, align: str = "center",
              spacing: float = 0.0, edge: str | None = None, edge_width: float = 0.0) -> None:
        """One line on the baseline ``y``. ``edge`` draws an outline around the letters first."""
        left = x - {"left": 0.0, "center": 0.5, "right": 1.0}[align] * width_of(text, face, size, spacing)
        self.canvas.saveState()  # letter spacing and outline would otherwise stay on for the next words
        for outline in ((True, False) if edge else (False,)):
            words = self.canvas.beginText(left, -y)
            words.setFont(name_of(face), size)
            words.setCharSpace(spacing)
            if outline:
                words.setTextRenderMode(2)
                words.setStrokeColor(HexColor(edge))
                words.setFillColor(HexColor(edge))
                self.canvas.setLineWidth(edge_width * 2)
                self.canvas.setLineJoin(1)
            else:
                words.setTextRenderMode(0)
                words.setFillColor(HexColor(fill))
            words.textOut(text)
            self.canvas.drawText(words)
        self.canvas.restoreState()

    def block(self, x: float, top: float, block: Block, fill: str, *, align: str = "center", edge: str | None = None,
              edge_width: float = 0.0, drop: str | None = None, drop_by: float = 0.0) -> float:
        """Lines from ``top`` (the top of the capitals). Returns the last baseline."""
        base = top + block.size * cap_height(block.face)
        layers = []
        if drop:
            layers.append((drop_by, drop, drop, edge_width))
        if edge:
            layers.append((0.0, edge, edge, edge_width))
        layers.append((0.0, fill, None, 0.0))
        for shift, colour, rim, rim_width in layers:  # every line's edge first, so no edge covers a letter
            y = base
            for line in block.lines:
                self.words(x + shift * 0.55, y + shift, line, block.face, block.size, colour, align=align,
                           edge=rim if rim_width else None, edge_width=rim_width)
                y += block.step
        return base + block.step * (len(block.lines) - 1) if block.lines else top


def spaced_fit(text: str, face: str, size: float, spacing: float, width: float, smallest: float = 6.0
               ) -> tuple[str, str, float, float]:
    """(text, face, size, letter spacing) of one spaced line that fits the width."""
    text = " ".join(text.split())
    face = face_for(face, text)
    while size > smallest and width_of(text, face, size, spacing * size) > width:
        size *= 0.96
    while spacing > 0 and width_of(text, face, size, spacing * size) > width:
        spacing = max(0.0, spacing - 0.02)
    while size > 2 and width_of(text, face, size) > width:
        size *= 0.95
    return text, face, size, spacing * size


__all__ = ["Board", "Block", "FACES", "balanced", "cap_height", "contrast", "face_for", "fit", "light", "mix",
           "name_of", "paragraphs", "readable", "register_reportlab", "spaced_fit", "width_of"]
