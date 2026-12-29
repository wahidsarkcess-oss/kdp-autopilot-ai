"""v0.28: the newer covers and lettering of coloring books, puzzle books, simple journals, page books and written
books. Books from before keep the cover and the lettering they had."""

from __future__ import annotations

import io
import json
import random

import numpy as np
import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from kdp_autopilot.coloring.patterns import STYLE_KEYS
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus, CoverTemplate, PaperType
from kdp_autopilot.makers.covers import board as bd
from kdp_autopilot.makers.covers import book as cover_files
from kdp_autopilot.makers.covers import fronts
from kdp_autopilot.makers.covers.colors import SETS, SHARED, custom
from kdp_autopilot.production.cover import CoverDesign, design_warnings, front_cover_files
from kdp_autopilot.production.fonts import FIRA, FONT_DIR, get_family
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC, barcode_box, cover_geometry
from kdp_autopilot.production.page_images import page_pictures
from kdp_autopilot.services import book_covers as bc
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import page_look
from tests.test_coloring_ui import SCRIPT as COLORING_PAGE
from tests.test_coloring_ui import env, ok, widget  # noqa: F401  (env is a fixture)
from tests.test_maker_ui import JOURNAL_PAGE, PUZZLE_PAGE

LONG = ("The Complete Illustrated Companion to Extraordinarily Difficult Word Puzzles for Grandparents and Their "
        "Enthusiastic Grandchildren: A Very Large Print Family Edition")
PAGES = tuple((("word_search", "sudoku", "maze")[i % 3], 40 + i, "animals") for i in range(12))
ALL = [(kind, layout) for kind in ("coloring", "puzzle", "journal", "why", "wyr", "written") for layout in
       fronts.layouts_for(kind)]


def job(kind: str, layout: str, title: str = "Quiet Evenings", colors: str = "ocean", **more) -> fronts.Job:
    styles = {"coloring": ("mandala",), "puzzle": ("word_search", "sudoku", "maze"), "journal": ("lined",)}.get(kind, ())
    values = dict(subtitle="A calm book for busy days", author="Ama Mensah", back_text="Words for the back.", seed=3,
                  styles=styles, level="easy" if kind == "why" else "medium", pages=PAGES if kind == "puzzle" else ())
    return fronts.Job(title=title, kind=kind, layout=layout, colors=SETS[colors], **{**values, **more})


@pytest.mark.parametrize("kind,layout", ALL)
def test_every_design_draws_and_its_words_stay_clear_of_the_edge(kind, layout, monkeypatch):
    seen = []
    draw = bd.Board.block

    def watched(self, x, top, block, *args, align="center", **kw):
        left = x - {"left": 0, "center": 0.5}[align] * block.width
        bottom = draw(self, x, top, block, *args, align=align, **kw)
        seen.append((left, top, left + block.width, bottom, block))
        return bottom

    monkeypatch.setattr(bd.Board, "block", watched)
    for title in ("Quiet Evenings", LONG, "Me Nkɔmmɔbɔ Nwoma"):
        for width, height in ((6, 9), (8.5, 11), (8.5, 8.5), (6, 9.6)):
            seen.clear()
            image = cover_files.front_image(job(kind, layout, title), width, height, 120)
            assert image.width == 120 and abs(image.height - 120 * height / width) <= 1
            assert len(seen) >= 2  # title and subtitle
            for left, top, right, bottom, block in seen:
                assert left >= 18 and right <= width * 72 - 18 and top >= 18 and bottom <= height * 72 - 18
                assert block.whole
            words = " ".join(line for *_, block in seen for line in block.lines).lower()
            assert all(w.strip(":").lower() in words for w in title.split())  # nothing of the title is lost


def test_a_title_is_large_enough_to_read_on_a_small_cover(monkeypatch):
    # In a list of search results a cover is about 160 pixels wide; capitals of 9 pixels and more can be read.
    for kind, layout in ALL:
        sizes = []
        draw = bd.Board.block
        monkeypatch.setattr(bd.Board, "block", lambda self, x, top, block, *a, **k: (
            sizes.append(block.size * bd.cap_height(block.face)), draw(self, x, top, block, *a, **k))[1])
        cover_files.front_image(job(kind, layout, "Calm Mandalas Coloring Book"), 8.5, 11, 160)
        monkeypatch.undo()
        assert max(sizes) * 160 / 612 >= 9, (kind, layout)


def test_words_read_well_in_every_color_set():
    for colors in [*SETS.values(), custom("#f4ead5", "#2b2b2b", "#c4572a"), custom("#777777", "#888888", "#777777")]:
        assert bd.contrast(colors.ground, colors.title) >= (3 if colors.key == "custom" else 4.5), colors.key
        assert bd.contrast(colors.paper, colors.ink) >= 4.5, colors.key
    assert set(bc.color_sets("why")) == set(SHARED) and set(bc.color_sets("puzzle")) == set(SETS)


def test_letters_a_lettering_lacks_change_the_whole_line_to_one_that_has_them():
    assert bd.face_for("serif", "Quiet Evenings") == "serif"
    for face in ("serif", "slab", "round", "text-italic"):
        plain = bd.face_for(face, "Nkɔmmɔbɔ Ɛdeɛn")
        assert plain != face and bd.face_for(plain, "Nkɔmmɔbɔ Ɛdeɛn") == plain


def test_every_lettering_comes_with_its_license():
    for path in FONT_DIR.glob("*.ttf"):
        text = (FONT_DIR / f"{path.stem.split('-')[0]}-OFL.txt").read_text(encoding="utf-8")
        assert "SIL Open Font License" in text


def _pixels(path, box, geometry, inset=0.03):
    """The part of the printed cover inside a box given in inches from the bottom left."""
    image = Image.open(io.BytesIO(page_pictures(path, [1], 1500)[1])).convert("RGB")
    s = image.width / geometry.width
    return np.asarray(image.crop((round((box.x + inset) * s), round((geometry.height - box.top + inset) * s),
                                  round((box.right - inset) * s), round((geometry.height - box.y - inset) * s)))).astype(int)


@pytest.mark.parametrize("kind,layout", [("coloring", "framed"), ("puzzle", "cards"), ("journal", "leaves"),
                                         ("why", "photos"), ("written", "bold")])
@pytest.mark.parametrize("words", ["Short words.", "A long back text that keeps going. " * 42])
def test_barcode_corner_and_spine_edges_stay_clear(tmp_path, kind, layout, words):
    trim = DEFAULT_SPEC.trim("6x9")
    geometry = cover_geometry(DEFAULT_SPEC, trim, 200, PaperType.BW_WHITE)

    def page(b, w, h):
        b.rect(0, 0, w, h, "#cccccc")

    result = cover_files.render_full_cover(tmp_path / "c.pdf", job(kind, layout, back_text=words), [page] * 3, DEFAULT_SPEC,
                                           geometry)
    assert result.back_text_complete and result.dpi >= 300
    ground = [int(SETS["ocean"].ground[i:i + 2], 16) for i in (1, 3, 5)]
    assert np.abs(_pixels(tmp_path / "c.pdf", barcode_box(DEFAULT_SPEC, geometry), geometry) - ground).max() <= 25
    spine = geometry.spine_box
    edge = type(spine)(spine.x, spine.y, DEFAULT_SPEC.spine_text_margin_in, spine.height)
    assert np.abs(_pixels(tmp_path / "c.pdf", edge, geometry, 0.012) - ground).max() <= 25
    middle = type(spine)(spine.x + 0.1, spine.y, spine.width - 0.2, spine.height)
    assert np.abs(_pixels(tmp_path / "c.pdf", middle, geometry) - ground).max() > 60  # the title is on the spine


def test_a_back_text_that_cannot_fit_is_reported(tmp_path):
    geometry = cover_geometry(DEFAULT_SPEC, DEFAULT_SPEC.trim("6x9"), 200, PaperType.BW_WHITE)
    result = cover_files.render_full_cover(tmp_path / "c.pdf", job("journal", "horizon", back_text="word " * 1500), [],
                                           DEFAULT_SPEC, geometry)
    assert not result.back_text_complete and any("cut short" in n for n in result.notes)


# ------------------------------------------------------------------------------------------ books

def make(session, kind="coloring", **more):
    count = {"coloring": 3, "puzzle": 6, "journal": 24}[kind]
    return cs.create_book(session, kind=kind, title="Quiet Evenings", author="Ama Mensah", designs=count,
                          rng=random.Random(4), **more)


def as_before(book, style="mandala"):
    """What a book saved by an older version looks like."""
    book.cover_style, book.cover_palette = style, "bright"
    return book


@pytest.mark.parametrize("kind", ["coloring", "puzzle", "journal"])
def test_new_books_get_a_new_cover_and_files_that_pass(session_factory, tmp_path, kind):
    with session_scope(session_factory) as s:
        for layout in bc.layouts(kind):
            book = make(s, kind)
            cs.set_cover(s, book, style=layout, palette="plum")
            summary = cs.build_files(s, book, tmp_path)
            assert all(c.status == CheckStatus.PASS for c in summary.checks), [c for c in summary.checks]
            printed = page_look.made_files(tmp_path, book)
            assert not page_look.report_for(s, printed).problems
            name, data, _ = cs.read_file(tmp_path, book, "front")
            assert Image.open(io.BytesIO(data)).width == round(DEFAULT_SPEC.trim(book.trim_key).width_in * 300)


def test_a_book_from_before_keeps_its_cover_and_lettering_until_the_owner_picks_a_design(session_factory, tmp_path):
    with session_scope(session_factory) as s:
        book = as_before(make(s))
        assert not bc.is_new(book) and bc.family_of(book).key == "vera"
        assert cs.cover_design(book).template == CoverTemplate.TOP_BAND
        cs.build_files(s, book, tmp_path)
        before, state = cs.read_file(tmp_path, book, "interior")[1], cp.book_state_hash(book)
        assert b"KDP-vera" in before or b"Vera" in before or b"BitstreamVera" in before
        old = cs.cover_preview_png(cs.load_spec(s), book)
        assert bc.preview_png(cs.load_spec(s), book, layout="window") != old  # looking at a new design changes nothing
        assert cp.book_state_hash(book) == state and book.built_at is not None
        cs.set_cover(s, book, style="window")
        assert bc.is_new(book) and book.built_at is None and cp.book_state_hash(book) != state
        assert bc.family_of(book).key == "fira_serif" and cs.cover_preview_png(cs.load_spec(s), book) != old
        cs.set_cover(s, book, style="mandala")  # and back again
        assert cs.cover_preview_png(cs.load_spec(s), book) == old
        cs.build_files(s, book, tmp_path)
        assert cs.read_file(tmp_path, book, "interior")[1] == before


def test_another_book_like_an_older_one_gets_a_new_cover_in_the_same_colors(session_factory):
    with session_scope(session_factory) as s:
        source = as_before(make(s, "puzzle"), "quilt")
        source.cover_palette = "forest"
        copy = cs.make_another(s, source, title="Quiet Evenings 2", rng=random.Random(1))
        assert bc.is_new(copy) and copy.cover_palette == "forest" and source.cover_style == "quilt"
        cs.set_cover(s, copy, style="tile-wall")
        assert cs.make_another(s, copy, title="Quiet Evenings 3", rng=random.Random(1)).cover_style == "tile-wall"


def test_only_known_designs_and_colors_are_taken(session_factory):
    with session_scope(session_factory) as s:
        book = make(s)
        for wrong in (dict(style="cards"), dict(style="nothing"), dict(palette="neon")):  # cards belong to puzzle books
            with pytest.raises(cs.ColoringError):
                cs.set_cover(s, book, **wrong)
        with pytest.raises(cs.ColoringError):
            cs.set_cover(s, book, style="mandala", palette="plum")  # the older covers never had it
        seed = book.cover_seed
        cs.set_cover(s, book, new_design=True, rng=random.Random(9))
        assert book.cover_seed != seed and all(style in STYLE_KEYS or style in bc.layouts("coloring")
                                               for style in [book.cover_style])


def test_twi_titles_print_in_a_lettering_that_has_the_letters(session_factory, tmp_path):
    with session_scope(session_factory) as s:
        book = make(s, "journal")
        book.title = "Me Nkɔmmɔbɔ Nwoma"
        assert bc.family_of(book) is FIRA
        cs.build_files(s, book, tmp_path)
        assert not page_look.report_for(s, page_look.made_files(tmp_path, book)).problems


# ------------------------------------------------------------------------------------------ written books

def test_a_written_cover_design_from_before_reads_as_a_plain_one():
    old = json.dumps({"title": "A Pond Book", "author": "Ama Mensah", "template": "TOP_BAND", "font_key": "vera"})
    design = CoverDesign.model_validate_json(old)
    assert (design.art, design.color_set) == ("", "")
    with pytest.raises(ValueError):
        CoverDesign(title="T", author="A", art="cards")
    with pytest.raises(ValueError):
        CoverDesign(title="T", author="A", art="bold", color_set="neon")


def test_a_drawn_written_cover_makes_the_print_and_kindle_pictures_and_steps_aside_for_an_own_picture():
    design = CoverDesign(title="Grow Herbs at Home", author="Ama Mensah", art="shapes", color_set="forest")
    files = front_cover_files(design, get_family("vera"), DEFAULT_SPEC, 6, 9)
    assert files.png_size == (1800, 2700) == Image.open(io.BytesIO(files.png)).size
    assert Image.open(io.BytesIO(files.kindle_jpg)).size == files.kindle_size
    assert design_warnings(design, background_image=False) == []
    out = io.BytesIO()
    Image.new("RGB", (600, 900), "#ff0000").save(out, "PNG")
    own = front_cover_files(design, get_family("vera"), DEFAULT_SPEC, 6, 9, out.getvalue())
    assert Image.open(io.BytesIO(own.png)).convert("RGB").getpixel((5, 5)) == (255, 0, 0)


# ------------------------------------------------------------------------------------------ the pages

def test_the_owner_picks_a_new_cover_for_an_older_book_from_its_page(env):  # noqa: F811
    with session_scope(env.session_factory) as s:
        book = as_before(make(s))
        cs.build_files(s, book, env.settings.resolved_data_dir)
        book_id = book.id

    def saved():
        with session_scope(env.session_factory) as s:
            book = cs.get_book(s, book_id)
            return book.cover_style, book.cover_palette, book.built_at is not None

    at = ok(AppTest.from_string(COLORING_PAGE, default_timeout=120).run())
    assert any("stays as it is until you press" in c.value for c in at.caption)
    assert saved() == ("mandala", "bright", True)  # looking changes nothing
    at.button(key=f"cl_use_window_{book_id}").click().run()
    ok(at)
    assert saved() == ("window", "bright", False)
    assert at.button(key=f"cl_use_window_{book_id}").disabled and not at.button(key=f"cl_use_framed_{book_id}").disabled
    widget(at.selectbox, "Colors").select("midnight").run()
    ok(at)
    widget(at.button, "New picture").click().run()
    ok(at)
    assert saved() == ("window", "midnight", False)
    widget(at.button, "Make the book files").click().run()
    ok(at)
    assert saved()[2]


@pytest.mark.parametrize("kind,page,prefix", [("puzzle", PUZZLE_PAGE, "pz"), ("journal", JOURNAL_PAGE, "jr")])
def test_puzzle_books_and_journals_show_every_design(env, kind, page, prefix):  # noqa: F811
    with session_scope(env.session_factory) as s:
        book_id = make(s, kind).id
    at = ok(AppTest.from_string(page, default_timeout=120).run())
    for layout in bc.layouts(kind):
        assert at.button(key=f"{prefix}_use_{layout}_{book_id}").label in ("In use", "Use this design")
    other = list(bc.layouts(kind))[-1]
    at.button(key=f"{prefix}_use_{other}_{book_id}").click().run()
    ok(at)
    with session_scope(env.session_factory) as s:
        assert cs.get_book(s, book_id).cover_style == other
