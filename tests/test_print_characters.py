"""v0.39.2: symbols that the book fonts lack print in a fallback font, and what no font has is named as soon as the files
are made. All text here is made up."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas

from kdp_autopilot.domain.enums import CheckStatus, PaperType
from kdp_autopilot.makers.kinds import COLORING
from kdp_autopilot.production import glyphs, layouts
from kdp_autopilot.production.fonts import LORA, register_reportlab
from kdp_autopilot.quality import page_check as pc
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import gate
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import why_books as wbs
from kdp_autopilot.verify import contents
from tests.gate_flow import Shelf
from tests.test_why_book import answer, env, picture, plan  # noqa: F401  (env is a fixture)

SYMBOLS = "Test data: SpO₂ 96%, CO₂ and H₂O, ✓ done, ★ tip, ☐ box, ■ square, ➜ next, ✏ write, ☀️ sun, ≤ 5, ± 2, café."
SHOWN = ["SpO₂", "CO₂", "H₂O", "✓", "★", "☐", "■", "➜", "✏", "☀"]
NAMES = [LORA.rl_name(x) for x in ("regular", "bold", "italic", "bold_italic", "display")]


def text_of(pdf: Path) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(pdf)).pages)


def boxes(pdf: Path) -> list[int]:
    return [n for n, page in enumerate(pc._read_pages(pdf), start=1) if page.boxes]


# --- the helper -------------------------------------------------------------------------------------------------------

def test_markup_sets_what_the_font_lacks_in_the_fallback_font():
    register_reportlab(LORA)
    out = glyphs.markup("<b>SpO₂</b> &amp; ✓ ok ☀\ufe0f 🐶 x ⇒ y ①", LORA.rl_name())
    assert '<b>SpO<font name="KDP-Fallback-Fira">₂</font></b>' in out  # the first fallback font that has it
    assert '&amp; <font name="KDP-Fallback-Symbols2">✓</font> ok <font name="KDP-Fallback-Symbols2">☀</font> 🐶' in out  # no selector
    assert 'x <font name="KDP-Fallback-Math">⇒</font> y <font name="KDP-Fallback-Symbols">①</font>' in out
    assert glyphs.markup("Plain words &amp; more", LORA.rl_name()) == "Plain words &amp; more"
    assert glyphs.markup("A box &#9744; here", LORA.rl_name()) == 'A box <font name="KDP-Fallback-Symbols2">☐</font> here'
    assert glyphs.markup(None, LORA.rl_name()) is None


def test_unprintable_names_only_what_no_font_has():
    register_reportlab(LORA)
    assert glyphs.unprintable("SpO₂ ✓ ★ ☐ ☀️ café ≤ ⇒ ① ♪ 🐶 🐶 👒", NAMES) == ["🐶", "👒"]
    assert glyphs.unprintable("Plain words, “quotes” and — dashes.", NAMES) == []


def test_text_drawn_on_a_page_is_set_in_a_font_that_has_it(tmp_path):
    register_reportlab(LORA)
    out = io.BytesIO()
    c = Canvas(out)
    c.setFont(LORA.rl_name(), 12)
    glyphs.draw(c, 300, 700, "CO₂ ✓ and ★", "center")
    assert (c._fontname, c._fontsize) == (LORA.rl_name(), 12)  # the canvas is left as it was
    glyphs.draw(c, 72, 650, "Only plain words here")
    c.showPage()
    c.save()
    pdf = tmp_path / "drawn.pdf"
    pdf.write_bytes(out.getvalue())
    assert boxes(pdf) == [] and "CO₂ ✓ and ★" in text_of(pdf)
    assert glyphs.width("CO₂", LORA.rl_name(), 12) > glyphs.width("CO", LORA.rl_name(), 12)


def test_a_sentence_missing_for_want_of_a_letter_names_the_characters():
    part = contents.Part("One", "We measured SpO₂ twice.", ("We measured SpO₂ twice.",), (), 0, False)
    exp = contents.Expected("T", "", "A", (), "en", (part,), layouts.get(None))
    problems, _ = contents.content_problems("pdf", "The print PDF", exp, ["We measured SpO twice."])
    assert problems and "₂ (U+2082)" in problems[0].fix and "Replace them" in problems[0].fix
    problems, _ = contents.content_problems("pdf", "The print PDF", exp, ["We measured SpO₂ once."])
    assert problems and problems[0].fix.startswith("Make the files again")  # every character is there: the old advice


def test_every_fallback_font_is_free_to_embed_and_comes_with_its_license():
    for _, path in glyphs.FALLBACKS:
        assert path.is_file()
        assert "SIL Open Font License" in (path.parent / f"{path.stem.split('-')[0]}-OFL.txt").read_text(encoding="utf-8")


# --- a written book, made the way the app makes it ----------------------------------------------------------------------

@pytest.fixture(scope="module")
def shelf(tmp_path_factory):
    return Shelf(tmp_path_factory.mktemp("glyphs"), ("herbs",))


def remade(w, extra: str, *, title: str | None = None):
    """The owner adds a paragraph (and renames a chapter), approves and makes the files again."""
    w.change(3, "\n\n", f"\n\n{extra}\n\n")
    if title:  # the chapter's name, as the pages read it: its heading, and its name on record
        with w.scope() as s:
            chapter = bf.get_project(s, w.pid).manuscript.chapters[3]
            old, chapter.title = chapter.title, title
        if f"# {old}" in w.text(3):
            w.change(3, f"# {old}", f"# {title}")
    w.again("herbs")
    with w.scope() as s:
        project = bf.get_project(s, w.pid)
        build = prod.latest_build(s, gate.look(s, w.pid, w.root).made.approved.id)
        pdf = w.root / next(a for k, a in prod.build_files(build).items() if k.value == "INTERIOR_PDF").rel_path
        return {c["key"]: c for c in prod.build_checks(build)}, pdf, project.id


def test_symbols_print_in_the_pages_the_contents_and_the_running_heads(shelf):
    with shelf.copy("herbs") as w:
        checks, pdf, _ = remade(w, SYMBOLS, title="Water by weight and CO₂ ✓")
        assert all(c["status"] == CheckStatus.PASS.value for c in checks.values()), [(c["key"], c["detail"], c.get("evidence")) for c in checks.values() if c["status"] != "PASS"]
        assert boxes(pdf) == []
        text = text_of(pdf)
        assert all(s in text for s in SHOWN), [s for s in SHOWN if s not in text]
        assert "\ufe0f" not in text
        assert text.count("Water by weight and CO₂ ✓") >= 3  # in the contents, at the chapter and in its running heads
        held = {i.problem.check for i in w.check().issues if i.status in ("OPEN", "CORRECTED")}
        assert not held & {"pdf_text_missing", "pdf_page_check", "file_font_embedding"}, held


def test_what_no_font_has_is_named_as_soon_as_the_files_are_made(shelf):
    with shelf.copy("herbs") as w:
        checks, pdf, _ = remade(w, SYMBOLS + " And a dog: 🐶.")
        fonts = checks["font_embedding"]
        assert fonts["status"] == CheckStatus.FAIL.value and "🐶 (U+1F436)" in fonts["detail"] and "page" in fonts["detail"]
        assert "₂" not in fonts["detail"]
        issues = {i.problem.check: i.problem for i in w.check().issues if i.status in ("OPEN", "CORRECTED")}
        assert "Manuscript Editor" in issues["file_font_embedding"].fix
        assert "🐶" in issues["pdf_page_check"].title and "₂" not in issues["pdf_page_check"].title  # only what really prints as a box


# --- made books -----------------------------------------------------------------------------------------------------

def test_a_why_book_prints_co2_and_a_tick(env):  # noqa: F811 - env is a fixture
    with session_scope(env) as s:
        book = wbs.create_from_plan(s, answer(plan(4, question="Why do plants need CO₂ ✓")), author="Ama Mensah",
                                    subject="plants", paper=PaperType.PREMIUM_COLOR_WHITE)
        root = env.settings.resolved_data_dir
        for i in range(len(wbs.pages(book))):
            wbs.set_picture(s, book, i, f"p{i}.png", picture(i), root)
            wbs.set_checked(s, book, i, True)
        assert cs.build_files(s, book, root).passed
        pdf = root / cs.last_build(book)["files"]["interior"]["rel_path"]
    assert boxes(pdf) == [] and "CO₂" in text_of(pdf) and "✓" in text_of(pdf)


def test_a_coloring_book_title_with_a_star_prints(env):  # noqa: F811 - env is a fixture
    with session_scope(env) as s:
        book = cs.create_book(s, title="Stars ★ and Hearts ♥", author="Ama Mensah", designs=2, kind=COLORING)
        cs.build_files(s, book, env.settings.resolved_data_dir)
        pdf = env.settings.resolved_data_dir / cs.last_build(book)["files"]["interior"]["rel_path"]
    assert boxes(pdf) == [] and "★" in text_of(pdf) and "♥" in text_of(pdf)


@pytest.mark.parametrize("renderer", ["puzzle and activity pages", "tracing pages", "designed journal pages"])
def test_the_pages_of_made_books_print_a_symbol(tmp_path, renderer):
    from kdp_autopilot.makers import drawing
    from kdp_autopilot.makers.designed import sheet
    from kdp_autopilot.makers.tracing import ink

    register_reportlab(LORA)
    out = io.BytesIO()
    c = Canvas(out, pagesize=(400, 400))
    words = "Test data: CO₂ ✓ ★ tip"
    if renderer == "puzzle and activity pages":
        drawing.draw_pdf(c, [drawing.Text(50, 200, words, 14, align="center")], 400, LORA)
    elif renderer == "tracing pages":
        ink.draw_pdf(c, [ink.Word(50, 200, words, 14)], 400, LORA)
    else:
        sheet.draw_pdf(c, [sheet.Words(50, 200, words, 14, spacing=0.5)], 0, 0, 400)
    c.showPage()
    c.save()
    pdf = tmp_path / "page.pdf"
    pdf.write_bytes(out.getvalue())
    assert boxes(pdf) == []
    assert "CO₂" in text_of(pdf).replace(" ", "") or "CO₂" in text_of(pdf)


def session_scope(ctx):
    from kdp_autopilot.db.session import session_scope as scope

    return scope(ctx.session_factory)

