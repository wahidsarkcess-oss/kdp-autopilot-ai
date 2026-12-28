"""Phase 5 production engine: KDP calculations, file writers and the formatting checks.

Every book here is synthetic. The checks are run on the real files the writers
produce, and on deliberately broken files, to show that a bad file is caught.
"""

from __future__ import annotations

import io
import math
import shutil
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from docx import Document as DocxDocument
from PIL import Image
from pydantic import ValidationError
from pypdf import PdfReader
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas as rl_canvas

from kdp_autopilot.domain.enums import CheckStatus, CoverTemplate, PaperType
from kdp_autopilot.files import UploadError
from kdp_autopilot.production import kdp_specs as ks
from kdp_autopilot.production.book import BookChapter, BookContent, chapter_doc, copyright_lines
from kdp_autopilot.production.cover import (
    CoverDesign,
    contrast_ratio,
    design_warnings,
    front_cover_files,
    render_full_cover,
)
from kdp_autopilot.production.docx_writer import render_docx
from kdp_autopilot.production.epub_writer import render_epub
from kdp_autopilot.production.fonts import available_families, get_family
from kdp_autopilot.production.images import check_image_upload, effective_dpi
from kdp_autopilot.production.markdown import Heading, ListBlock, Paragraph, Table, parse, safe_link
from kdp_autopilot.production.pdf_interior import render_interior
from kdp_autopilot.production.report_pdf import render_report_pdf
from kdp_autopilot.production.validate import BuildFiles, analyse_pdf, check_epub, validate_build

SPEC = ks.DEFAULT_SPEC
TRIM = SPEC.trim("6x9")
PARA = "A plain sentence about keeping a small garden pond healthy through the seasons. " * 12

CHAPTER_MD = (
    "# {title}\n\nAn opening line with *italic* and **bold** words and a note.[^n]\n\n"
    + (PARA + "\n\n") * 4
    + "## A smaller heading\n\n- first point\n- second point\n\n1. step one\n2. step two\n\n"
    "> A quoted line.\n\n| Plant | Depth |\n|---|---|\n| Iris | 10 cm |\n\n[^n]: The note text.\n"
)


def book(chapters: int = 4) -> BookContent:
    chs = tuple(BookChapter(i, f"Chapter {i}", CHAPTER_MD.format(title=f"Chapter {i}")) for i in range(1, chapters + 1))
    return BookContent("A Synthetic Pond Book", "For testing only", "Ama Mensah", chs,
                       copyright_lines("Ama Mensah", 2026), "urn:uuid:00000000-0000-0000-0000-000000000001")


def family():
    return get_family("vera")


DESIGN = CoverDesign(title="A Synthetic Pond Book", subtitle="For testing only", author="Ama Mensah",
                     back_text="A short synthetic description for the back cover.")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """One full set of files, written once and shared by the tests that only read them."""
    out = tmp_path_factory.mktemp("build")
    content = book()
    interior = render_interior(out / "interior.pdf", content, SPEC, trim=TRIM, paper=PaperType.BW_WHITE,
                               bleed=False, family=family(), font_size=11, line_spacing=1.35, inside_min=0.5,
                               outside=0.5, top=0.6, bottom=0.6, pad_to_minimum=True)
    front = front_cover_files(DESIGN, family(), SPEC, TRIM.width_in, TRIM.height_in)
    (out / "front.png").write_bytes(front.png)
    (out / "kindle.jpg").write_bytes(front.kindle_jpg)
    geometry = ks.cover_geometry(SPEC, TRIM, interior.page_count, PaperType.BW_WHITE)
    cover = render_full_cover(out / "cover.pdf", DESIGN, family(), SPEC, geometry, None)
    epub = render_epub(out / "book.epub", content, cover_jpg=front.kindle_jpg)
    docx = render_docx(out / "book.docx", content, trim=TRIM, margins=interior.geometry.margins, family=family(),
                       font_size=11, line_spacing=1.35)
    files = BuildFiles(spec=SPEC, trim=TRIM, paper=PaperType.BW_WHITE, bleed=False,
                       margins=interior.geometry.margins, interior_pdf=out / "interior.pdf",
                       cover_pdf=out / "cover.pdf", epub=out / "book.epub", front_png=out / "front.png",
                       kindle_jpg=out / "kindle.jpg", recorded_pages=interior.page_count,
                       numbered_pages=tuple(interior.numbered_pages), chapter_pages=tuple(interior.chapter_pages),
                       expected_chapters=len(content.chapters))
    return {"dir": out, "interior": interior, "front": front, "cover": cover, "epub": epub, "docx": docx,
            "files": files, "geometry": geometry}


def statuses(checks) -> dict[str, CheckStatus]:
    return {c.key: c.status for c in checks}


def copy_files(built, tmp_path: Path) -> BuildFiles:
    """A private copy of the shared build, so a test can break files without touching the others."""
    for name in ("interior.pdf", "cover.pdf", "book.epub", "front.png", "kindle.jpg"):
        shutil.copy(built["dir"] / name, tmp_path / name)
    return replace(built["files"], interior_pdf=tmp_path / "interior.pdf", cover_pdf=tmp_path / "cover.pdf",
                   epub=tmp_path / "book.epub", front_png=tmp_path / "front.png", kindle_jpg=tmp_path / "kindle.jpg")


# ------------------------------------------------------------------------------------------ KDP spec profile

def test_gutter_follows_page_count_steps():
    assert ks.required_gutter(SPEC, 24) == 0.375
    assert ks.required_gutter(SPEC, 150) == 0.375
    assert ks.required_gutter(SPEC, 151) == 0.5
    assert ks.required_gutter(SPEC, 501) == 0.75
    assert ks.required_gutter(SPEC, 900) == 0.875  # above the last step the last value applies


def test_interior_size_spine_and_full_cover():
    assert ks.interior_page_size(SPEC, TRIM, False) == (6, 9)
    assert ks.interior_page_size(SPEC, TRIM, True) == pytest.approx((6.125, 9.25))
    assert ks.spine_width(SPEC, 200, PaperType.BW_WHITE) == pytest.approx(200 * 0.002252)
    assert ks.spine_width(SPEC, 200, PaperType.BW_CREAM) == pytest.approx(0.5)
    geo = ks.cover_geometry(SPEC, TRIM, 200, PaperType.BW_CREAM)
    assert geo.width == pytest.approx(2 * 0.125 + 2 * 6 + 0.5)
    assert geo.height == pytest.approx(9 + 2 * 0.125)
    assert geo.spine == pytest.approx(0.5)
    assert ks.spine_text_allowed(SPEC, 79) is False and ks.spine_text_allowed(SPEC, 80) is True
    assert ks.pixels_needed(6, 9, 300) == (1800, 2700)
    calc = ks.calculate(SPEC, TRIM, 10, PaperType.BW_WHITE, False)
    assert calc.pages_ok is False  # below the 24-page minimum
    assert calc.cover_pixels == ks.pixels_needed(calc.cover.width, calc.cover.height, 300)


def test_effective_margins_raise_owner_values_to_kdp_minimums():
    m = ks.effective_margins(SPEC, 400, True, inside_min=0.3, outside=0.2, top=1.0, bottom=0.1)
    assert m.inside == 0.625 and m.outside == 0.375 and m.top == 1.0 and m.bottom == 0.375


def test_spec_profile_is_editable_and_validated():
    custom = SPEC.model_copy(update={"bleed_in": 0.2})
    assert ks.spec_from_json(custom.model_dump_json()).bleed_in == 0.2
    assert ks.spec_from_json(None) == SPEC
    with pytest.raises(ValidationError):
        ks.spec_from_json('{"bleed_in": 0.1}')  # incomplete profile is refused, not half-used
    data = SPEC.model_dump(mode="json")
    data["gutter_steps"] = [{"max_pages": 150, "inside_margin_in": 0.5}, {"max_pages": 300, "inside_margin_in": 0.4}]
    with pytest.raises(ValidationError, match="shrink"):
        ks.KdpSpec.model_validate(data)
    with pytest.raises(ValueError):
        SPEC.trim("99x99")
    assert [t.key for t in ks.parse_trim_list("6x9, 5.5 x 8.5\n8.5x11")] == ["6x9", "5.5x8.5", "8.5x11"]
    with pytest.raises(ValueError):
        ks.parse_trim_list("six by nine")


# ------------------------------------------------------------------------------------------ Markdown

def test_markdown_parser_blocks_and_safe_links():
    doc = parse(CHAPTER_MD.format(title="One"))
    kinds = [type(b) for b in doc.blocks]
    assert kinds[0] is Heading and Paragraph in kinds and ListBlock in kinds and Table in kinds
    assert chapter_doc(BookChapter(1, "TOC title", "# Real title\n\nText.")).title == "Real title"
    assert chapter_doc(BookChapter(1, "TOC title", "Just text.")).title == "TOC title"
    assert safe_link("https://example.org/a") == "https://example.org/a"
    for bad in ("javascript:alert(1)", "file:///etc/passwd", "data:text/html,x", None):
        assert safe_link(bad) is None


# ------------------------------------------------------------------------------------------ writers

def test_interior_pdf_layout(built):
    interior = built["interior"]
    assert interior.page_count >= SPEC.paper[PaperType.BW_WHITE].min_pages
    assert [t for t, _ in interior.chapter_pages] == [f"Chapter {i}" for i in range(1, 5)]
    reader = PdfReader(str(built["files"].interior_pdf))
    assert len(reader.pages) == interior.page_count
    assert float(reader.pages[0].mediabox.width) == pytest.approx(6 * 72)
    facts = analyse_pdf(built["files"].interior_pdf)
    assert facts.fonts and all(facts.fonts.values())  # every font embedded


def test_docx_is_editable_with_chapter_headings(built):
    document = DocxDocument(str(built["dir"] / "book.docx"))
    headings = [p.text for p in document.paragraphs if p.style.name == "Heading 1"]
    assert headings == [f"Chapter {i}" for i in range(1, 5)]
    section = document.sections[0]
    assert section.page_width.inches == pytest.approx(6, abs=0.01)
    assert section.page_height.inches == pytest.approx(9, abs=0.01)
    assert built["docx"].chapter_headings == 4


def test_epub_structure_and_metadata(built):
    check = check_epub(built["files"].epub)
    assert check.status == CheckStatus.PASS, check
    with zipfile.ZipFile(built["files"].epub) as z:
        assert z.infolist()[0].filename == "mimetype"
        opf = next(n for n in z.namelist() if n.endswith(".opf"))
        text = z.read(opf).decode()
    assert "A Synthetic Pond Book" in text and "urn:uuid:00000000" in text and "<dc:language>en" in text
    assert built["epub"].chapters == 4


def test_cover_files_have_kdp_dimensions(built):
    front = built["front"]
    assert front.png_size == (1800, 2700) and front.kindle_size == (1600, 2560)
    with Image.open(io.BytesIO(front.kindle_jpg)) as im:
        assert im.size == (1600, 2560) and im.format == "JPEG"
    geo = built["geometry"]
    page = PdfReader(str(built["files"].cover_pdf)).pages[0]
    assert float(page.mediabox.width) / 72 == pytest.approx(geo.width, abs=0.01)
    assert float(page.mediabox.height) / 72 == pytest.approx(geo.height, abs=0.01)
    assert built["cover"].dpi >= 300


@pytest.mark.parametrize("template", list(CoverTemplate))
def test_every_cover_template_renders(template):
    design = DESIGN.model_copy(update={"template": template})
    files = front_cover_files(design, family(), SPEC, 5, 8)
    with Image.open(io.BytesIO(files.png)) as im:
        assert im.size == (1500, 2400)


def test_cover_design_validation_and_warnings():
    with pytest.raises(ValidationError):
        CoverDesign(title="T", author="A", background_color="red")
    with pytest.raises(ValidationError):
        CoverDesign(title="", author="A")
    assert contrast_ratio("#000000", "#ffffff") == pytest.approx(21, abs=0.1)
    low = CoverDesign(title="T", author="A", background_color="#777777", text_color="#888888")
    assert any("contrast" in w.lower() for w in design_warnings(low, background_image=False))


def test_report_pdf_embeds_fonts(tmp_path):
    data = render_report_pdf("# Report\n\nSome **synthetic** findings.\n\n- one\n- two\n", title="Report",
                             family=family())
    assert data.startswith(b"%PDF")
    path = tmp_path / "r.pdf"
    path.write_bytes(data)
    facts = analyse_pdf(path)
    assert facts.fonts and all(facts.fonts.values())


def test_fonts_are_free_and_found():
    keys = {f.key for f in available_families()}
    assert "vera" in keys
    with pytest.raises(ValueError):
        get_family("not-a-font")


# ------------------------------------------------------------------------------------------ formatting checks

def test_good_build_passes_every_check(built):
    checks = validate_build(built["files"])
    assert len(checks) == 10
    assert statuses(checks) == {c.key: CheckStatus.PASS for c in checks}, [c.detail for c in checks
                                                                          if c.status != CheckStatus.PASS]


def test_bleed_build_with_uneven_margins_passes(tmp_path):
    # Different inside and outside margins show whether the gutter is on the spine side of every page.
    content = book(2)
    interior = render_interior(tmp_path / "i.pdf", content, SPEC, trim=SPEC.trim("5x8"),
                               paper=PaperType.PREMIUM_COLOR_WHITE, bleed=True, family=family(), font_size=11,
                               line_spacing=1.35, inside_min=0.8, outside=0.45, top=0.6, bottom=0.6,
                               pad_to_minimum=True)
    assert float(PdfReader(str(tmp_path / "i.pdf")).pages[0].mediabox.width) / 72 == pytest.approx(5.125)
    front = front_cover_files(DESIGN, family(), SPEC, 5, 8)
    (tmp_path / "f.png").write_bytes(front.png)
    (tmp_path / "k.jpg").write_bytes(front.kindle_jpg)
    geo = ks.cover_geometry(SPEC, SPEC.trim("5x8"), interior.page_count, PaperType.PREMIUM_COLOR_WHITE)
    render_full_cover(tmp_path / "c.pdf", DESIGN, family(), SPEC, geo, None)
    render_epub(tmp_path / "b.epub", content, cover_jpg=front.kindle_jpg)
    files = BuildFiles(spec=SPEC, trim=SPEC.trim("5x8"), paper=PaperType.PREMIUM_COLOR_WHITE, bleed=True,
                       margins=interior.geometry.margins, interior_pdf=tmp_path / "i.pdf",
                       cover_pdf=tmp_path / "c.pdf", epub=tmp_path / "b.epub", front_png=tmp_path / "f.png",
                       kindle_jpg=tmp_path / "k.jpg", recorded_pages=interior.page_count,
                       numbered_pages=tuple(interior.numbered_pages), chapter_pages=tuple(interior.chapter_pages),
                       expected_chapters=2)
    result = statuses(validate_build(files))
    assert set(result.values()) == {CheckStatus.PASS}, result


def _plain_pdf(path: Path, size_in=(6, 9), pages=24, *, font="Helvetica", text_x_in=1.0):
    """A deliberately bad interior: standard font, not embedded."""
    c = rl_canvas.Canvas(str(path), pagesize=(size_in[0] * 72, size_in[1] * 72))
    for i in range(pages):
        c.setFont(font, 11)
        c.drawString(text_x_in * 72, size_in[1] * 72 / 2, f"Synthetic page text {i + 1}")
        c.showPage()
    c.save()


def test_unembedded_font_and_wrong_page_size_fail(built, tmp_path):
    files = copy_files(built, tmp_path)
    _plain_pdf(files.interior_pdf, size_in=(5.5, 8.5), pages=files.recorded_pages)
    result = statuses(validate_build(files))
    assert result["font_embedding"] == CheckStatus.FAIL
    assert result["page_dimensions"] == CheckStatus.FAIL
    assert result["pagination"] == CheckStatus.FAIL  # no page numbers in the footer
    assert result["missing_pages"] == CheckStatus.FAIL  # chapter titles are not where the build says


def test_text_in_the_margin_fails(built, tmp_path):
    files = copy_files(built, tmp_path)
    _plain_pdf(files.interior_pdf, pages=files.recorded_pages, text_x_in=0.1)
    result = statuses(validate_build(files))
    assert result["margins"] == CheckStatus.FAIL
    assert result["gutter"] == CheckStatus.FAIL


def test_page_count_that_does_not_match_the_cover_fails(built, tmp_path):
    files = copy_files(built, tmp_path)
    content = book(16)  # a much longer book, so the spine no longer matches the cover
    interior = render_interior(files.interior_pdf, content, SPEC, trim=TRIM, paper=PaperType.BW_WHITE, bleed=False,
                               family=family(), font_size=11, line_spacing=1.35, inside_min=0.5, outside=0.5,
                               top=0.6, bottom=0.6)
    assert interior.page_count != built["interior"].page_count
    files = replace(files, recorded_pages=interior.page_count, numbered_pages=tuple(interior.numbered_pages),
                    chapter_pages=tuple(interior.chapter_pages), margins=interior.geometry.margins,
                    expected_chapters=16)
    result = statuses(validate_build(files))
    assert result["cover_dimensions"] == CheckStatus.FAIL


def test_low_resolution_cover_artwork_fails(built, tmp_path):
    files = copy_files(built, tmp_path)
    geo = built["geometry"]
    c = rl_canvas.Canvas(str(files.cover_pdf), pagesize=(geo.width * 72, geo.height * 72))
    small = Image.new("RGB", (int(geo.width * 100), int(geo.height * 100)), "#336699")  # 100 dpi
    c.drawImage(ImageReader(small), 0, 0, geo.width * 72, geo.height * 72)
    c.showPage()
    c.save()
    result = {c.key: c for c in validate_build(files)}
    assert result["image_resolution"].status == CheckStatus.FAIL
    assert "100 dpi" in result["image_resolution"].detail


def test_small_kindle_cover_fails(built, tmp_path):
    files = copy_files(built, tmp_path)
    Image.new("RGB", (400, 640), "white").save(files.kindle_jpg, format="JPEG")
    result = statuses(validate_build(files))
    assert result["image_resolution"] == CheckStatus.FAIL


def _rezip(src: Path, dest: Path, *, drop=(), first=None, replace_files=None, mimetype_deflated=False):
    with zipfile.ZipFile(src) as z:
        items = [(i.filename, z.read(i.filename)) for i in z.infolist() if i.filename not in drop]
    if first:
        items.sort(key=lambda kv: kv[0] != first)
    replace_files = replace_files or {}
    with zipfile.ZipFile(dest, "w") as out:
        for name, data in items:
            data = replace_files.get(name, data)
            method = zipfile.ZIP_STORED if name == "mimetype" and not mimetype_deflated else zipfile.ZIP_DEFLATED
            out.writestr(name, data, compress_type=method)


def test_broken_epubs_fail(built, tmp_path):
    src = built["files"].epub
    with zipfile.ZipFile(src) as z:
        opf = next(n for n in z.namelist() if n.endswith(".opf"))
        xhtml = next(n for n in z.namelist() if n.endswith(".xhtml") and "nav" not in n)
        opf_text = z.read(opf).decode()
    cases = {
        "no_container": dict(drop=("META-INF/container.xml",)),
        "mimetype_compressed": dict(mimetype_deflated=True),
        "mimetype_not_first": dict(first="META-INF/container.xml"),
        "bad_xhtml": dict(replace_files={xhtml: b"<html><body><p>unclosed</body>"}),
        "script": dict(replace_files={xhtml: b'<html xmlns="http://www.w3.org/1999/xhtml"><body>'
                                              b"<script>alert(1)</script></body></html>"}),
        "no_title": dict(replace_files={opf: opf_text.replace("<dc:title", "<dc:x").replace("</dc:title>",
                                                                                          "</dc:x>").encode()}),
        "entity": dict(replace_files={xhtml: b'<!DOCTYPE x [<!ENTITY a "b">]><html/>'}),
    }
    for name, kwargs in cases.items():
        dest = tmp_path / f"{name}.epub"
        _rezip(src, dest, **kwargs)
        assert check_epub(dest).status == CheckStatus.FAIL, name
    (tmp_path / "junk.epub").write_bytes(b"not a zip")
    assert check_epub(tmp_path / "junk.epub").status == CheckStatus.FAIL
    assert check_epub(None).status == CheckStatus.FAIL


def test_missing_files_never_pass_and_never_raise(built, tmp_path):
    files = replace(built["files"], interior_pdf=None, cover_pdf=None, epub=None, front_png=None, kindle_jpg=None)
    checks = validate_build(files)
    assert len(checks) == 10
    assert all(c.status == CheckStatus.FAIL for c in checks)
    (tmp_path / "broken.pdf").write_bytes(b"%PDF-1.4 nonsense")
    files = replace(built["files"], interior_pdf=tmp_path / "broken.pdf")
    assert statuses(validate_build(files))["page_dimensions"] == CheckStatus.FAIL


# ------------------------------------------------------------------------------------------ image uploads

def _image_bytes(fmt="PNG", size=(800, 1200), mode="RGB") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, "#3366aa" if mode == "RGB" else None).save(out, format=fmt)
    return out.getvalue()


def test_image_upload_accepts_real_images_and_strips_metadata():
    jpeg = io.BytesIO()
    exif = Image.Exif()
    exif[0x010F] = "SyntheticCam"
    Image.new("RGB", (900, 1400), "white").save(jpeg, format="JPEG", exif=exif)
    checked = check_image_upload("../My Cover.JPG", jpeg.getvalue())
    assert checked.source_format == "JPEG" and (checked.width, checked.height) == (900, 1400)
    assert "/" not in checked.filename and ".." not in checked.filename
    with Image.open(io.BytesIO(checked.png)) as im:
        assert im.format == "PNG" and not im.getexif()
    rgba = check_image_upload("a.png", _image_bytes(mode="RGBA"))
    with Image.open(io.BytesIO(rgba.png)) as im:
        assert im.mode == "RGB"


def test_image_upload_refuses_bad_files():
    with pytest.raises(UploadError, match="Only"):
        check_image_upload("cover.gif", _image_bytes("GIF"))
    with pytest.raises(UploadError, match="not a PNG or JPEG"):
        check_image_upload("cover.png", _image_bytes("BMP"))  # renamed file is detected
    with pytest.raises(UploadError, match="could not be read"):
        check_image_upload("cover.png", b"\x89PNG\r\n\x1a\n" + b"garbage" * 50)
    with pytest.raises(UploadError, match="could not be read"):
        check_image_upload("cover.jpg", _image_bytes("JPEG")[:400])  # cut short
    with pytest.raises(UploadError, match="too small"):
        check_image_upload("cover.png", _image_bytes(size=(100, 100)))
    with pytest.raises(UploadError, match="larger than"):
        check_image_upload("cover.png", _image_bytes(), max_bytes=100)
    with pytest.raises(UploadError, match="empty"):
        check_image_upload("cover.png", b"")
    bomb = io.BytesIO()
    Image.new("1", (10000, 9000)).save(bomb, format="PNG")  # 90 million pixels, tiny file
    with pytest.raises(UploadError, match="too many pixels"):
        check_image_upload("bomb.png", bomb.getvalue())


def test_effective_dpi():
    assert effective_dpi(1800, 2700, 6, 9) == 300
    assert effective_dpi(1800, 1800, 6, 9) == 200
    assert effective_dpi(10, 10, 0, 9) == 0
    assert math.isclose(effective_dpi(3000, 3000, 10, 10), 300)


def test_back_cover_words_stay_half_an_inch_from_the_edge_and_the_spine(tmp_path, monkeypatch):
    from PIL import ImageChops

    from kdp_autopilot.production import cover as cv

    drawn = {}
    original = cv._back_panel

    def watch(canvas, *args):
        before = canvas.copy()
        done = original(canvas, *args)
        drawn["box"], drawn["width"] = ImageChops.difference(before, canvas).getbbox(), canvas.width
        return done

    monkeypatch.setattr(cv, "_back_panel", watch)
    geometry = ks.cover_geometry(SPEC, TRIM, 120, PaperType.BW_WHITE)
    design = DESIGN.model_copy(update={"back_text": "Many ordinary words about a small garden pond. " * 12})
    assert render_full_cover(tmp_path / "cover.pdf", design, family(), SPEC, geometry, None).back_text_complete
    left, top, right, _ = (v * geometry.width / drawn["width"] for v in drawn["box"])
    near = cv.BACK_TEXT_INSET_IN - 0.02
    assert left >= geometry.back.x + near and top >= geometry.back.y + near
    assert right <= geometry.back.x + geometry.back.width - near
