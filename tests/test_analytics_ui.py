"""Headless UI tests for Sales Analytics (Phase 7): synthetic data, no network."""

from __future__ import annotations

from datetime import date

import pytest
import streamlit as st
from sqlalchemy import func, select
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import Expense, SalesImport, SalesRecord
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import ExpenseCategory, SalesImportStatus
from kdp_autopilot.services import sales as svc
from kdp_autopilot.services.bootstrap import bootstrap
from tests.test_quality_ui import widget

PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import analytics_pages
analytics_pages.render_sales_analytics(bootstrap())
"""
REPORT = (b"Royalty Date,Title,Author Name,ASIN/ISBN,Marketplace,Format,Royalty Type,Transaction Type,Units Sold,"
          b"Units Refunded,Net Units Sold,Avg. List Price without tax,Avg. Offer Price without tax,Avg. Delivery Cost,"
          b"Avg. Manufacturing Cost,Royalty,Currency\n"
          b"2026-11-03,Garden Log,A. Writer,B0TESTAAAA,Amazon.com,Kindle eBook,70%,Standard,10,0,10,4.99,4.99,0.05,,"
          b"34.58,USD\n"
          b"2026-11-04,Garden Log,A. Writer,B0TESTAAAA,Amazon.com,Kindle eBook,70%,Standard,2,0,2,4.99,4.99,0.05,,"
          b"6.92,USD\n")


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


def run() -> AppTest:
    at = AppTest.from_string(PAGE, default_timeout=120).run()
    assert not at.exception, at.exception
    return at


def texts(at) -> str:
    return " ".join(e.value for kind in (at.info, at.success, at.error, at.warning, at.markdown, at.caption)
                    for e in kind)


def count(ctx, model) -> int:
    with session_scope(ctx.session_factory) as s:
        return s.scalar(select(func.count()).select_from(model))


def upload(at, data: bytes, name: str = "royalty.csv"):
    at.file_uploader[0].set_value((name, data, "text/csv"))
    at.run()
    assert not at.exception, at.exception
    return at


def test_empty_page_explains_and_offers_templates(env):
    at = run()
    assert at.title[0].value == "Sales Analytics"
    body = texts(at)
    assert "No sales reports, expenses or payments yet" in body and "Nothing here contacts Amazon or KDP" in body
    # The guidance matches what the importer reads: KDP's .xlsx as it is, or a CSV.
    assert "Excel file (.xlsx) here as it is" in body and "saved as CSV works too" in body
    assert "save each sheet as CSV" not in body
    labels = [b.label for b in at.get("download_button")]
    assert "Template: Royalty report (estimated royalties)" in labels
    assert "Expenses template" in labels and "Payments template" in labels


def test_report_upload_preview_import_and_duplicate_refusal(env):
    at = upload(run(), REPORT)
    assert "2 valid line(s)" in texts(at)
    assert [m.value for m in at.metric][:3] == ["2", "0", "0"]
    widget(at.button, "Import report").click().run()
    assert not at.exception, at.exception
    assert "2 new line(s)" in texts(at)
    assert count(env, SalesRecord) == 2
    at = upload(run(), REPORT)  # the same file again
    assert "already imported" in texts(at)
    assert widget(at.button, "Import report").disabled
    assert count(env, SalesRecord) == 2


def test_conflicting_lines_need_a_choice_in_the_page(env):
    at = upload(run(), REPORT)
    widget(at.button, "Import report").click().run()
    at = upload(run(), REPORT.replace(b"34.58", b"35.00"), name="corrected.csv")
    assert "different figures" in texts(at)
    assert widget(at.button, "Import report").disabled
    at.radio[0].set_value("Use the figures in this file").run()
    widget(at.button, "Import report").click().run()
    assert not at.exception, at.exception
    assert "1 replaced" in texts(at)
    with session_scope(env.session_factory) as s:
        frame = svc.sales_frame(s)
    assert sorted(frame["royalty_micros"]) == [6_920_000, 35_000_000]


def test_dashboard_shows_unknowns_charts_and_withdrawal(env):
    with session_scope(env.session_factory) as s:
        from kdp_autopilot.analytics.kdp_reports import parse_sales_report

        svc.commit_import(s, parse_sales_report("royalty.csv", REPORT))
        svc.add_expense(s, spent_on=date(2026, 10, 5), amount="12", category=ExpenseCategory.EDITING,
                        description="Proofread")
    at = run()
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Estimated royalties"] == "$41.50" and metrics["Paid royalties"] == "unknown"
    assert metrics["Expenses"] == "$12.00"
    assert "Oct 2026" in texts(at) and "unknown, not zero" in texts(at)
    assert len(at.get("plotly_chart")) >= 3
    form_reason = widget(at.text_input, "Why")
    form_reason.set_value("Wrong account")
    widget(at.button, "Withdraw import").click().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        assert s.scalar(select(SalesImport.status)) == SalesImportStatus.WITHDRAWN


def test_expense_and_payment_forms(env):
    at = run()
    widget(at.text_input, "Amount").set_value("25.00")
    widget(at.text_input, "Description").set_value("Cover photo")
    widget(at.button, "Save expense").click().run()
    assert not at.exception, at.exception
    assert count(env, Expense) == 1
    at = run()
    widget(at.text_input, "Amount paid").set_value("abc")
    widget(at.button, "Save payment").click().run()
    assert at.error and "number" in at.error[0].value


def test_export_tab_offers_reports(env):
    with session_scope(env.session_factory) as s:
        from kdp_autopilot.analytics.kdp_reports import parse_sales_report

        svc.commit_import(s, parse_sales_report("royalty.csv", REPORT))
    at = run()
    labels = [b.label for b in at.get("download_button")]
    assert "Business report (Markdown)" in labels and "Monthly performance (CSV)" in labels
    widget(at.button, "Make PDF report").click().run()
    assert not at.exception, at.exception
    assert "Business report (PDF)" in [b.label for b in at.get("download_button")]
