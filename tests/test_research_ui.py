"""Headless UI tests for the Phase 2 pages (synthetic data, no network)."""

from __future__ import annotations

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import Competitor, NicheEvidence, OpportunityScore
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import ScoreFactor
from kdp_autopilot.research.schemas import CompetitorInput, EvidenceInput
from kdp_autopilot.services import research
from kdp_autopilot.services.bootstrap import bootstrap
from tests.factories import csv_bytes, fake_asin

SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import research_pages
research_pages.render_{page}(bootstrap())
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


def page(name: str) -> AppTest:
    return AppTest.from_string(SCRIPT.format(page=name), default_timeout=30)


def widget(elements, label):
    return next(e for e in elements if e.label == label)


def seed(ctx, *, competitors=6, notes=True) -> int:
    with session_scope(ctx.session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic niche").id
        for i in range(competitors):
            research.save_competitor(s, niche_id, CompetitorInput(
                title=f"Synthetic {i}", asin=fake_asin(100 + i), price_usd="14.99", rating=4.2, review_count=90,
                best_sellers_rank=22_000, book_format="paperback"))
        if notes:
            for f in (ScoreFactor.CONTENT_GAPS, ScoreFactor.PRODUCTION_FEASIBILITY, ScoreFactor.LONG_TERM_RELEVANCE):
                research.add_evidence(s, niche_id, EvidenceInput(factor=f, rating=4, note="Synthetic research note"))
    return niche_id


def count(ctx, model) -> int:
    with session_scope(ctx.session_factory) as s:
        return s.query(model).count()


def test_scanner_starts_with_create_niche(env):
    at = page("market_scanner").run()
    assert not at.exception, at.exception
    assert "Create a niche first" in at.info[0].value
    widget(at.text_input, "Niche name").input("NCLEX practice workbooks")
    widget(at.button, "Create niche").click().run()
    assert not at.exception, at.exception
    assert any("Created niche" in s.value for s in at.success)
    assert len(at.tabs) == 4


def test_add_book_from_link(env):
    seed(env, competitors=0, notes=False)
    at = page("market_scanner").run()
    widget(at.text_input, "Amazon.com book link (optional)").input(
        f"https://www.amazon.com/Synthetic/dp/{fake_asin(7)}/ref=sr_1?tag=x")
    widget(at.text_input, "Title *").input("Synthetic Linked Book")
    widget(at.number_input, "Price (USD)").set_value(12.99)
    widget(at.number_input, "Best Sellers Rank").set_value(45_000)
    widget(at.button, "Save book").click().run()
    assert not at.exception, at.exception
    assert any("Saved 'Synthetic Linked Book'" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        comp = s.query(Competitor).one()
        assert comp.asin == fake_asin(7) and comp.price_cents == 1299 and comp.best_sellers_rank == 45_000
        assert comp.rating is None and comp.review_count is None  # left empty, stays unknown
        assert comp.amazon_url == f"https://www.amazon.com/dp/{fake_asin(7)}"


def test_add_book_rejects_other_marketplaces(env):
    seed(env, competitors=0, notes=False)
    at = page("market_scanner").run()
    widget(at.text_input, "Amazon.com book link (optional)").input(f"https://www.amazon.co.uk/dp/{fake_asin(8)}")
    widget(at.text_input, "Title *").input("Synthetic")
    widget(at.button, "Save book").click().run()
    assert any("This link is from amazon.co.uk" in e.value for e in at.error)
    assert count(env, Competitor) == 0


def test_csv_upload_preview_and_import(env):
    seed(env, competitors=0, notes=False)
    data = csv_bytes([{"title": f"Synthetic {i}", "asin": fake_asin(200 + i), "price": "9.99", "bsr": 1000 * (i + 1)}
                      for i in range(3)] + [{"title": "Bad", "asin": "", "price": "abc", "bsr": ""}])
    at = page("market_scanner").run()
    at.file_uploader[0].set_value(("synthetic.csv", data, "text/csv"))
    at.run()
    assert not at.exception, at.exception
    assert any("3 valid" in m.value for m in at.markdown)
    widget(at.button, "Import 3 valid rows").click().run()
    assert any("3 new" in s.value for s in at.success)
    assert count(env, Competitor) == 3
    at.run()  # a later rerun with the same file does not import it twice
    assert count(env, Competitor) == 3
    assert any("has been imported" in s.value for s in at.success)


def test_csv_with_review_column_is_refused(env):
    seed(env, competitors=0, notes=False)
    at = page("market_scanner").run()
    at.file_uploader[0].set_value(("r.csv", csv_bytes([{"title": "A", "Review Text": "copied"}]), "text/csv"))
    at.run()
    assert any("must not be copied" in e.value for e in at.error)
    assert not [b for b in at.button if b.label.startswith("Import")]


def test_competitor_list_history_and_delete(env):
    seed(env, competitors=2, notes=False)
    at = page("market_scanner").run()
    assert not at.exception, at.exception
    assert len(at.dataframe) >= 2  # competitors table and the history of the opened one
    widget(at.button, "Delete competitor").click().run()
    assert any("Tick the box" in e.value for e in at.error)
    assert count(env, Competitor) == 2
    widget(at.checkbox, "I understand this also deletes its observation history").check()
    widget(at.button, "Delete competitor").click().run()
    assert count(env, Competitor) == 1
    assert any("Competitor deleted" in s.value for s in at.success)


def test_opportunities_scores_and_shows_evidence(env):
    seed(env)
    at = page("opportunities").run()
    assert not at.exception, at.exception
    assert any("not been scored" in i.value for i in at.info)
    widget(at.button, "Score this niche now").click().run()
    assert not at.exception, at.exception
    score_metric = widget(at.metric, "Opportunity score")
    assert score_metric.value.endswith("/ 100")
    assert widget(at.metric, "Information you have").value == "100%"
    assert count(env, OpportunityScore) == 1


def test_opportunities_insufficient_data_is_shown_plainly(env):
    seed(env, competitors=1, notes=False)
    at = page("opportunities").run()
    widget(at.button, "Score this niche now").click().run()
    assert widget(at.metric, "Opportunity score").value == "Not scored yet"
    shown = " ".join(str(e.value) for e in at.get("html"))
    assert "No verdict yet" in shown and any("Add 2 more books" in m.value for m in at.markdown)


def test_add_research_note_and_validation(env):
    seed(env, competitors=0, notes=False)
    at = page("opportunities").run()
    widget(at.text_area, "What you found (at least 10 characters)").input("short")
    widget(at.button, "Add note").click().run()
    assert any("Not saved" in e.value for e in at.error) and count(env, NicheEvidence) == 0
    widget(at.text_area, "What you found (at least 10 characters)").input("Readers ask for rationales")
    widget(at.button, "Add note").click().run()
    assert count(env, NicheEvidence) == 1


def test_weights_must_add_to_100(env):
    seed(env, competitors=0, notes=False)
    at = page("opportunities").run()
    widget(at.number_input, "Pricing potential").set_value(30)
    widget(at.button, "Save weights").click().run()
    assert any("add up to 100" in e.value for e in at.error)
    widget(at.number_input, "Pricing potential").set_value(5)
    widget(at.number_input, "Long-term relevance").set_value(10)
    widget(at.button, "Save weights").click().run()
    assert not at.exception, at.exception
    assert any("Weights saved" in s.value for s in at.success)
    assert widget(at.number_input, "Pricing potential").value == 5
    widget(at.button, "Reset to defaults").click().run()
    assert widget(at.number_input, "Pricing potential").value == 10


def test_research_library_lists_sources_and_offers_reports(env):
    seed(env)
    at = page("research_library").run()
    assert not at.exception, at.exception
    assert len(at.dataframe) == 1  # sources table
    downloads = at.get("download_button")
    assert len(downloads) == 4  # Markdown, JSON, CSV and (Phase 5) PDF
    assert any(m.value.startswith("# Research report: Synthetic niche") for m in at.markdown)


def test_research_library_add_public_source(env):
    seed(env, competitors=0, notes=False)
    at = page("research_library").run()
    widget(at.text_input, "Link *").input("https://example.org/forum/thread")
    widget(at.text_area, "What it shows *").input("Students ask for rationales")
    widget(at.button, "Save source").click().run()
    assert any("Source saved" in s.value for s in at.success)
    widget(at.text_input, "Link *").input("javascript:alert(1)")
    widget(at.text_area, "What it shows *").input("bad")
    widget(at.button, "Save source").click().run()
    assert any("Not saved" in e.value for e in at.error)


def test_empty_library_and_opportunities_are_honest(env):
    for name, text in (("research_library", "No research yet"), ("opportunities", "Create a niche")):
        at = page(name).run()
        assert not at.exception, at.exception
        assert any(text in i.value for i in at.info)


def test_niche_store_sets_the_link_price_and_list_currency(env):
    with session_scope(env.session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic Pflege", marketplace="amazon.de").id
    at = page("market_scanner").run()
    assert not at.exception, at.exception
    assert any("Amazon.de (Germany) (EUR)" in m.value for m in at.caption)
    widget(at.text_input, "Amazon.de book link (optional)").input(f"https://www.amazon.de/dp/{fake_asin(9)}")
    widget(at.text_input, "Title *").input("Synthetisches Buch")
    widget(at.number_input, "Price (EUR)").set_value(12.99)
    widget(at.button, "Save book").click().run()
    assert not at.exception, at.exception
    assert not at.error, [e.value for e in at.error]
    with session_scope(env.session_factory) as s:
        comp = s.query(Competitor).one()
        assert comp.niche_id == niche_id and comp.currency == "EUR" and comp.price_cents == 1299
        assert comp.amazon_url == f"https://www.amazon.de/dp/{fake_asin(9)}"
    listing = page("market_scanner").run()
    assert not listing.exception, listing.exception


def test_new_niche_form_saves_store_and_category(env):
    at = page("market_scanner").run()
    widget(at.text_input, "Niche name").input("Synthetic UK niche")
    widget(at.selectbox, "Amazon store").select("amazon.co.uk")
    widget(at.text_input, "Amazon category (optional)").input("Books > Medical > Nursing")
    next(b for b in at.button if b.label == "Create niche").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        niche = research.list_niches(s)[0]
        assert (niche.marketplace, niche.category_name) == ("amazon.co.uk", "Books > Medical > Nursing")


def test_planned_book_form_sorts_competitors(env):
    with session_scope(env.session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic animal coloring").id
        for i, title in enumerate(["Cute Animals Coloring Book", "Mandala Coloring Book", "A Novel"]):
            research.save_competitor(s, niche_id, CompetitorInput(title=title, asin=fake_asin(700 + i)))
    at = page("market_scanner").run()
    assert not at.exception, at.exception
    assert any("Describe your planned book" in i.value for i in at.info)
    [t for t in at.text_input if t.label == "Kind of book"][-1].input("coloring book")  # the niche's form,
    [t for t in at.text_input if t.label == "Subject"][-1].input("animals")  # not the create-niche form
    widget(at.button, "Save and sort competitors").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        classes = {c.title: c.relevance.value for c in s.query(Competitor)}
    assert classes == {"Cute Animals Coloring Book": "DIRECT", "Mandala Coloring Book": "RELATED",
                       "A Novel": "UNRELATED"}
    assert any("1 direct, 1 related, 0 indirect, 1 unrelated" in m.value for m in list(at.success) + list(at.toast))


def test_owner_class_shows_and_can_go_back_to_the_app(env):
    with session_scope(env.session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic owner class", product_type="coloring book",
                                         subject="animals").id
        comp_id = research.save_competitor(s, niche_id, CompetitorInput(title="A Novel", asin=fake_asin(710))
                                           ).competitor.id
        research.set_competitor_relevance(s, comp_id, research.Relevance.DIRECT)
    at = page("market_scanner").run()
    assert not at.exception, at.exception
    assert any("Class: Direct" in m.value and "set by you" in m.value for m in at.markdown)
    widget(at.button, "Let the app decide the class again").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        assert s.get(Competitor, comp_id).relevance.value == "UNRELATED"
