"""UI tests using Streamlit's headless AppTest runner (no browser, no network)."""

import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot import CURRENT_PHASE
from kdp_autopilot.ui.navigation import HEALTH_SECTION, PHASES, SECTIONS, all_sections
from tests.conftest import PROJECT_ROOT

REQUIRED_NAV = [
    "Home", "My books", "Create a book", "Coloring book", "Puzzle book", "Journal and planner", "Tracing book", "Why book", "Research a niche", "Market Scanner", "Research Dashboard", "Opportunities", "Keyword Intelligence", "Research Library", "Book Factory", "Manuscript Editor", "Edit and score a book",
    "Cover Studio", "Originality Guard", "Quality Control", "KDP Listing Builder", "Publishing Manager",
    "Sales Analytics", "Pricing and Promotions", "Ads and True Profit", "Settings", "Help",
]


def test_navigation_matches_spec_order():
    assert [s.title for s in SECTIONS] == REQUIRED_NAV


def test_navigation_keys_unique_and_phases_valid():
    keys = [s.key for s in all_sections()]
    assert len(keys) == len(set(keys))
    valid = {n for n, _ in PHASES}
    assert all(s.phase in valid for s in all_sections())
    # Exactly the sections of the phases built so far are marked as built
    assert {s.key for s in all_sections() if s.built} == {
        "my-books", "create-book", "coloring-book", "puzzle-book", "journal-maker", "tracing-book", "why-book", "dashboard", "settings", "help", HEALTH_SECTION.key, "research-a-niche", "market-scanner", "research-dashboard", "opportunities", "keyword-intelligence", "research-library",
        "book-factory", "manuscript-editor", "edit-and-score", "cover-studio", "originality-guard", "quality-control",
        "kdp-listing-builder", "pricing-tools", "publishing-manager", "sales-analytics", "ad-automation",
    }
    assert all(s.built == (s.phase <= CURRENT_PHASE) for s in all_sections())


def _app(tmp_path, monkeypatch) -> AppTest:
    from kdp_autopilot.config import reset_settings_cache
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)  # no stray .env is read
    reset_settings_cache()
    st.cache_resource.clear()
    return AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30)


def _sign_in(at: AppTest, tmp_path) -> AppTest:
    """Set the owner password from 'this computer' and sign in on the gate (Phase 8: every page needs it)."""
    from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
    from kdp_autopilot.services import owner_auth

    engine = create_db_engine(tmp_path / "data" / "kdp_autopilot.db")
    try:
        with session_scope(make_session_factory(engine)) as session:
            owner_auth.set_password_locally(session, "correct horse battery 1")
    finally:
        engine.dispose()
    at.run()
    at.text_input[0].set_value("correct horse battery 1")
    at.button[0].click().run()
    return at


def test_app_starts_and_dashboard_renders(tmp_path, monkeypatch):
    at = _app(tmp_path, monkeypatch).run()
    assert not at.exception, at.exception
    assert at.title[0].value == "KDP AUTOPILOT AI"  # the sign-in gate comes first
    at = _sign_in(at, tmp_path)
    assert not at.exception, at.exception
    assert at.title[0].value == "Home"
    labels = [m.label.split(": ", 1)[-1] for m in at.metric]  # v0.18 Creator Studio cards
    assert labels == ["Books in progress", "Ready to publish", "Research opportunities", "Quality score"]
    assert [m.value for m in at.metric] == ["0", "0", "0", "Not checked yet"]
    assert any("System status: PASS" in s.value for s in at.success)
    assert any("No books yet" in m.value for m in at.markdown)  # the empty state guides a new owner
    assert (tmp_path / "data" / "kdp_autopilot.db").exists()


PAGE_SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import pages
from kdp_autopilot.ui.navigation import all_sections
ctx = bootstrap()
section = {{s.key: s for s in all_sections()}}["{key}"]
if section.key == "system-health":
    pages.render_health(ctx)
elif section.key == "settings":
    pages.render_settings(ctx)
else:
    pages.render_planned(section)
"""


def _page(tmp_path, monkeypatch, key) -> AppTest:
    _app(tmp_path, monkeypatch)  # same isolated environment
    return AppTest.from_string(PAGE_SCRIPT.format(key=key), default_timeout=30)


def test_health_page_renders_checks(tmp_path, monkeypatch):
    at = _page(tmp_path, monkeypatch, "system-health").run()
    assert not at.exception, at.exception
    assert at.title[0].value == "System Health"
    text = " ".join(m.value for m in at.markdown)
    for name in ("Database connection", "Referential integrity", "Cost control"):
        assert name in text
    assert "FAIL]" not in text
    assert len(at.button) == 1  # the only control, and it re-runs the checks
    at.button[0].click().run()
    assert not at.exception


PLANNED_SCRIPT = """
from kdp_autopilot.ui import pages
from kdp_autopilot.ui.navigation import Section
pages.render_planned(Section("future", "Future page", ":material/schedule:", 7, "Something for a later phase."))
"""


def test_planned_page_is_honest_and_has_no_controls(tmp_path, monkeypatch):
    # Every navigation section is built after Phase 7, so the placeholder is checked with a made-up section.
    _app(tmp_path, monkeypatch)
    at = AppTest.from_string(PLANNED_SCRIPT, default_timeout=30).run()
    assert not at.exception, at.exception
    assert "Not built yet" in at.info[0].value and "Phase 7" in at.info[0].value
    assert len(at.button) == 0 and len(at.text_input) == 0


def test_settings_page_shows_cost_limits(tmp_path, monkeypatch):
    at = _page(tmp_path, monkeypatch, "settings").run()
    assert not at.exception, at.exception
    assert at.title[0].value == "Settings"
    # The configuration itself stays read-only. The controls are the backup button and, since v0.14.3,
    # "Sign out everywhere" (Security tab), which stays disabled until its confirmation box is ticked. Since v0.19 the
    # AI models tab adds the OpenRouter model-list, test and save buttons; the test stays disabled without a key.
    assert [b.label for b in at.button] == ["Refresh the model list", "Test the connection", "Save the models",
                                           "Create a full backup now", "Sign out everywhere"]
    assert next(b for b in at.button if b.label == "Test the connection").disabled
    assert next(b for b in at.button if b.label == "Sign out everywhere").disabled
    df = at.dataframe[0].value
    row = df[df["Setting"] == "Max external API spend (USD)"]
    assert row["Value"].iloc[0] == "0"


def test_every_planned_section_renders(tmp_path, monkeypatch):
    for section in SECTIONS:
        if section.built:
            continue
        at = _page(tmp_path, monkeypatch, section.key).run()
        assert not at.exception, (section.key, at.exception)
        assert f"Phase {section.phase}" in at.info[0].value


def test_bad_config_shows_error_instead_of_crashing(tmp_path, monkeypatch):
    at = _app(tmp_path, monkeypatch)
    monkeypatch.setenv("KDP_MAX_EXTERNAL_API_SPEND_USD", "10")
    at.run()
    assert at.error and "could not start" in at.error[0].value


def test_phase6_pages_render_through_the_shell(tmp_path, monkeypatch):
    script = """
from kdp_autopilot.ui import shell
from kdp_autopilot.ui.navigation import all_sections
section = {{s.key: s for s in all_sections()}}["{key}"]
import streamlit as st
st.navigation([shell._page_for(section, shell._get_context())]).run()
"""
    for key, title in (("kdp-listing-builder", "KDP Listing Builder"), ("publishing-manager", "Publishing Manager")):
        _app(tmp_path, monkeypatch)
        at = AppTest.from_string(script.format(key=key), default_timeout=30).run()
        assert not at.exception, (key, at.exception)
        assert at.title[0].value == title
        assert "never submits or publishes anything" in " ".join(c.value for c in at.caption)


def test_dashboard_links_to_create_a_book(tmp_path, monkeypatch):
    at = _sign_in(_app(tmp_path, monkeypatch).run(), tmp_path)
    assert not at.exception, at.exception
    assert at.title[0].value == "Home"
    start = next(b for b in at.button if b.label == "Create a book")
    start.click().run()
    assert not at.exception, at.exception
    assert at.title[0].value == "Create a book"


def test_every_built_page_renders_through_the_shell(tmp_path, monkeypatch):
    script = """
from kdp_autopilot.ui import shell
from kdp_autopilot.ui.navigation import all_sections
section = {{s.key: s for s in all_sections()}}["{key}"]
import streamlit as st
st.navigation([shell._page_for(section, shell._get_context())]).run()
"""
    _app(tmp_path, monkeypatch)
    for section in all_sections():
        if not section.built:
            continue
        at = AppTest.from_string(script.format(key=section.key), default_timeout=60).run()
        assert not at.exception, (section.key, at.exception)
        assert at.title, section.key
