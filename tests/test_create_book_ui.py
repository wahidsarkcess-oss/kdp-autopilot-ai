"""Headless test of the Create a book page: a new owner walks from a typed topic to downloadable files."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import quick_book as qb
from kdp_autopilot.services.bootstrap import bootstrap
from tests.test_quick_book import CHAPTER_TITLES, chapter_body, plan_json

SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import create_book_page
create_book_page.render_create_book(bootstrap())
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    yield ctx
    ctx.engine.dispose()


def widget(elements, label):
    return next(e for e in elements if e.label == label)


def ok(at: AppTest) -> AppTest:
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    return at


def test_new_owner_walks_from_topic_to_book_files(env):
    at = AppTest.from_string(SCRIPT, default_timeout=60).run()
    ok(at)
    assert "Step 1 of 6" in at.get("progress")[0].proto.text

    # Step 1: a typed topic with no research behind it.
    widget(at.text_input, "Topic").input("Small garden ponds").run()
    widget(at.button, "Start this book").click().run()
    assert any("Tick the box" in e.value for e in at.error)
    widget(at.checkbox, "Write the book without a market score").check().run()
    widget(at.button, "Start this book").click().run()
    ok(at)
    assert any("Book started" in s.value for s in at.success)
    assert "Plan the book" in at.get("progress")[0].proto.text

    # Step 2: one prompt, one answer.
    assert "Small garden ponds" in at.code[0].value
    widget(at.text_area, "Paste Claude's answer here").input(plan_json()).run()
    widget(at.button, "Save the plan").click().run()
    ok(at)
    assert any("Plan saved" in s.value for s in at.success)

    # Step 3: chapters in batches; the default batch for short chapters covers all four.
    assert "Write the chapters" in at.get("progress")[0].proto.text
    prompt = at.code[0].value
    assert all(f"# {t}" in prompt for t in CHAPTER_TITLES)
    answer = "Here you go!\n\n" + "\n\n".join(chapter_body(t) for t in CHAPTER_TITLES) + "\n\nHope this helps!"
    widget(at.text_area, "Paste Claude's answer here").input(answer).run()
    widget(at.button, "Save these chapters").click().run()
    ok(at)
    assert any("Saved:" in s.value for s in at.success)

    # Step 4: read and approve.
    assert "Read and approve" in at.get("progress")[0].proto.text
    assert widget(at.button, "Approve the text").disabled
    widget(at.checkbox, "I have read the book and I'm happy with the text").check().run()
    widget(at.button, "Approve the text").click().run()
    ok(at)

    # Step 5: author name and one click.
    assert "Make the book files" in at.get("progress")[0].proto.text
    widget(at.text_input, "Author name on the cover").input("Test Author").run()
    widget(at.button, "Make the book files").click().run()
    ok(at)
    assert any("Book files ready" in s.value for s in at.success)

    # Step 6: downloads and the way to KDP.
    assert "Get it ready for KDP" in at.get("progress")[0].proto.text
    downloads = [b for b in at.get("download_button")]
    assert len(downloads) >= 5
    text = " ".join(m.value for m in at.markdown)
    assert "Originality Guard" in text and "Publishing Manager" in text
    with session_scope(env.session_factory) as s:
        pid = s.query(Project).one().id
        assert qb.progress(s, pid).step == qb.STEP_DONE


def test_cut_off_chapter_is_explained_and_asked_again(env):
    with session_scope(env.session_factory) as s:
        pid = qb.start_book(s, topic="Small garden ponds", accept_unscored=True).id
        options = qb.PlanOptions(chapters=4, words_per_chapter=300)
        qb.apply_plan(s, pid, qb.plan_request(s, pid, options), plan_json(), options=options)
    at = AppTest.from_string(SCRIPT, default_timeout=60).run()
    ok(at)
    widget(at.selectbox, "Chapters per answer").set_value(2).run()
    first, second = CHAPTER_TITLES[:2]
    cut = chapter_body(second).rstrip()[:200].rstrip(" .") + " and then"
    widget(at.text_area, "Paste Claude's answer here").input(chapter_body(first) + "\n" + cut).run()
    widget(at.button, "Save these chapters").click().run()
    assert not at.exception, at.exception
    assert any(f"'{second}' stopped partway" in w.value for w in at.warning)
    assert f"# {second}" in at.code[0].value  # the next prompt asks for it again


def test_bad_plan_answer_shows_a_plain_reason(env):
    with session_scope(env.session_factory) as s:
        qb.start_book(s, topic="Small garden ponds", accept_unscored=True)
    at = AppTest.from_string(SCRIPT, default_timeout=60).run()
    widget(at.text_area, "Paste Claude's answer here").input("Sorry, I can't do that.").run()
    widget(at.button, "Save the plan").click().run()
    assert not at.exception, at.exception
    assert any("The plan was not saved" in e.value for e in at.error)


def test_short_chapters_can_be_asked_for_again_on_the_approve_step(env):
    with session_scope(env.session_factory) as s:
        pid = qb.start_book(s, topic="Small garden ponds", accept_unscored=True).id
        options = qb.PlanOptions(chapters=4, words_per_chapter=300)
        qb.apply_plan(s, pid, qb.plan_request(s, pid, options), plan_json(), options=options)
        ids = qb.next_chapter_ids(s, pid, 4)
        answer = "\n\n".join(chapter_body(t, words=300 if n else 40) for n, t in enumerate(CHAPTER_TITLES))
        qb.apply_chapters(s, pid, ids, qb.chapters_request(s, pid, ids), answer)
    at = AppTest.from_string(SCRIPT, default_timeout=60).run()
    assert not at.exception, at.exception
    assert "Read and approve" in at.get("progress")[0].proto.text
    assert any("need fixing" in e.value for e in at.error)
    assert "An earlier draft of this chapter was not usable" in at.code[0].value
    widget(at.text_area, "Paste Claude's new answer here").input(chapter_body(CHAPTER_TITLES[0])).run()
    widget(at.button, "Save the new text").click().run()
    ok(at)
    assert any(f"Saved: '{CHAPTER_TITLES[0]}'" in s.value for s in at.success)
    assert widget(at.checkbox, "I have read the book and I'm happy with the text")
