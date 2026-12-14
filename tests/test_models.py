from datetime import datetime, timezone

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError, StatementError

from kdp_autopilot.db.models import AIUsage, AuditLog, Competitor, Niche, Project, ResearchSource, UserSetting
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BookFormat, BookType, PublicationStatus, SourceType

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
EXPECTED_TABLES = {
    "user_settings", "audit_logs", "ai_usage", "niches", "research_sources", "competitors", "projects", "schema_version",
}


def test_all_phase1_tables_exist(engine):
    assert EXPECTED_TABLES <= set(inspect(engine).get_table_names())


def test_foreign_keys_enforced_on_every_connection(engine):
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1


def _niche(session, name="Synthetic test niche"):
    niche = Niche(name=name, description="Synthetic data for tests")
    session.add(niche)
    session.flush()
    return niche


def test_project_gets_unique_id_and_draft_status(session_factory):
    with session_scope(session_factory) as s:
        a = Project(working_title="Synthetic book A", book_type=BookType.WORKBOOK)
        b = Project(working_title="Synthetic book B")
        s.add_all([a, b])
    assert a.id and b.id and a.id != b.id and len(a.id) == 36
    assert a.status == PublicationStatus.DRAFT
    assert a.created_at is not None and a.updated_at is not None


def test_research_and_competitor_relationships(session_factory):
    with session_scope(session_factory) as s:
        niche = _niche(s)
        source = ResearchSource(
            niche=niche, source_type=SourceType.MANUAL_ENTRY, captured_at=NOW, notes="typed in by owner"
        )
        comp = Competitor(
            niche=niche, research_source=source, title="Example Competitor Title", author="A. Writer",
            book_format=BookFormat.PAPERBACK, price_cents=1299, captured_at=NOW,
        )
        s.add_all([source, comp])
    with session_scope(session_factory) as s:
        stored = s.scalars(select(Competitor)).one()
        assert stored.niche.name == "Synthetic test niche"
        assert stored.research_source.source_type == SourceType.MANUAL_ENTRY
        # Unknown values stay unknown, never zero
        assert stored.rating is None and stored.review_count is None


def test_competitor_requires_existing_niche(session_factory):
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            s.add(Competitor(niche_id=9999, title="Orphan", captured_at=NOW))


def test_niche_with_evidence_cannot_be_deleted(session_factory):
    with session_scope(session_factory) as s:
        niche = _niche(s)
        s.add(Competitor(niche=niche, title="Kept evidence", captured_at=NOW))
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            s.execute(text("DELETE FROM niches"))


@pytest.mark.parametrize(
    "kwargs",
    [{"rating": 5.5}, {"rating": -1.0}, {"review_count": -3}, {"price_cents": -1}],
)
def test_competitor_value_constraints(session_factory, kwargs):
    with session_scope(session_factory) as s:
        niche_id = _niche(s).id
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            s.add(Competitor(niche_id=niche_id, title="Bad values", captured_at=NOW, **kwargs))


def test_niche_names_are_unique(session_factory):
    with session_scope(session_factory) as s:
        _niche(s, "Duplicate")
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            _niche(s, "Duplicate")


def test_invalid_enum_value_is_rejected(session_factory):
    with pytest.raises((StatementError, IntegrityError, LookupError, ValueError)):
        with session_scope(session_factory) as s:
            s.add(Project(working_title="x", status="NOT_A_STATUS"))


def test_research_source_requires_capture_date(session_factory):
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            s.add(ResearchSource(source_type=SourceType.CSV_IMPORT))


def test_ai_usage_cost_cannot_be_negative(session_factory):
    with pytest.raises(IntegrityError):
        with session_scope(session_factory) as s:
            s.add(AIUsage(provider="ollama", operation="test", cost_microusd=-1))


def test_user_settings_and_audit_round_trip(session_factory):
    with session_scope(session_factory) as s:
        s.add(UserSetting(key="pen_name", value="Synthetic Pen Name"))
        s.add(AuditLog(actor="tester", action="unit_test"))
    with session_scope(session_factory) as s:
        assert s.scalars(select(UserSetting)).one().value == "Synthetic Pen Name"
        assert s.scalars(select(AuditLog).where(AuditLog.action == "unit_test")).one().actor == "tester"


def test_session_scope_rolls_back_on_error(session_factory):
    with pytest.raises(RuntimeError):
        with session_scope(session_factory) as s:
            s.add(Niche(name="Should not persist"))
            s.flush()
            raise RuntimeError("boom")
    with session_scope(session_factory) as s:
        assert s.scalars(select(Niche).where(Niche.name == "Should not persist")).first() is None
