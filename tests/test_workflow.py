"""The sixteen-stage view of a written book: every status comes from the records the other pages keep."""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PublicationFormat, RevisionSource
from kdp_autopilot.services import home
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import workflow as wf
from tests import kdp_flow as kf
from tests.factories import fake_asin
from tests.test_book_factory import chapter_ids
from tests.test_create_book_ui import SCRIPT, env, ok  # noqa: F401  (env is a fixture)
from tests.test_production_services import DESIGN, build, design_id, locked_version
from tests.test_publishing import act, approve, tick_all


def flow(factory, root, pid) -> wf.Workflow:
    with session_scope(factory) as s:
        return wf.book_workflow(s, pid, root)


def statuses(w: wf.Workflow) -> dict[str, str]:
    return {stage.key: stage.status for stage in w.stages}


def test_a_new_project_shows_sixteen_stages_and_one_next_step(session_factory, tmp_path):
    pid = kf.new_project(session_factory)
    w = flow(session_factory, tmp_path, pid)
    assert [s.number for s in w.stages] == list(range(1, 17))
    got = statuses(w)
    assert got["evaluate"] == wf.DONE  # the niche was scored before the project was made
    assert sum(1 for s in w.stages if s.status == wf.CURRENT) == 1
    assert w.next_stage is not None and w.next_stage.required and w.next_stage.status == wf.CURRENT
    later = [s for s in w.stages if s.number > w.next_stage.number]
    assert all(s.status in (wf.TODO, wf.OPTIONAL) for s in later)
    assert not w.problems
    assert got["approval"] == got["package"] == got["status"] == wf.TODO


def test_a_checked_book_waits_only_for_the_owner(session_factory, tmp_path):
    root = tmp_path / "files"
    book = kf.ready_book(session_factory, root)
    w = flow(session_factory, root, book["project"])
    got = statuses(w)
    for key in ("concept", "outline", "chapters", "manuscript", "references", "originality", "quality", "files",
                "validate", "listing", "pricing"):
        assert got[key] == wf.DONE, (key, w.stages)
    assert got["approval"] == wf.CURRENT
    assert w.next_stage.key == "approval" and w.next_stage.page_key == "publishing-manager"
    assert "estimates" in next(s for s in w.stages if s.key == "pricing").detail  # never earnings
    assert not w.problems


def test_approval_export_and_kdp_status_follow_the_owner(session_factory, tmp_path):
    root = tmp_path / "files"
    book = kf.ready_book(session_factory, root)
    pid, token = book["project"], kf.owner_token(session_factory)
    approve(session_factory, root, pid, token)
    got = statuses(flow(session_factory, root, pid))
    assert got["approval"] == wf.DONE and got["package"] == wf.CURRENT
    with session_scope(session_factory) as s:
        pub.export_package(s, pid, root)
    got = statuses(flow(session_factory, root, pid))
    assert got["package"] == wf.DONE and got["status"] == wf.CURRENT
    act(session_factory, root, pid, "start_submission", token)
    tick_all(session_factory, pid, token)
    act(session_factory, root, pid, "mark_submitted", token)
    w = flow(session_factory, root, pid)
    assert statuses(w)["status"] == wf.CURRENT and "waiting for KDP" in w.stages[-1].detail
    with session_scope(session_factory) as s:
        pub.record_asin(s, pid, PublicationFormat.KINDLE, fake_asin(7), token)
    act(session_factory, root, pid, "mark_published", token)
    w = flow(session_factory, root, pid)
    assert statuses(w)["status"] == wf.DONE and w.next_stage is None


def test_an_edit_after_approval_is_a_problem(session_factory, tmp_path):
    root = tmp_path / "files"
    book = kf.ready_book(session_factory, root)
    pid = book["project"]
    cid = chapter_ids(session_factory, pid)[0]
    with session_scope(session_factory) as s:
        text = ms.latest_revision(s, cid).content
        ms.add_revision(s, cid, text + "\nOne more line from me.", source=RevisionSource.OWNER_EDIT,
                        acknowledge_locked=True)
    w = flow(session_factory, root, pid)
    assert statuses(w)["manuscript"] == wf.PROBLEM
    assert any("changed after version" in p for p in w.problems)
    assert w.next_stage.key == "manuscript"  # fix the first problem before anything later


def test_home_card_names_the_next_stage_and_problems(session_factory, tmp_path):
    root = tmp_path / "files"
    book = kf.ready_book(session_factory, root)
    pid = book["project"]
    cid = chapter_ids(session_factory, pid)[0]
    with session_scope(session_factory) as s:
        ms.add_revision(s, cid, ms.latest_revision(s, cid).content + "\nNew line.", source=RevisionSource.OWNER_EDIT,
                        acknowledge_locked=True)
    with session_scope(session_factory) as s:
        plain = next(c for c in home.overview(s).books if c.book_id == pid)
        full = next(c for c in home.overview(s, root).books if c.book_id == pid)
    assert plain.problems == ()  # without the data folder the card is as before
    assert any("changed after version" in p for p in full.problems)
    assert full.next_step == plain.next_step  # the guided step ("read and approve") still leads


def test_home_card_names_the_next_of_sixteen_stages_once_files_are_made(session_factory, tmp_path):
    root = tmp_path / "files"
    pid = kf.new_project(session_factory)
    vid = locked_version(session_factory, pid)
    build(session_factory, root, vid, design_id(session_factory, pid), copyright_holder=DESIGN.author)
    with session_scope(session_factory) as s:
        card = next(c for c in home.overview(s, root).books if c.book_id == pid)
    assert card.next_step.startswith("Stage 7 of 16: Verify claims and references")
    assert card.page_key == "quality-control"


def test_unknown_project_is_refused(session_factory, tmp_path):
    with session_scope(session_factory) as s, pytest.raises(ValueError):
        wf.book_workflow(s, "no-such-project", tmp_path)


def test_create_book_page_shows_the_whole_way(env):  # noqa: F811  (the imported fixture)
    kf.new_project(env.session_factory)
    at = ok(AppTest.from_string(SCRIPT, default_timeout=60).run())
    labels = [e.proto.label for e in at.get("expander")]
    assert any("The whole way to Amazon" in label and "of 16 stages done" in label for label in labels)
