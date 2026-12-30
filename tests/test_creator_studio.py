"""v0.18 Creator Studio: light/dark tokens and switch, the menu groups and Help page, and the Home dashboard's data.

Every dashboard value must come from the app's own records; with nothing recorded the page says so rather than
showing a made-up number."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import PublicationStatus
from kdp_autopilot.research import verdict as plain
from kdp_autopilot.services import home, ui_prefs
from kdp_autopilot.services import quality as qsvc
from kdp_autopilot.services import studio as sd
from kdp_autopilot.services.ai_settings import OllamaOptions, save_ollama_options
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import appearance, theme
from kdp_autopilot.ui.navigation import GROUPS, all_sections, page_keys
from tests.book_data import seed_scored_niche
from tests.kdp_flow import ready_book
from tests.test_home import _book
from tests.test_quick_book import plan

APP = Path(__file__).resolve().parents[1] / "app.py"


# --- theme tokens ------------------------------------------------------------------------------------------------

def _defined(mode: str) -> set[str]:
    return set(re.findall(r"(--kdp-[a-z0-9-]+)\s*:", theme.TOKENS[mode]))


def test_both_palettes_define_every_colour_the_stylesheet_uses():
    used = set(re.findall(r"var\((--kdp-[a-z0-9-]+)", theme.CSS))
    shared = set(re.findall(r"(--kdp-[a-z0-9-]+)\s*:", theme.CSS))  # the same in both modes (navy, easing)
    assert used, "the stylesheet should be written with tokens"
    for mode in theme.MODES:
        missing = used - _defined(mode) - shared
        assert not missing, (mode, missing)
    assert _defined("light") == _defined("dark")  # the two palettes are complete, not one patched over the other


def test_brief_palette_values():
    assert "--kdp-bg: #080F20" in theme.TOKENS["dark"] and "--kdp-accent: #FF9F0A" in theme.TOKENS["dark"]
    assert "--kdp-bg: #F4F6FC" in theme.TOKENS["light"] and "--kdp-gold: #FFC247" in theme.TOKENS["light"]


def test_stylesheet_puts_the_mode_tokens_first_and_stays_self_contained():
    for mode in theme.MODES:
        css = theme.stylesheet(mode)
        assert css.strip().startswith("<style>\n:root {") and theme.TOKENS[mode] in css
        assert "http://" not in css and "https://" not in css and "@import" not in css
    assert css.count("{") == css.count("}")


def test_current_mode_falls_back_to_the_saved_choice_then_light():
    assert theme.current_mode("dark") == "dark"  # outside a browser session Streamlit reports no theme
    assert theme.current_mode(None) == "light" and theme.current_mode("purple") == "light"


# --- the switch --------------------------------------------------------------------------------------------------

def test_theme_choice_is_saved(session_factory):
    with session_scope(session_factory) as s:
        assert ui_prefs.theme(s) is None
        ui_prefs.set_theme(s, "dark")
    with session_scope(session_factory) as s:
        assert ui_prefs.theme(s) == "dark"
        with pytest.raises(ValueError):
            ui_prefs.set_theme(s, "neon")


def test_switch_script_writes_streamlits_own_theme_keys():
    code = appearance.script("dark", True)
    body = code[len("<script>"):-len("</script>")]
    assert code.startswith("<script>") and code.endswith("</script>")
    # the HTML cleaner reads "<" and "&" in a script as markup, and the script then never runs
    assert "<" not in body and "&" not in body
    assert "stActiveTheme-" in body and "-v2" in body and '"\\"Dark\\""' in body
    assert "window.location.reload()" in body and "if(true)" in body
    # never a reload loop: one reload per choice in a row, the mark cleared once the browser shows it
    assert "ss.getItem(mark)!==want" in body and "ss.setItem(mark,want)" in body and "ss.removeItem(mark)" in body
    assert "if(false)" in appearance.script("light", False) and '"\\"Light\\""' in appearance.script("light", False)
    for key in page_keys():
        assert f'"{key}"' in body  # every page address gets the choice
    with pytest.raises(ValueError):
        appearance.script("x</script><script>alert(1)", True)


def test_reload_only_when_it_keeps_the_owner_signed_in(monkeypatch):
    open_ctx = SimpleNamespace(settings=SimpleNamespace(require_login=False))
    locked = SimpleNamespace(settings=SimpleNamespace(require_login=True))
    monkeypatch.setattr(appearance.device_cookie, "read", lambda: None)
    assert appearance.can_reload(open_ctx) and not appearance.can_reload(locked)
    monkeypatch.setattr(appearance.device_cookie, "read", lambda: "a-kept-sign-in")
    assert appearance.can_reload(locked)


SETTINGS = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import pages
pages.render_settings(bootstrap())
"""


def _switches(at) -> list[str]:
    return [b.key for b in at.get("button_group") if b.key and b.key.startswith("theme_switch")]


def test_home_has_no_light_and_dark_switch_and_keeps_the_saved_choice(env):
    with session_scope(env.session_factory) as s:
        ui_prefs.set_theme(s, "dark")
    at = AppTest.from_string(HOME, default_timeout=60).run()
    assert not at.exception, at.exception
    assert _switches(at) == []
    with session_scope(env.session_factory) as s:
        assert ui_prefs.theme(s) == "dark"


def test_light_and_dark_switch_stays_in_the_menu_and_settings(env, monkeypatch):
    settings_page = AppTest.from_string(SETTINGS, default_timeout=60).run()
    assert not settings_page.exception, settings_page.exception
    assert _switches(settings_page) == ["theme_switch_settings"]
    monkeypatch.setenv("KDP_REQUIRE_LOGIN", "false")
    reset_settings_cache()
    st.cache_resource.clear()
    whole_app = AppTest.from_file(str(APP), default_timeout=60).run()  # opens on Home, with the menu
    assert not whole_app.exception, whole_app.exception
    assert whole_app.title[0].value == "Home"
    assert _switches(whole_app) == ["theme_switch_sidebar"]


# --- menu --------------------------------------------------------------------------------------------------------

def test_menu_groups_follow_the_brief_with_settings_and_help_last():
    assert GROUPS == ("", "Make a book", "Publish and sell", "Research", "Edit and check", "Settings, backups, help")
    sections = all_sections()
    assert {s.group for s in sections} <= set(GROUPS)
    titles = [s.title for s in sections if s.group == "Settings, backups, help"]
    assert titles[:2] == ["Settings", "Help"]
    trust = [s.key for s in sections if s.group == "Edit and check"]
    assert "originality-guard" in trust and "quality-control" in trust


# --- dashboard data ----------------------------------------------------------------------------------------------

def _overview(factory, root=None) -> home.Overview:
    with session_scope(factory) as s:
        return home.overview(s, root)


def test_nothing_recorded_means_zeros_and_none_never_a_made_up_number(session_factory):
    view = _overview(session_factory)
    with session_scope(session_factory) as s:
        k = sd.kpis(s, view)
        assert sd.spotlight(s) == [] and sd.written_books(s) == []
    assert (k.in_progress, k.ready, k.books, k.niches_scored, k.niches_worth_pursuing) == (0, 0, 0, 0, 0)
    assert k.quality_percent is None and k.quality_books == k.quality_checks == 0
    assert sd.active_books(view) == [] and sd.notifications(view) == [] and sd.search(view, "pond") == []


def test_quality_score_counts_only_passed_checks(session_factory, settings):
    root = settings.resolved_data_dir
    ids = ready_book(session_factory, root)
    with session_scope(session_factory) as s:
        checks = qsvc.report_checks(qsvc.latest_report(s, ids["version"]))
        percent, books, total = sd.quality_score(s)
    passed = sum(1 for c in checks if c["status"] == "PASS")
    assert books == 1 and total == len(checks) > 0
    assert percent == pytest.approx(100.0 * passed / total)
    assert passed < total or percent == 100.0


def test_spotlight_shows_the_recorded_score_only(session_factory):
    seed_scored_niche(session_factory)
    with session_scope(session_factory) as s:
        [spot] = sd.spotlight(s)
        k = sd.kpis(s, home.overview(s))
    assert k.niches_scored == 1
    assert spot.recommendation in plain.SHORT.values()
    assert spot.score is None or 0 <= spot.score <= 100
    for factor in (spot.demand, spot.competition):
        assert factor is None or 0 <= factor <= 100


def test_continue_work_leaves_out_published_books_and_search_finds_titles(session_factory):
    first = _book(session_factory, "Small garden ponds")
    plan(session_factory, first)
    done = _book(session_factory, "Quiet balcony herbs")
    with session_scope(session_factory) as s:
        s.get(Project, done).status = PublicationStatus.PUBLISHED
    view = _overview(session_factory)
    assert [c.book_id for c in sd.active_books(view)] == [first]
    assert [c.book_id for c in sd.search(view, "still WATER")] == [first]
    assert sd.search(view, "   ") == [] and sd.search(view, "tractor") == []
    assert sd.search(view, "still tractor") == []  # every word must be in the title
    assert sd.initials("Still Water at Home") == "SW" and sd.initials("The Untitled Book") == "B"


def test_readiness_of_a_finished_book_follows_its_tracker(session_factory, settings):
    root = settings.resolved_data_dir
    ids = ready_book(session_factory, root)
    with session_scope(session_factory) as s:
        checks = sd.readiness(s, root, ids["project"])
        assert sd.written_books(s)[0][0] == ids["project"]
        thumb = sd.cover_thumbnail(s, root, home.overview(s, root).books[0])
    assert [c.name for c in checks] == [name for name, _ in sd.READINESS]
    assert {c.status for c in checks} <= {sd.OK, sd.WARN, sd.BAD, sd.TODO}
    by = {c.name: c.status for c in checks}
    assert by["Manuscript complete and approved"] == sd.OK and by["Interior and cover files"] == sd.OK
    assert by["Your final approval"] != sd.OK  # only the owner approves; nothing here does it for them
    assert thumb is None or thumb.startswith("data:image/jpeg;base64,")


def test_readiness_colours_follow_every_stage_it_rests_on(monkeypatch):
    from kdp_autopilot.services import workflow as wf

    states = {"chapters": wf.DONE, "manuscript": wf.CURRENT,  # half done: amber, never green
              "references": wf.DONE, "originality": wf.PROBLEM, "quality": wf.TODO,
              "files": wf.DONE, "validate": wf.DONE, "listing": wf.DONE, "pricing": wf.TODO, "approval": wf.TODO}
    stages = [wf.Stage(i, k, k.title(), v, f"{k} detail", f"page-{k}") for i, (k, v) in enumerate(states.items())]
    monkeypatch.setattr(sd.wf, "book_workflow", lambda session, pid, root: wf.Workflow(pid, "T", stages))
    by = {c.name: c for c in sd.readiness(None, None, "p")}
    assert [by[name].status for name, _ in sd.READINESS] == [sd.WARN, sd.OK, sd.BAD, sd.TODO, sd.OK, sd.WARN,
                                                              sd.TODO]
    assert by["Manuscript complete and approved"].page_key == "page-manuscript"  # the first stage not done
    assert by["Listing and metadata"].page_key == "page-pricing"


def test_readiness_of_a_new_book_is_not_started(session_factory, settings):
    pid = _book(session_factory)
    with session_scope(session_factory) as s:
        checks = sd.readiness(s, settings.resolved_data_dir, pid)
    assert all(c.status in (sd.TODO, sd.WARN) for c in checks)
    assert {c.name: c.status for c in checks}["Your final approval"] == sd.TODO


def test_ai_status_is_read_from_settings_without_calling_anything(session_factory):
    online = SimpleNamespace(cloud_mode=True, external_ai_enabled=False, max_external_api_spend_usd=0)
    with session_scope(session_factory) as s:
        status = sd.ai_status(s, online)
    by = {a.name: a.status for a in status.services}
    assert by == {"Claude (copy and paste)": sd.ACTIVE,  # no Ollama: the online app can never reach it
                  "OpenRouter": sd.NOT_SET_UP, "Paid AI services": sd.OFF}
    assert status.active == 1
    local = SimpleNamespace(cloud_mode=False, external_ai_enabled=True, max_external_api_spend_usd=5)
    with session_scope(session_factory) as s:
        assert {a.name: a.status for a in sd.ai_status(s, local).services}["Ollama (on your computer)"] == \
            sd.NOT_SET_UP
        save_ollama_options(s, OllamaOptions(model="llama3.2"))
    with session_scope(session_factory) as s:
        status = sd.ai_status(s, local)
    assert status.active == 3 and "llama3.2" in status.services[1].detail


# --- pages -------------------------------------------------------------------------------------------------------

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
    reset_settings_cache()


HOME = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import pages
pages.render_dashboard(bootstrap())
"""

HELP = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import help_page
help_page.render_help(bootstrap())
"""


def _texts(at) -> str:
    return "\n".join([m.value for m in at.markdown] + [c.value for c in at.caption])


def test_empty_home_shows_the_studio_with_honest_empty_states(env):
    at = AppTest.from_string(HOME, default_timeout=60).run()
    assert not at.exception, at.exception
    html = "\n".join(str(h.proto.body) for h in at.get("html"))
    assert "Your KDP Success Journey" in html and "Research, create, and publish amazing books with smart AI tools." \
        in html and "Create • Publish • Grow" in html
    links = [c.value for c in at.caption]  # page buttons show as "→ label" where the menu isn't built
    assert "→ CREATE A BOOK" in links and "→ EXPLORE OPPORTUNITIES" in links
    values = {m.label.split(": ", 1)[-1]: m.value for m in at.metric}
    assert values == {"Books in progress": "0", "Ready to publish": "0", "Research opportunities": "0",
                      "Quality score": "Not checked yet"}
    text = _texts(at)
    assert "No books yet" in text and "No niche scored yet" in text
    assert "Paste an Amazon best-seller list" in text  # research empty state
    assert "Nothing is ever published automatically" in text
    for tool in ("Book Factory", "Manuscript Editor", "Cover Studio", "Originality Guard"):
        assert tool in text
    assert "Claude (copy and paste): Active" in html and "Paid AI services: Off" in html


def test_home_with_a_scored_niche_shows_its_real_score(env):
    seed_scored_niche(env.session_factory)
    with session_scope(env.session_factory) as s:
        [spot] = sd.spotlight(s)
    at = AppTest.from_string(HOME, default_timeout=60).run()
    assert not at.exception, at.exception
    values = {m.label.split(": ", 1)[-1]: m.value for m in at.metric}
    assert values["Research opportunities"] == "1"
    text = _texts(at)
    shown = "not scored (too little data)" if spot.score is None else f"Score {spot.score:.0f}/100"
    assert shown in text and spot.recommendation in text


def test_help_page_lists_every_menu_group_and_the_rules(env):
    at = AppTest.from_string(HELP, default_timeout=60).run()
    assert not at.exception, at.exception
    assert at.title[0].value == "Help"
    expanders = [e.label for e in at.expander]
    for group in GROUPS:
        assert any(group in label for label in expanders), group
    assert "never" in _texts(at).lower()
