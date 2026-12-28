"""v0.18.1: the owner deletes any book they want. An approved coloring, puzzle or journal book can't be erased (its
approval history is kept by the database), so Delete takes it off every list with its files kept, and My books can
restore it. A never-approved one is still deleted with its files."""

from __future__ import annotations

from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.models import ColoringApproval, ColoringBook
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from tests import coloring_flow as cf
from tests import kdp_flow as kf
from tests.test_coloring_ui import SCRIPT as COLORING, env, ok, widget  # noqa: F401  (env is a fixture)
from tests.test_my_books import SCRIPT as MY_BOOKS
from tests.page_flow import look_through


def _approved(ctx) -> str:
    root = ctx.settings.resolved_data_dir
    book_id = cf.ready_book(ctx.session_factory, root)["book"]
    token = kf.owner_token(ctx.session_factory)
    look_through(ctx.session_factory, root, book_id, token)
    kf.fresh(ctx.session_factory, token)
    with session_scope(ctx.session_factory) as s:
        cp.approve(s, book_id, token, root, note="Looks right.")
    return book_id


def _texts(at) -> str:
    return "\n".join([m.value for m in at.markdown] + [s.value for s in at.success] + [c.value for c in at.caption])


def test_delete_on_the_coloring_page_takes_an_approved_book_off_the_lists(env):  # noqa: F811
    book_id = _approved(env)
    at = AppTest.from_string(COLORING, default_timeout=120)
    at.session_state["cl_book"] = book_id
    ok(at.run())
    widget(at.checkbox, "Yes, delete this book and its files").check().run()
    widget(at.button, "Delete book").click().run()
    ok(at)  # no "approved for KDP, so it is kept" refusal any more
    assert "approved for KDP" in _texts(at) and "restore it" in _texts(at)
    with session_scope(env.session_factory) as s:
        assert cs.list_books(s) == [] and s.get(ColoringBook, book_id) is not None
        assert s.query(ColoringApproval).filter_by(book_id=book_id).count() == 1

    at = AppTest.from_string(MY_BOOKS, default_timeout=60).run()
    ok(at)
    assert any(e.label.startswith("Deleted books (1)") for e in at.expander)
    assert "coloring book · deleted" in _texts(at)
    widget(at.button, "Restore").click().run()
    ok(at)
    with session_scope(env.session_factory) as s:
        assert [b.id for b in cs.list_books(s)] == [book_id]


def test_a_never_approved_book_is_still_deleted_with_its_files(env):  # noqa: F811
    root = env.settings.resolved_data_dir
    book_id = cf.ready_book(env.session_factory, root)["book"]
    at = AppTest.from_string(COLORING, default_timeout=120)
    at.session_state["cl_book"] = book_id
    ok(at.run())
    widget(at.checkbox, "Yes, delete this book and its files").check().run()
    widget(at.button, "Delete book").click().run()
    ok(at)
    with session_scope(env.session_factory) as s:
        assert s.get(ColoringBook, book_id) is None and cs.list_hidden(s) == []
