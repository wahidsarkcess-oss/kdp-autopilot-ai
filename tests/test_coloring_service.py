"""Coloring book service: making a book, changing designs, building and protecting the files."""

from __future__ import annotations

import json
import random
import sqlite3

import pytest
from sqlalchemy import inspect, select, text

from kdp_autopilot.db.migrations import LATEST_VERSION, current_version, upgrade_database
from kdp_autopilot.db.models import AuditLog, ColoringBook
from kdp_autopilot.db.session import create_db_engine, session_scope
from kdp_autopilot.domain.enums import CheckStatus, PaperType
from kdp_autopilot.services import coloring as cs
from tests.phase_db import make_like_v7


def make(session, **overrides):
    values = dict(title="Calm Patterns", author="Ama Mensah", styles=["mandala", "geometric"], designs=6,
                  rng=random.Random(1))
    values.update(overrides)
    return cs.create_book(session, **values)


def test_new_book_mixes_the_chosen_styles(session_factory):
    with session_scope(session_factory) as s:
        book = make(s, designs=8)
        pages = cs.pages_of(book)
        assert len(pages) == 8 and {p.style for p in pages} == {"mandala", "geometric"}
        assert all(pages[i].style != pages[i + 1].style for i in range(7))  # styles take turns
        assert len({p.seed for p in pages}) == 8
        assert book.level == "medium" and book.trim_key == "8.5x11" and book.paper == PaperType.BW_WHITE
        assert s.scalar(select(AuditLog).where(AuditLog.action == "coloring.book_created")) is not None


@pytest.mark.parametrize("overrides, message", [
    (dict(title="  "), "title is required"),
    (dict(author=""), "author name is required"),
    (dict(styles=[]), "at least one pattern style"),
    (dict(styles=["photo"]), "Unknown pattern style"),
    (dict(level="expert"), "Unknown detail level"),
    (dict(designs=0), "1 to 100"),
    (dict(designs=101), "1 to 100"),
    (dict(trim_key="5x8"), "not offered"),
    (dict(paper=PaperType.PREMIUM_COLOR_WHITE), "black-and-white paper"),
])
def test_bad_choices_are_refused_in_plain_words(session_factory, overrides, message):
    with session_scope(session_factory) as s, pytest.raises(cs.ColoringError, match=message):
        make(s, **overrides)


def test_offered_trims_come_from_the_kdp_size_data(session_factory):
    with session_scope(session_factory) as s:
        keys = [t.key for t in cs.offered_trims(cs.load_spec(s))]
    assert keys[0] == "8.5x11" and set(keys) <= set(cs.COLORING_TRIMS) and len(keys) >= 4


def test_redraw_one_page_count_styles_and_cover(session_factory):
    with session_scope(session_factory) as s:
        book = make(s)
        before = cs.pages_of(book)
        new = cs.redraw_page(s, book, 2, rng=random.Random(9))
        after = cs.pages_of(book)
        assert after[2] == new and new.seed != before[2].seed and new.style == before[2].style
        assert after[:2] == before[:2] and after[3:] == before[3:]
        assert cs.redraw_page(s, book, 0, style="quilt").style == "quilt"
        with pytest.raises(cs.ColoringError):
            cs.redraw_page(s, book, 6)

        cs.set_design_count(s, book, 9, rng=random.Random(2))
        assert len(cs.pages_of(book)) == 9 and cs.pages_of(book)[1:6] == after[1:6]
        cs.set_design_count(s, book, 4)
        assert len(cs.pages_of(book)) == 4

        cs.set_styles(s, book, ["doodle"], rng=random.Random(4))
        assert {p.style for p in cs.pages_of(book)} == {"doodle"} and cs.styles_of(book) == ("doodle",)

        cs.set_cover(s, book, style="geometric", palette="ocean")
        seed = book.cover_seed
        cs.set_cover(s, book, new_design=True, rng=random.Random(5))
        assert book.cover_style == "geometric" and book.cover_palette == "ocean" and book.cover_seed != seed
        with pytest.raises(cs.ColoringError):
            cs.set_cover(s, book, palette="neon")


def test_details_change_and_default_back_text(session_factory):
    with session_scope(session_factory) as s:
        book = make(s)
        assert "6 original designs" in cs.default_back_text(book) and "mandala" in cs.default_back_text(book)
        cs.update_details(s, book, title="Big Easy Patterns", author="A. Writer", subtitle="For kids",
                          level="easy", trim_key="8.5x8.5", paper=PaperType.BW_CREAM, back_text="Have fun!")
        assert (book.title, book.level, book.trim_key, book.paper) == ("Big Easy Patterns", "easy", "8.5x8.5",
                                                                     PaperType.BW_CREAM)
        assert cs.cover_design(book).back_text == "Have fun!"


def test_build_makes_checked_files_and_spots_changed_ones(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = make(s, designs=4, level="easy", trim_key="8x10")
        summary = cs.build_files(s, book, root)
        book_id = book.id
    assert summary.passed and summary.page_count == 24 and summary.padded_pages == 12
    assert all(c.status == CheckStatus.PASS for c in summary.checks)
    with session_scope(session_factory) as s:
        book = cs.get_book(s, book_id)
        assert book.built_at is not None and cs.last_build(book)["designs"] == 4
        name, data, media = cs.read_file(root, book, "interior")
        assert name == "calm-patterns-interior.pdf" and data.startswith(b"%PDF") and media == "application/pdf"
        assert cs.read_file(root, book, "front")[1].startswith(b"\x89PNG")
        files = sorted(p.name for p in (root / "coloring" / book_id).iterdir())
        assert files == ["calm-patterns-cover.pdf", "calm-patterns-front-cover.png", "calm-patterns-interior.pdf"]

        cs.redraw_page(s, book, 0)
        assert book.built_at is None  # the files no longer match the book

        (root / "coloring" / book_id / "calm-patterns-cover.pdf").write_bytes(b"%PDF-1.4 changed")
        with pytest.raises(cs.ColoringError, match="changed after it was made"):
            cs.read_file(root, book, "cover")
        (root / "coloring" / book_id / "calm-patterns-cover.pdf").unlink()
        with pytest.raises(cs.ColoringError, match="missing"):
            cs.read_file(root, book, "cover")

        book.title = "Second Title"
        cs.build_files(s, book, root)
        files = sorted(p.name for p in (root / "coloring" / book_id).iterdir())
        assert files == ["second-title-cover.pdf", "second-title-front-cover.png", "second-title-interior.pdf"]
        assert not [p for p in (root / "coloring").iterdir() if p.name.startswith(".")]  # no build leftovers
        log = s.scalars(select(AuditLog).where(AuditLog.action == "coloring.files_made")).all()
        assert len(log) == 2 and json.loads(log[-1].details)["passed"] is True


def test_unbuilt_book_has_no_files_and_delete_removes_everything(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = make(s, designs=2)
        with pytest.raises(cs.ColoringError, match="not been made"):
            cs.read_file(root, book, "interior")
        cs.build_files(s, book, root)
        folder = root / "coloring" / book.id
        assert folder.is_dir()
        cs.delete_book(s, book, root)
        assert not folder.exists()
    with session_scope(session_factory) as s:
        assert s.query(ColoringBook).count() == 0
        with pytest.raises(cs.ColoringError):
            cs.get_book(s, "00000000-0000-0000-0000-000000000000")


def test_previews_are_png_pictures(session_factory):
    with session_scope(session_factory) as s:
        book = make(s)
        spec = cs.load_spec(s)
        w, h = cs.page_size_pt(spec, book)
        page = cs.pages_of(book)[0]
        assert cs.design_preview_png(page.style, page.seed, book.level, w, h).startswith(b"\x89PNG")
        assert cs.cover_preview_png(spec, book, width_px=200).startswith(b"\x89PNG")


def test_upgrade_from_v7_adds_the_coloring_books_table(tmp_path):
    db = tmp_path / "v7.db"
    engine = create_db_engine(db)
    upgrade_database(engine, db, tmp_path / "b0")
    engine.dispose()
    con = sqlite3.connect(db)
    make_like_v7(con)
    con.close()
    engine = create_db_engine(db)
    assert current_version(engine) == 7 and "coloring_books" not in inspect(engine).get_table_names()
    result = upgrade_database(engine, db, tmp_path / "backups")
    assert LATEST_VERSION == 20 and result.from_version == 7 and result.applied == (8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20)
    assert result.backup_path is not None
    assert "coloring_books" in inspect(engine).get_table_names()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM coloring_books")).scalar() == 0
    engine.dispose()
