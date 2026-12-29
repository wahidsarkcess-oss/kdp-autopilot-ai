"""Tracing books (v0.27): the app's own alphabet, the pictures, every page at every size, the files, the KDP listing
and the Tracing book page."""

from __future__ import annotations

import io
import string
import zipfile

import numpy as np
import pytest
from PIL import Image
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import AIDisclosure, CheckStatus, PaperType, PublicationStatus
from kdp_autopilot.listing.coloring import ai_items, rights_items
from kdp_autopilot.listing import tracing_books as trl
from kdp_autopilot.makers.kinds import KINDS, TRACING
from kdp_autopilot.makers.layout import BookText
from kdp_autopilot.makers.tracing import book as tb
from kdp_autopilot.makers.tracing import cover as tc
from kdp_autopilot.makers.tracing import letters as lt
from kdp_autopilot.makers.tracing import pages as pg
from kdp_autopilot.makers.tracing import pictures, plans
from kdp_autopilot.makers.tracing.ink import Disc, Shape, length
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC, barcode_box, cover_geometry
from kdp_autopilot.quality import picture_books
from kdp_autopilot.research.feasibility import feasibility_hints
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import kdp_upload as ku
from kdp_autopilot.services import tracing_books as trb
from tests import kdp_flow as kf
from tests.page_flow import look_through
from tests.test_coloring_ui import env, ok, widget  # noqa: F401  (env is a fixture)

PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import tracing_page
tracing_page.render_tracing_book(bootstrap())
"""


def failed(checks):
    return [(c.name, c.detail) for c in checks if c.status == CheckStatus.FAIL]


def content(preset_key):
    ready = plans.get_preset(preset_key)
    return tb.TracingContent(BookText(ready.title, ready.subtitle, "Ama Mensah", "Ama Mensah", 2026), ready, ready.parts)


# --- the alphabet ------------------------------------------------------------------------------------

def _start(char, stroke=0):
    return lt.GLYPHS[char].strokes[stroke][0][0]


def _turn(char, stroke=0):
    """+1 when the first run of a stroke goes round anticlockwise, -1 when it goes clockwise (y points up)."""
    points = lt.GLYPHS[char].strokes[stroke][0]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1]))
    return 1 if area > 0 else -1


def test_every_letter_and_number_can_be_written():
    for char in string.ascii_letters + string.digits:
        glyph = lt.glyph(char)
        assert glyph and glyph.strokes, char
        for stroke in glyph.strokes:
            for before, after in zip(stroke, stroke[1:]):  # the pencil never jumps inside a stroke
                assert abs(before[-1][0] - after[0][0]) < 0.02 and abs(before[-1][1] - after[0][1]) < 0.02, char
        ys = [y for stroke in glyph.strokes for run in stroke for _, y in run]
        assert -0.52 <= min(ys) and max(ys) <= 1.02, (char, min(ys), max(ys))


def test_letters_are_formed_the_way_schools_teach_plain_print():
    for char in "BDEFHIJKLMNPRTUVWXYZ":  # capitals start at the top
        assert _start(char)[1] > 0.95, char
    for char in "bhkl":  # tall small letters start at the top line
        assert _start(char)[1] > 0.95, char
    for char in "cagdoq":  # round letters start near the top right and go anticlockwise
        assert _start(char)[1] > 0.3, char
        assert _turn(char) == 1, char
    assert _turn("O") == _turn("0") == 1
    for char in "BDEFHKLMNPRbhklmnpru":  # the tall line comes first and goes down, except u, which goes down and round
        first = lt.GLYPHS[char].strokes[0][0]
        assert first[0][1] > first[-1][1], char
    for char, count in {"A": 3, "E": 4, "H": 3, "T": 2, "L": 2, "i": 2, "j": 2, "t": 2, "f": 2, "4": 2, "5": 2}.items():
        assert len(lt.GLYPHS[char].strokes) == count, char


def test_dots_are_evenly_spaced_and_fade_out():
    strokes = lt.pen("S", 0, 100, 100)[0][1]
    dots = [d for d in lt.dotted(strokes, 5, 1) if isinstance(d, Disc)]
    gaps = [length([(a.x, a.y), (b.x, b.y)]) for a, b in zip(dots, dots[1:])]
    assert len(dots) > 20 and max(gaps) < 1.35 * min(gaps)
    assert len(lt.dotted(strokes, 5, 1, keep=3)) < len(dots) / 2


# --- pictures and pages --------------------------------------------------------------------------------

def test_every_letter_number_and_word_has_its_own_picture():
    known = set(pictures.names())
    used = [v[1] for table in (plans.CAPITAL_WORDS, plans.SMALL_WORDS) for v in table.values()]
    used += [pic for _, pic in plans.WORD_LIST] + [p for ready in plans.PRESETS.values() for p in ready.pictures]
    assert set(used) <= known, set(used) - known
    for char, (word, *_rest) in plans.CAPITAL_WORDS.items():
        assert word.startswith(char), word
    for char, (word, *_rest) in plans.SMALL_WORDS.items():
        assert word.startswith(char) or char == "x" and "x" in word, word
        assert lt.can_write(word)
    assert [c for c in plans.CAPITAL_WORDS] == list(string.ascii_uppercase)
    assert [c for c in plans.SMALL_WORDS] == list(string.ascii_lowercase)


def test_letter_steps_match_the_strokes_drawn():
    for table in (plans.CAPITAL_WORDS, plans.SMALL_WORDS):
        for char, (_, _, steps, _) in table.items():
            assert len(steps) == len(lt.GLYPHS[char].strokes), char


@pytest.mark.parametrize("trim_key", KINDS[TRACING].trims)
@pytest.mark.parametrize("preset_key", plans.PRESETS)
def test_every_page_stays_inside_the_margins(tmp_path, preset_key, trim_key):
    done = tb.render_interior(tmp_path / "book.pdf", content(preset_key), DEFAULT_SPEC, trim=DEFAULT_SPEC.trim(trim_key),
                              paper=PaperType.BW_WHITE)
    assert done.out_of_bounds == [] and done.page_count % 2 == 0 and done.page_count >= 24
    reader = PdfReader(done.path)
    assert len(reader.pages) == done.page_count == tb.page_count_for(len(plans.content_pages(content(preset_key).parts)))[0]


def test_any_single_part_makes_whole_pages():
    for key in plans.PARTS:
        listed = pg.book_pages(content("workbook").book, plans.get_preset("workbook"), (key,))
        assert len(listed) % 2 == 0
        for draw in listed:
            assert draw(480, 720)


def test_every_practice_page_has_something_to_trace():
    """Dotted lines or letters on every page of lines, letters, numbers and words; the few pages without are listed."""
    without = []
    for part, key in plans.content_pages(tuple(plans.PARTS)):
        ops = pg.page(key)(480, 720)
        dots = [o for o in ops if isinstance(o, Disc) and o.r < 3] + [o for o in ops if isinstance(o, Shape) and o.dash]
        if len(dots) < 5:
            without.append(key)
    assert set(without) <= {"shape_match", "letter_pairs", "missing_letters", "copy_words"}, without


def test_the_book_says_what_is_in_it():
    path = {key: pg._stops(ready.parts) for key, ready in plans.PRESETS.items()}
    assert [label for _, label in path["words"]][0] == "cat to bus" and len(path["words"]) == 6
    assert [label for _, label in path["numbers"]] == ["0 to 4", "5 to 10", "11 to 15", "16 to 20"]
    assert len(path["workbook"]) == len(plans.get_preset("workbook").parts)
    assert pg._plan_in_two_lines((plans.WORD_PAGES,)) == ("We'll trace words", "and color the pictures.")


# --- covers --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("look", tc.LOOKS)
def test_covers_keep_the_barcode_corner_clear(session_factory, tmp_path, look):
    with session_scope(session_factory) as s:
        book = trb.create(s, preset="lines", author="Ama Mensah")
        trb.set_cover(s, book, look=look)
        geometry = cover_geometry(DEFAULT_SPEC, DEFAULT_SPEC.trim("8.5x11"), 40, PaperType.BW_WHITE)
        cover = trb.render_cover(tmp_path / "cover.pdf", book, DEFAULT_SPEC, geometry)
    assert cover.dpi >= 300 and cover.back_text_complete
    image = np.asarray(PdfReader(tmp_path / "cover.pdf").pages[0].images[0].image.convert("RGB")).astype(int)
    box = barcode_box(DEFAULT_SPEC, geometry)
    y0, y1 = int((geometry.height - box.top) * 300), int((geometry.height - box.y) * 300)
    corner = image[y0:y1, int(box.x * 300):int(box.right * 300)]
    assert abs(corner - corner[0, 0]).max() < 12  # one plain color, so KDP's barcode covers nothing


# --- the book, its files and its listing ------------------------------------------------------------------

def test_a_tracing_book_needs_only_an_author_name(session_factory, settings):
    with session_scope(session_factory) as s:
        with pytest.raises(cs.ColoringError, match="author name is required"):
            trb.create(s, preset="workbook", author=" ")
        with pytest.raises(cs.ColoringError):
            trb.create(s, preset="nothing", author="Ama Mensah")
        with pytest.raises(cs.ColoringError, match="Tracing book page"):
            cs.create_book(s, kind=TRACING, title="T", author="A", styles=["lines"], level="kids", designs=10)
        book = trb.create(s, preset="workbook", author="Ama Mensah")
        assert (book.title, len(cs.pages_of(book))) == ("Wiggle Lines to First Words", 100)
        assert cs.page_count_preview(s, book) == (108, 0)
        built = cs.build_files(s, book, settings.resolved_data_dir)
        assert built.passed and built.page_count == 108
        assert failed(built.checks) == []
        front = Image.open(io.BytesIO(cs.read_file(settings.resolved_data_dir, book, "front")[1]))
        assert front.width >= 1600 and front.height > front.width


def test_changing_the_parts_or_color_asks_for_new_files(session_factory, settings):
    with session_scope(session_factory) as s:
        book = trb.create(s, preset="lines", author="Ama Mensah")
        cs.build_files(s, book, settings.resolved_data_dir)
        trb.set_parts(s, book, parts=["shapes", "curves", "lines"])  # the same parts in another order
        assert book.built_at is not None and trb.parts_of(book) == ("lines", "curves", "shapes")
        trb.set_parts(s, book, parts=["numbers", "lines"])
        assert book.built_at is None and [p.style for p in cs.pages_of(book)] == ["lines"] * 12 + ["numbers"] * 11
        cs.build_files(s, book, settings.resolved_data_dir)
        trb.set_cover(s, book, look="berry")
        assert book.built_at is None
        with pytest.raises(cs.ColoringError, match="at least one part"):
            trb.set_parts(s, book, parts=[])
        with pytest.raises(cs.ColoringError, match="KDP prints from 24"):
            trb.set_parts(s, book, parts=["shapes"])
        with pytest.raises(cs.ColoringError, match="Unknown part"):
            trb.set_parts(s, book, parts=["cursive"])
        with pytest.raises(cs.ColoringError):
            cs.redraw_all(s, book)
        with pytest.raises(cs.ColoringError):
            cs.set_design_count(s, book, 40)
        with pytest.raises(cs.ColoringError, match="Tracing book page"):
            cs.make_another(s, book, title="Another one")


@pytest.mark.parametrize("preset_key", plans.PRESETS)
def test_listing_draft_passes_its_checks_for_every_ready_made_book(session_factory, settings, preset_key):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = trb.create(s, preset=preset_key, author="Ama Mensah")
        cs.build_files(s, book, root)
        listing = cp.draft_for(s, book.id, root).listing
        low, high = plans.get_preset(preset_key).ages
        assert (listing.reading_age_min, listing.reading_age_max) == (low, high)
        assert listing.ai_text == listing.ai_images == AIDisclosure.AI_GENERATED
        assert len(listing.keywords) == 7 and 1 <= len(listing.categories) <= 3
        checks = cp.listing_checks(cp.save_listing(s, root, book.id, _ticked(listing)))
    problems = [(c.key, c.detail, c.evidence) for c in checks if c.status != CheckStatus.PASS]
    assert not problems, problems


def _ticked(listing):
    return listing.model_copy(update={
        "rights_checklist": {k: True for k, _ in rights_items(TRACING)}, "description_confirmed": True,
        "ai_checklist": {k: True for k, _ in ai_items(listing.ai_text, listing.ai_images)}})


def test_listing_claims_are_compared_with_the_book(session_factory, settings):
    with session_scope(session_factory) as s:
        book = trb.create(s, preset="lines", author="Ama Mensah")
        cs.build_files(s, book, settings.resolved_data_dir)
        facts = cp.facts_for(s, book, settings.resolved_data_dir)
    from kdp_autopilot.listing.coloring import _page_claim

    def said(text):
        fails, warns = trl.claims(text, facts, _page_claim)
        return " | ".join(fails), " | ".join(warns)

    assert said(trl.description(facts)) == ("", "")
    assert "alphabet" in said("Trace the whole alphabet.")[1]
    assert "color" in said("Printed in full color.")[0]
    assert "promise" in said("Guaranteed to teach writing.")[0]
    assert "ages 6-9" in said("For ages 6-9.")[1]
    assert said("This book has 90 pages.")[0]


def test_a_tracing_book_is_approved_and_packaged(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = trb.create(s, preset="numbers", author="Ama Mensah", trim_key="8x10")
        cs.build_files(s, book, root)
        book_id = book.id
    with session_scope(session_factory) as s:
        cp.save_listing(s, root, book_id, _ticked(cp.draft_for(s, book_id, root).listing))
    token = kf.owner_token(session_factory)
    look_through(session_factory, root, book_id, token)
    kf.fresh(session_factory, token)
    with session_scope(session_factory) as s:
        cp.approve(s, book_id, token, root, note="Fine.")
        assert cp.status_of(s, book_id) == PublicationStatus.OWNER_APPROVED
        _, package = cp.export_package(s, book_id, root)
        sheet = ku.sheets(s, book_id)[0]
    with zipfile.ZipFile(io.BytesIO(package)) as zf:
        steps = zf.read("KDP-STEPS.md").decode()
    assert "No bleed" in steps and "Claude" in steps
    assert "tracing workbooks" in sheet.line("low-content").value
    with session_scope(session_factory) as s:  # other pages take the approval away
        trb.set_parts(s, cs.get_book(s, book_id), ["numbers", "teens", "lines"])
        assert cp.sync(s, book_id, root).invalidated_now


# --- advice elsewhere in the app --------------------------------------------------------------------------

def test_a_written_tracing_book_is_sent_to_the_tracing_book_page():
    found = picture_books.blocking("Wiggle Lines: Pencil Control Practice")
    assert found.page_key == "tracing-book" and "Tracing book page" in found.advice
    [hint] = feasibility_hints("activity book", "letter tracing for preschool")
    assert "Tracing book maker" in hint


# --- the page ------------------------------------------------------------------------------------------------

def test_owner_makes_a_tracing_book_from_the_page(env):  # noqa: F811
    at = ok(AppTest.from_string(PAGE, default_timeout=240).run())
    for key in plans.PRESETS:  # every ready-made book can be looked at first
        widget(at.selectbox, "Which book do you want to make?").set_value(key).run()
        ok(at)
    widget(at.selectbox, "Which book do you want to make?").set_value("letters").run()
    assert widget(at.text_input, "Book title").value == "Start at the Dot: Letters A to Z"
    widget(at.button, "Make this book").click().run()
    assert any("author name is required" in e.value for e in at.error)
    widget(at.text_input, "Author name on the cover").input("Ama Mensah")
    widget(at.button, "Make this book").click().run()
    ok(at)
    assert any("62-page tracing book" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        [book] = cs.list_books(s, TRACING)
        book_id = book.id

    pages = widget(at.selectbox, "Pages to look at")
    assert len(pages.options) == 6
    for start in (0, 24, 60):
        widget(at.selectbox, "Pages to look at").set_value(start).run()
        ok(at)
    widget(at.selectbox, "Cover color").set_value("leaf").run()
    ok(at)
    boxes = {b.label: b for b in at.checkbox}
    next(b for label, b in boxes.items() if label.startswith("Numbers 0 to 10")).check()
    widget(at.button, "Save the parts").click().run()
    ok(at)
    widget(at.text_input, "Title").input("First Letters")
    widget(at.button, "Save changes").click().run()
    ok(at)
    widget(at.button, "Make the book files").click().run()
    ok(at)
    assert any("The files are ready" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id)
        assert (book.title, book.cover_palette, book.built_at is not None) == ("First Letters", "leaf", True)
        assert trb.parts_of(book) == ("capitals", "small", "numbers", "matching")

    widget(at.selectbox, "Your tracing books").set_value("__new__").run()  # the name is not typed twice
    ok(at)
    assert widget(at.text_input, "Author name on the cover").value == "Ama Mensah"
