"""Phase F: the guided 8-step research path, filling missing ranks and prices, and the richer report."""

from datetime import datetime, timedelta, timezone

import pytest
import streamlit as st
from pydantic import ValidationError
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import UserSetting
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BsrStore, Relevance
from kdp_autopilot.research.reports import COMPETITOR_CSV_COLUMNS, render_competitors_csv, render_markdown
from kdp_autopilot.research.schemas import CompetitorInput
from kdp_autopilot.services import opportunities, research
from kdp_autopilot.services import research_flow as flow
from kdp_autopilot.services.bootstrap import bootstrap
from tests.factories import fake_asin

T0 = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
T1 = T0 + timedelta(days=7)


def _list(s, nid, when, entries):
    items = [CompetitorInput(title=t, asin=fake_asin(a), review_count=r, rating=4.4,
                             price_usd=price, best_sellers_rank=b, book_format="paperback", list_position=p,
                             captured_at=when) for t, a, r, b, p, price in entries]
    research.import_pasted_list(s, nid, items, list_name="Synthetic list", source_url=None, captured_at=when)


def test_flow_progress_is_saved_per_niche(session_factory):
    with session_scope(session_factory) as s:
        a = research.create_niche(s, "Synthetic flow A").id
        b = research.create_niche(s, "Synthetic flow B").id
        state = flow.load_flow(s, a)
        assert (state.step, state.done, state.complete) == (0, set(), False)
        state.objective = "new"
        flow.finish_step(s, state, 0)
        flow.finish_step(s, state, 1)
    with session_scope(session_factory) as s:
        state = flow.load_flow(s, a)
        assert (state.objective, state.step, state.done) == ("new", 2, {0, 1})
        assert state.progress == pytest.approx(2 / 8)
        assert flow.load_flow(s, b).step == 0  # another niche has its own progress
        flow.go_to(s, state, 99)
        assert flow.load_flow(s, a).step == 7
        flow.finish_step(s, state, 7)  # the last step does not move past the end
        assert flow.load_flow(s, a).step == 7
        flow.reset_flow(s, a)
        assert flow.load_flow(s, a).done == set()


def test_damaged_progress_starts_again(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic damaged").id
        s.add(UserSetting(key=f"research_flow:{nid}", value="not json"))
    with session_scope(session_factory) as s:
        assert flow.load_flow(s, nid).step == 0
    assert len(flow.STEPS) == len(flow.STEP_HELP) == 8


def test_fill_missing_fills_only_empty_values_in_the_same_session(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic fill", product_type="coloring book", subject="animals").id
        _list(s, nid, T0, [("Animal Coloring Book", 1, 100, None, 1, None),
                           ("Farm Animal Coloring", 2, 50, 30_000, 2, "9.99")])
        first, second = sorted(research.list_competitors(s, nid), key=lambda c: c.list_position)
        assert [c.title for c in flow.missing_market(s, nid)] == ["Animal Coloring Book"]
        filled = research.fill_missing_market(s, first.id, best_sellers_rank=12_345, price="11.50")
        assert filled == ["Best Sellers Rank", "price"]
        assert first.best_sellers_rank == 12_345 and first.bsr_store == BsrStore.BOOKS  # from the format
        assert first.price_cents == 1150 and first.bsr_observed_at is not None
        snap = first.snapshots[-1]
        assert snap.best_sellers_rank == 12_345 and snap.price_cents == 1150 and len(first.snapshots) == 1
        # A value that was already recorded is never overwritten here
        assert research.fill_missing_market(s, second.id, best_sellers_rank=1, price="1.00") == []
        assert second.best_sellers_rank == 30_000 and second.price_cents == 999
        assert flow.missing_market(s, nid) == []
        with pytest.raises(ValidationError):
            research.fill_missing_market(s, first.id, best_sellers_rank=0)
        with pytest.raises(research.ResearchError):
            research.fill_missing_market(s, 999_999, best_sellers_rank=5)


def test_review_lists_what_is_missing(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic review").id
        research.save_competitor(s, nid, CompetitorInput(title="Typed book", asin=fake_asin(9)))
        checks = flow.review_books(s, nid)
    assert checks[0].problems == ("format unknown", "no price", "no number of ratings", "no Best Sellers Rank")


def test_report_has_classes_list_positions_and_changes(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic report", product_type="coloring book", subject="animals",
                                    category_name="Books > Children's Books").id
        _list(s, nid, T0, [("Animal Coloring Book", 1, 100, 20_000, 1, "9.99"),
                           ("Cooking Basics", 3, 900, 8_000, 2, "14.99")])
        _list(s, nid, T1, [("Animal Coloring Book", 1, 130, 15_000, 1, "10.99"),
                           ("Dog Coloring Book", 4, 10, 90_000, 2, "8.99")])
        opportunities.run_scoring(s, nid, now=T1 + timedelta(days=1))
        data = opportunities.build_report_data(s, nid)
    md = render_markdown(data)
    assert "Amazon category: Books > Children's Books" in md and "Planned book: coloring book · animals" in md
    assert "## Changes since the last research session" in md
    assert "New on the list (1): Dog Coloring Book" in md and "Dropped off the list (1): Cooking Basics" in md
    assert "Animal Coloring Book: rank 20,000 to 15,000, price $9.99 to $10.99, ratings 100 to 130" in md
    assert "| Class | List # |" in md and "Classes: Direct 2, Unrelated 1" in md
    classes = {c.title: c.relevance for c in data.competitors}
    assert classes["Animal Coloring Book"] == "Direct" and classes["Cooking Basics"] == "Unrelated"
    assert all(c.bsr_store == "Books" for c in data.competitors)
    csv_text = render_competitors_csv(data.competitors)
    header = csv_text.splitlines()[0].split(",")
    assert header == list(COMPETITOR_CSV_COLUMNS) and header[-3:] == ["bsr_store", "list_position", "competitor_class"]
    assert ",Books,1,Direct" in csv_text


def test_report_without_a_second_session_has_no_changes(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic single").id
        _list(s, nid, T0, [("Some Book", 5, 10, None, 1, None)])
        data = opportunities.build_report_data(s, nid)
    assert data.changes == [] and data.planned_book is None
    assert "Changes since the last research session" not in render_markdown(data)


# --- the page -----------------------------------------------------------------------------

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


SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import research_flow_page
research_flow_page.render_research_flow(bootstrap())
"""


def _button(at, label):
    return next(b for b in at.button if b.label == label)


def _messages(at):
    return [m.value for m in list(at.success) + list(at.warning) + list(at.error) + list(at.info)]


def test_guided_path_from_a_new_niche_to_the_report(env):
    at = AppTest.from_string(SCRIPT, default_timeout=60).run()
    assert not at.exception, at.exception
    # Step 1: a name is required
    _button(at, "Create the niche and continue").click().run()
    assert any("Type a name" in m for m in _messages(at))
    at.text_input(key="flow_new_name").input("Synthetic guided niche").run()
    _button(at, "Create the niche and continue").click().run()
    assert not at.exception, at.exception
    assert any("Created the niche" in m for m in _messages(at))
    assert at.subheader[0].value == "Step 2: Store and category"
    with session_scope(env.session_factory) as s:
        nid = research.list_niches(s)[0].id
        assert flow.load_flow(s, nid).done == {0}

    # Step 2: the planned book is required, then saved
    _button(at, "Save and continue").click().run()
    assert any("kind of book or the subject" in m for m in _messages(at))
    [w for w in at.text_input if w.label == "Kind of book"][-1].input("coloring book")
    [w for w in at.text_input if w.label == "Subject"][-1].input("animals")
    [w for w in at.text_input if w.label == "Amazon category"][-1].input("Books > Children's Books")
    _button(at, "Save and continue").click().run()
    assert not at.exception, at.exception
    assert at.subheader[0].value == "Step 3: Import books"

    # Step 3: needs at least one book
    _button(at, "I've added the books, continue").click().run()
    assert any("Add at least one book" in m for m in _messages(at))
    with session_scope(env.session_factory) as s:
        _list(s, nid, T0, [("Animal Coloring Book", 1, 100, None, 1, None),
                           ("Cooking Basics", 3, 900, 8_000, 2, "14.99")])
    at.run()
    _button(at, "I've added the books, continue").click().run()
    assert at.subheader[0].value == "Step 4: Review books"
    assert any("no Best Sellers Rank" in str(df.value) for df in at.dataframe)
    _button(at, "The books look right, continue").click().run()

    # Step 5: classes were sorted from the planned book
    assert at.subheader[0].value == "Step 5: Sort competitors"
    assert any("Direct 1" in m.value and "Unrelated 1" in m.value for m in at.markdown)
    _button(at, "The classes look right, continue").click().run()

    # Step 6: only the competing book that misses a value is listed
    assert at.subheader[0].value == "Step 6: Add ranks and prices"
    assert any("1 competing books" in m.value for m in at.markdown)
    _button(at, "Continue to the analysis").click().run()

    # Step 7: score, then go on
    assert at.subheader[0].value == "Step 7: Analysis"
    _button(at, "Score this niche now").click().run()
    assert not at.exception, at.exception
    assert any(m.label == "Competition level" for m in at.metric)
    _button(at, "Continue to the report").click().run()

    # Step 8: downloads and completion
    assert at.subheader[0].value == "Step 8: Save or export"
    assert {b.label for b in at.get("download_button")} >= {"Report (Markdown)", "Report (PDF)"}
    _button(at, "Mark this research complete").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        assert flow.load_flow(s, nid).complete
    assert any("This research is complete" in m for m in _messages(at))

    # Going back a step keeps everything
    _button(at, "Back a step").click().run()
    assert at.subheader[0].value == "Step 7: Analysis"


def test_fill_step_lists_missing_values_and_updates_after_saving(env):
    with session_scope(env.session_factory) as s:
        nid = research.create_niche(s, "Synthetic fill page", product_type="coloring book", subject="animals").id
        _list(s, nid, T0, [("Animal Coloring Book", 1, 100, None, 1, "9.99"),
                           ("Cooking Basics", 3, 900, None, 2, None)])
        flow.go_to(s, flow.load_flow(s, nid), 5)
    at = AppTest.from_string(SCRIPT, default_timeout=60)
    at.session_state["flow_niche"] = nid
    at.run()
    assert not at.exception, at.exception
    assert at.subheader[0].value == "Step 6: Add ranks and prices"
    # Only the direct competitor is listed; the unrelated book is not scored, so it is not asked for
    assert any("1 competing books" in m.value for m in at.markdown)
    assert not any(b.label.startswith("Save ") for b in at.button)  # nothing typed yet
    with session_scope(env.session_factory) as s:
        book = next(c for c in research.list_competitors(s, nid) if c.relevance == Relevance.DIRECT)
        research.fill_missing_market(s, book.id, best_sellers_rank=4321)
    at.run()
    assert any("Every competing book has a rank and a price" in m for m in _messages(at))


def test_jump_to_a_step_and_start_again(env):
    with session_scope(env.session_factory) as s:
        nid = research.create_niche(s, "Synthetic jump").id
    at = AppTest.from_string(SCRIPT, default_timeout=60)
    at.session_state["flow_niche"] = nid
    at.run()
    assert at.subheader[0].value == "Step 1: Objective"
    at.selectbox(key="flow_jump_0").select(3).run()
    assert at.subheader[0].value == "Step 4: Review books"
    assert any("No books yet" in m for m in _messages(at))
    _button(at, "Start again from step 1").click().run()
    assert not at.exception, at.exception
    assert at.subheader[0].value == "Step 1: Objective"
    assert any("Started the path again" in m for m in _messages(at))


def test_report_csv_imports_back_with_rank_store_and_list_position():
    from kdp_autopilot.research.csv_import import parse_competitor_csv
    from kdp_autopilot.research.reports import ReportCompetitor

    book = ReportCompetitor(title="Animal Coloring Book", author="A", asin=None, book_format="PAPERBACK",
                            category=None, price_cents=999, rating=4.5, review_count=10, best_sellers_rank=1234,
                            page_count=None, publication_date=None, amazon_url=None, captured_at=T0,
                            source_type="PASTE", snapshot_count=1, relevance="Direct", list_position=1,
                            bsr_store="Books")
    preview = parse_competitor_csv("report.csv", render_competitors_csv([book]).encode())
    assert preview.errors == []
    item = preview.valid_rows[0][1]
    assert (item.best_sellers_rank, item.bsr_store, item.list_position) == (1234, BsrStore.BOOKS, 1)
    assert any("competitor_class" in w for w in preview.warnings)  # classes come from the planned book
