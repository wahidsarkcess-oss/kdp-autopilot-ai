"""Pictures that Claude draws as SVG code in the chat, turned into print pictures without any paid service.

Only plain shapes are read (paths, circles, rectangles and the like, groups, and shapes used again). Scripts, links,
embedded pictures, fonts, styles from elsewhere and letters are refused or left out, so a pasted drawing can never run
anything, load anything or print stray words. The shapes are drawn into a PDF page and that page into a picture sharp
enough for print.
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, replace
from xml.etree import ElementTree

from PIL import Image
from reportlab.lib import colors
from reportlab.pdfgen.canvas import Canvas

MAX_CHARS, MAX_SHAPES, MAX_DEPTH, MIN_SHAPES = 300_000, 6000, 24, 6
_SHAPES = {"path", "circle", "ellipse", "rect", "line", "polyline", "polygon"}
_IGNORED = {"title", "desc", "metadata", "text", "tspan", "clippath", "mask", "filter", "pattern", "marker"}
_REFUSED = {"script", "image", "foreignobject", "iframe", "a", "animate", "animatetransform", "set", "style"}


class ArtError(ValueError):
    """The drawing can't be used (the message is for the owner)."""


@dataclass(frozen=True)
class Drawing:
    source: str
    width: float
    height: float
    shapes: int
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Paint:
    fill: str | None = "#000000"
    stroke: str | None = None
    width: float = 1.0
    opacity: float = 1.0
    fill_opacity: float = 1.0
    stroke_opacity: float = 1.0
    cap: int = 0
    join: int = 0
    even: bool = False


_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_PATH = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")


def _tag(node) -> str:
    return node.tag.rsplit("}", 1)[-1].lower() if isinstance(node.tag, str) else ""


def _numbers(text: str | None) -> list[float]:
    return [float(x) for x in _NUM.findall(text or "")]


def _number(node, name: str, default: float = 0.0) -> float:
    found = _numbers(node.get(name))
    return found[0] if found and math.isfinite(found[0]) else default


def find(answer: str) -> list[str]:
    """Every <svg>...</svg> in an answer, in order."""
    return re.findall(r"<svg\b.*?</svg\s*>", answer or "", re.S | re.I)


def _root(source: str):
    if len(source) > MAX_CHARS:
        raise ArtError("the drawing is too long.")
    if re.search(r"<!(?:DOCTYPE|ENTITY)|<\?xml-stylesheet", source, re.I):
        raise ArtError("the drawing holds code that is not a shape.")
    source = re.sub(r"\s+xlink:href=", " href=", source)
    source = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", source)
    try:
        root = ElementTree.fromstring(source)
    except ElementTree.ParseError:
        raise ArtError("the drawing's code is broken, or was not copied whole.") from None
    if _tag(root) != "svg":
        raise ArtError("it is not a drawing.")
    return root


def check(source: str) -> Drawing:
    """Read a drawing and refuse what can't or shouldn't be printed."""
    root = _root(source.strip())
    box = _numbers(root.get("viewBox") or root.get("viewbox"))
    if len(box) != 4:
        box = [0, 0, _number(root, "width"), _number(root, "height")]
    if box[2] <= 0 or box[3] <= 0:
        raise ArtError("the drawing has no size.")
    count, notes = 0, []
    for node in root.iter():
        name = _tag(node)
        if name in _REFUSED:
            raise ArtError(f"the drawing holds a <{name}> part, which can't be printed safely.")
        href = node.get("href", "")
        if href and not href.startswith("#"):
            raise ArtError("the drawing points to something outside itself.")
        if name == "text" and "Words in the drawing are left out." not in notes:
            notes.append("Words in the drawing are left out.")
        count += name in _SHAPES
    if count > MAX_SHAPES:
        raise ArtError("the drawing has too many shapes.")
    if count < MIN_SHAPES:
        raise ArtError(f"the drawing has only {count} shape(s), so it is not finished.")
    drawing = Drawing(source.strip(), box[2], box[3], count, tuple(notes))
    _pdf(drawing)  # drawn once now, so a bad path is found here and not while the book is made
    return drawing


# --- colours and transforms ---------------------------------------------------------------------------------------------

def _colour(value: str | None, gradients: dict[str, str]) -> str | None:
    value = (value or "").strip()
    if not value or value == "none" or value == "transparent":
        return None
    if m := re.match(r"url\(\s*['\"]?#([^'\")]+)['\"]?\s*\)", value):
        return gradients.get(m.group(1), "#cccccc")
    if m := re.fullmatch(r"#([0-9a-fA-F]{3})", value):
        return "#" + "".join(c * 2 for c in m.group(1))
    if m := re.fullmatch(r"#([0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?", value):
        return "#" + m.group(1)
    if m := re.match(r"rgba?\(([^)]+)\)", value):
        parts = [min(255, max(0, int(float(x.strip().rstrip("%")) * (2.55 if "%" in x else 1)))) for x in m.group(1).split(",")[:3]]
        return "#%02x%02x%02x" % tuple(parts) if len(parts) == 3 else "#888888"
    named = getattr(colors, value.lower(), None)
    return "#" + named.hexval()[2:8] if isinstance(named, colors.Color) else "#888888"


def _gradients(root) -> dict[str, str]:
    """A gradient is printed as the middle of its colours."""
    out = {}
    for node in root.iter():
        if _tag(node) in ("lineargradient", "radialgradient") and node.get("id"):
            found = []
            for stop in node:
                style = _style(stop)
                if c := _colour(style.get("stop-color") or stop.get("stop-color"), {}):
                    found.append([int(c[i:i + 2], 16) for i in (1, 3, 5)])
            if found:
                out[node.get("id")] = "#%02x%02x%02x" % tuple(round(sum(c[i] for c in found) / len(found)) for i in range(3))
    return out


def _style(node) -> dict[str, str]:
    return {k.strip().lower(): v.strip() for k, _, v in (p.partition(":") for p in (node.get("style") or "").split(";")) if v}


def _paint(node, base: _Paint, gradients: dict[str, str]) -> _Paint:
    style = _style(node)

    def get(name: str) -> str | None:
        return style.get(name, node.get(name))
    changes: dict = {}
    if (v := get("fill")) is not None and v != "inherit" and v != "currentColor":
        changes["fill"] = _colour(v, gradients)
    if (v := get("stroke")) is not None and v != "inherit":
        changes["stroke"] = _colour(v, gradients) if v != "currentColor" else "#000000"
    if n := _numbers(get("stroke-width")):
        changes["width"] = max(0.0, n[0])
    if n := _numbers(get("opacity")):
        changes["opacity"] = base.opacity * min(1.0, max(0.0, n[0]))
    for name, key in (("fill-opacity", "fill_opacity"), ("stroke-opacity", "stroke_opacity")):
        if n := _numbers(get(name)):
            changes[key] = min(1.0, max(0.0, n[0]))
    if v := get("stroke-linecap"):
        changes["cap"] = {"round": 1, "square": 2}.get(v, 0)
    if v := get("stroke-linejoin"):
        changes["join"] = {"round": 1, "bevel": 2}.get(v, 0)
    if v := get("fill-rule"):
        changes["even"] = v == "evenodd"
    return replace(base, **changes)


def _transform(canvas: Canvas, text: str | None) -> None:
    for name, raw in re.findall(r"(\w+)\s*\(([^)]*)\)", text or ""):
        n = _numbers(raw)
        if name == "translate" and n:
            canvas.translate(n[0], n[1] if len(n) > 1 else 0)
        elif name == "scale" and n:
            sx, sy = n[0], n[1] if len(n) > 1 else n[0]
            canvas.scale(sx if abs(sx) > 1e-6 else 1e-6, sy if abs(sy) > 1e-6 else 1e-6)
        elif name == "rotate" and n:
            if len(n) >= 3:
                canvas.translate(n[1], n[2])
            canvas.rotate(n[0])
            if len(n) >= 3:
                canvas.translate(-n[1], -n[2])
        elif name == "matrix" and len(n) == 6:
            canvas.transform(*n)
        elif name == "skewX" and n:
            canvas.transform(1, 0, math.tan(math.radians(n[0])), 1, 0, 0)
        elif name == "skewY" and n:
            canvas.transform(1, math.tan(math.radians(n[0])), 0, 1, 0, 0)


# --- paths --------------------------------------------------------------------------------------------------------------

def _arc(x1: float, y1: float, rx: float, ry: float, turn: float, large: bool, sweep: bool, x2: float, y2: float
         ) -> list[tuple[float, float, float, float, float, float]]:
    """An SVG arc as Bézier curves (the conversion given in the SVG standard)."""
    if rx == 0 or ry == 0 or (x1 == x2 and y1 == y2):
        return [(x1, y1, x2, y2, x2, y2)]
    rx, ry, phi = abs(rx), abs(ry), math.radians(turn)
    c, s = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    xp, yp = c * dx + s * dy, -s * dx + c * dy
    grow = xp * xp / (rx * rx) + yp * yp / (ry * ry)
    if grow > 1:
        rx, ry = rx * math.sqrt(grow), ry * math.sqrt(grow)
    top = max(0.0, rx * rx * ry * ry - rx * rx * yp * yp - ry * ry * xp * xp)
    k = math.sqrt(top / (rx * rx * yp * yp + ry * ry * xp * xp or 1e-12)) * (-1 if large == sweep else 1)
    cxp, cyp = k * rx * yp / ry, -k * ry * xp / rx
    cx, cy = c * cxp - s * cyp + (x1 + x2) / 2, s * cxp + c * cyp + (y1 + y2) / 2
    a1 = math.atan2((yp - cyp) / ry, (xp - cxp) / rx)
    a2 = math.atan2((-yp - cyp) / ry, (-xp - cxp) / rx)
    delta = a2 - a1
    if sweep and delta < 0:
        delta += 2 * math.pi
    elif not sweep and delta > 0:
        delta -= 2 * math.pi
    pieces = max(1, math.ceil(abs(delta) / (math.pi / 2) - 1e-9))
    step, out = delta / pieces, []
    t = 4 / 3 * math.tan(step / 4)

    def place(ex: float, ey: float) -> tuple[float, float]:
        return cx + c * rx * ex - s * ry * ey, cy + s * rx * ex + c * ry * ey
    for i in range(pieces):
        a, b = a1 + i * step, a1 + (i + 1) * step
        p1 = place(math.cos(a) - t * math.sin(a), math.sin(a) + t * math.cos(a))
        p2 = place(math.cos(b) + t * math.sin(b), math.sin(b) - t * math.cos(b))
        out.append((*p1, *p2, *place(math.cos(b), math.sin(b))))
    return out


def _draw_path(path, data: str) -> None:
    tokens = [(a, float(b) if b else 0.0) for a, b in _PATH.findall(re.sub(r"(?<=[aA])([^a-zA-Z]*)", lambda m: _flags(m.group(1)), data))]
    i, x, y, sx, sy, last, cx, cy = 0, 0.0, 0.0, 0.0, 0.0, "", 0.0, 0.0
    need = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}
    command, started = "", False
    while i < len(tokens):
        if tokens[i][0]:
            command = tokens[i][0]
            i += 1
        elif not command:
            raise ArtError("a line in the drawing is broken.")
        up, rel = command.upper(), command.islower()
        if up == "Z":
            if started:
                path.close()
            x, y, last = sx, sy, "Z"
            command = ""
            continue
        n = [t[1] for t in tokens[i:i + need[up]] if not t[0]]
        if len(n) < need[up]:
            raise ArtError("a line in the drawing stops halfway.")
        i += need[up]
        ox, oy = (x, y) if rel else (0.0, 0.0)
        if up == "M":
            x, y = ox + n[0], oy + n[1]
            path.moveTo(x, y)
            sx, sy, started = x, y, True
            command = "l" if rel else "L"
        elif not started:
            raise ArtError("a line in the drawing has no start.")
        elif up in "LHV":
            x = ox + n[0] if up in "LH" else x
            y = oy + n[-1] if up in "LV" else y
            path.lineTo(x, y)
        elif up in "CS":
            if up == "S":
                n = [(2 * x - cx if last in "CS" and last else x) - ox, (2 * y - cy if last in "CS" and last else y) - oy, *n]
            path.curveTo(ox + n[0], oy + n[1], ox + n[2], oy + n[3], ox + n[4], oy + n[5])
            cx, cy, x, y = ox + n[2], oy + n[3], ox + n[4], oy + n[5]
        elif up in "QT":
            if up == "T":
                n = [(2 * x - cx if last in "QT" and last else x) - ox, (2 * y - cy if last in "QT" and last else y) - oy, *n]
            qx, qy, ex, ey = ox + n[0], oy + n[1], ox + n[2], oy + n[3]
            path.curveTo(x + 2 / 3 * (qx - x), y + 2 / 3 * (qy - y), ex + 2 / 3 * (qx - ex), ey + 2 / 3 * (qy - ey), ex, ey)
            cx, cy, x, y = qx, qy, ex, ey
        elif up == "A":
            ex, ey = ox + n[5], oy + n[6]
            for piece in _arc(x, y, n[0], n[1], n[2], n[3] != 0, n[4] != 0, ex, ey):
                path.curveTo(*piece)
            x, y = ex, ey
        last = up


def _flags(args: str) -> str:
    """Arc flags may be written without spaces ('a5 5 0 0110 0'); put the spaces in."""
    out, rest = [], args
    pattern = re.compile(r"\s*,?\s*(" + _NUM.pattern + r")\s*,?\s*(" + _NUM.pattern + r")\s*,?\s*(" + _NUM.pattern + r")\s*,?\s*([01])\s*,?\s*"
                         r"([01])\s*,?\s*(" + _NUM.pattern + r")\s*,?\s*(" + _NUM.pattern + ")")
    while m := pattern.match(rest):
        out.append(" ".join(m.groups()))
        rest = rest[m.end():]
    return " " + " ".join(out) + " " + rest if out else args


def _shape(canvas: Canvas, node, paint: _Paint) -> None:
    name = _tag(node)
    path = canvas.beginPath()
    fill = paint.fill is not None
    if name == "path":
        _draw_path(path, node.get("d") or "")
    elif name == "circle":
        r = _number(node, "r")
        if r <= 0:
            return
        path.circle(_number(node, "cx"), _number(node, "cy"), r)
    elif name == "ellipse":
        rx, ry = _number(node, "rx"), _number(node, "ry")
        if rx <= 0 or ry <= 0:
            return
        path.ellipse(_number(node, "cx") - rx, _number(node, "cy") - ry, 2 * rx, 2 * ry)
    elif name == "rect":
        w, h = _number(node, "width"), _number(node, "height")
        if w <= 0 or h <= 0:
            if "%" in (node.get("width") or ""):
                raise ArtError("a shape is sized in percent; ask for plain numbers.")
            return
        r = min(_number(node, "rx", _number(node, "ry")), w / 2, h / 2)
        (path.roundRect(_number(node, "x"), _number(node, "y"), w, h, r) if r > 0 else path.rect(_number(node, "x"), _number(node, "y"), w, h))
    elif name == "line":
        path.moveTo(_number(node, "x1"), _number(node, "y1"))
        path.lineTo(_number(node, "x2"), _number(node, "y2"))
        fill = False
    else:
        n = _numbers(node.get("points"))
        if len(n) < 4:
            return
        path.moveTo(n[0], n[1])
        for a, b in zip(n[2::2], n[3::2]):
            path.lineTo(a, b)
        if name == "polygon":
            path.close()
    stroke = paint.stroke is not None and paint.width > 0
    if not fill and not stroke:
        return
    if fill:
        canvas.setFillColor(colors.HexColor(paint.fill), alpha=paint.opacity * paint.fill_opacity)
    if stroke:
        canvas.setStrokeColor(colors.HexColor(paint.stroke), alpha=paint.opacity * paint.stroke_opacity)
        canvas.setLineWidth(paint.width)
        canvas.setLineCap(paint.cap)
        canvas.setLineJoin(paint.join)
    canvas.drawPath(path, stroke=int(stroke), fill=int(fill), fillMode=0 if paint.even else 1)


def _pdf(drawing: Drawing) -> bytes:
    root = _root(drawing.source)
    box = _numbers(root.get("viewBox") or root.get("viewbox"))
    if len(box) != 4:
        box = [0, 0, drawing.width, drawing.height]
    gradients = _gradients(root)
    ids = {n.get("id"): n for n in root.iter() if n.get("id")}
    out = io.BytesIO()
    page = 500.0, 500.0 * box[3] / box[2]
    canvas = Canvas(out, pagesize=page, invariant=1, pageCompression=1)
    canvas.saveState()
    clip = canvas.beginPath()
    clip.rect(0, 0, *page)
    canvas.clipPath(clip, stroke=0, fill=0)
    k = page[0] / box[2]
    canvas.transform(k, 0, 0, -k, -box[0] * k, page[1] + box[1] * k)
    drawn = [0]

    def walk(node, paint: _Paint, depth: int) -> None:
        name = _tag(node)
        if depth > MAX_DEPTH or name in _IGNORED or name in ("defs", "lineargradient", "radialgradient") or (name == "symbol" and depth == 0):
            return
        if _style(node).get("display", node.get("display")) == "none":
            return
        paint = _paint(node, paint, gradients)
        canvas.saveState()
        _transform(canvas, node.get("transform"))
        if name in _SHAPES:
            drawn[0] += 1
            if drawn[0] > MAX_SHAPES * 2:
                raise ArtError("the drawing has too many shapes.")
            _shape(canvas, node, paint)
        elif name == "use":
            target = ids.get(node.get("href", "").lstrip("#"))
            if target is not None and target is not node:
                canvas.translate(_number(node, "x"), _number(node, "y"))
                if _tag(target) == "symbol":
                    inner = _paint(target, paint, gradients)
                    for child in target:
                        walk(child, inner, depth + 1)
                else:
                    walk(target, paint, depth + 1)
        elif name in ("g", "svg"):
            for child in node:
                walk(child, paint, depth + 1)
        canvas.restoreState()

    for child in root:
        walk(child, _paint(root, _Paint(), gradients), 1)
    if drawn[0] < MIN_SHAPES:
        raise ArtError("hardly anything of the drawing can be printed.")
    canvas.restoreState()
    canvas.showPage()
    canvas.save()
    return out.getvalue()


def picture(source: str, width_px: int = 2640) -> bytes:
    """The drawing as a JPEG of this width."""
    from kdp_autopilot.production.page_images import picture_of

    image = picture_of(_pdf(check(source)), width_px)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=92, dpi=(300, 300))
    return out.getvalue()


def is_blank(data: bytes) -> bool:
    """One flat colour nearly everywhere: nothing was drawn."""
    image = Image.open(io.BytesIO(data)).convert("L").resize((60, 60))
    low, high = image.getextrema()
    return high - low < 12
