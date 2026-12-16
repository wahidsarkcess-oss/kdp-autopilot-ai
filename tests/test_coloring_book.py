"""Coloring book print files: page layout, blank backs, KDP sizes and the checks that read the files back."""

from __future__ import annotations

import io

import pytest
from PIL import Image
from pypdf import PdfReader

from kdp_autopilot.coloring.book import (
    FIRST_DESIGN_PAGE,
    PALETTES,
    ColoringContent,
    PageDesign,
    check_files,
    colored_art,
    design_size,
    page_count_for,
    render_interior,
)
from kdp_autopilot.domain.enums import CheckStatus, PaperType
from kdp_autopilot.production.cover import CoverDesign, front_cover_files, render_full_cover
from kdp_autopilot.production.fonts import get_family
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC, POINTS_PER_INCH, cover_geometry
from kdp_autopilot.production.validate import analyse_pdf

STYLES = ("mandala", "geometric", "doodle", "quilt")


def content(designs: int, level: str = "medium") -> ColoringContent:
    return ColoringContent(title="Calm Patterns Coloring Book", subtitle="Relaxing designs", author="Test Author",
                           level=level, pages=tuple(PageDesign(STYLES[i % 4], 100 + i) for i in range(designs)),
                           copyright_holder="Test Author", year=2026)


def test_page_count_has_front_pages_blank_backs_and_reaches_the_paper_minimum():
    assert page_count_for(DEFAULT_SPEC, 30, PaperType.BW_WHITE) == (64, 0)
    total, padding = page_count_for(DEFAULT_SPEC, 3, PaperType.BW_WHITE)
    assert total == DEFAULT_SPEC.paper[PaperType.BW_WHITE].min_pages and padding == total - 10
    total, padding = page_count_for(DEFAULT_SPEC, 3, PaperType.STANDARD_COLOR_WHITE)
    assert total % 2 == 0 and total >= DEFAULT_SPEC.paper[PaperType.STANDARD_COLOR_WHITE].min_pages


def test_design_area_keeps_kdp_margins():
    trim = DEFAULT_SPEC.trim("8.5x11")
    w, h = design_size(DEFAULT_SPEC, trim, 204)  # the most pages a 100-design book has
    assert w / POINTS_PER_INCH <= 8.5 - 0.625 - 0.5 + 1e-6 and h / POINTS_PER_INCH <= 11 - 1 + 1e-6
    assert design_size(DEFAULT_SPEC, trim, 6) == design_size(DEFAULT_SPEC, trim, 204)  # same size at any length


@pytest.mark.parametrize("trim_key", ["8.5x11", "8x10", "8.5x8.5", "6x9"])
def test_interior_and_cover_pass_every_check(tmp_path, trim_key):
    spec, trim, paper, family = DEFAULT_SPEC, DEFAULT_SPEC.trim(trim_key), PaperType.BW_WHITE, get_family("vera")
    book = content(9, "easy" if trim_key == "6x9" else "medium")
    interior = render_interior(tmp_path / "interior.pdf", book, spec, trim=trim, paper=paper, family=family)
    assert interior.page_count == 24 and interior.padded_pages == 2
    assert interior.design_pages == list(range(FIRST_DESIGN_PAGE, FIRST_DESIGN_PAGE + 18, 2))
    assert not interior.out_of_bounds

    geometry = cover_geometry(spec, trim, interior.page_count, paper)
    art = colored_art("mandala", 7, "easy", trim.width_in + spec.bleed_in, trim.height_in + 2 * spec.bleed_in,
                      spec.min_image_dpi, "pastel")
    design = CoverDesign(title="Calm Patterns", author="Test Author", back_text="Designs to color.")
    render_full_cover(tmp_path / "cover.pdf", design, family, spec, geometry, art)
    (tmp_path / "front.png").write_bytes(front_cover_files(design, family, spec, trim.width_in, trim.height_in,
                                                           art).png)
    checks = check_files(spec, trim, paper, interior, tmp_path / "cover.pdf", tmp_path / "front.png")
    assert [c.name for c in checks if c.status != CheckStatus.PASS] == []
    assert {c.name for c in checks} >= {"Page size", "Page count", "Designs inside the margins",
                                         "One design per page, blank backs", "Fonts embedded", "Cover size",
                                         "Cover picture resolution"}

    facts = analyse_pdf(tmp_path / "interior.pdf")
    assert all(abs(w - trim.width_in) < 0.01 and abs(h - trim.height_in) < 0.01 for w, h in facts.pages)
    assert facts.fonts and all(facts.fonts.values())
    assert facts.images == []  # the designs are vector lines, sharp at any size


def test_the_checks_catch_a_printed_back_page_and_a_wrong_cover(tmp_path):
    spec, trim, paper, family = DEFAULT_SPEC, DEFAULT_SPEC.trim("8.5x11"), PaperType.BW_WHITE, get_family("vera")
    interior = render_interior(tmp_path / "interior.pdf", content(12), spec, trim=trim, paper=paper, family=family)
    interior.design_pages = [p + 1 for p in interior.design_pages]  # claim the designs are on the backs
    other = cover_geometry(spec, spec.trim("6x9"), interior.page_count, paper)
    design = CoverDesign(title="Calm Patterns", author="Test Author")
    render_full_cover(tmp_path / "cover.pdf", design, family, spec, other)
    Image.new("RGB", (900, 900), "white").save(tmp_path / "front.png")
    failed = {c.name for c in check_files(spec, trim, paper, interior, tmp_path / "cover.pdf",
                                          tmp_path / "front.png") if c.status == CheckStatus.FAIL}
    assert {"One design per page, blank backs", "Cover size", "Front cover picture"} <= failed


def test_front_matter_and_blank_backs(tmp_path):
    spec, trim = DEFAULT_SPEC, DEFAULT_SPEC.trim("8.5x11")
    render_interior(tmp_path / "i.pdf", content(12), spec, trim=trim, paper=PaperType.BW_WHITE,
                    family=get_family("vera"))
    reader = PdfReader(str(tmp_path / "i.pdf"))
    assert "Calm Patterns Coloring Book" in " ".join(reader.pages[0].extract_text().split())
    assert "Test Author" in reader.pages[1].extract_text() and "2026" in reader.pages[1].extract_text()
    assert "belongs to" in reader.pages[2].extract_text().lower()
    assert reader.pages[5].extract_text().strip() == ""


def test_colored_art_has_the_size_asked_for_and_uses_the_palette():
    png = colored_art("mandala", 3, "easy", 2.0, 3.0, 100, "ocean")
    with Image.open(io.BytesIO(png)) as image:
        assert image.size == (200, 300)
        colors = {c for _, c in image.convert("RGB").getcolors(200 * 300)}
    palette = {tuple(int(h[i:i + 2], 16) for i in (1, 3, 5)) for h in PALETTES["ocean"][1]}
    assert len(colors & palette) >= 3
    with pytest.raises(ValueError):
        colored_art("mandala", 3, "easy", 2.0, 3.0, 100, "neon")
