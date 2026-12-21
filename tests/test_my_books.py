"""v0.17.3: My books lists every book with Open, Download (one ZIP) and Delete. Written books are hidden and can be
restored; coloring, puzzle and journal books are deleted with their files unless approved for KDP."""

from __future__ import annotations

import io
import zipfile

import pytest
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PublicationStatus
from kdp_autopilot.db.models import Project
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import library as lib
from kdp_autopilot.services import quick_book as qb
from tests.test_coloring_service import make
from tests.test_create_book_ui import env, ok, widget  # noqa: F401  (env is a fixture)
from tests.test_quick_book import CHAPTER_TITLES, plan, started, write_batch  # noqa: F401

SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import library_page
library_page.render_my_books(bootstrap())
"""


def _names(data: bytes) -> list[str]:
    return sorted(zipfile.ZipFile(io.BytesIO(data)).namelist())


def test_a_written_book_downloads_its_text_and_files(session_factory, settings, started):  # noqa: F811
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        assert not lib.has_files(s, root, lib.TEXT, started)
        with pytest.raises(lib.LibraryError, match="Nothing to download yet"):
            lib.package(s, root, lib.TEXT, started)
    plan(session_factory, started)
    write_batch(session_factory, started, 2)
    with session_scope(session_factory) as s:
        assert lib.has_files(s, root, lib.TEXT, started)
        name, data = lib.package(s, root, lib.TEXT, started)
        assert name == "still-water-at-home.zip" and _names(data) == ["still-water-at-home-text.md"]
        text = zipfile.ZipFile(io.BytesIO(data)).read("still-water-at-home-text.md").decode()
        assert text.startswith("# Still Water at Home") and f"# {CHAPTER_TITLES[1]}" in text
    write_batch(session_factory, started, 2)
    with session_scope(session_factory) as s:
        qb.approve_text(s, started, confirmed=True)
        build_id = qb.make_files(s, root, started, author="Test Author").id
    from kdp_autopilot.db.models import ProductionBuild
    from kdp_autopilot.services import production as prod
    with session_scope(session_factory) as s:
        prod_build = s.get(ProductionBuild, build_id)
        names = _names(lib.package(s, root, lib.TEXT, started)[1])
        assert len(names) >= 6 and any(n.endswith(".pdf") for n in names) and any(n.endswith(".epub") for n in names)
        asset = next(a for a in prod.build_files(prod_build).values() if a.filename.endswith(".epub"))
        epub = asset.filename
        prod.asset_path(root, asset).write_bytes(b"changed after it was made")
        after = _names(lib.package(s, root, lib.TEXT, started)[1])
        assert epub not in after and len(after) == len(names) - 1  # a changed file is left out, never sent


def test_deleting_from_my_books(session_factory, settings, started):  # noqa: F811
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = make(s)
        cs.build_files(s, book, root)
        book_id = book.id
        assert lib.has_files(s, root, "coloring", book_id)
        assert _names(lib.package(s, root, "coloring", book_id)[1]) == sorted(
            cs.read_file(root, book, k)[0] for k in cs.FILE_KINDS)
        folder = next(root.rglob(book_id))
        with pytest.raises(lib.LibraryError, match="Tick the box"):
            lib.delete(s, root, "coloring", book_id, confirmed=False)
        assert "deleted" in lib.delete(s, root, "coloring", book_id, confirmed=True)
        assert s.get(type(book), book_id) is None and not folder.exists()
        assert "restore it" in lib.delete(s, root, lib.TEXT, started, confirmed=True)
        assert started in bf.deleted_ids(s)
        other = qb.start_book(s, topic="Bird feeders", accept_unscored=True).id
        s.get(Project, other).status = PublicationStatus.PUBLISHED
        # v0.18.1: a book on KDP can be deleted too; it is hidden and keeps its status and records
        assert "restore it" in lib.delete(s, root, lib.TEXT, other, confirmed=True)
        assert other in bf.deleted_ids(s) and s.get(Project, other).status == PublicationStatus.PUBLISHED


def test_my_books_page(env):  # noqa: F811
    root = env.settings.resolved_data_dir
    with session_scope(env.session_factory) as s:
        first = qb.start_book(s, topic="Small garden ponds", accept_unscored=True).id
        book = make(s)
        cs.build_files(s, book, root)
        coloring_id = book.id
    at = AppTest.from_string(SCRIPT, default_timeout=60).run()
    ok(at)
    assert "2 of 2 book(s)." in [c.value for c in at.caption]
    assert any(b.label == "Download (ZIP)" for b in at.get("download_button"))
    assert any(c.value == "Nothing to download yet." for c in at.caption)  # the written book has no text yet
    widget(at.text_input, "Find a book").input("calm").run()
    assert "1 of 2 book(s)." in [c.value for c in at.caption]
    widget(at.text_input, "Find a book").input("").run()

    # delete the written book, then restore it
    assert next(b for b in at.button if b.key == f"lib_del_{first}").disabled
    next(c for c in at.checkbox if c.key == f"lib_sure_{first}").check().run()
    next(b for b in at.button if b.key == f"lib_del_{first}").click().run()
    ok(at)
    assert any("restore it under 'Deleted books'" in m.value for m in at.success)
    assert "1 of 1 book(s)." in [c.value for c in at.caption]
    widget(at.button, "Restore").click().run()
    ok(at)
    assert "2 of 2 book(s)." in [c.value for c in at.caption]

    # delete the coloring book for good
    next(c for c in at.checkbox if c.key == f"lib_sure_{coloring_id}").check().run()
    next(b for b in at.button if b.key == f"lib_del_{coloring_id}").click().run()
    ok(at)
    assert any("and its files were deleted" in m.value for m in at.success)
    with session_scope(env.session_factory) as s:
        assert [p.id for p in bf.list_projects(s)] == [first] and cs.list_books(s) == []
