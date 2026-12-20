"""The date the owner last compared the app's KDP numbers with KDP's help pages."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import select

from kdp_autopilot.db.models import AuditLog, UserSetting
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import rules_age as ra
from tests.test_kdp_ui import LISTING, env, press, run, texts  # noqa: F401  (env is a fixture)

TODAY = date(2026, 12, 20)


def test_never_checked_is_a_warning_not_a_pass(session_factory):
    with session_scope(session_factory) as s:
        for kind in (ra.LISTING, ra.SPEC):
            f = ra.freshness(s, kind, TODAY)
            assert f.status == ra.NEVER and f.verified_on is None
            assert "not yet recorded" in f.message


def test_recent_and_old_dates(session_factory):
    with session_scope(session_factory) as s:
        ra.mark_verified(s, ra.LISTING, today=TODAY - timedelta(days=30))
        assert ra.freshness(s, ra.LISTING, TODAY).status == ra.OK
        assert ra.freshness(s, ra.SPEC, TODAY).status == ra.NEVER  # each kind on its own
        ra.mark_verified(s, ra.LISTING, today=TODAY - timedelta(days=ra.MAX_AGE_DAYS + 1))
        old = ra.freshness(s, ra.LISTING, TODAY)
        assert old.status == ra.OLD and old.age_days == ra.MAX_AGE_DAYS + 1 and "check again" in old.message
        ra.mark_verified(s, ra.LISTING, today=TODAY + timedelta(days=3))  # a clock that ran ahead
        assert ra.freshness(s, ra.LISTING, TODAY).status == ra.OLD
    with session_scope(session_factory) as s:
        audits = s.scalars(select(AuditLog).where(AuditLog.action == "kdp_rules_verified")).all()
        assert len(audits) == 3


def test_unreadable_date_counts_as_never(session_factory):
    with session_scope(session_factory) as s:
        s.add(UserSetting(key="rules.verified_on:listing", value="soon"))
    with session_scope(session_factory) as s:
        assert ra.freshness(s, ra.LISTING, TODAY).status == ra.NEVER


def test_recording_the_date_leaves_the_rules_unchanged(session_factory):
    with session_scope(session_factory) as s:
        before = lst.load_rules(s).model_dump_json()
        ra.mark_verified(s, ra.LISTING, today=TODAY)
        assert lst.load_rules(s).model_dump_json() == before  # saved listings stay current
        assert not lst.rules_are_customised(s)


def test_unknown_kind_is_refused(session_factory):
    with session_scope(session_factory) as s, pytest.raises(ValueError):
        ra.freshness(s, "prices", TODAY)


def test_listing_builder_warns_then_records_the_check(env):  # noqa: F811  (the imported fixture)
    at = run(LISTING)
    assert any("not yet recorded" in w.value for w in at.warning)
    press(at, "I checked these against KDP's help pages today")
    assert not any("not yet recorded" in w.value for w in at.warning)
    assert "You checked the KDP listing rules" in texts(at)
    with session_scope(env.session_factory) as s:
        assert ra.freshness(s, ra.LISTING).status == ra.OK
        assert ra.freshness(s, ra.SPEC).status == ra.NEVER
