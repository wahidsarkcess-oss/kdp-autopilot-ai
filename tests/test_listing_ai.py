"""v0.19.1: OpenRouter drafts the listing's description, keywords and categories in the KDP Listing Builder.
OpenRouter is faked; nothing is contacted."""

from __future__ import annotations

import json

import pytest
import streamlit as st
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from kdp_autopilot.ai import openrouter as orc
from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import ListingVersion, ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.listing.rules import ListingRules
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import listing_ai
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services.bootstrap import bootstrap
from tests.test_openrouter import KEY, FakeOpenRouter
from tests.test_quality_ui import saved_version, widget

RULES = ListingRules()
GOOD = {"description": "A calm, practical guide to building a small garden pond in one season. " * 4,
        "keywords": ["small garden pond", "wildlife pond guide", "Small Garden Pond", "x" * 80, "pond liner tips"],
        "categories": ["Books > Crafts, Hobbies & Home > Gardening & Landscape Design"]}


def answer(data=GOOD, fenced=True) -> str:
    body = json.dumps(data)
    return f"Here is your listing:\n```json\n{body}\n```\nGood luck!" if fenced else body


# --- reading the answer ------------------------------------------------------------------------------------------

def test_answer_fills_the_three_fields_and_drops_what_breaks_the_rules():
    s = listing_ai.parse(answer(), RULES)
    assert s.description.startswith("A calm, practical guide")
    assert s.keywords == ["small garden pond", "wildlife pond guide", "pond liner tips"]  # duplicate and too long out
    assert any("over 50 characters" in n for n in s.notes)
    assert any("exists on KDP" in n for n in s.notes)
    assert listing_ai.parse(answer(fenced=False), RULES).categories == GOOD["categories"]


def test_too_many_keywords_and_categories_are_cut_to_the_rules_with_a_note():
    data = {**GOOD, "keywords": [f"pond word {i}" for i in range(12)], "categories": [f"Books > C{i}" for i in range(6)]}
    s = listing_ai.parse(answer(data), RULES)
    assert len(s.keywords) == RULES.keyword_slots and len(s.categories) == RULES.max_categories
    assert any("first 7 keywords" in n for n in s.notes) and any("first 3 categories" in n for n in s.notes)


def test_long_description_is_kept_but_flagged():
    s = listing_ai.parse(answer({**GOOD, "description": "word " * 1200}), RULES)
    assert len(s.description) > RULES.description_max_chars and any("shorten it" in n for n in s.notes)


@pytest.mark.parametrize("text", ["Sorry, I cannot help with that.", '{"keywords": ["a"]}', "", "{not json}"])
def test_unusable_answers_are_refused_plainly(text):
    with pytest.raises(listing_ai.ListingError):
        listing_ai.parse(text, RULES)


# --- the prompt -------------------------------------------------------------------------------------------------

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    yield ctx
    ctx.engine.dispose()
    reset_settings_cache()
    st.cache_resource.clear()


def test_prompt_uses_only_the_approved_text_and_the_listing_rules(env):
    _, version_id = saved_version(env)
    with session_scope(env.session_factory) as s:
        version = s.get(ManuscriptVersion, version_id)
        request = listing_ai.request_for(s, version, lst.load_rules(s))
        title = version.title
    assert f"Title: {title}" in request.prompt and "Chapters, each with the start of its text:" in request.prompt
    assert "up to 7 search phrases" in request.prompt and "up to 3 Amazon book category paths" in request.prompt
    assert "Never invent sales figures, rankings, bestseller status, awards, reviews" in request.system
    assert KEY not in request.prompt + request.system
    assert len(request.prompt.split()) < 4000  # excerpts only, never the whole book
    chapter_lines = [line for line in request.prompt.splitlines() if line[:1].isdigit() and ". " in line]
    assert chapter_lines and all(line.endswith(" …") for line in chapter_lines)  # each chapter is cut short
    # number, title (a few words) and at most EXCERPT_WORDS words of the chapter
    assert all(len(line.split()) <= listing_ai.EXCERPT_WORDS + 12 for line in chapter_lines)


# --- the Listing Builder ----------------------------------------------------------------------------------------

LISTING = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import kdp_pages
kdp_pages.render_listing_builder(bootstrap())
"""
LABEL = "Draft the description, keywords and categories with OpenRouter"


def test_listing_builder_offers_the_draft_only_when_openrouter_is_on(env):
    saved_version(env)
    at = AppTest.from_string(LISTING, default_timeout=120).run()
    assert not at.exception, at.exception
    assert LABEL not in [e.label for e in at.expander]  # key set, but OpenRouter is still off


def test_openrouter_draft_fills_the_form_and_the_owner_still_confirms_and_saves(env, monkeypatch):
    pid, _ = saved_version(env)
    with session_scope(env.session_factory) as s:
        orr.save_prefs(s, orr.OpenRouterPrefs(enabled=True))
    fake = FakeOpenRouter(content=answer())
    monkeypatch.setattr(orc, "urllib_transport", fake)
    at = AppTest.from_string(LISTING, default_timeout=120).run()
    assert not at.exception, at.exception
    assert LABEL in [e.label for e in at.expander] and fake.calls == []
    at.button(key="lb_openrouter").click().run()
    assert not at.exception, at.exception
    assert len(fake.calls) == 1 and fake.calls[0][3]["provider"]["max_price"]["completion"] == 0
    assert widget(at.text_area, "Book description").value.startswith("A calm, practical guide")
    assert widget(at.text_input, "Keyword 1").value == "small garden pond"
    assert "Gardening & Landscape Design" in widget(at.text_area, "Categories (one per line, up to 3)").value
    confirm = widget(at.checkbox, "I read the description and it describes this book accurately, with no claims "
                                  "the book cannot back up.")
    assert confirm.value is False  # the model's draft never ticks the owner's confirmation
    with session_scope(env.session_factory) as s:
        assert s.scalar(select(ListingVersion)) is None  # nothing saved by the model
        (row,) = orr.history(s)
    assert (row.task, row.status, row.free) == ("Marketing", "ok", True)

    widget(at.text_input, "Author or pen name (as on the cover)").set_value("Ama Mensah")
    widget(at.button, "Check and save listing").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        saved = s.scalar(select(ListingVersion))
        assert saved.project_id == pid and "small garden pond" in saved.data_json
        assert json.loads(saved.data_json)["description_confirmed"] is False


def test_a_bad_answer_changes_nothing(env, monkeypatch):
    saved_version(env)
    with session_scope(env.session_factory) as s:
        orr.save_prefs(s, orr.OpenRouterPrefs(enabled=True))
    monkeypatch.setattr(orc, "urllib_transport", FakeOpenRouter(content="I can't write listings."))
    at = AppTest.from_string(LISTING, default_timeout=120).run()
    before = widget(at.text_area, "Book description").value
    at.button(key="lb_openrouter").click().run()
    assert not at.exception, at.exception
    assert any("no listing in it" in e.value for e in at.error)
    assert widget(at.text_area, "Book description").value == before


def test_claude_draft_by_copy_and_paste_needs_no_openrouter_and_saves_nothing(env):
    saved_version(env)
    at = AppTest.from_string(LISTING, default_timeout=120).run()
    assert not at.exception, at.exception
    assert any("Write the listing:" in c.value for c in at.code)  # the prompt to copy
    box = widget(at.text_area, "Paste Claude's answer here")
    box.set_value("I can't write listings.")
    widget(at.button, "Put it in the form").click().run()
    assert any("no listing in it" in e.value for e in at.error)
    widget(at.text_area, "Paste Claude's answer here").set_value(answer())
    widget(at.button, "Put it in the form").click().run()
    assert not at.exception, at.exception
    assert widget(at.text_area, "Book description").value.startswith("A calm, practical guide")
    assert [widget(at.text_input, f"Keyword {n}").value for n in (1, 2, 3)] == \
        ["small garden pond", "wildlife pond guide", "pond liner tips"]
    assert widget(at.text_area, "Paste Claude's answer here").value == ""  # used, so not kept
    with session_scope(env.session_factory) as s:
        assert s.scalar(select(ListingVersion)) is None
    widget(at.button, "Remove the draft").click().run()
    assert not widget(at.text_area, "Book description").value.startswith("A calm, practical guide")
