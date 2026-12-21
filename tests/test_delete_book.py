"""v0.17.1: the owner can delete a written book. It leaves every list and page, its records stay (approved versions
and history can't be removed), and it can be restored. Since v0.18.1 that includes a book on KDP."""

from __future__ import annotations

import json

import pytest
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.models import AuditLog, ChapterRevision, Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import home
from kdp_autopilot.services import quick_book as qb
from tests.test_create_book_ui import SCRIPT, env, ok, widget  # noqa: F401  (env is a fixture)
from tests.test_quick_book import plan, started, write_batch  # noqa: F401


def test_deleting_hides_a_book_keeps_its_records_and_can_be_undone(session_factory, settings, started):  # noqa: F811
    plan(session_factory, started)
    write_batch(session_factory, started, 4)
    with session_scope(session_factory) as s:
        other = qb.start_book(s, topic="Bird feeders", accept_unscored=True).id
        revisions = s.query(ChapterRevision).count()
        with pytest.raises(bf.FactoryError, match="Tick the box"):
            bf.delete_project(s, started, confirmed=False)
        bf.delete_project(s, started, confirmed=True)
        with pytest.raises(bf.FactoryError, match="already deleted"):
            bf.delete_project(s, started, confirmed=True)
        assert [p.id for p in bf.list_projects(s)] == [other]
        assert {p.id for p in bf.list_projects(s, include_deleted=True)} == {started, other}
        assert [p.id for p, _ in bf.list_deleted(s)] == [started]
        assert [c.book_id for c in home.overview(s, settings.resolved_data_dir).books] == [other]
        # nothing was removed from the database
        assert s.get(Project, started) is not None and s.query(ChapterRevision).count() == revisions
        audit = s.query(AuditLog).filter_by(action="book_deleted").one()
        assert json.loads(audit.details)["title"] == "Still Water at Home"
        bf.restore_project(s, started)
        assert started in {p.id for p in bf.list_projects(s)} and bf.list_deleted(s) == []
        assert s.query(AuditLog).filter_by(action="book_restored").count() == 1
        with pytest.raises(bf.FactoryError, match="not in the deleted books"):
            bf.restore_project(s, started)


@pytest.mark.parametrize("status", bf.KEEP_ON_KDP)
def test_a_book_on_kdp_can_be_deleted_and_keeps_its_status(session_factory, started, status):  # noqa: F811
    """v0.18.1: the owner deletes what they want. A book on KDP is hidden like any other; its status and records
    stay, so it can be restored."""
    with session_scope(session_factory) as s:
        s.get(Project, started).status = status
        with pytest.raises(bf.FactoryError, match="Tick the box"):
            bf.delete_project(s, started, confirmed=False)
        bf.delete_project(s, started, confirmed=True)
        assert started not in {p.id for p in bf.list_projects(s)}
        assert s.get(Project, started).status == status
        bf.restore_project(s, started)
        assert started in {p.id for p in bf.list_projects(s)} and s.get(Project, started).status == status


def test_delete_and_restore_buttons_on_create_a_book(env):  # noqa: F811
    with session_scope(env.session_factory) as s:
        first = qb.start_book(s, topic="Small garden ponds", accept_unscored=True).id
        qb.start_book(s, topic="Bird feeders", accept_unscored=True)
    at = AppTest.from_string(SCRIPT, default_timeout=60).run()
    ok(at)
    at.selectbox(key="cb_project").set_value(first).run()
    assert widget(at.button, "Delete this book").disabled
    widget(at.checkbox, "Yes, delete 'Untitled book: Small garden ponds'").check().run()
    widget(at.button, "Delete this book").click().run()
    ok(at)
    assert first not in at.selectbox(key="cb_project").options
    assert any("was deleted" in s.value for s in at.success)
    assert any(e.label.startswith("Deleted books (1)") for e in at.expander)
    widget(at.button, "Restore").click().run()
    ok(at)
    assert at.selectbox(key="cb_project").value == first
    with session_scope(env.session_factory) as s:
        assert bf.list_deleted(s) == []
