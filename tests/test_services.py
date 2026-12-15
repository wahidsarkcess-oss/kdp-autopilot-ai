import json
from decimal import Decimal

from sqlalchemy import select

from kdp_autopilot.config import Settings
from kdp_autopilot.db.models import AIUsage, AuditLog, Niche, Project
from kdp_autopilot.db.session import create_db_engine, session_scope
from kdp_autopilot.domain.enums import CheckStatus
from kdp_autopilot.services import health
from kdp_autopilot.services.audit import record_audit, recent_audit_entries
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.services.health import HealthCheck, HealthReport, run_health_checks
from kdp_autopilot.services.stats import dashboard_stats


def test_bootstrap_creates_database_and_audits_once(settings):
    ctx = bootstrap(settings)
    assert settings.resolved_db_path.exists()
    assert (settings.log_dir / "kdp_autopilot.log").exists()
    ctx2 = bootstrap(settings)  # restart: no new schema event
    with session_scope(ctx2.session_factory) as s:
        actions = [e.action for e in s.scalars(select(AuditLog))]
    # The schema event is recorded once; a setup code is issued at each start while no owner exists.
    # Since Phase 8 the second start (existing database) also makes the daily full backup.
    assert actions == ["database_created", "owner_setup_code_issued",
                       "backup_created", "owner_setup_code_issued"]
    ctx.engine.dispose(); ctx2.engine.dispose()


def test_audit_details_are_json_and_redacted(session_factory):
    with session_scope(session_factory) as s:
        record_audit(s, "settings_changed", actor="owner", details={"note": "api_key=abcdef123456"})
    with session_scope(session_factory) as s:
        entry = recent_audit_entries(s)[0]
        data = json.loads(entry.details)
    assert "abcdef123456" not in data["note"]
    assert entry.actor == "owner"


def test_audit_requires_action(session_factory):
    import pytest
    with session_scope(session_factory) as s:
        with pytest.raises(ValueError):
            record_audit(s, "  ")


def test_health_all_pass_on_fresh_install(settings, engine):
    report = run_health_checks(settings, engine)
    assert {c.status for c in report.checks} == {CheckStatus.PASS}, report.checks
    assert report.overall == CheckStatus.PASS


def test_health_warns_when_external_ai_enabled(tmp_path, engine):
    s = Settings(data_dir=tmp_path, external_ai_enabled=True, max_external_api_spend_usd=Decimal("2"))
    assert health.check_cost_guard(s).status == CheckStatus.WARNING


def test_health_detects_old_python():
    assert health.check_python((3, 10, 4)).status == CheckStatus.FAIL
    assert health.check_python((3, 12, 0)).status == CheckStatus.PASS


def test_health_detects_missing_package():
    result = health.check_packages(("sqlalchemy", "definitely_not_a_real_package_xyz"))
    assert result.status == CheckStatus.FAIL and "definitely_not_a_real_package_xyz" in result.detail


def test_health_detects_uninitialised_database(tmp_path):
    engine = create_db_engine(tmp_path / "empty.db")
    assert health.check_schema(engine).status == CheckStatus.FAIL
    engine.dispose()


def test_health_detects_foreign_keys_off(tmp_path):
    from sqlalchemy import create_engine
    raw = create_engine(f"sqlite:///{tmp_path / 'raw.db'}")  # no FK listener
    assert health.check_foreign_keys(raw).status == CheckStatus.FAIL
    raw.dispose()


def test_crashing_check_is_reported_as_fail_not_pass():
    def boom():
        raise OSError("disk gone")
    result = health._safe("Exploding check", boom)
    assert result.status == CheckStatus.FAIL and "disk gone" in result.detail


def test_overall_status_ordering():
    def rep(*statuses):
        return HealthReport(tuple(HealthCheck(str(i), s, "") for i, s in enumerate(statuses)))
    assert rep().overall == CheckStatus.NOT_EVALUABLE  # no checks never means PASS
    assert rep(CheckStatus.PASS, CheckStatus.NOT_EVALUABLE).overall == CheckStatus.NOT_EVALUABLE
    assert rep(CheckStatus.PASS, CheckStatus.WARNING, CheckStatus.NOT_EVALUABLE).overall == CheckStatus.WARNING
    assert rep(CheckStatus.WARNING, CheckStatus.FAIL).overall == CheckStatus.FAIL


def test_dashboard_stats_counts_real_rows(session_factory):
    with session_scope(session_factory) as s:
        assert dashboard_stats(s).projects == 0
        s.add_all([Niche(name="n1"), Project(working_title="p1"), Project(working_title="p2")])
        s.add(AIUsage(provider="ollama", operation="t", is_external=False, cost_microusd=0))
        s.add(AIUsage(provider="future_api", operation="t", is_external=True, cost_microusd=1_250_000))
    with session_scope(session_factory) as s:
        stats = dashboard_stats(s)
    assert (stats.projects, stats.niches, stats.competitors) == (2, 1, 0)
    assert stats.external_ai_spend_usd == Decimal("1.25")
