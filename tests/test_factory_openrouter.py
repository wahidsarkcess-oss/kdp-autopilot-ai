"""v0.19.2: Book Factory stages with OpenRouter. OpenRouter is faked; nothing is contacted."""

from __future__ import annotations

from decimal import Decimal

import pytest
import streamlit as st
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from kdp_autopilot.ai import openrouter as orc
from kdp_autopilot.ai.base import ProviderKind
from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import AIUsage, BookIdea, GenerationRecord
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import GenerationStage, GenerationStatus, RevisionSource
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services.bootstrap import bootstrap
from tests.book_data import chapter_text, concepts_json, seed_scored_niche
from tests.test_book_factory import build_to_briefs, chapter_ids
from tests.test_openrouter import KEY, PAID, FakeOpenRouter, load_list


def settings(tmp_path, **over) -> Settings:
    return Settings(**{"environment": "test", "data_dir": tmp_path / "data", "openrouter_api_key": KEY, **over})


@pytest.fixture
def project_id(session_factory):
    niche_id = seed_scored_niche(session_factory)
    with session_scope(session_factory) as s:
        return bf.create_project(s, niche_id).id


def turn_on(factory, **over):
    with session_scope(factory) as s:
        orr.save_prefs(s, orr.OpenRouterPrefs(enabled=True, **over))


def test_stages_map_to_planning_and_writing():
    assert bf.openrouter_task(GenerationStage.CONCEPTS) == orr.Task.BOOK_PLANNING
    assert bf.openrouter_task(GenerationStage.CHAPTER_BRIEFS) == orr.Task.BOOK_PLANNING
    assert bf.openrouter_task(GenerationStage.CHAPTER) == orr.Task.WRITING


def test_concepts_with_openrouter_go_through_the_same_checks(tmp_path, session_factory, project_id):
    turn_on(session_factory)
    fake = FakeOpenRouter(content=concepts_json())
    rid, warnings = bf.generate_openrouter(session_factory, settings(tmp_path), project_id,
                                           GenerationStage.CONCEPTS, transport=fake)
    assert warnings == () and len(fake.calls) == 1
    assert fake.calls[0][3]["provider"]["max_price"]["prompt"] == 0  # free first
    with session_scope(session_factory) as s:
        record = s.get(GenerationRecord, rid)
        assert (record.status, record.provider) == (GenerationStatus.COMPLETED, "openrouter")
        assert s.query(BookIdea).filter_by(project_id=project_id).count() == 5
        usage = s.scalars(select(AIUsage)).all()
        assert [(u.provider, u.operation) for u in usage] == [("openrouter", "openrouter.book_planning")]
        assert orr.history(s)[0].task == "Book planning"


def test_a_refused_answer_is_stored_as_failed(tmp_path, session_factory, project_id):
    turn_on(session_factory)
    rid, _ = bf.generate_openrouter(session_factory, settings(tmp_path), project_id, GenerationStage.CONCEPTS,
                                    transport=FakeOpenRouter(content="Sorry, I can't."))
    with session_scope(session_factory) as s:
        assert s.get(GenerationRecord, rid).status == GenerationStatus.FAILED


def test_openrouter_down_is_recorded_not_raised(tmp_path, session_factory, project_id):
    turn_on(session_factory)
    rid, _ = bf.generate_openrouter(session_factory, settings(tmp_path), project_id, GenerationStage.CONCEPTS,
                                    transport=FakeOpenRouter(status=429))
    with session_scope(session_factory) as s:
        record = s.get(GenerationRecord, rid)
        assert record.status == GenerationStatus.FAILED and "rate limit" in record.error
        assert orr.history(s)[0].status == "failed"


def test_refused_by_the_rules_stores_nothing_and_sends_nothing(tmp_path, session_factory, project_id):
    fake = FakeOpenRouter(content=concepts_json())
    with pytest.raises(bf.FactoryError, match="turned off"):
        bf.generate_openrouter(session_factory, settings(tmp_path), project_id, GenerationStage.CONCEPTS,
                               transport=fake)
    load_list(session_factory)
    turn_on(session_factory, free_only=False, paid_enabled=True, budget_usd=Decimal("5"), default_model=PAID)
    paid = settings(tmp_path, external_ai_enabled=True, max_external_api_spend_usd=Decimal("5"))
    with pytest.raises(bf.FactoryError, match="confirmation"):
        bf.generate_openrouter(session_factory, paid, project_id, GenerationStage.CONCEPTS, transport=fake)
    with pytest.raises(bf.FactoryError):  # later stages stay gated in order
        bf.generate_openrouter(session_factory, paid, project_id, GenerationStage.OUTLINE, confirmed=True,
                               transport=fake)
    assert fake.calls == []
    with session_scope(session_factory) as s:
        assert s.query(GenerationRecord).count() == 0
    rid, _ = bf.generate_openrouter(session_factory, paid, project_id, GenerationStage.CONCEPTS, confirmed=True,
                                    transport=FakeOpenRouter(content=concepts_json(), cost="0.002"))
    with session_scope(session_factory) as s:
        assert s.get(GenerationRecord, rid).status == GenerationStatus.COMPLETED
        assert orr.openrouter_spend_usd(s) == Decimal("0.002")


def test_chapter_with_openrouter_is_ai_written(tmp_path, session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    turn_on(session_factory)
    cid = chapter_ids(session_factory, project_id)[0]
    bf.generate_openrouter(session_factory, settings(tmp_path), project_id, GenerationStage.CHAPTER, chapter_id=cid,
                           transport=FakeOpenRouter(content=chapter_text("Stage 1")))
    with session_scope(session_factory) as s:
        rev = ms.latest_revision(s, cid)
        assert rev.source == RevisionSource.OLLAMA and rev.generation_id is not None  # the "app-run AI" class
        assert s.get(GenerationRecord, rev.generation_id).provider == "openrouter"
        assert orr.history(s)[0].task == "Writing"


# --- the page ---------------------------------------------------------------------------------------------------

FACTORY = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import factory_pages
factory_pages.render_book_factory(bootstrap())
"""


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


def test_book_factory_offers_openrouter_when_on_and_runs_a_stage(env, monkeypatch):
    niche_id = seed_scored_niche(env.session_factory)
    with session_scope(env.session_factory) as s:
        pid = bf.create_project(s, niche_id).id
    at = AppTest.from_string(FACTORY, default_timeout=120).run()
    assert not at.exception, at.exception
    from kdp_autopilot.ai.base import PROVIDER_LABELS

    label = PROVIDER_LABELS[ProviderKind.OPENROUTER]
    assert label not in [str(o) for o in at.radio(key="factory_provider").options]  # key set, still off

    turn_on(env.session_factory)
    fake = FakeOpenRouter(content=concepts_json())
    monkeypatch.setattr(orc, "urllib_transport", fake)
    at = AppTest.from_string(FACTORY, default_timeout=120).run()
    assert label in [str(o) for o in at.radio(key="factory_provider").options]
    at.radio(key="factory_provider").set_value(ProviderKind.OPENROUTER).run()
    assert not at.exception, at.exception
    assert any("Book planning model: openrouter/free (free)" in c.value for c in at.caption)
    button = at.button(key="gen_concepts")
    assert button.label == "Generate 5 concepts with OpenRouter" and fake.calls == []
    button.click().run()
    assert not at.exception, at.exception
    assert len(fake.calls) == 1
    with session_scope(env.session_factory) as s:
        assert s.query(BookIdea).filter_by(project_id=pid).count() == 5
