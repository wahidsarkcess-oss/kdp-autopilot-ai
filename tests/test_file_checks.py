"""The checks that open the finished files and the puzzle pages, on real files with one thing broken in each."""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers import puzzle_book as pb
from kdp_autopilot.makers import puzzles as pz
from kdp_autopilot.makers.layout import BookText
from kdp_autopilot.production import layouts
from kdp_autopilot.production.book import BookChapter, BookContent, copyright_lines
from kdp_autopilot.production.docx_writer import render_docx
from kdp_autopilot.production.epub_writer import render_epub
from kdp_autopilot.production.fonts import get_family
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC
from kdp_autopilot.production.pages import render_pages
from kdp_autopilot.production.pdf_interior import render_interior
from kdp_autopilot.verify import contents, docx_file, epub_file, pdf_file, puzzle_file

FIGURE = "```figure\ntype: steps\ntitle: From seed to pot\ncaption: Three moves\n- Sow\n- Wait\n- Move\n```"
PARA = "The {n} bed gets its water in the morning, before the sun is high, and it keeps that water until the evening comes. "


def text(n: int) -> str:
    body = "\n\n".join(PARA.format(n=f"{w} {n}") * 6 for w in ("first", "second", "third", "fourth"))
    return f"{body}\n\n## A closer look {n}\n\n{body}\n\n{FIGURE if n == 2 else ''}"


def content(count: int = 8) -> BookContent:
    chapters = tuple(BookChapter(n, f"Garden part number {n}", text(n)) for n in range(1, count + 1))
    return BookContent("Quiet Beds", "Water and time", "A. Tester", chapters, copyright_lines("A. Tester", 2026), "urn:uuid:1")


SETTINGS = dict(trim=DEFAULT_SPEC.trim("6x9"), paper=PaperType.BW_WHITE, bleed=False, font_size=11, line_spacing=1.4, inside_min=0.5, outside=0.5, top=0.6, bottom=0.6,
                pad_to_minimum=True)


def make(path: Path, book: BookContent, key: str = "nonfiction"):
    family = get_family("lora" if key != "classic" else "vera")
    return (render_interior(path, book, DEFAULT_SPEC, family=family, **SETTINGS) if key == "classic" else
            render_pages(path, book, DEFAULT_SPEC, layouts.get(key), family=family, **SETTINGS))


def read(path: Path, made, book: BookContent, key: str = "nonfiction"):
    m = made.geometry.margins
    return pdf_file.check(path, contents.expected(book, layouts.get(key)), chapter_pages=made.chapter_pages, numbered=made.numbered_pages, padded=made.padded_pages,
                          spec=DEFAULT_SPEC, trim=SETTINGS["trim"], margins={"inside": m.inside, "outside": m.outside, "top": m.top, "bottom": m.bottom})


def found(report) -> set[str]:
    return {p.check for p in report.problems}


# --- PDF -------------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("key", ["classic", "nonfiction", "novel", "textbook", "reference", "workbook"])
def test_a_good_pdf_passes_in_every_design(tmp_path, key):
    book = content()
    made = make(tmp_path / "a.pdf", book, key)
    report = read(tmp_path / "a.pdf", made, book, key)
    assert report.ok, [(p.title, p.page, p.quote) for p in report.problems]
    lines = {x.label: x.status for x in report.lines}
    assert lines["It holds the approved text"] == contents.PASS and lines["Contents and page numbers"] == contents.PASS


def test_a_pdf_of_another_text_is_found(tmp_path):
    book = content()
    made = make(tmp_path / "a.pdf", book)
    chapter = book.chapters[3]
    newer = replace(book, chapters=(*book.chapters[:3], replace(chapter, markdown=chapter.markdown + "\n\nOne sentence was added afterwards."), *book.chapters[4:]))
    report = read(tmp_path / "a.pdf", made, newer)
    lost = next(p for p in report.problems if p.check == "pdf_text_missing")
    assert lost.chapter == chapter.title and lost.quote == "One sentence was added afterwards." and not report.ok
    older = replace(book, chapters=(replace(book.chapters[0], markdown=PARA.format(n="first 1") * 6), *book.chapters[1:]))
    assert "pdf_text_missing" not in found(read(tmp_path / "a.pdf", made, older))


def test_the_contents_must_name_the_right_pages(tmp_path):
    book = content()
    made = make(tmp_path / "a.pdf", book)
    wrong = replace(made, chapter_pages=[(t, p + (1 if i == 4 else 0)) for i, (t, p) in enumerate(made.chapter_pages)])
    report = read(tmp_path / "a.pdf", wrong, book)
    assert "pdf_contents_wrong" in found(report)


def test_words_over_words_and_empty_pages(tmp_path):
    from pypdf import PdfReader, PdfWriter
    book = content()
    made = make(tmp_path / "a.pdf", book)
    reader, writer = PdfReader(str(tmp_path / "a.pdf")), PdfWriter()
    for i, page in enumerate(reader.pages):
        writer.add_page(page)
        if i == 9:
            writer.pages[-1].merge_page(reader.pages[12])  # two pages printed on one sheet
        if i == 14:
            for _ in range(5):
                writer.add_blank_page(432, 648)
    with (tmp_path / "b.pdf").open("wb") as handle:
        writer.write(handle)
    report = read(tmp_path / "b.pdf", made, book)
    assert {"pdf_overprint", "pdf_blank_many"} <= found(report) and not report.ok
    assert next(p for p in report.problems if p.check == "pdf_overprint").page == 10


@pytest.mark.parametrize("key", ["classic", "nonfiction"])
def test_a_short_book_gets_lined_notes_pages_and_keeps_its_last_page_number(tmp_path, key):
    book = content(2)
    made = make(tmp_path / "a.pdf", book, key)
    assert made.page_count == 24 and made.padded_pages > 10 and "lined Notes" in " ".join(made.notes)
    report = read(tmp_path / "a.pdf", made, book, key)
    assert report.ok and "pdf_no_number" not in found(report)
    assert report.facts["blank"] == []
    longer = content(6)
    few = make(tmp_path / "b.pdf", longer, key)
    if few.padded_pages:  # up to ten empty pages are allowed at the end, and stay as they were
        assert few.padded_pages <= 10 and read(tmp_path / "b.pdf", few, longer, key).ok


def test_a_picture_book_with_a_picture_twice_or_on_the_wrong_side(tmp_path):
    from PIL import Image

    def picture(color) -> bytes:
        out = io.BytesIO()
        image = Image.new("RGB", (900, 900), color)
        image.paste((250, 240, 200), (300, 300, 600, 600))  # a moon: a plain patch is no picture
        image.save(out, "PNG")
        return out.getvalue()
    pages = tuple(BookChapter(n, f"Page {n}", f"Otter number {n} looks for the {w} moon.") for n, w in enumerate("old new red blue small round pale high low wide".split(), 1))
    book = BookContent("Otter", None, "A. Tester", pages, copyright_lines("A. Tester", 2026), "x", pictures={n: picture((20 * n, 90, 120)) for n in range(1, 11)})
    settings = {**SETTINGS, "trim": DEFAULT_SPEC.trim("8.5x8.5"), "paper": PaperType.PREMIUM_COLOR_WHITE, "font_size": 22}
    layout = layouts.get("childrens")

    def run(b, path):
        made = render_pages(path, b, DEFAULT_SPEC, layout, family=get_family("fira"), **settings)
        m = made.geometry.margins
        return pdf_file.check(path, contents.expected(book, layout), chapter_pages=made.chapter_pages, numbered=made.numbered_pages, padded=made.padded_pages, spec=DEFAULT_SPEC,
                              trim=settings["trim"], margins={"inside": m.inside, "outside": m.outside, "top": m.top, "bottom": m.bottom})
    good = run(book, tmp_path / "a.pdf")
    assert good.ok and any("10 of 10 pictures" in x.detail for x in good.lines), [p.title for p in good.problems]
    twice = replace(book, pictures={**book.pictures, 5: book.pictures[2]})
    assert "pdf_picture_twice" in found(run(twice, tmp_path / "b.pdf"))
    plain = io.BytesIO()
    Image.new("RGB", (900, 900), (10, 20, 30)).save(plain, "PNG")
    assert "pdf_picture_blank" in found(run(replace(book, pictures={**book.pictures, 4: plain.getvalue()}), tmp_path / "d.pdf"))
    fewer = replace(book, pictures={k: v for k, v in book.pictures.items() if k != 7})
    assert "pdf_picture_missing" in found(run(fewer, tmp_path / "c.pdf"))


# --- EPUB ---------------------------------------------------------------------------------------------------------------------------

def epub(tmp_path: Path, book: BookContent) -> Path:
    from PIL import Image
    cover = io.BytesIO()
    Image.new("RGB", (1600, 2560), "navy").save(cover, "JPEG")
    render_epub(tmp_path / "a.epub", book, cover_jpg=cover.getvalue(), layout=layouts.get("nonfiction"), family=get_family("lora"))
    return tmp_path / "a.epub"


def change(path: Path, name: str, edit) -> Path:
    """A copy of the EPUB with one inner file changed (``edit`` returns None to leave it out)."""
    out = path.with_name(f"changed-{abs(hash((name, id(edit))))}.epub")
    with zipfile.ZipFile(path) as a, zipfile.ZipFile(out, "w") as b:
        for info in a.infolist():
            data = a.read(info.filename)
            if re.search(name, info.filename):
                data = edit(data)
            if data is not None:
                b.writestr(info, data)
    return out


def test_a_good_epub_passes_and_every_break_is_found(tmp_path):
    book = content()
    path = epub(tmp_path, book)
    exp = contents.expected(book, layouts.get("nonfiction"))
    good = epub_file.check(path, exp)
    assert good.ok and epub_file.NOT_RUN in good.limits, [p.title for p in good.problems]
    cases = {
        "epub_text_missing": (r"chapter-004", lambda d: d.replace(b"before the sun is high", b"at noon")),
        "epub_link_broken": (r"chapter-002", lambda d: d.replace(b"images/figure-", b"images/other-")),
        "epub_picture_broken": (r"figure-002-1\.png", lambda d: b"not a picture"),
        "epub_metadata": (r"content\.opf", lambda d: d.replace(b"Quiet Beds", b"Loud Beds")),
        "epub_nav_missing": (r"nav\.xhtml", lambda d: re.sub(rb'<li>\s*<a href="chapter-003\.xhtml">.*?</li>', b"", d, flags=re.S)),
        "epub_structure": (r"mimetype", lambda d: b"text/plain"),
    }
    for check, (name, edit) in cases.items():
        report = epub_file.check(change(path, name, edit), exp)
        assert check in found(report) and not report.ok, (check, found(report))
    (tmp_path / "x.epub").write_bytes(b"nothing")
    assert found(epub_file.check(tmp_path / "x.epub", exp)) == {"epub_unreadable"}


# --- Word ----------------------------------------------------------------------------------------------------------------------------

def test_a_good_word_file_passes_and_every_break_is_found(tmp_path):
    from docx import Document
    from docx.shared import Inches
    book = content()
    exp = contents.expected(book, layouts.get("nonfiction"))
    trim = SETTINGS["trim"]
    from kdp_autopilot.production.kdp_specs import Margins
    margins = {"inside": 0.5, "outside": 0.5, "top": 0.6, "bottom": 0.6}
    path = tmp_path / "a.docx"
    render_docx(path, book, trim=trim, margins=Margins(0.5, 0.5, 0.6, 0.6), family=get_family("lora"), layout=layouts.get("nonfiction"))
    good = docx_file.check(path, exp, trim=trim, margins=margins)
    assert good.ok and good.limits == (docx_file.LIMIT,), [p.title for p in good.problems]

    def broken(edit) -> set[str]:
        document = Document(str(path))
        edit(document)
        document.save(str(tmp_path / "b.docx"))
        return found(docx_file.check(tmp_path / "b.docx", exp, trim=trim, margins=margins))

    def drop_heading(d):
        next(p for p in d.paragraphs if p.style.name == "Heading 1" and "number 3" in p.text).style = d.styles["Normal"]

    def drop_words(d):
        for p in [p for p in d.paragraphs if "second 5" in p.text]:
            p.runs[0].text = "Something else stands here."
    assert "docx_headings" in broken(drop_heading)
    assert "docx_text_missing" in broken(drop_words)
    assert "docx_size" in broken(lambda d: setattr(d.sections[0], "page_width", Inches(8.5)))
    assert "docx_margins" in broken(lambda d: setattr(d.sections[0], "left_margin", Inches(0.1)))
    assert "docx_picture_missing" in broken(lambda d: [r._r.clear() for p in d.paragraphs for r in p.runs if r._r.xpath(".//w:drawing")])


# --- puzzles ----------------------------------------------------------------------------------------------------------------------------

KINDS = ("word_search", "sudoku", "maze", "sudoku", "maze", "word_search")


def puzzles(tmp_path: Path, *, large: bool = False, trim: str = "8.5x11") -> Path:
    book = pb.PuzzleContent(BookText("Quiet Puzzles", None, "A. Tester", "A. Tester", 2026), "medium", tuple(pb.PuzzlePage(k, i + 5) for i, k in enumerate(KINDS)), (), large)
    pb.render_interior(tmp_path / "p.pdf", book, DEFAULT_SPEC, trim=DEFAULT_SPEC.trim(trim), paper=PaperType.BW_WHITE, family=get_family("vera"))
    return tmp_path / "p.pdf"


@pytest.mark.parametrize("large,trim", [(False, "8.5x11"), (True, "8.5x11"), (False, "6x9"), (True, "5x8")])
def test_every_printed_puzzle_is_solved_again(tmp_path, large, trim):
    report = puzzle_file.check(puzzles(tmp_path, large=large, trim=trim), KINDS)
    assert report.ok and report.facts["right"] == 6 and report.facts["words"] > 10, [p.items for p in report.problems]


def test_wrong_answers_are_found_in_the_printed_book(tmp_path, monkeypatch):
    """The book prints right puzzles and wrong answers: as it was with mazes before v0.30."""
    real_ws, real_sd, real_mz, calls = pz.word_search, pz.sudoku, pz.maze, {"ws": 0, "sd": 0, "mz": 0}

    def later(name, real, other):
        def made(seed, *rest):
            calls[name] += 1
            return other(real(seed, *rest), seed, rest) if calls[name] > sum(k == {"ws": "word_search", "sd": "sudoku", "mz": "maze"}[name] for k in KINDS) else real(seed, *rest)
        return made

    def lose_a_word(ws, *_):
        return replace(ws, placements=ws.placements[:-1])

    def swap(sd, *_):
        i = next(i for i in range(81) if not sd.puzzle[i])
        return replace(sd, solution=tuple(v % 9 + 1 if k == i else v for k, v in enumerate(sd.solution)))
    monkeypatch.setattr(pz, "word_search", later("ws", real_ws, lose_a_word))
    monkeypatch.setattr(pz, "sudoku", later("sd", real_sd, swap))
    monkeypatch.setattr(pz, "maze", later("mz", real_mz, lambda m, seed, rest: real_mz(seed + 100, *rest)))
    pb.pz = pz
    made = pb.PuzzleContent(BookText("Quiet Puzzles", None, "A. Tester", "A. Tester", 2026), "medium", tuple(pb.PuzzlePage(k, i + 5) for i, k in enumerate(KINDS)), (), False)
    monkeypatch.setattr(pb, "title_decoration", lambda *a, **k: lambda w, h: [])
    pb.render_interior(tmp_path / "p.pdf", made, DEFAULT_SPEC, trim=DEFAULT_SPEC.trim("8.5x11"), paper=PaperType.BW_WHITE, family=get_family("vera"))
    monkeypatch.undo()
    report = puzzle_file.check(tmp_path / "p.pdf", KINDS)
    said = " ".join(x for p in report.problems for x in p.items)
    assert not report.ok and "does not mark exactly the words" in said and "breaks the rules of a sudoku" in said and "shows another maze" in said
    assert report.facts["right"] == 0


def test_counts_read_like_words():
    from kdp_autopilot.verify.model import grammar
    for was, becomes in {"1 page(s) hold only a line": "1 page holds only a line", "6 statement(s) that nobody has looked up": "6 statements that nobody has looked up",
                         "1 answer(s) with figures wait for somebody": "1 answer with figures waits for somebody", "1 sentence(s) of the approved text are not in it": "1 sentence of the approved text is not in it",
                         "12 small heading(s) stand alone": "12 small headings stand alone", "See f(s) and x": "See f(s) and x"}.items():
        assert grammar(was) == becomes
