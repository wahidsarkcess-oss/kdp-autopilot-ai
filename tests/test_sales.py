"""Phase 7: sales imports, duplicate handling, book matching, KENP, payments, expenses, profit and export.

Synthetic data only. Nothing here contacts Amazon or KDP.
"""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DatabaseError, IntegrityError

from kdp_autopilot.analytics import aggregate as agg
from kdp_autopilot.analytics import export
from kdp_autopilot.analytics.kdp_reports import parse_sales_report
from kdp_autopilot.analytics.ledger_csv import parse_expenses_csv, parse_payments_csv
from kdp_autopilot.db.models import AuditLog, Niche, Project, Publication, SalesImport, SalesRecord
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import ExpenseCategory, PublicationFormat, SalesImportStatus
from kdp_autopilot.production.report_pdf import render_report_pdf
from kdp_autopilot.services import sales as svc

TODAY = date(2026, 12, 15)
HEADER = ("Royalty Date,Title,Author Name,ASIN/ISBN,Marketplace,Format,Royalty Type,Transaction Type,Units Sold,"
          "Units Refunded,Net Units Sold,Avg. List Price without tax,Avg. Offer Price without tax,Avg. Delivery Cost,"
          "Avg. Manufacturing Cost,Royalty,Currency\n")
US = "{m},Garden Log,A. Writer,B0TESTAAAA,Amazon.com,Kindle eBook,70%,Standard,10,0,10,4.99,4.99,0.05,,{r},USD"
UK = "{m},Garden Log,A. Writer,B0TESTAAAA,Amazon.co.uk,Kindle eBook,70%,Standard,2,0,2,3.99,3.99,0.04,,5.53,GBP"
POND = "{m},Pond Book,A. Writer,B0TESTBBBB,Amazon.com,Paperback,60%,Standard,2,0,2,9.99,9.99,,3.50,4.99,USD"


def report(*rows: str, name: str = "royalty.csv", month: str = "2026-11", royalty: str = "34.58"):
    body = HEADER + "".join(r.format(m=month, r=royalty) + "\n" for r in rows)
    return parse_sales_report(name, body.encode(), today=TODAY)


def kenp(pages: int = 1200, day: str = "2026-11-03", name: str = "kenp.csv"):
    data = (f"Date,Title,Author Name,ASIN,Marketplace,Kindle Edition Normalized Pages (KENP) Read\n"
            f"{day},Garden Log,A. Writer,B0TESTAAAA,Amazon.com,{pages}\n").encode()
    return parse_sales_report(name, data, today=TODAY)


@pytest.fixture
def factory(session_factory):
    return session_factory


def imported(factory, preview, **kw) -> int:
    with session_scope(factory) as s:
        return svc.commit_import(s, preview, **kw).id


def frame(factory):
    with session_scope(factory) as s:
        return svc.sales_frame(s), svc.expenses_frame(s), svc.payments_frame(s), svc.rates_lookup(s)


def add_project(factory, title="Garden Log", niche="Backyard ponds") -> str:
    with session_scope(factory) as s:
        n = s.scalar(select(Niche).where(Niche.name == niche)) or Niche(name=niche)
        s.add(n)
        s.flush()
        p = Project(working_title=title, niche_id=n.id)
        s.add(p)
        s.flush()
        return p.id


# --- duplicate detection --------------------------------------------------------------------------

def test_import_counts_new_lines_and_audits(factory):
    import_id = imported(factory, report(US, UK))
    with session_scope(factory) as s:
        row = s.get(SalesImport, import_id)
        assert (row.added_count, row.duplicate_count, row.status) == (2, 0, SalesImportStatus.ACTIVE)
        assert s.scalar(select(func.count()).select_from(SalesRecord)) == 2
        assert s.scalar(select(AuditLog).where(AuditLog.action == "sales_report_imported")) is not None


def test_same_file_cannot_be_imported_twice(factory):
    preview = report(US)
    imported(factory, preview)
    with session_scope(factory) as s:
        assert svc.plan_import(s, preview).same_file_import is not None
        with pytest.raises(svc.SalesError, match="already imported"):
            svc.commit_import(s, preview)


def test_same_lines_in_another_file_are_not_counted_twice(factory):
    imported(factory, report(US, UK))
    second = report(US, UK, POND, name="royalty-again.csv")  # different file, two lines already counted
    with session_scope(factory) as s:
        plan = svc.plan_import(s, second)
        assert (len(plan.new), len(plan.duplicates), len(plan.conflicts)) == (1, 2, 0)
        row = svc.commit_import(s, second)
        assert (row.added_count, row.duplicate_count) == (1, 2)
    sales, *_ = frame(factory)
    assert len(sales) == 3
    usd = agg.by_book(sales)
    garden = usd[(usd["book"] == "Garden Log") & (usd["currency"] == "USD")].iloc[0]
    assert garden["net_units"] == 10 and garden["sales_royalty_micros"] == 34_580_000


def test_conflicting_figures_need_a_choice(factory):
    imported(factory, report(US))
    changed = report(US, name="corrected.csv", royalty="35.00")
    with session_scope(factory) as s:
        assert len(svc.plan_import(s, changed).conflicts) == 1
        with pytest.raises(svc.SalesError, match="different figures"):
            svc.commit_import(s, changed)


def test_use_new_replaces_and_withdrawal_restores_the_older_line(factory):
    first = imported(factory, report(US))
    second = imported(factory, report(US, name="corrected.csv", royalty="35.00"), conflict_policy=svc.USE_NEW)
    sales, *_ = frame(factory)
    assert list(sales["royalty_micros"]) == [35_000_000] and list(sales["import_id"]) == [second]
    with session_scope(factory) as s:
        assert svc.import_line_counts(s, first)["counting"] == 0
        svc.withdraw_import(s, second, "Imported the wrong month")
    sales, *_ = frame(factory)
    assert list(sales["royalty_micros"]) == [34_580_000] and list(sales["import_id"]) == [first]


def test_keep_existing_keeps_the_counted_line(factory):
    first = imported(factory, report(US))
    imported(factory, report(US, name="other.csv", royalty="35.00"), conflict_policy=svc.KEEP_EXISTING)
    sales, *_ = frame(factory)
    assert list(sales["import_id"]) == [first] and list(sales["royalty_micros"]) == [34_580_000]


def test_withdrawn_file_can_be_imported_again_and_withdrawal_needs_a_reason(factory):
    preview = report(US)
    first = imported(factory, preview)
    with session_scope(factory) as s:
        with pytest.raises(svc.SalesError, match="why"):
            svc.withdraw_import(s, first, "")
        svc.withdraw_import(s, first, "Wrong account")
        with pytest.raises(svc.SalesError, match="already"):
            svc.withdraw_import(s, first, "again")
    sales, *_ = frame(factory)
    assert sales.empty
    again = imported(factory, preview)
    with session_scope(factory) as s:
        assert s.get(SalesImport, again).added_count == 1


def test_sales_lines_are_append_only_and_imports_frozen(factory, engine):
    import_id = imported(factory, report(US))
    with engine.begin() as conn:
        with pytest.raises(DatabaseError):
            conn.execute(text("UPDATE sales_records SET royalty_micros = 1"))
    with engine.begin() as conn:
        with pytest.raises(DatabaseError):
            conn.execute(text("DELETE FROM sales_records"))
    with engine.begin() as conn:
        with pytest.raises(DatabaseError):
            conn.execute(text("DELETE FROM sales_imports"))
    with engine.begin() as conn:
        with pytest.raises(DatabaseError):
            conn.execute(text("UPDATE sales_imports SET added_count = 99"))
    with session_scope(factory) as s:
        svc.withdraw_import(s, import_id, "test")
    with engine.begin() as conn:
        with pytest.raises(DatabaseError):
            conn.execute(text("UPDATE sales_imports SET status = 'ACTIVE'"))


def test_daily_and_monthly_lines_for_the_same_month_are_not_added_together(factory):
    day_rows = (HEADER + "2026-11-03,Garden Log,A. Writer,B0TESTAAAA,Amazon.com,Kindle eBook,70%,Standard,4,0,4,"
                "4.99,4.99,0.05,,13.83,USD\n").encode()
    imported(factory, parse_sales_report("daily.csv", day_rows, today=TODAY))
    with session_scope(factory) as s:
        plan = svc.plan_import(s, report(US))
        assert plan.overlap_notes and not plan.conflicts
    imported(factory, report(US))
    sales, *_ = frame(factory)
    monthly, dropped = agg.monthly(sales)
    assert dropped == 1
    assert monthly.iloc[0]["net_units"] == 10 and monthly.iloc[0]["sales_royalty_micros"] == 34_580_000
    assert agg.daily(sales).iloc[0]["net_units"] == 4


# --- missing data is never zero ----------------------------------------------------------------------

def test_missing_royalty_is_unknown_not_zero(factory):
    blank = "2026-11,Garden Log,A. Writer,B0TESTAAAA,Amazon.com,Kindle eBook,70%,Standard,10,0,10,,,,,,USD"
    imported(factory, report(blank))
    sales, expenses, payments, rates = frame(factory)
    month = agg.monthly(sales)[0].iloc[0]
    assert agg.is_missing(month["sales_royalty_micros"]) and month["sales_royalty_missing"] == 1
    assert agg.is_missing(month["estimated_royalty_micros"]) and not month["estimated_complete"]
    profit = agg.profit_by_month(sales, expenses, payments, rates)[0]
    assert profit.estimated_royalty_micros is None and profit.estimated_profit_micros is None


def test_months_without_reports_are_unknown(factory):
    imported(factory, report(US))
    with session_scope(factory) as s:
        svc.add_expense(s, spent_on=date(2026, 10, 5), amount="10", category=ExpenseCategory.ISBN,
                        description="ISBN", today=TODAY)
    sales, expenses, payments, rates = frame(factory)
    assert agg.missing_months(sales, date(2026, 9, 1), date(2026, 11, 30)) == [date(2026, 9, 1), date(2026, 10, 1)]
    october = agg.profit_by_month(sales, expenses, payments, rates)[0]
    assert october.month == date(2026, 10, 1) and october.estimated_royalty_micros is None
    assert october.expenses_micros == 10_000_000 and october.estimated_profit_micros is None
    total = agg.profit_total(agg.profit_by_month(sales, expenses, payments, rates))
    assert total.unknown_months == [date(2026, 10, 1)] and not total.estimated_complete


def test_kenp_royalty_unknown_until_rate_entered(factory):
    imported(factory, report(US))
    imported(factory, kenp(1200))
    sales, expenses, payments, rates = frame(factory)
    month = agg.monthly(sales, rates)[0]
    usd = month[month["currency"] == "USD"].iloc[0]
    assert usd["kenp_pages"] == 1200 and agg.is_missing(usd["kenp_royalty_micros"]) and not usd["estimated_complete"]
    with session_scope(factory) as s:
        svc.set_kenp_rate(s, date(2026, 11, 20), "amazon.com", "0.0045")
        with pytest.raises(svc.SalesError):
            svc.set_kenp_rate(s, date(2026, 11, 1), "amazon.com", "4.5")
        with pytest.raises(svc.SalesError):
            svc.set_kenp_rate(s, date(2026, 11, 1), "amazon.com", "0")
    sales, expenses, payments, rates = frame(factory)
    usd = agg.monthly(sales, rates)[0].iloc[0]
    assert usd["kenp_royalty_micros"] == 5_400_000 and usd["estimated_royalty_micros"] == 39_980_000
    assert usd["estimated_complete"]


# --- books, niches and formats ---------------------------------------------------------------------------

def test_lines_match_books_by_own_link_and_publication_asin(factory):
    garden = add_project(factory, "Garden Log", "Backyard ponds")
    pond = add_project(factory, "Pond Book Project", "Water gardens")
    imported(factory, report(US, POND))
    with session_scope(factory) as s:
        assert {u["identifier"] for u in svc.unlinked_identifiers(s)} == {"B0TESTAAAA", "B0TESTBBBB"}
        s.add(Publication(project_id=pond, book_format=PublicationFormat.PAPERBACK, asin="B0TESTBBBB"))
        s.flush()
        svc.link_identifier(s, "b0testaaaa", garden)
        with pytest.raises(svc.SalesError, match="another"):
            svc.link_identifier(s, "B0TESTBBBB", garden)
        assert svc.unlinked_identifiers(s) == []
        links = svc.book_links(s)
        assert links["B0TESTAAAA"].how == "your link" and links["B0TESTBBBB"].project_id == pond
    sales, _, _, rates = frame(factory)
    niches = agg.by_niche(sales, rates)
    assert list(niches["niche"]) == ["Backyard ponds", "Water gardens"]  # ranked by USD royalties
    formats = agg.by_format(sales, rates)
    assert set(formats["book_format"]) == {"KINDLE", "PAPERBACK"}
    with session_scope(factory) as s:
        svc.unlink_identifier(s, "B0TESTAAAA")
        assert [u["identifier"] for u in svc.unlinked_identifiers(s)] == ["B0TESTAAAA"]


def test_listing_isbn_matches_paperback_lines(factory, tmp_path):
    from tests import kdp_flow as kf

    book = kf.ready_book(factory, tmp_path / "files")
    data = kf.good_listing(factory, tmp_path / "files", book["project"], paperback_isbn="978-0-306-40615-7")
    kf.save_listing(factory, tmp_path / "files", book["project"], data)
    row = "{m},Pond Book,A. Writer,9780306406157,Amazon.com,Paperback,60%,Standard,2,0,2,9.99,9.99,,3.50,4.99,USD"
    imported(factory, report(row))
    with session_scope(factory) as s:
        link = svc.book_links(s)["9780306406157"]
        assert link.project_id == book["project"] and link.how == "ISBN in the KDP listing"


# --- payments and expenses --------------------------------------------------------------------------------

def test_paid_royalties_stay_separate_from_estimates(factory):
    imported(factory, report(US))
    with session_scope(factory) as s:
        svc.add_payment(s, royalty_month=date(2026, 11, 1), marketplace="amazon.com", amount="30.00",
                        paid_on=date(2026, 12, 14), reference="EFT", today=TODAY)
        with pytest.raises(svc.DuplicateEntryError):
            svc.add_payment(s, royalty_month=date(2026, 11, 1), marketplace="amazon.com", amount="30.00",
                            paid_on=date(2026, 12, 14), reference="EFT", today=TODAY)
        with pytest.raises(svc.SalesError):
            svc.add_payment(s, royalty_month=date(2027, 1, 1), marketplace="amazon.com", amount="1", today=TODAY)
        svc.add_expense(s, spent_on=date(2026, 11, 2), amount="25", category=ExpenseCategory.ADVERTISING,
                        description="Ads", today=TODAY)
    sales, expenses, payments, rates = frame(factory)
    month = agg.profit_by_month(sales, expenses, payments, rates)[0]
    assert month.estimated_royalty_micros == 34_580_000 and month.paid_royalty_micros == 30_000_000
    assert month.estimated_profit_micros == 9_580_000 and month.paid_profit_micros == 5_000_000


def test_payment_csv_import_skips_already_recorded(factory):
    data = (b"royalty_month,marketplace,amount,currency,payment_date,reference\n"
            b"2026-10,amazon.com,12.00,USD,2026-12-01,EFT\n")
    with session_scope(factory) as s:
        first = svc.import_payments(s, parse_payments_csv("p.csv", data, today=TODAY))
        again = svc.import_payments(s, parse_payments_csv("p.csv", data, today=TODAY))
    assert (first["added"], again["added"], again["duplicates"]) == (1, 0, 1)


def test_expenses_add_change_delete_and_duplicates(factory):
    garden = add_project(factory)
    with session_scope(factory) as s:
        e = svc.add_expense(s, spent_on=date(2026, 11, 2), amount="$25.00", category=ExpenseCategory.ADVERTISING,
                            description="Ads", project_id=garden, vendor="AdCo", today=TODAY)
        with pytest.raises(svc.DuplicateEntryError):
            svc.add_expense(s, spent_on=date(2026, 11, 2), amount="25", category=ExpenseCategory.ADVERTISING,
                            description="Ads", project_id=garden, vendor="AdCo", today=TODAY)
        svc.add_expense(s, spent_on=date(2026, 11, 2), amount="25", category=ExpenseCategory.ADVERTISING,
                        description="Ads", project_id=garden, vendor="AdCo", allow_duplicate=True, today=TODAY)
        for bad in ("0", "-5", "abc"):
            with pytest.raises(svc.SalesError):
                svc.add_expense(s, spent_on=date(2026, 11, 2), amount=bad, category=ExpenseCategory.OTHER,
                                description="x", today=TODAY)
        with pytest.raises(svc.SalesError):
            svc.add_expense(s, spent_on=date(2026, 11, 2), amount="5", category=ExpenseCategory.OTHER,
                            description="  ", today=TODAY)
        svc.update_expense(s, e.id, spent_on=date(2026, 11, 3), amount="30", category=ExpenseCategory.MARKETING,
                           description="Ads, more", project_id=garden, today=TODAY)
        assert s.get(type(e), e.id).amount_micros == 30_000_000
        svc.delete_expense(s, e.id)
        actions = set(s.scalars(select(AuditLog.action)))
        assert {"expense_added", "expense_changed", "expense_deleted"} <= actions
    _, expenses, _, _ = frame(factory)
    assert len(expenses) == 1 and expenses.iloc[0]["book"] == "Garden Log"
    assert agg.expenses_by(expenses, ["category"]).iloc[0]["amount_micros"] == 25_000_000


def test_expense_csv_import_resolves_books_and_skips_repeats(factory):
    add_project(factory, "Garden Log")
    data = (b"date,amount,currency,category,book,description,vendor\n"
            b"2026-11-02,25,USD,Advertising,garden log,Ads,AdCo\n"
            b"2026-11-03,9,USD,Editing,No Such Book,Proofread,\n")
    with session_scope(factory) as s:
        result = svc.import_expenses(s, parse_expenses_csv("e.csv", data, today=TODAY))
        again = svc.import_expenses(s, parse_expenses_csv("e.csv", data, today=TODAY))
    assert result["added"] == 2 and "No Such Book" in result["notes"][0]
    assert again["added"] == 0 and again["duplicates"] == 2
    _, expenses, _, _ = frame(factory)
    assert set(expenses["book"].fillna("-")) == {"Garden Log", "-"}


def test_other_currencies_are_not_added_to_usd_profit(factory):
    imported(factory, report(US, UK))
    with session_scope(factory) as s:
        svc.add_expense(s, spent_on=date(2026, 11, 2), amount="10", currency="EUR",
                        category=ExpenseCategory.EDITING, description="Editor", today=TODAY)
    sales, expenses, payments, rates = frame(factory)
    month = agg.profit_by_month(sales, expenses, payments, rates)[0]
    assert month.estimated_royalty_micros == 34_580_000 and month.expenses_micros == 0
    assert any("other currencies" in n for n in month.notes)
    assert set(agg.monthly(sales)[0]["currency"]) == {"GBP", "USD"}


# --- royalty checks and export ----------------------------------------------------------------------------

def test_royalty_checks_flag_differences(factory):
    off = US.replace("{r}", "30.00")
    imported(factory, report(US.replace("Garden Log", "Other").replace("B0TESTAAAA", "B0TESTCCCC"), off))
    sales, *_ = frame(factory)
    checks = agg.royalty_checks(sales)
    assert sorted(checks["status"]) == ["PASS", "WARNING"]


def test_report_export_markdown_pdf_and_csv(factory):
    imported(factory, report(US, UK))
    with session_scope(factory) as s:
        svc.add_expense(s, spent_on=date(2026, 11, 2), amount="25", category=ExpenseCategory.ADVERTISING,
                        description="=HYPERLINK(\"x\")", today=TODAY)
    sales, expenses, payments, rates = frame(factory)
    md = export.business_report_markdown(sales=sales, expenses=expenses, payments=payments, rates=rates,
                                         start=date(2026, 11, 1), end=date(2026, 11, 30))
    assert "Estimated profit: $9.58" in md and "Paid royalties recorded: unknown" in md
    assert "5.53 GBP" in md and "Nothing was fetched from Amazon or KDP" in md
    assert render_report_pdf(md, title="Business report").startswith(b"%PDF")
    csv_text = export.table_csv(expenses).decode()
    assert "'=HYPERLINK" in csv_text and "25" in csv_text
    by_book = export.table_csv(agg.by_book(sales, rates)).decode().splitlines()
    assert by_book[0].startswith("book,currency,net_units") and "34.58" in by_book[2]


def test_filters(factory):
    imported(factory, report(US, POND))
    imported(factory, report(US, name="oct.csv", month="2026-10"))
    sales, *_ = frame(factory)
    assert len(agg.filter_sales(sales, start=date(2026, 11, 15), end=date(2026, 11, 30))) == 2
    assert len(agg.filter_sales(sales, formats=["PAPERBACK"])) == 1
    assert len(agg.filter_sales(sales, marketplaces=["amazon.co.uk"])) == 0
    assert len(agg.filter_sales(sales, books=["Pond Book"])) == 1


# --- schema upgrade ------------------------------------------------------------------------------------

def test_phase6_database_upgrades_to_v7_and_keeps_data(tmp_path):
    from kdp_autopilot.config import Settings
    from kdp_autopilot.db.migrations import LATEST_VERSION, upgrade_database
    from kdp_autopilot.db.session import create_db_engine, make_session_factory
    from tests.phase_db import make_like_phase6

    settings = Settings(environment="test", data_dir=tmp_path / "data")
    db = settings.resolved_db_path
    engine = create_db_engine(db)
    upgrade_database(engine, db, settings.backup_dir)
    pid = add_project(make_session_factory(engine))
    engine.dispose()
    con = sqlite3.connect(db)
    make_like_phase6(con)
    assert con.execute("SELECT name FROM sqlite_master WHERE name='sales_records'").fetchone() is None
    con.close()
    engine = create_db_engine(db)
    result = upgrade_database(engine, db, settings.backup_dir)
    assert LATEST_VERSION == 20 and result.from_version == 6 and result.applied == (7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20)
    assert result.backup_path is not None and "pre-v7" in result.backup_path.name
    factory = make_session_factory(engine)
    with session_scope(factory) as s:
        assert s.get(Project, pid) is not None
        svc.commit_import(s, report(US))
    engine.dispose()


def test_expense_amount_must_be_positive_in_database(factory, engine):
    with engine.begin() as conn:
        with pytest.raises(IntegrityError):
            conn.execute(text("INSERT INTO expenses (spent_on, amount_micros, currency, category, description, "
                              "source, fingerprint, created_at, updated_at) VALUES ('2026-11-01', 0, 'USD', 'OTHER', "
                              "'x', 'MANUAL', 'f', '2026-11-01', '2026-11-01')"))
