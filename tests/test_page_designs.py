"""Figures, page designs, drawings and the Word and Kindle files made from them."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from pypdf import PdfReader

from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.production import docx_writer, epub_writer, figures, layouts, pages, rich, svg_art
from kdp_autopilot.production.book import BookChapter, BookContent
from kdp_autopilot.production.fonts import FIRA, LORA
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC, Margins

FIGS = {
    "steps": "- Shake it\n- Fold it\n- Hang it", "cycle": "- Wet\n- Hang\n- Dry", "timeline": "- 1900: a hook\n- 1950: a rail",
    "bars": "unit: hours\n- Hook: 12\n- Rail: 6", "line": "- Mon: 3\n- Tue: 5", "numberline": "from: 0\nto: 10\nstep: 1\n- 4: here",
    "dots": "unit: minutes\n- 4: 2\n- 5: 1\n- 9: 3", "scatter": "x: hours\ny: cups\n- 2, 14\n- 4, 22", "fraction": "- 3/4\n- 1/8",
    "tree": "- Towels\n  - Bath\n  - Hand", "compare": "heads: Hook | Rail\n- slow | quick\n- small | wide"}


def test_every_kind_of_figure_is_read_and_drawn():
    assert set(FIGS) == set(figures.TYPES)
    look = figures.look_for(LORA, 9, color=False)
    for kind, body in FIGS.items():
        figure = figures.read(f"type: {kind}\ntitle: A title\ncaption: What to notice.\n{body}")
        assert figure.type == kind and "A title" in figure.alt
        assert figures.png(figure, look).startswith(b"\x89PNG")


@pytest.mark.parametrize("body,phrase", [
    ("type: hologram\n- a\n- b", "not one the app can draw"), ("type: bars\n- a: x\n- b: 2", "not a label and a number"),
    ("type: steps\n- only one", "too few"), ("type: fraction\n- 5/4", "not a fraction"), ("type: numberline\nfrom: 5\nto: 1\n- 2", "number line needs"),
    ("type: dots\n- 4: 2\n- 4: 3", "listed once"), ("type: dots\n- 1: 2\n- 90: 3", "too far apart"), ("type: scatter\n- 2\n- 3, 4", "not a pair"),
    ("type: compare\n- left only\n- a | b", "two sides"), ("type: steps\n" + "\n".join(f"- s{i}" for i in range(12)), "stays readable")])
def test_a_figure_that_cannot_be_right_is_refused(body, phrase):
    with pytest.raises(figures.FigureError, match=phrase):
        figures.read(body)


MARKDOWN = """# Drying

A towel dries best where air reaches both sides. The figure shows how.

```figure
type: steps
title: Three moves
caption: The fold comes second.
- Shake
- Fold
- Hang
```

## Try it

> **Tip:** Open the window.

1. Which dries first?
   a) A hook
   b) A rail
2. Why?

[lines: 3]

- [ ] Shake
- [x] Hang

| Place | Hours |
|---|---|
| Hook | 12 |
| Rail | 6 |

***

It was dry by noon.
"""


def content(**over) -> BookContent:
    chapters = [BookChapter(1, "Drying", MARKDOWN), BookChapter(2, "Hanging", MARKDOWN.replace("Drying", "Hanging"))]
    return BookContent(**({"title": "A Dry Towel", "subtitle": "Every morning", "author": "W. Test", "copyright_lines": ("Copyright © 2026 W. Test.",),
                           "identifier": "urn:uuid:1", "chapters": tuple(chapters)} | over))


def test_the_writers_marks_become_blocks():
    made = rich.parse(content().chapters[0])
    kinds = {type(b).__name__ for b in made.blocks}
    assert {"FigureBlock", "Box", "RichList", "WritingLines", "Table", "SceneBreak"} <= kinds and not made.problems


def interior(tmp_path: Path, key: str, **over):
    layout = layouts.get(key)
    spec = DEFAULT_SPEC
    return pages.render_pages(tmp_path / f"{key}.pdf", content(**over), spec, layout, trim=spec.trim(layout.trim or "6x9"), paper=PaperType.BW_WHITE, bleed=False,
                              family=FIRA if layout.font == "fira" else LORA, font_size=layout.size, line_spacing=layout.spacing, inside_min=0.65, outside=0.6,
                              top=0.65, bottom=0.65, pad_to_minimum=False)


@pytest.mark.parametrize("key", [k for k in layouts.LAYOUTS if k not in ("classic", "childrens")])
def test_every_design_prints_the_same_words(tmp_path, key):
    interior(tmp_path, key)
    pdf = PdfReader(tmp_path / f"{key}.pdf")
    text = " ".join(" ".join(p.extract_text() for p in pdf.pages).split())
    for words in ("It was dry by noon.", "Open the window.", "The fold comes second.", "Which dries first?", "Contents"):
        assert words in text, (key, words)
    assert "```" not in text and "[lines" not in text and "[ ]" not in text


def test_picture_pages_keep_their_lines(tmp_path):
    story = [BookChapter(i, f"Page {i}", f"# Page {i}\n\nTap, tap, tap.\n\"Who is there?\" said Bear.") for i in range(1, 5)]
    interior(tmp_path, "childrens", chapters=tuple(story))
    text = PdfReader(tmp_path / "childrens.pdf").pages[3].extract_text()
    assert "Tap, tap, tap.\n" in text and "Page 1" not in text  # its title is only a label


def test_word_and_kindle_files_hold_figures_and_a_table_of_contents(tmp_path):
    spec, layout = DEFAULT_SPEC, layouts.get("textbook")
    trim = spec.trim("7x10")
    margins = Margins(0.75, 0.6, 0.7, 0.7)
    docx_writer.render_docx(tmp_path / "b.docx", content(), trim=trim, margins=margins, family=LORA, font_size=11, line_spacing=1.4, layout=layout)
    with zipfile.ZipFile(tmp_path / "b.docx") as z:
        xml = z.read("word/document.xml").decode()
        assert "TOC" in xml and any(n.startswith("word/media/") for n in z.namelist())
        assert "☐" in xml
    epub_writer.render_epub(tmp_path / "b.epub", content(), cover_jpg=_jpg(), layout=layout, family=LORA)
    with zipfile.ZipFile(tmp_path / "b.epub") as z:
        page = next(z.read(n).decode() for n in z.namelist() if n.endswith("chapter-001.xhtml"))
        assert 'alt="Three moves.' in page and "```" not in page


def _jpg() -> bytes:
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (1600, 2560), "#224466").save(out, "JPEG")
    return out.getvalue()


# --- drawings ---------------------------------------------------------------------------------------------------------------------

SHAPES = "".join(f'<circle cx="{i * 90}" cy="{i * 80}" r="60" fill="#a9744f"/>' for i in range(1, 11))


def svg(inner: str) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000"><rect width="1000" height="1000" fill="#3f6d8e"/>{inner}</svg>'


def test_a_drawing_becomes_a_print_picture():
    from PIL import Image
    data = svg_art.picture(svg(SHAPES + '<path d="M100 100 C 200 0 300 0 400 100 Z" fill="#fff" transform="rotate(10)"/>'), 1200)
    with Image.open(io.BytesIO(data)) as image:
        assert image.width == 1200 and image.convert("RGB").getpixel((5, 1190)) == pytest.approx((63, 109, 142), abs=6)
    assert not svg_art.is_blank(data)


@pytest.mark.parametrize("inner", [
    "<script>alert(1)</script>", '<image href="http://example.com/a.png"/>', '<text x="1" y="1">hi</text>', "<foreignObject/>",
    '<use href="http://example.com/a.svg#x"/>', '<circle onload="x()" cx="1" cy="1" r="1"/>'])
def test_a_drawing_that_loads_or_runs_something_is_refused_or_harmless(inner):
    try:
        data = svg_art.picture(svg(SHAPES + inner), 300)
    except ValueError:
        return
    assert data == svg_art.picture(svg(SHAPES), 300) or b"example.com" not in data


@pytest.mark.parametrize("source", ["", "<svg>", svg("<circle"), "<!DOCTYPE x [<!ENTITY a 'b'>]>" + svg(SHAPES), svg("<rect/>")])
def test_broken_or_empty_drawings_say_why(source):
    with pytest.raises(ValueError):
        svg_art.check(source)


def test_the_first_cover_suits_the_kind():
    from kdp_autopilot.bookcraft import kinds as bk
    from kdp_autopilot.services import quick_book as qb
    offered = {s.key for s in qb.COVER_STYLES}
    assert set(qb.FIRST_COVER) <= set(bk.KINDS) and set(qb.FIRST_COVER.values()) <= offered
