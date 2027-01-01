"""Every character of a print file in a font that has it.

The fonts of the books (Lora, DM Serif Display and the other letterings) have no letter for many symbols that
Claude and authors write: subscript digits (SpO₂, CO₂, H₂O), ✓, ★, ☐, ■, arrows, ✏, ☀. ReportLab then prints the
font's empty box, so the printed page said "SpO▯". Here every run of characters that a font lacks is set in the
first of these fonts that has them:

* Fira Sans, the app's own text font (subscript and superscript digits, simple arrows, the letters of Twi and Ewe);
* Noto Sans Symbols 2 (ticks, crosses, stars, boxes, shapes, pencil, sun, hearts);
* Noto Sans Math (mathematical signs, double arrows, music notes);
* Noto Sans Symbols (circled numbers, smiling faces).

All of them come with the app in ``assets/fonts`` under the SIL Open Font License, which allows embedding them in a book.
Invisible marks that no reader sees are left out where the font lacks them: the variation selector after a symbol,
zero-width joiners and spaces, a soft hyphen. What none of these fonts has, most emoji, stays as it is:
``unprintable`` names those characters, and the file check "Font embedding" asks for other words.

Two ways in: ``Para`` (a ReportLab paragraph) for flowing text, and ``draw`` for text drawn straight on a page
(running heads, figures, the pages of made books).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from reportlab.platypus import Paragraph

from kdp_autopilot.production.fonts import FIRA, FONT_DIR

FALLBACKS: tuple[tuple[str, Path], ...] = (
    ("KDP-Fallback-Fira", FIRA.regular),
    ("KDP-Fallback-Symbols2", FONT_DIR / "NotoSansSymbols2-Regular.ttf"),
    ("KDP-Fallback-Math", FONT_DIR / "NotoSansMath-Regular.ttf"),
    ("KDP-Fallback-Symbols", FONT_DIR / "NotoSansSymbols-Regular.ttf"),
)
_INVISIBLE = re.compile(r"[\u00ad\u200b-\u200f\u2060-\u2064\ufe00-\ufe0f\ufeff]")
_TAG = re.compile(r"(<[^>]*>)")
_FONT_NAME = re.compile(r"""<font\b[^>]*?\bname\s*=\s*["']([^"']+)["']""", re.I)
_ENTITY = re.compile(r"&#(x[0-9a-fA-F]+|[0-9]+);")
_covered: dict[str, frozenset[int]] = {}


def invisible(ch: str) -> bool:
    """A mark without ink that the print files leave out where the font lacks it (variation selector, zero-width joiner)."""
    return bool(_INVISIBLE.match(ch))


def register() -> None:
    """Register the fallback fonts with ReportLab (safe to call more than once)."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    registered = set(pdfmetrics.getRegisteredFontNames())
    for name, path in FALLBACKS:
        if name not in registered:
            pdfmetrics.registerFont(TTFont(name, str(path)))


@lru_cache(maxsize=None)
def _file_covers(path: str) -> frozenset[int]:
    from reportlab.pdfbase.ttfonts import TTFontFile

    return frozenset(TTFontFile(path).charToGlyph)


def fallback_for(ch: str) -> str | None:
    """The name of the first fallback font that has this character (None when none has it)."""
    code = ord(ch)
    return next((name for name, path in FALLBACKS if code in _file_covers(str(path))), None)


def covered(font_name: str) -> frozenset[int] | None:
    """The characters a registered TrueType font has. None for a font that does not say: nothing is changed for it."""
    if font_name in _covered:
        return _covered[font_name]
    from reportlab.pdfbase import pdfmetrics

    if font_name not in pdfmetrics.getRegisteredFontNames():
        return None
    glyphs = getattr(getattr(pdfmetrics.getFont(font_name), "face", None), "charToGlyph", None)
    if not glyphs:
        return None
    _covered[font_name] = frozenset(glyphs)
    return _covered[font_name]


def _faces(font_name: str) -> set[str]:
    """The font and the bold and italic faces that a paragraph set in it can switch to."""
    from reportlab.lib.fonts import tt2ps

    names = {font_name}
    for bold in (0, 1):
        for italic in (0, 1):
            try:
                names.add(tt2ps(font_name, bold, italic))
            except ValueError:
                continue
    return names


def _have(names: Iterable[str]) -> frozenset[int] | None:
    """The characters that every one of these fonts has (None when none of them says)."""
    sets = [s for s in (covered(n) for n in names) if s is not None]
    return frozenset.intersection(*sets) if sets else None


def _as_character(match: re.Match) -> str:
    """A numeric entity of a character outside ASCII, as the character (so that it is looked at like the others)."""
    raw = match.group(1)
    code = int(raw[1:], 16) if raw[0] in "xX" else int(raw)
    return chr(code) if 127 < code < 0x110000 else match.group(0)


def _font_of(ch: str, have: frozenset[int]) -> str | None:
    """'' for the font itself, a fallback font's name, or None for a mark to leave out."""
    if ord(ch) in have or ch.isspace():
        return ""
    if invisible(ch):
        return None
    return fallback_for(ch) or ""  # no font here has it: the file check names it


def markup(text: str | None, font_name: str | None) -> str | None:
    """ReportLab paragraph markup in which every character that the paragraph's fonts lack is set in a fallback font.
    Tags are left as they are; so is a character that no font here has."""
    if not text or not font_name or (text.isascii() and "&#" not in text):
        return text
    text = _ENTITY.sub(_as_character, text)
    names = _faces(font_name)
    for inner in _FONT_NAME.findall(text):
        names |= _faces(inner)
    have = _have(names)
    if have is None:
        return text
    register()
    out: list[str] = []
    for piece in _TAG.split(text):
        if piece.startswith("<") and piece.endswith(">"):
            out.append(piece)
            continue
        runs: list[tuple[str, str]] = []  # (font name, or "" for the paragraph's own font; text)
        for ch in piece:
            font = _font_of(ch, have)
            if font is None:
                continue
            if runs and runs[-1][0] == font:
                runs[-1] = (font, runs[-1][1] + ch)
            else:
                runs.append((font, ch))
        out += [f'<font name="{font}">{words}</font>' if font else words for font, words in runs]
    return "".join(out)


class Para(Paragraph):
    """A ReportLab paragraph whose characters are all printed (see ``markup``)."""

    def __init__(self, text, style=None, *args, **kwargs):
        super().__init__(markup(text, getattr(style, "fontName", None)) if isinstance(text, str) else text, style, *args, **kwargs)


def pieces(text: str, font_name: str) -> list[tuple[str, str]]:
    """(text, font) runs for drawing straight on a page: the font where it has the character, else a fallback font."""
    if not text or text.isascii():  # every font of the app has plain ASCII: the usual case costs nothing
        return [(text, font_name)] if text else []
    have = covered(font_name)
    if have is None:
        return [(text, font_name)]
    register()
    out: list[tuple[str, str]] = []
    for ch in text:
        font = _font_of(ch, have)
        if font is None:
            continue
        font = font or font_name
        if out and out[-1][1] == font:
            out[-1] = (out[-1][0] + ch, font)
        else:
            out.append((ch, font))
    return out


def width(text: str, font_name: str, size: float) -> float:
    """How wide ``draw`` sets this text."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    return sum(stringWidth(t, f, size) for t, f in pieces(text, font_name))


def draw(canvas, x: float, y: float, text: str, align: str = "left", *, char_space: float = 0.0) -> None:
    """Like drawString, drawCentredString or drawRightString in the canvas's current font, with a fallback font for the
    characters that font lacks."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    font, size = canvas._fontname, canvas._fontsize
    parts = pieces(text, font)
    extra = {"charSpace": char_space} if char_space else {}
    if all(f == font for _, f in parts):  # the usual case: exactly as before
        whole = "".join(t for t, _ in parts)
        {"center": canvas.drawCentredString, "right": canvas.drawRightString}.get(align, canvas.drawString)(x, y, whole, **extra)
        return
    total = sum(stringWidth(t, f, size) + char_space * len(t) for t, f in parts)
    at = x - total / 2 if align == "center" else x - total if align == "right" else x
    leading = getattr(canvas, "_leading", None)
    for t, f in parts:
        canvas.setFont(f, size, leading)
        canvas.drawString(at, y, t, **extra)
        at += stringWidth(t, f, size) + char_space * len(t)
    canvas.setFont(font, size, leading)


def unprintable(text: str, font_names: Iterable[str]) -> list[str]:
    """The characters of ``text`` that neither these fonts nor any fallback font has: they would print as empty boxes."""
    names: set[str] = set()
    for name in font_names:
        names |= _faces(name)
    have = _have(names) or frozenset()
    return list(dict.fromkeys(ch for ch in text if not ch.isspace() and not invisible(ch)
                              and ord(ch) not in have and fallback_for(ch) is None))
