"""OpenRouter AI Model Manager (v0.19). Every OpenRouter call is faked: no test contacts OpenRouter."""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from types import SimpleNamespace

import pytest
import streamlit as st
from pydantic import ValidationError
from sqlalchemy import select, text
from streamlit.testing.v1 import AppTest

from kdp_autopilot.ai import openrouter as orc
from kdp_autopilot.ai.base import CostLimitExceeded, GenerationRequest, ProviderError, ProviderKind, \
    ProviderUnavailable
from kdp_autopilot.config import Settings, load_settings, reset_settings_cache
from kdp_autopilot.db.models import AIUsage, AuditLog, ChapterRevision, GenerationRecord
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import RevisionSource
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services import quality as qc
from kdp_autopilot.services import quick_book as qb
from kdp_autopilot.services.bootstrap import bootstrap
from tests.test_quick_book import CHAPTER_TITLES, chapter_body, plan

KEY = "sk-or-v1-TESTKEY-0123456789abcdef-not-real"
REQ = GenerationRequest("test", "You are a careful writer.", "Write one short paragraph about ponds.")
PAID = "vendor/paid-model"
FREE = "vendor/free-model:free"


def model_list(*extra) -> dict:
    return {"data": [
        {"id": FREE, "name": "Free model", "context_length": 32000,
         "pricing": {"prompt": "0", "completion": "0", "request": "0"}},
        {"id": PAID, "name": "Paid model", "context_length": 128000,
         "pricing": {"prompt": "0.000001", "completion": "0.000002", "request": "0"}},
        {"id": "vendor/variable", "name": "Variable", "pricing": {"prompt": "-1", "completion": "-1", "request": "0"}},
        {"id": "vendor/no-request-price", "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "vendor/no-pricing"},
        {"id": "vendor/garbage", "pricing": {"prompt": "abc", "completion": "0", "request": "0"}},
        {"id": "bad id with spaces", "pricing": {"prompt": "0", "completion": "0", "request": "0"}},
        "not a dict",
        *extra,
    ]}


class FakeOpenRouter:
    """Records every call; answers like OpenRouter."""

    def __init__(self, *, status=200, model=None, cost="0", content="A calm paragraph about ponds.",
                 finish="stop", raw=None, error=None):
        self.calls: list[tuple[str, str, dict, dict | None]] = []
        self.status, self.model, self.cost, self.content = status, model, cost, content
        self.finish, self.raw, self.error = finish, raw, error

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers), body))
        if self.error:
            raise self.error
        if url.endswith("/models"):
            return 200, json.dumps(model_list()).encode()
        if self.raw is not None:
            return self.status, self.raw
        if self.status >= 400:
            return self.status, json.dumps({"error": {"code": self.status,
                                                      "message": f"bad key {KEY} refused"}}).encode()
        usage = {"prompt_tokens": 40, "completion_tokens": 12}
        if self.cost is not None:
            usage["cost"] = self.cost
        return 200, json.dumps({"id": "gen-1", "model": self.model or body["model"],
                                "choices": [{"message": {"role": "assistant", "content": self.content},
                                             "finish_reason": self.finish}], "usage": usage}).encode()


def settings_with(tmp_path, **over) -> Settings:
    base = {"environment": "test", "data_dir": tmp_path / "data", "openrouter_api_key": KEY}
    base.update(over)
    return Settings(**base)


def set_prefs(factory, **over) -> orr.OpenRouterPrefs:
    with session_scope(factory) as s:
        return orr.save_prefs(s, orr.OpenRouterPrefs(**{"enabled": True, **over}))


def load_list(factory):
    with session_scope(factory) as s:
        orr.save_catalogue(s, orc.parse_models(model_list()))


# --- free or not -------------------------------------------------------------------------------------------------

def test_only_exactly_zero_known_prices_count_as_free():
    models = {m.id: m for m in orc.parse_models(model_list())}
    assert models[FREE].is_free and models[FREE].estimate_usd(1000, 1000) == 0
    assert not models[PAID].is_free and models[PAID].estimate_usd(1000, 500) == Decimal("0.002")
    for unknown in ("vendor/variable", "vendor/no-request-price", "vendor/no-pricing", "vendor/garbage"):
        assert not models[unknown].is_free, unknown  # unknown pricing is never free
        assert not models[unknown].pricing_known and models[unknown].estimate_usd(10, 10) is None
    assert "bad id with spaces" not in models
    with pytest.raises(ProviderError, match="unexpected shape"):
        orc.parse_models({"models": []})


def test_cached_list_round_trips_and_keeps_unknown_prices_unknown(session_factory):
    load_list(session_factory)
    with session_scope(session_factory) as s:
        cat = orr.load_catalogue(s)
    assert cat.fetched_at is not None and {m.id for m in cat.free} == {FREE}
    assert cat.get("vendor/variable").prompt_price is None
    assert orr.is_free_model(orc.FREE_ROUTER, cat) and not orr.is_free_model("vendor/unlisted", cat)


# --- the client ------------------------------------------------------------------------------------------------

def test_free_request_caps_price_at_zero_never_names_fallbacks_and_sends_the_key_only_there():
    fake = FakeOpenRouter()
    provider = orc.OpenRouterProvider(KEY, orc.ChatOptions(FREE, free_only=True, max_output_tokens=500), fake)
    result = provider.generate(REQ)
    provider.list_models()
    (m1, url1, h1, body), (m2, url2, h2, none) = fake.calls
    assert (m1, url1) == ("POST", "https://openrouter.ai/api/v1/chat/completions")
    assert h1["Authorization"] == f"Bearer {KEY}"
    assert body["provider"] == {"max_price": {"prompt": 0, "completion": 0, "request": 0}}
    assert "models" not in body and "route" not in body  # no fallback models: nothing can switch to a paid one
    assert body["model"] == FREE and body["max_tokens"] == 500 and body["messages"][0]["role"] == "system"
    assert KEY not in json.dumps(body)  # the key is never in the prompt
    assert (m2, url2, none) == ("GET", "https://openrouter.ai/api/v1/models", None)
    assert "Authorization" not in h2  # the public list is fetched without the key
    assert result.provider == ProviderKind.OPENROUTER and result.text == "A calm paragraph about ponds."
    assert (result.input_tokens, result.output_tokens, result.cost_microusd) == (40, 12, 0)
    assert result.details["cost_confirmed"] is True and KEY not in repr(provider)


def test_paid_request_has_no_price_cap_and_reports_the_real_cost():
    fake = FakeOpenRouter(cost="0.0012345")
    result = orc.OpenRouterProvider(KEY, orc.ChatOptions(PAID, free_only=False), fake).generate(REQ)
    assert "provider" not in fake.calls[0][3]
    assert result.cost_microusd == 1235 and result.details["confirmed_cost_usd"] == "0.0012345"
    missing = orc.OpenRouterProvider(KEY, orc.ChatOptions(PAID, free_only=False),
                                     FakeOpenRouter(cost=None)).generate(REQ)
    assert missing.cost_microusd == 0 and missing.details["cost_confirmed"] is False


@pytest.mark.parametrize("status,phrase", [(401, "refused the key"), (402, "no credit"), (429, "rate limit"),
                                           (500, "HTTP 500")])
def test_errors_are_plain_and_never_contain_the_key(status, phrase):
    with pytest.raises(ProviderError) as exc:
        orc.OpenRouterProvider(KEY, orc.ChatOptions(FREE, True), FakeOpenRouter(status=status)).generate(REQ)
    assert phrase in str(exc.value) and KEY not in str(exc.value) and "sk-or" not in str(exc.value)


@pytest.mark.parametrize("fake,phrase", [
    (FakeOpenRouter(error=TimeoutError()), "did not answer"),
    (FakeOpenRouter(error=OSError(f"connect failed token={KEY}")), "could not be reached"),
    (FakeOpenRouter(raw=b"<html>"), "not valid JSON"),
    (FakeOpenRouter(content="   "), "empty answer"),
])
def test_network_and_reply_failures_become_provider_errors(fake, phrase):
    with pytest.raises(ProviderError) as exc:
        orc.OpenRouterProvider(KEY, orc.ChatOptions(FREE, True), fake).generate(REQ)
    assert phrase in str(exc.value) and KEY not in str(exc.value)


def test_no_key_no_request_and_only_openrouter_urls():
    fake = FakeOpenRouter()
    with pytest.raises(ProviderUnavailable, match="No OpenRouter key"):
        orc.OpenRouterProvider(None, orc.ChatOptions(FREE, True), fake).generate(REQ)
    assert fake.calls == []
    with pytest.raises(ProviderUnavailable, match="Choose an OpenRouter model"):
        orc.OpenRouterProvider(KEY, orc.ChatOptions("no-slash", True), fake)
    with pytest.raises(ProviderError, match="only to OpenRouter"):
        orc.urllib_transport("GET", "https://example.com/api/v1/models", {}, None, 1)
    with pytest.raises(ProviderError, match="only to OpenRouter"):
        orc.urllib_transport("GET", "https://openrouter.ai.evil.example/api/v1/models", {}, None, 1)


def test_cut_off_answer_is_marked():
    result = orc.OpenRouterProvider(KEY, orc.ChatOptions(FREE, True), FakeOpenRouter(finish="length")).generate(REQ)
    assert result.details["truncated"] is True


# --- the key ---------------------------------------------------------------------------------------------------

def test_key_comes_from_the_documented_secret_and_is_never_shown(tmp_path):
    s = load_settings(env={"OPENROUTER_API_KEY": f"  {KEY} "})
    assert s.openrouter_api_key.get_secret_value() == KEY
    assert KEY not in repr(s) and KEY not in str(s.model_dump()) and KEY not in json.dumps(s.public_summary())
    assert load_settings(env={"KDP_OPENROUTER_API_KEY": KEY}).openrouter_api_key.get_secret_value() == KEY
    assert load_settings(env={}).openrouter_api_key is None


# --- preferences -----------------------------------------------------------------------------------------------

def test_defaults_are_off_free_only_no_paid_and_zero_budget(session_factory):
    with session_scope(session_factory) as s:
        prefs = orr.load_prefs(s)
    assert (prefs.enabled, prefs.free_only, prefs.paid_enabled, prefs.budget_usd, prefs.default_model) == \
        (False, True, False, Decimal(0), orc.FREE_ROUTER)
    assert prefs.model_for(orr.Task.WRITING) == orc.FREE_ROUTER


def test_paid_cannot_be_on_with_free_only_and_bad_ids_are_refused():
    with pytest.raises(ValidationError, match="free-only"):
        orr.OpenRouterPrefs(free_only=True, paid_enabled=True)
    with pytest.raises(ValidationError):
        orr.OpenRouterPrefs(default_model="not a model")
    with pytest.raises(ValidationError):
        orr.OpenRouterPrefs(task_models={orr.Task.WRITING: "bad model;rm"})
    with pytest.raises(ValidationError):
        orr.OpenRouterPrefs(budget_usd=Decimal("-1"))
    prefs = orr.OpenRouterPrefs(task_models={orr.Task.WRITING: FREE, orr.Task.EDITING: "  "})
    assert prefs.model_for(orr.Task.WRITING) == FREE and prefs.model_for(orr.Task.EDITING) == orc.FREE_ROUTER


def test_broken_stored_prefs_fall_back_to_the_safe_defaults(session_factory):
    with session_scope(session_factory) as s:
        orr.save_prefs(s, orr.OpenRouterPrefs(enabled=True))
        s.execute(text("UPDATE user_settings SET value = :v WHERE key = :k"),
                  {"v": json.dumps({"enabled": True, "free_only": True, "paid_enabled": True}), "k": orr.PREFS_KEY})
    with session_scope(session_factory) as s:
        prefs = orr.load_prefs(s)
    assert not prefs.enabled and prefs.free_only and not prefs.paid_enabled


# --- the guard -------------------------------------------------------------------------------------------------

def test_without_key_or_switched_off_nothing_can_run(tmp_path, session_factory):
    with session_scope(session_factory) as s:
        no_key = orr.plan(s, settings_with(tmp_path, openrouter_api_key=None), orr.Task.WRITING, REQ,
                          orr.OpenRouterPrefs(enabled=True))
        off = orr.plan(s, settings_with(tmp_path), orr.Task.WRITING, REQ, orr.OpenRouterPrefs())
    assert "No OpenRouter key" in no_key.blocked and "turned off" in off.blocked


def test_free_only_blocks_paid_and_unknown_models(tmp_path, session_factory):
    load_list(session_factory)
    settings = settings_with(tmp_path)
    with session_scope(session_factory) as s:
        free = orr.plan(s, settings, orr.Task.WRITING, REQ, orr.OpenRouterPrefs(enabled=True, default_model=FREE))
        router = orr.plan(s, settings, orr.Task.WRITING, REQ, orr.OpenRouterPrefs(enabled=True))
        paid = orr.plan(s, settings, orr.Task.WRITING, REQ, orr.OpenRouterPrefs(enabled=True, default_model=PAID))
        unknown = orr.plan(s, settings, orr.Task.WRITING, REQ,
                           orr.OpenRouterPrefs(enabled=True, default_model="vendor/variable"))
        unlisted = orr.plan(s, settings, orr.Task.WRITING, REQ,
                            orr.OpenRouterPrefs(enabled=True, default_model="vendor/unlisted:free"))
    assert free.allowed and free.free and free.estimated_usd == 0 and not free.needs_confirmation
    assert router.allowed and router.free
    assert not paid.allowed and "paid model" in paid.blocked and not paid.free
    assert not unknown.allowed and "not known" in unknown.blocked and not unknown.free
    assert not unlisted.allowed and not unlisted.free  # a ':free' name alone does not make a model free


def paid_settings(tmp_path, cap="5"):
    return settings_with(tmp_path, external_ai_enabled=True, max_external_api_spend_usd=Decimal(cap))


def test_paid_needs_every_lock_open(tmp_path, session_factory):
    load_list(session_factory)
    open_prefs = orr.OpenRouterPrefs(enabled=True, free_only=False, paid_enabled=True, budget_usd=Decimal("2"),
                                     default_model=PAID)
    with session_scope(session_factory) as s:
        off = orr.plan(s, paid_settings(tmp_path), orr.Task.WRITING, REQ,
                       open_prefs.model_copy(update={"paid_enabled": False}))
        zero = orr.plan(s, paid_settings(tmp_path), orr.Task.WRITING, REQ,
                        open_prefs.model_copy(update={"budget_usd": Decimal(0)}))
        app_lock = orr.plan(s, settings_with(tmp_path), orr.Task.WRITING, REQ, open_prefs)
        unknown = orr.plan(s, paid_settings(tmp_path), orr.Task.WRITING, REQ,
                           open_prefs.model_copy(update={"default_model": "vendor/variable"}))
        ok = orr.plan(s, paid_settings(tmp_path), orr.Task.WRITING, REQ, open_prefs)
    assert "Paid requests are off" in off.blocked and "Paid requests are off" in zero.blocked
    assert "KDP_EXTERNAL_AI_ENABLED" in app_lock.blocked
    assert "not known" in unknown.blocked
    assert ok.allowed and ok.needs_confirmation and ok.estimated_usd > 0


def test_paid_request_without_confirmation_sends_nothing(tmp_path, session_factory):
    load_list(session_factory)
    set_prefs(session_factory, free_only=False, paid_enabled=True, budget_usd=Decimal("2"), default_model=PAID)
    fake = FakeOpenRouter(cost="0.001")
    with pytest.raises(CostLimitExceeded, match="confirmation"):
        orr.generate(session_factory, paid_settings(tmp_path), orr.Task.WRITING, REQ, transport=fake)
    assert fake.calls == []
    out = orr.generate(session_factory, paid_settings(tmp_path), orr.Task.WRITING, REQ, confirmed=True,
                       transport=fake)
    assert len(fake.calls) == 1 and out.result.cost_microusd == 1000
    with session_scope(session_factory) as s:
        assert orr.openrouter_spend_usd(s) == Decimal("0.001")
        row = s.scalars(select(AIUsage)).one()
        assert (row.provider, row.operation, row.is_external, row.model) == \
            ("openrouter", "openrouter.writing", True, PAID)
        use = orr.usage(s)
    assert (use.requests, use.paid_requests, use.free_requests, use.unconfirmed_requests) == (1, 1, 0, 0)
    assert use.remaining_usd == Decimal("1.999")


def test_unreported_cost_counts_the_estimate_and_budget_stops_the_next_request(tmp_path, session_factory):
    load_list(session_factory)
    big = GenerationRequest("t", "s", "x" * 3000)
    set_prefs(session_factory, free_only=False, paid_enabled=True, budget_usd=Decimal("0.02"), default_model=PAID,
              max_output_tokens=8192)
    with session_scope(session_factory) as s:
        estimate = orr.plan(s, paid_settings(tmp_path), orr.Task.WRITING, big).estimated_usd
    out = orr.generate(session_factory, paid_settings(tmp_path), orr.Task.WRITING, big, confirmed=True,
                       transport=FakeOpenRouter(cost=None))
    assert Decimal(out.result.cost_microusd) / orc.MICRO == estimate  # the most it could have cost
    with session_scope(session_factory) as s:
        assert orr.usage(s).unconfirmed_requests == 1
        again = orr.plan(s, paid_settings(tmp_path), orr.Task.WRITING, big)
    assert not again.allowed and "go over your OpenRouter budget" in again.blocked
    fake = FakeOpenRouter()
    with pytest.raises(ProviderUnavailable, match="budget"):
        orr.generate(session_factory, paid_settings(tmp_path), orr.Task.WRITING, big, confirmed=True, transport=fake)
    assert fake.calls == []


def test_failed_request_is_in_the_history_and_costs_nothing(tmp_path, session_factory):
    set_prefs(session_factory)
    with pytest.raises(ProviderError):
        orr.generate(session_factory, settings_with(tmp_path), orr.Task.EDITING, REQ,
                     transport=FakeOpenRouter(status=429))
    with session_scope(session_factory) as s:
        assert s.scalars(select(AIUsage)).all() == []
        (row,) = orr.history(s)
        use = orr.usage(s)
    assert (row.status, row.task, row.free) == ("failed", "Editing", True) and "rate limit" in row.note
    assert KEY not in row.note and (use.requests, use.failed) == (0, 1)


def test_a_different_model_or_a_cost_on_a_free_request_is_flagged(tmp_path, session_factory):
    load_list(session_factory)
    set_prefs(session_factory, default_model=FREE)
    out = orr.generate(session_factory, settings_with(tmp_path), orr.Task.WRITING, REQ,
                       transport=FakeOpenRouter(model=PAID, cost="0.0005"))
    joined = " ".join(out.warnings)
    assert f"answered with '{PAID}'" in joined and "reported a cost" in joined
    with session_scope(session_factory) as s:
        assert orr.openrouter_spend_usd(s) == Decimal("0.0005")  # recorded, never hidden
        assert "instead of" in orr.history(s)[0].note
    set_prefs(session_factory)  # the free router
    routed = orr.generate(session_factory, settings_with(tmp_path), orr.Task.WRITING, REQ,
                          transport=FakeOpenRouter(model="vendor/some-model"))
    assert any("does not show as free" in w for w in routed.warnings)
    fine = orr.generate(session_factory, settings_with(tmp_path), orr.Task.WRITING, REQ,
                        transport=FakeOpenRouter(model=FREE))
    assert fine.warnings == ()


def test_the_key_is_never_stored_or_logged(tmp_path, session_factory, caplog):
    caplog.set_level(logging.DEBUG)
    load_list(session_factory)
    set_prefs(session_factory)
    orr.generate(session_factory, settings_with(tmp_path), orr.Task.WRITING, REQ, transport=FakeOpenRouter())
    with pytest.raises(ProviderError):
        orr.generate(session_factory, settings_with(tmp_path), orr.Task.WRITING, REQ,
                     transport=FakeOpenRouter(status=401))
    with session_scope(session_factory) as s:
        dump = []
        for (name,) in s.execute(text("SELECT name FROM sqlite_master WHERE type='table'")):
            dump += [str(r) for r in s.execute(text(f'SELECT * FROM "{name}"'))]
    everything = "\n".join(dump) + caplog.text
    assert KEY not in everything and "TESTKEY" not in everything


# --- in the book workflow --------------------------------------------------------------------------------------

@pytest.fixture
def started(session_factory):
    with session_scope(session_factory) as s:
        return qb.start_book(s, topic="Small garden ponds", accept_unscored=True).id


def test_openrouter_chapters_count_as_ai_written_and_are_named(tmp_path, session_factory, started):
    plan(session_factory, started)
    with session_scope(session_factory) as s:
        for title in CHAPTER_TITLES:
            ids = qb.next_chapter_ids(s, started, 1)
            request = qb.chapters_request(s, started, ids)
            qb.apply_chapters(s, started, ids, request, chapter_body(title), provider=ProviderKind.OPENROUTER,
                              model=FREE)
        revs = s.scalars(select(ChapterRevision)).all()
        assert revs and all(r.source == RevisionSource.OLLAMA for r in revs)  # the "app-run AI model" class
        assert {g.provider for g in s.scalars(select(GenerationRecord)).all()} >= {"openrouter"}
        assert s.scalars(select(AIUsage)).all() == []  # recorded only when the request is made, never twice
        version = qb.approve_text(s, started, confirmed=True, flags_acknowledged=True)
        data, _, _ = qc.build_input(s, version)
    assert data.ai_tools == frozenset({"openrouter"})
    from kdp_autopilot.quality.checks import check_ai_disclosure

    assert "chapter text from: openrouter" in str(check_ai_disclosure(data))


def test_openrouter_fixes_are_labelled_as_openrouter():
    from kdp_autopilot.quality.checks import revision_tool

    assert revision_tool(RevisionSource.OLLAMA, "openrouter") == "openrouter"
    assert revision_tool(RevisionSource.OLLAMA, None, "Writing check: 2 sentence(s) fixed by OpenRouter (x)") \
        == "openrouter"
    assert revision_tool(RevisionSource.MANUAL_CLAUDE, None, "fixed by Claude") == "manual claude"
    assert revision_tool(RevisionSource.OWNER_EDIT, "openrouter") == "owner edit"


def test_ai_status_names_openrouter_state(session_factory):
    from kdp_autopilot.services import studio as sd

    base = dict(cloud_mode=True, external_ai_enabled=False, max_external_api_spend_usd=0)
    with session_scope(session_factory) as s:
        keyed = SimpleNamespace(openrouter_api_key="set", **base)
        assert {a.name: a.status for a in sd.ai_status(s, keyed).services}["OpenRouter"] == sd.OFF
        orr.save_prefs(s, orr.OpenRouterPrefs(enabled=True))
        status = {a.name: a for a in sd.ai_status(s, keyed).services}["OpenRouter"]
    assert status.status == sd.ACTIVE and "free models only" in status.detail


# --- screens ---------------------------------------------------------------------------------------------------

SETTINGS_PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import model_manager
model_manager.render_model_manager(bootstrap())
"""


@pytest.fixture
def app_env(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    yield monkeypatch
    reset_settings_cache()
    st.cache_resource.clear()


def test_model_manager_without_a_key_explains_the_secret_and_never_asks_for_it(app_env):
    at = AppTest.from_string(SETTINGS_PAGE, default_timeout=60).run()
    assert not at.exception, at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Key (OPENROUTER_API_KEY)"] == "Not set" and metrics["OpenRouter"] == "Off"
    assert metrics["Mode"] == "Free only" and metrics["Spent (USD)"] == "0"
    assert any("OPENROUTER_API_KEY" in i.value for i in at.info)
    assert all("key" not in t.label.lower() for t in at.text_input)  # no box to type a key into
    assert at.button(key="mm_test").disabled


def test_model_manager_turns_on_and_saves_task_models_without_storing_the_key(app_env):
    app_env.setenv("OPENROUTER_API_KEY", KEY)
    at = AppTest.from_string(SETTINGS_PAGE, default_timeout=60).run()
    assert {m.label: m.value for m in at.metric}["Key (OPENROUTER_API_KEY)"] == "Set"
    at.toggle(key="mm_enabled").set_value(True).run()
    at.button(key="mm_save_switches").click().run()
    assert not at.exception, at.exception
    at.text_input(key="mm_custom").set_value(FREE).run()
    at.button(key="mm_save_models").click().run()
    assert not at.exception, at.exception
    ctx = bootstrap()
    with session_scope(ctx.session_factory) as s:
        prefs = orr.load_prefs(s)
        stored = " ".join(v for (v,) in s.execute(text("SELECT value FROM user_settings")))
        audit = " ".join(d or "" for d in s.scalars(select(AuditLog.details)))
    assert prefs.enabled and prefs.free_only and prefs.default_model == FREE
    assert KEY not in stored and KEY not in audit
    assert KEY not in "\n".join(str(e) for e in at.main)


CREATE_PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import create_book_page
create_book_page.render_create_book(bootstrap())
"""


class BookAnswers(FakeOpenRouter):
    """Answers the plan request with a plan and a chapter request with that chapter."""

    def __call__(self, method, url, headers, body, timeout):
        from tests.test_quick_book import plan_json

        prompt = body["messages"][1]["content"] if body else ""
        title = next((t for t in CHAPTER_TITLES if f"# {t}" in prompt), None)
        self.content = chapter_body(title) if title else plan_json()
        return super().__call__(method, url, headers, body, timeout)


def test_create_a_book_offers_openrouter_only_when_ready_and_runs_through_the_same_checks(app_env):
    from tests.test_quick_book import plan_json  # noqa: F401 - used by BookAnswers

    ctx = bootstrap()
    with session_scope(ctx.session_factory) as s:
        qb.start_book(s, topic="Small garden ponds", accept_unscored=True)
    at = AppTest.from_string(CREATE_PAGE, default_timeout=60).run()
    assert [str(o) for o in at.radio(key="cb_how_plan").options] == \
        ["Claude, by copy and paste (free, no API)", "Ollama on this computer (free, runs by itself)"]

    app_env.setenv("OPENROUTER_API_KEY", KEY)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap()
    with session_scope(ctx.session_factory) as s:
        orr.save_prefs(s, orr.OpenRouterPrefs(enabled=True))
    fake = BookAnswers()
    app_env.setattr(orc, "urllib_transport", fake)
    at = AppTest.from_string(CREATE_PAGE, default_timeout=60).run()
    assert "OpenRouter (free models first)" in [str(o) for o in at.radio(key="cb_how_plan").options]
    at.radio(key="cb_how_plan").set_value(ProviderKind.OPENROUTER).run()
    assert any("openrouter/free" in c.value and "(free)" in c.value for c in at.caption)
    assert fake.calls == []  # nothing is sent before the button is pressed
    at.button(key="cb_plan_openrouter").click().run()
    assert not at.exception, at.exception
    assert any("Plan saved" in s.value for s in at.success), [e.value for e in at.error]
    assert len(fake.calls) == 1 and fake.calls[0][3]["provider"]["max_price"]["prompt"] == 0

    at.radio(key="cb_how_write").set_value(ProviderKind.OPENROUTER).run()
    at.button(key="cb_write_openrouter").click().run()
    assert not at.exception, at.exception
    assert any(f"Saved: '{CHAPTER_TITLES[0]}'" in s.value for s in at.success)
    assert len(fake.calls) == 2  # one chapter per press
    with session_scope(ctx.session_factory) as s:
        hist = orr.history(s)
        records = s.scalars(select(GenerationRecord)).all()
    assert [h.task for h in hist] == ["Writing", "Book planning"] and all(h.status == "ok" for h in hist)
    assert {r.provider for r in records} == {"openrouter"}


def test_a_reply_naming_the_free_router_itself_is_not_flagged(tmp_path, session_factory):
    set_prefs(session_factory)
    out = orr.generate(session_factory, settings_with(tmp_path), orr.Task.WRITING, REQ,
                       transport=FakeOpenRouter(model=orc.FREE_ROUTER))
    assert out.warnings == ()


# --- one safe second try -----------------------------------------------------------------------------------------

class Stumbles(FakeOpenRouter):
    """Fails the first time for a passing reason, then answers."""

    def __init__(self, first: int):
        super().__init__()
        self.first = first

    def __call__(self, *args):
        self.status = self.first if not self.calls else 200
        return super().__call__(*args)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_a_free_request_is_tried_once_more(status):
    fake = Stumbles(status)
    result = orc.OpenRouterProvider(KEY, orc.ChatOptions(FREE, free_only=True), fake).generate(REQ)
    assert result.text == "A calm paragraph about ponds." and len(fake.calls) == 2


@pytest.mark.parametrize(("model", "free", "status"), [(PAID, False, 429), (PAID, False, 500), (FREE, True, 401), (FREE, True, 402)])
def test_paid_requests_and_final_errors_are_never_sent_twice(model, free, status):
    fake = Stumbles(status)
    with pytest.raises(orc.ProviderError):
        orc.OpenRouterProvider(KEY, orc.ChatOptions(model, free_only=free), fake).generate(REQ)
    assert len(fake.calls) == 1
