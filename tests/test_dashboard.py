"""Phase E: research dashboard data, history between sessions, and the pages (synthetic data, no network)."""

from datetime import datetime, timedelta, timezone

import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BsrStore, Relevance, ScoreFactor
from kdp_autopilot.research import history
from kdp_autopilot.research.history import Observation
from kdp_autopilot.research.schemas import CompetitorInput, EvidenceInput
from kdp_autopilot.services import dashboard, opportunities, research
from kdp_autopilot.services.bootstrap import bootstrap
from tests.factories import fake_asin

import pytest

T0 = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
T1 = T0 + timedelta(days=14)


def o(cid, key, when, **kw):
    return Observation(cid, kw.pop("title", f"Book {cid}"), key, kw.pop("kind", "PASTE"), when, **kw)


OBS = [
    o(1, "source:1", T0, best_sellers_rank=5_000, bsr_store=BsrStore.BOOKS, review_count=100, list_position=1,
      price_cents=999, rating=4.5),
    o(2, "source:1", T0, best_sellers_rank=9_000, bsr_store=BsrStore.BOOKS, review_count=50, list_position=2),
    o(3, "source:1", T0, list_position=3),
    o(1, "source:2", T1, best_sellers_rank=3_000, bsr_store=BsrStore.BOOKS, review_count=160, list_position=2,
      price_cents=1099, rating=4.6),
    o(2, "source:2", T1, best_sellers_rank=4_000, bsr_store=BsrStore.KINDLE_STORE, review_count=55, list_position=1),
    o(4, "source:2", T1, list_position=3),
]


def test_sessions_are_listed_oldest_first_with_labels():
    infos = history.sessions(OBS)
    assert [i.key for i in infos] == ["source:1", "source:2"]
    assert infos[0].label == "2026-12-01 10:00 · pasted list · 3 books"
    assert history.session_key(None, T0) == "day:2026-12-01" and history.session_key(7, T0) == "source:7"


def test_compare_shows_changes_new_and_dropped_books():
    cmp = history.compare(OBS, "source:1", "source:2")
    assert cmp.days == 14
    first, second = cmp.changes  # ordered by the later list position
    assert (first.competitor_id, second.competitor_id) == (2, 1)
    assert second.delta("best_sellers_rank") == -2000 and second.delta("review_count") == 60
    assert second.delta("price_cents") == 100 and second.delta("rating") == 0.1 and second.changed
    assert first.delta("best_sellers_rank") is None  # the store changed, so the ranks are not compared
    assert "different Amazon stores" in first.notes[0]
    assert [b.competitor_id for b in cmp.new_books] == [4] and [b.competitor_id for b in cmp.dropped_books] == [3]
    with pytest.raises(KeyError):
        history.compare(OBS, "source:1", "source:9")


def test_latest_observation_in_a_session_wins_and_trend_rows():
    later_same_day = o(1, "source:1", T0 + timedelta(minutes=5), review_count=120, snapshot_id=9)
    cmp = history.compare(OBS + [later_same_day], "source:1", "source:2")
    assert next(c for c in cmp.changes if c.competitor_id == 1).before.review_count == 120
    rows = history.trend(OBS, "review_count", [1])
    assert [(r["Book"], r["Value"]) for r in rows] == [("Book 1", 100), ("Book 1", 160)]
    assert len(history.trend(OBS, "list_position")) == 6


def _seed(s, nid, when, entries, kind="paste"):
    items = [CompetitorInput(title=t, asin=fake_asin(a), review_count=r, rating=4.4, price_usd="12.99",
                             best_sellers_rank=b, book_format="paperback", list_position=p, bsr_store="BOOKS",
                             captured_at=when) for t, a, r, b, p in entries]
    research.import_pasted_list(s, nid, items, list_name="Synthetic list", source_url=None, captured_at=when)


def test_dashboard_data_and_history_from_the_database(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic dash", product_type="coloring book", subject="animals").id
        _seed(s, nid, T0, [("Animal Coloring Book", 1, 100, 20_000, 1), ("Cat Coloring Book", 2, 40, 50_000, 2),
                           ("Cooking Basics", 3, 900, 8_000, 3)])
        _seed(s, nid, T1, [("Animal Coloring Book", 1, 130, 15_000, 2), ("Cat Coloring Book", 2, 44, 60_000, 1),
                           ("Dog Coloring Book", 4, 10, 90_000, 3)])
        research.add_evidence(s, nid, EvidenceInput(factor=ScoreFactor.CONTENT_GAPS, rating=4, note="Synthetic gap note"))
        opportunities.run_scoring(s, nid, now=T1 + timedelta(days=1))
        board = dashboard.niche_dashboard(s, nid)
        obs = dashboard.observations(s, nid)
        card = dashboard.research_card(s)
    assert board.class_counts == {"Direct": 3, "Unrelated": 1}
    assert board.stats()["books"] == 4 and board.rank_coverage == (4, 4) and board.rank_store == BsrStore.BOOKS
    assert [b.title for b in board.best_by_rank(2)] == ["Cooking Basics", "Animal Coloring Book"]
    assert [b.list_position for b in board.best_by_position()] == [1, 2, 3, 3]
    assert {step.label: step.done for step in board.progress}["Planned book described"]
    assert board.score_status is not None and board.competition_level is not None
    infos = history.sessions(obs)
    assert len(infos) == 2 and all(i.kind == "PASTE" for i in infos)
    cmp = history.compare(obs, infos[0].key, infos[1].key)
    assert [b.title for b in cmp.new_books] == ["Dog Coloring Book"]
    assert [b.title for b in cmp.dropped_books] == ["Cooking Basics"]
    assert next(c for c in cmp.changes if c.title == "Animal Coloring Book").delta("review_count") == 30
    assert card.niches == 1 and card.books == 4 and card.best_niche in (None, "Synthetic dash")


def test_manual_books_group_by_day(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic manual").id
        for i in range(2):
            research.save_competitor(s, nid, CompetitorInput(title=f"Typed {i}", asin=fake_asin(40 + i),
                                                             captured_at=T0 + timedelta(hours=i)))
        infos = history.sessions(dashboard.observations(s, nid))
    assert len(infos) == 2 or infos[0].book_count == 2  # one session per import call or per day
    assert all("typed in" in i.label or "book link" in i.label for i in infos)


# --- pages --------------------------------------------------------------------------------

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
from kdp_autopilot.ui import dashboard_pages
dashboard_pages.render_research_dashboard(bootstrap())
"""


def test_dashboard_page_without_niches(env):
    at = AppTest.from_string(SCRIPT, default_timeout=30).run()
    assert not at.exception, at.exception
    assert any("No niches yet" in i.value for i in at.info)


def test_dashboard_page_overview_and_history(env):
    with session_scope(env.session_factory) as s:
        nid = research.create_niche(s, "Synthetic page", product_type="coloring book", subject="animals").id
        _seed(s, nid, T0, [("Animal Coloring Book", 1, 100, 20_000, 1), ("Cat Coloring Book", 2, 40, 50_000, 2)])
    at = AppTest.from_string(SCRIPT, default_timeout=30).run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs] == ["Overview", "History"]
    assert any("History needs two research sessions" in i.value for i in at.info)
    with session_scope(env.session_factory) as s:
        _seed(s, nid, T1, [("Animal Coloring Book", 1, 130, 15_000, 1), ("Dog Coloring Book", 4, 10, 90_000, 2)])
    at = AppTest.from_string(SCRIPT, default_timeout=30).run()
    assert not at.exception, at.exception
    labels = [m.label for m in at.metric]
    assert "Books researched" in labels and "New books" in labels and "Dropped off" in labels
    assert any("Dog Coloring Book" in m.value for m in at.markdown)
    at.selectbox(key="hist_metric").select("Ratings").run()
    assert not at.exception, at.exception


def test_home_shows_the_research_card(env):
    script = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import pages
pages.render_dashboard(bootstrap())
"""
    at = AppTest.from_string(script, default_timeout=30).run()
    assert not at.exception, at.exception
    assert any("Paste an Amazon best-seller list" in c.value for c in at.caption)
