"""Phase 7 page: Sales Analytics.

UI only. Every control calls ``kdp_autopilot.services.sales`` or the pure ``kdp_autopilot.analytics``
modules. Nothing here contacts Amazon or KDP: the owner downloads reports from KDP and uploads them.
"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

from kdp_autopilot.analytics import aggregate as agg
from kdp_autopilot.analytics import export
from kdp_autopilot.analytics import values as v
from kdp_autopilot.analytics.kdp_reports import ReportError, parse_sales_report, template_csv, workbook_sheets
from kdp_autopilot.analytics.ledger_csv import (
    LedgerError,
    expense_template_csv,
    parse_expenses_csv,
    parse_payments_csv,
    payment_template_csv,
)
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    EXPENSE_CATEGORY_LABELS,
    SALES_REPORT_KIND_LABELS,
    BookFormat,
    ExpenseCategory,
    SalesImportStatus,
    SalesReportKind,
)
from kdp_autopilot.files import UploadError
from kdp_autopilot.production.report_pdf import render_report_pdf
from kdp_autopilot.services import sales as svc
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.research_pages import _flash, _show_flash

NOT_FETCHED = ("Nothing here contacts Amazon or KDP. Download your reports from KDP's Reports page and import the "
               "Excel file (.xlsx) here as it is, choosing the sheet; a report saved as CSV works too.")
MARKETPLACES = list(v.MARKETPLACE_CURRENCY)
FORMAT_CHOICES = {"Let the file decide": None, "Kindle eBook": BookFormat.KINDLE,
                  "Paperback": BookFormat.PAPERBACK, "Hardcover": BookFormat.HARDCOVER}


def _money(micros, currency) -> str:
    return agg.money_cell(micros, currency)


def _load(ctx: AppContext):
    with session_scope(ctx.session_factory) as session:
        return (svc.sales_frame(session), svc.expenses_frame(session), svc.payments_frame(session),
                svc.rates_lookup(session))


def render_sales_analytics(ctx: AppContext) -> None:
    st.title("Sales Analytics")
    _show_flash()
    st.caption("Sales, royalties, expenses and profit from the reports you import. Unknown figures stay "
               "unknown, never zero. Estimated royalties and paid royalties are kept apart, and money is never "
               "converted between currencies. " + NOT_FETCHED)
    tabs = st.tabs(["Dashboard", "Import reports", "Royalties and payments", "Expenses", "Books", "Export"])
    with tabs[0]:
        _dashboard(ctx)
    with tabs[1]:
        _imports(ctx)
    with tabs[2]:
        _royalties(ctx)
    with tabs[3]:
        _expenses(ctx)
    with tabs[4]:
        _books(ctx)
    with tabs[5]:
        _export(ctx)


# --- dashboard ------------------------------------------------------------------------------------

def _filters(sales: pd.DataFrame, key: str, expenses: pd.DataFrame | None = None,
             payments: pd.DataFrame | None = None):
    """Date range (default: everything recorded) and book, marketplace and format filters."""
    dates = list(sales["period_start"]) if not sales.empty else []
    if expenses is not None:
        dates += list(expenses["spent_on"])
    if payments is not None:
        dates += list(payments["month"])
    first = min(dates) if dates else date.today().replace(day=1) - timedelta(days=365)
    last = max(dates) if dates else date.today()
    c1, c2 = st.columns(2)
    start = c1.date_input("From", value=v.month_start(first), key=f"{key}_from")
    end = c2.date_input("To", value=max(last, v.month_end(last)), key=f"{key}_to")
    c3, c4, c5 = st.columns(3)
    books = c3.multiselect("Books", sorted(sales["book"].dropna().unique()) if not sales.empty else [],
                           key=f"{key}_books")
    markets = c4.multiselect("Marketplaces", sorted(sales["marketplace"].dropna().unique())
                             if not sales.empty else [], key=f"{key}_markets")
    formats = c5.multiselect("Formats", sorted(sales["book_format"].dropna().unique()) if not sales.empty else [],
                             key=f"{key}_formats")
    return start, end, books, markets, formats


def _dashboard(ctx: AppContext) -> None:
    sales, expenses, payments, rates = _load(ctx)
    if sales.empty and expenses.empty and payments.empty:
        st.info("No sales reports, expenses or payments yet. Start in Import reports.")
        return
    start, end, books, markets, formats = _filters(sales, "dash", expenses, payments)
    if start > end:
        st.error("The start date is after the end date.")
        return
    chosen = agg.filter_sales(sales, start=start, end=end, books=books, marketplaces=markets, formats=formats)
    exp = agg.filter_by_month(expenses, "spent_on", start, end)
    pay = agg.filter_by_month(payments, "month", start, end)
    if books:
        exp = exp[exp["book"].isin(books)]
    currencies = agg.currencies(chosen) or [v.PRIMARY_CURRENCY]
    currency = st.selectbox("Currency for money charts", currencies,
                            index=currencies.index("USD") if "USD" in currencies else 0, key="dash_currency")

    months = agg.profit_by_month(chosen, exp, pay, rates)
    total = agg.profit_total(months)
    st.subheader("Profit in USD")
    # Two short rows instead of five narrow boxes, so the figures stay readable on a phone or tablet.
    m1, m2, m3 = st.columns(3)
    m4, m5 = st.columns(2)
    m1.metric("Estimated royalties", _money(total.estimated_royalty_micros, "USD"),
              help="From your sales reports, plus KENP reads where you entered the per-page rate.")
    m2.metric("Paid royalties", _money(total.paid_royalty_micros, "USD"), help="Payments you recorded.")
    m3.metric("Expenses", _money(total.expenses_micros, "USD"))
    m4.metric("Estimated profit", _money(total.estimated_profit_micros, "USD"))
    m5.metric("Profit on paid", _money(total.paid_profit_micros, "USD"))
    if not total.estimated_complete and months:
        st.warning("The estimated figures are incomplete. See the notes in the monthly table below.")
    gaps = agg.missing_months(chosen, start, min(end, date.today()))
    if gaps and not chosen.empty:
        st.info("No royalty report is imported for " + ", ".join(m.strftime("%b %Y") for m in gaps)
                + ". Those months are unknown, not zero.")

    profit = agg.profit_frame(months)
    if not profit.empty:
        chart = profit.assign(
            Month=profit["month"].astype(str),
            **{"Estimated profit": profit["estimated_profit_micros"].map(_to_float),
               "Expenses": profit["expenses_micros"].map(_to_float),
               "Estimated royalties": profit["estimated_royalty_micros"].map(_to_float)})
        fig = px.bar(chart, x="Month", y=["Estimated royalties", "Expenses", "Estimated profit"], barmode="group",
                     title="Net profit estimate by month (USD; gaps are unknown months)")
        st.plotly_chart(fig, width="stretch", key="chart_profit")
        st.dataframe(_show_profit(profit), hide_index=True, width="stretch")

    if chosen.empty:
        st.info("No sales lines match these filters.")
        return
    monthly, dropped = agg.monthly(chosen, rates)
    mc = monthly[monthly["currency"] == currency]
    if not mc.empty:
        fig = px.line(mc.assign(Month=mc["month"].astype(str), Royalties=mc["estimated_royalty_micros"]
                                .map(_to_float)), x="Month", y="Royalties", markers=True,
                      title=f"Revenue trend: estimated royalties by month ({currency})")
        st.plotly_chart(fig, width="stretch", key="chart_trend")
    st.markdown("**Monthly performance**")
    st.dataframe(_show_perf(monthly, "month"), hide_index=True, width="stretch")
    if dropped:
        st.caption(f"{dropped} daily line(s) are left out of monthly figures because monthly lines cover the same "
                   "book and month.")

    day = agg.daily(chosen, rates)
    st.markdown("**Daily performance**")
    if day.empty:
        st.caption("No daily lines imported. Monthly reports have no daily figures.")
    else:
        du = agg.units(chosen[chosen["granularity"] == "DAY"], ["period_start"])
        fig = px.bar(du.assign(Day=du["period_start"].astype(str), Units=du["net_units"].astype("Float64"),
                               Ordered=du["units_ordered"].astype("Float64")),
                     x="Day", y=["Units", "Ordered"], title="Units per day (royalty report net units and orders "
                                                            "report units are separate series)")
        st.plotly_chart(fig, width="stretch", key="chart_daily")
        st.dataframe(_show_perf(day, "period_start"), hide_index=True, width="stretch")

    left, right = st.columns(2)
    books_table = agg.by_book(chosen, rates)
    bc = books_table[books_table["currency"] == currency]
    with left:
        if not bc.empty:
            fig = px.bar(bc.assign(Royalties=bc["estimated_royalty_micros"].map(_to_float)), x="book", y="Royalties",
                         title=f"Royalties by title ({currency})", labels={"book": "Book"})
            st.plotly_chart(fig, width="stretch", key="chart_books")
    formats_table = agg.by_format(chosen, rates)
    fc = formats_table[formats_table["currency"] == currency]
    with right:
        if not fc.empty:
            fig = px.bar(fc.assign(Royalties=fc["estimated_royalty_micros"].map(_to_float)), x="book_format",
                         y="Royalties", title=f"Format comparison ({currency})", labels={"book_format": "Format"})
            st.plotly_chart(fig, width="stretch", key="chart_formats")
    st.markdown("**Book comparison**")
    st.dataframe(_show_perf(books_table, "book"), hide_index=True, width="stretch")
    st.markdown("**Formats**")
    st.dataframe(_show_perf(formats_table, "book_format"), hide_index=True, width="stretch")
    st.markdown("**Marketplaces**")
    st.dataframe(_show_perf(agg.by_marketplace(chosen, rates), "marketplace"), hide_index=True,
                 width="stretch")
    st.markdown("**Best-performing niches**")
    st.caption("A book counts under a niche once its sales lines are matched to a book project (see Books).")
    st.dataframe(_show_perf(agg.by_niche(chosen, rates), "niche"), hide_index=True, width="stretch")
    st.markdown("**Expenses by category**")
    by_cat = agg.expenses_by(exp, ["category"])
    if by_cat.empty:
        st.caption("No expenses recorded in this period.")
    else:
        st.dataframe(by_cat.assign(category=by_cat["category"].map(
            lambda c: EXPENSE_CATEGORY_LABELS.get(ExpenseCategory(c), c)),
            amount=[_money(a, c) for a, c in zip(by_cat["amount_micros"], by_cat["currency"], strict=True)])[
            ["category", "currency", "amount", "entries"]], hide_index=True, width="stretch")


def _to_float(value):
    """Chart value: NaN (a gap in the chart) for unknown, never 0."""
    return float("nan") if agg.is_missing(value) else float(v.micros_to_decimal(int(value)))


def _show_perf(table: pd.DataFrame, key: str) -> pd.DataFrame:
    if table.empty:
        return pd.DataFrame()
    return pd.DataFrame({
        key.replace("_", " ").capitalize(): table[key].astype(str),
        "Currency": table["currency"],
        "Net units": [agg.count_cell(x, int(m))
                      for x, m in zip(table["net_units"], table["net_units_missing"], strict=True)],
        "Units ordered": [agg.count_cell(x) for x in table["units_ordered"]],
        "KENP pages": [agg.count_cell(x, int(m))
                       for x, m in zip(table["kenp_pages"], table["kenp_pages_missing"], strict=True)],
        "Sales royalties": [_money(x, c)
                            for x, c in zip(table["sales_royalty_micros"], table["currency"], strict=True)],
        "KENP royalties": [_money(x, c) if not agg.is_missing(x) or int(m) else "-"
                           for x, c, m in zip(table["kenp_royalty_micros"], table["currency"],
                                              table["kenp_royalty_missing"], strict=True)],
        "Estimated total": [_money(x, c)
                            for x, c in zip(table["estimated_royalty_micros"], table["currency"], strict=True)],
        "Complete": ["yes" if x else "no" for x in table["estimated_complete"]],
    })


def _show_profit(profit: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({
        "Month": [m.strftime("%b %Y") for m in profit["month"]],
        "Estimated royalties": [_money(x, "USD") for x in profit["estimated_royalty_micros"]],
        "Paid royalties": [_money(x, "USD") for x in profit["paid_royalty_micros"]],
        "Expenses": [_money(x, "USD") for x in profit["expenses_micros"]],
        "Estimated profit": [_money(x, "USD") for x in profit["estimated_profit_micros"]],
        "Profit on paid": [_money(x, "USD") for x in profit["paid_profit_micros"]],
        "Notes": profit["notes"],
    })


# --- imports --------------------------------------------------------------------------------------

def _imports(ctx: AppContext) -> None:
    st.subheader("Import a KDP report")
    st.caption("Accepted: the royalty report (units and royalties), the KENP read report and the orders report, "
               "as KDP's Excel download (.xlsx, choose the sheet) or saved as CSV. The same file or sheet "
               "cannot be imported twice, and lines already counted from another file are not counted again. "
               + NOT_FETCHED)
    cols = st.columns(3)
    for col, kind in zip(cols, SalesReportKind, strict=True):
        col.download_button(f"Template: {SALES_REPORT_KIND_LABELS[kind]}", template_csv(kind),
                            file_name=f"{kind.value.lower()}_report_template.csv", mime="text/csv",
                            key=f"tpl_{kind.value}")
    upload = st.file_uploader("Report file (.xlsx or .csv)", type=["xlsx", "csv"], key="sales_upload",
                              max_upload_size=25)
    c1, c2 = st.columns(2)
    fmt_label = c1.selectbox("Format, if the file has no format column", list(FORMAT_CHOICES), key="sales_fmt")
    market = c2.selectbox("Marketplace, if the file has no marketplace column", ["Use the file"] + MARKETPLACES,
                          key="sales_market")
    if upload is None:
        _import_history(ctx)
        return
    sheet = None
    if upload.name.lower().endswith(".xlsx"):
        try:
            sheets = workbook_sheets(upload.name, upload.getvalue())
        except (UploadError, ReportError, ValueError) as exc:
            st.error(str(exc))
            _import_history(ctx)
            return
        names = [name for name, _ in sheets]
        kinds = dict(sheets)
        first = next((i for i, (_, kind) in enumerate(sheets) if kind is not None), 0)
        sheet = st.selectbox("Sheet to import", names, index=first, key="sales_sheet",
                             format_func=lambda n: f"{n} · {SALES_REPORT_KIND_LABELS[kinds[n]]}" if kinds[n]
                             else f"{n} · not a sales report")
        if kinds[sheet] is None:
            st.warning("This sheet has no report header the app knows. Choose another sheet.")
            _import_history(ctx)
            return
    try:
        preview = parse_sales_report(upload.name, upload.getvalue(), default_format=FORMAT_CHOICES[fmt_label],
                                     default_marketplace=None if market == "Use the file" else market, sheet=sheet)
    except (UploadError, ReportError, ValueError) as exc:
        st.error(str(exc))
        _import_history(ctx)
        return
    with session_scope(ctx.session_factory) as session:
        plan = svc.plan_import(session, preview)
        same = plan.same_file_import
        same_text = (f"This exact file was already imported on {same.imported_at:%Y-%m-%d} (import #{same.id})."
                     if same else None)
        conflicts = [{"Row": line.row, "Book": line.title or line.identifier, "Period": str(line.period_start),
                      "Marketplace": line.marketplace, "Counted royalty now": _money(old.royalty_micros, old.currency),
                      "Royalty in this file": _money(line.royalty_micros, line.currency),
                      "Units now": agg.count_cell(old.net_units), "Units in file": agg.count_cell(line.net_units)}
                     for line, old in plan.conflicts]
    st.markdown(f"**{SALES_REPORT_KIND_LABELS[preview.kind]}** · {preview.total_rows} row(s) read · "
                f"{len(preview.lines)} valid line(s) · {len(preview.errors)} row(s) with problems")
    if preview.period_range:
        st.caption(f"Covers {preview.period_range[0]} to {preview.period_range[1]}.")
    a, b, c = st.columns(3)
    a.metric("New lines", len(plan.new))
    b.metric("Already counted (skipped)", len(plan.duplicates))
    c.metric("Different figures", len(plan.conflicts))
    for note in preview.warnings + plan.overlap_notes:
        st.warning(theme.no_images(note))
    if preview.errors:
        with st.expander(f"Rows that will not be imported ({len(preview.errors)})"):
            st.dataframe(pd.DataFrame([{"Row": e.row, "Problem": e.message} for e in preview.errors[:200]]),
                         hide_index=True, width="stretch")
    policy = None
    if conflicts:
        st.markdown("**These lines are already counted with different figures from an earlier report.**")
        st.dataframe(pd.DataFrame(conflicts), hide_index=True, width="stretch")
        choice = st.radio("Which figures should count?", ["Use the figures in this file",
                                                          "Keep the figures already counted"],
                          index=None, key="sales_policy")
        policy = {"Use the figures in this file": svc.USE_NEW,
                  "Keep the figures already counted": svc.KEEP_EXISTING}.get(choice)
    if same_text:
        st.error(same_text + " Withdraw that import below first if you want to import it again.")
    disabled = not plan.can_import or (bool(conflicts) and policy is None)
    if st.button("Import report", type="primary", disabled=disabled, key="sales_import_btn"):
        try:
            with session_scope(ctx.session_factory) as session:
                row = svc.commit_import(session, preview, conflict_policy=policy)
                message = (f"Imported {row.filename}: {row.added_count} new line(s), {row.duplicate_count} already "
                           f"counted, {row.replaced_count} replaced, {row.kept_older_count} kept as before.")
        except svc.SalesError as exc:
            st.error(str(exc))
        else:
            _flash(message)
    _import_history(ctx)


def _import_history(ctx: AppContext) -> None:
    st.subheader("Imported reports")
    with session_scope(ctx.session_factory) as session:
        rows = []
        for imp in svc.list_imports(session):
            counts = svc.import_line_counts(session, imp.id)
            rows.append({"ID": imp.id, "File": imp.filename, "Kind": SALES_REPORT_KIND_LABELS[imp.report_kind],
                         "Period": f"{imp.period_start} to {imp.period_end}" if imp.period_start else "-",
                         "Imported (UTC)": f"{imp.imported_at:%Y-%m-%d %H:%M}",
                         "New": imp.added_count, "Already counted": imp.duplicate_count,
                         "Replaced": imp.replaced_count, "Kept older": imp.kept_older_count,
                         "Counting now": counts["counting"], "Problem rows": imp.error_count,
                         "Status": "Active" if imp.status == SalesImportStatus.ACTIVE
                         else f"Withdrawn: {imp.withdrawn_reason}"})
    if not rows:
        st.caption("No reports imported yet.")
        return
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    active = [r["ID"] for r in rows if r["Status"] == "Active"]
    if not active:
        return
    with st.form("withdraw_import"):
        st.markdown("**Withdraw an import**")
        st.caption("Its lines stop counting; any older lines they replaced count again. Nothing is deleted and the "
                   "change is kept in the audit log.")
        import_id = st.selectbox("Import", active, format_func=lambda i: f"#{i}")
        reason = st.text_input("Why", max_chars=300)
        if st.form_submit_button("Withdraw import"):
            try:
                with session_scope(ctx.session_factory) as session:
                    svc.withdraw_import(session, import_id, reason)
            except svc.SalesError as exc:
                st.error(str(exc))
            else:
                _flash(f"Import #{import_id} withdrawn.")


# --- royalties, KENP rates and payments ----------------------------------------------------------------

def _royalties(ctx: AppContext) -> None:
    st.subheader("KENP per-page rates")
    st.caption("KDP publishes the KDP Select Global Fund rate per page each month. Enter it here to estimate "
               "page-read royalties; without it those royalties stay unknown.")
    with st.form("kenp_rate"):
        c1, c2, c3 = st.columns(3)
        month = c1.date_input("Month", value=v.month_start(date.today()) - timedelta(days=1))
        market = c2.selectbox("Marketplace", MARKETPLACES)
        rate = c3.text_input("Rate per page", placeholder="0.0045")
        note = st.text_input("Note (optional)", max_chars=300)
        if st.form_submit_button("Save rate"):
            try:
                with session_scope(ctx.session_factory) as session:
                    svc.set_kenp_rate(session, month, market, rate, note=note or None)
            except svc.SalesError as exc:
                st.error(str(exc))
            else:
                _flash("Rate saved.")
    with session_scope(ctx.session_factory) as session:
        rates = [(r.id, r.month, r.marketplace, r.currency, v.micros_to_decimal(r.rate_micros_per_page), r.note)
                 for r in svc.kenp_rates(session)]
    if rates:
        st.dataframe(pd.DataFrame([{"Month": m.strftime("%b %Y"), "Marketplace": mk, "Rate": f"{r} {c}",
                                    "Note": n or ""} for _, m, mk, c, r, n in rates]),
                     hide_index=True, width="stretch")
        names = {i: f"{m:%b %Y} · {mk}" for i, m, mk, *_ in rates}
        c1, c2 = st.columns([3, 1])
        rate_id = c1.selectbox("Rate to delete", list(names), format_func=names.get, key="rate_del")
        if c2.button("Delete rate", key="rate_del_btn"):
            with session_scope(ctx.session_factory) as session:
                svc.delete_kenp_rate(session, rate_id)
            _flash("Rate deleted.")

    st.subheader("Paid royalties")
    st.caption("Record what KDP actually paid you for a royalty month. These are kept apart from the estimated "
               "royalties in your sales reports. Don't enter bank or card numbers.")
    with st.form("payment"):
        c1, c2, c3, c4 = st.columns(4)
        month = c1.date_input("Royalty month", value=v.month_start(date.today()) - timedelta(days=1))
        market = c2.selectbox("Marketplace", MARKETPLACES, key="pay_market")
        amount = c3.text_input("Amount paid")
        currency = c4.text_input("Currency (blank: the marketplace's)", max_chars=3)
        c5, c6 = st.columns(2)
        paid_on = c5.date_input("Payment date", value=None)
        reference = c6.text_input("Payment reference (optional)", max_chars=200)
        if st.form_submit_button("Save payment"):
            try:
                with session_scope(ctx.session_factory) as session:
                    svc.add_payment(session, royalty_month=month, marketplace=market, amount=amount,
                                    currency=currency or None, paid_on=paid_on, reference=reference or None)
            except svc.SalesError as exc:
                st.error(str(exc))
            else:
                _flash("Payment saved.")
    upload = st.file_uploader("Import payments from CSV", type=["csv"], key="pay_upload", max_upload_size=25)
    st.download_button("Payments template", payment_template_csv(), file_name="payments_template.csv",
                       mime="text/csv", key="pay_tpl")
    if upload is not None:
        _ledger_import(ctx, upload, parse_payments_csv, svc.import_payments, "pay")
    with session_scope(ctx.session_factory) as session:
        rows = [(p.id, p.royalty_month, p.marketplace, p.currency, p.amount_micros, p.paid_on, p.reference)
                for p in svc.payments(session)]
    if rows:
        st.dataframe(pd.DataFrame([{"Royalty month": m.strftime("%b %Y"), "Marketplace": mk,
                                    "Amount": _money(a, c), "Paid on": str(d or "-"), "Reference": r or ""}
                                   for _, m, mk, c, a, d, r in rows]), hide_index=True, width="stretch")
        names = {i: f"{m:%b %Y} · {mk} · {_money(a, c)}" for i, m, mk, c, a, *_ in rows}
        c1, c2 = st.columns([3, 1])
        pay_id = c1.selectbox("Payment to delete", list(names), format_func=names.get, key="pay_del")
        if c2.button("Delete payment", key="pay_del_btn"):
            with session_scope(ctx.session_factory) as session:
                svc.delete_payment(session, pay_id)
            _flash("Payment deleted.")

    st.subheader("Royalty checks")
    st.caption("Each royalty line is recalculated from its prices, delivery or printing cost and royalty plan, and "
               "compared with what KDP reported. A difference can come from KDP's own rounding, taxes or a price "
               "change during the period, so check the line in KDP before acting on it.")
    sales, *_ = _load(ctx)
    checks = agg.royalty_checks(sales)
    if checks.empty:
        st.caption("No royalty report lines yet.")
        return
    counts = checks["status"].value_counts().to_dict()
    a, b, c = st.columns(3)
    a.metric("Match", counts.get("PASS", 0))
    b.metric("Differ", counts.get("WARNING", 0))
    c.metric("Could not check", counts.get("NOT_EVALUABLE", 0))
    shown = checks[checks["status"] != "PASS"]
    if not shown.empty:
        st.dataframe(pd.DataFrame({"Period": shown["period_start"].astype(str), "Book": shown["book"],
                                   "Marketplace": shown["marketplace"], "Format": shown["book_format"],
                                   "Status": shown["status"], "Detail": shown["detail"]}),
                     hide_index=True, width="stretch")


def _ledger_import(ctx: AppContext, upload, parser, importer, key: str) -> None:
    try:
        preview = parser(upload.name, upload.getvalue())
    except (UploadError, LedgerError, ValueError) as exc:
        st.error(str(exc))
        return
    st.markdown(f"{preview.total_rows} row(s) read · {len(preview.rows)} valid · {len(preview.errors)} with problems")
    for note in preview.warnings:
        st.warning(theme.no_images(note))
    if preview.errors:
        st.dataframe(pd.DataFrame([{"Row": e.row, "Problem": e.message} for e in preview.errors[:200]]),
                     hide_index=True, width="stretch")
    if st.button("Import these rows", disabled=not preview.rows, key=f"{key}_import_btn"):
        with session_scope(ctx.session_factory) as session:
            result = importer(session, preview)
        notes = result.get("notes") or []
        _flash(f"Added {result['added']}; {result['duplicates']} already recorded and skipped."
               + (" " + " ".join(notes[:5]) if notes else ""))


# --- expenses ------------------------------------------------------------------------------------

def _expenses(ctx: AppContext) -> None:
    st.subheader("Add an expense")
    with session_scope(ctx.session_factory) as session:
        projects = svc.project_choices(session)
    book_names = {None: "Not for one book"} | dict(projects)
    with st.form("expense"):
        c1, c2, c3 = st.columns(3)
        spent_on = c1.date_input("Date", value=date.today())
        amount = c2.text_input("Amount")
        currency = c3.text_input("Currency", value="USD", max_chars=3)
        c4, c5 = st.columns(2)
        category = c4.selectbox("Category", list(ExpenseCategory), format_func=EXPENSE_CATEGORY_LABELS.get)
        project_id = c5.selectbox("Book", list(book_names), format_func=book_names.get)
        description = st.text_input("Description", max_chars=500)
        vendor = st.text_input("Vendor (optional)", max_chars=200)
        allow = st.checkbox("Save even if the same expense is already recorded")
        if st.form_submit_button("Save expense"):
            try:
                with session_scope(ctx.session_factory) as session:
                    svc.add_expense(session, spent_on=spent_on, amount=amount, category=category,
                                    description=description, currency=currency, project_id=project_id,
                                    vendor=vendor or None, allow_duplicate=allow)
            except svc.SalesError as exc:
                st.error(str(exc))
            else:
                _flash("Expense saved.")
    upload = st.file_uploader("Import expenses from CSV", type=["csv"], key="exp_upload", max_upload_size=25)
    st.download_button("Expenses template", expense_template_csv(), file_name="expenses_template.csv",
                       mime="text/csv", key="exp_tpl")
    if upload is not None:
        _ledger_import(ctx, upload, parse_expenses_csv, svc.import_expenses, "exp")
    with session_scope(ctx.session_factory) as session:
        rows = [(e.id, e.spent_on, e.amount_micros, e.currency, e.category, e.project_id, e.description, e.vendor)
                for e in svc.expenses(session)]
    st.subheader("Expenses")
    if not rows:
        st.caption("No expenses recorded yet.")
        return
    st.dataframe(pd.DataFrame([{"Date": str(d), "Amount": _money(a, c), "Category": EXPENSE_CATEGORY_LABELS[cat],
                                "Book": book_names.get(p, p), "Description": desc, "Vendor": ven or ""}
                               for _, d, a, c, cat, p, desc, ven in rows]), hide_index=True, width="stretch")
    names = {r[0]: f"{r[1]} · {_money(r[2], r[3])} · {r[6][:40]}" for r in rows}
    expense_id = st.selectbox("Expense to change or delete", list(names), format_func=names.get, key="exp_pick")
    current = next(r for r in rows if r[0] == expense_id)
    with st.form("expense_edit"):
        c1, c2, c3 = st.columns(3)
        spent_on = c1.date_input("Date", value=current[1])
        amount = c2.text_input("Amount", value=str(v.micros_to_decimal(current[2])))
        currency = c3.text_input("Currency", value=current[3], max_chars=3)
        c4, c5 = st.columns(2)
        cats = list(ExpenseCategory)
        category = c4.selectbox("Category", cats, index=cats.index(current[4]), format_func=EXPENSE_CATEGORY_LABELS.get)
        ids = list(book_names)
        project_id = c5.selectbox("Book", ids, index=ids.index(current[5]) if current[5] in ids else 0,
                                  format_func=book_names.get)
        description = st.text_input("Description", value=current[6], max_chars=500)
        vendor = st.text_input("Vendor", value=current[7] or "", max_chars=200)
        save, delete = st.columns(2)
        saved = save.form_submit_button("Save changes")
        deleted = delete.form_submit_button("Delete expense")
    if saved or deleted:
        try:
            with session_scope(ctx.session_factory) as session:
                if deleted:
                    svc.delete_expense(session, expense_id)
                else:
                    svc.update_expense(session, expense_id, spent_on=spent_on, amount=amount, category=category,
                                       description=description, currency=currency, project_id=project_id,
                                       vendor=vendor or None)
        except svc.SalesError as exc:
            st.error(str(exc))
        else:
            _flash("Expense deleted." if deleted else "Expense changed.")


# --- books -----------------------------------------------------------------------------------------

def _books(ctx: AppContext) -> None:
    st.subheader("Match report lines to your books")
    st.caption("Lines are matched by ASIN or ISBN: your own links first, then ASINs recorded in Publishing Manager, "
               "then the paperback ISBN in a KDP listing. A matched line counts for that book and its niche. "
               "Coloring books, puzzle books, journals and tracing books count under their own kind, in place of a niche.")
    with session_scope(ctx.session_factory) as session:
        links = svc.book_links(session)
        projects = dict(svc.link_choices(session))
        unlinked = svc.unlinked_identifiers(session)
        own = svc.own_links(session)
    if links:
        st.dataframe(pd.DataFrame([{"ASIN or ISBN": k, "Book": projects.get(link.project_id, link.project_id),
                                    "Matched by": link.how} for k, link in sorted(links.items())]),
                     hide_index=True, width="stretch")
    if unlinked:
        st.markdown("**Not matched to a book yet**")
        st.dataframe(pd.DataFrame(unlinked).rename(columns={"identifier": "ASIN or ISBN", "title": "Title in report",
                                                            "lines": "Lines"}), hide_index=True,
                     width="stretch")
    if not projects:
        st.info("Make a book first (Create a book, Coloring book, Puzzle book, Journal and planner or Tracing book) to match "
                "report lines to it.")
        return
    with st.form("link_identifier"):
        c1, c2 = st.columns(2)
        default = unlinked[0]["identifier"] if unlinked else ""
        identifier = c1.text_input("ASIN or ISBN", value=default)
        project_id = c2.selectbox("Book", list(projects), format_func=projects.get)
        if st.form_submit_button("Link"):
            try:
                with session_scope(ctx.session_factory) as session:
                    svc.link_identifier(session, identifier, project_id)
            except svc.SalesError as exc:
                st.error(str(exc))
            else:
                _flash("Linked.")
    if own:
        c1, c2 = st.columns([3, 1])
        target = c1.selectbox("Your link to remove", own, key="unlink_pick")
        if c2.button("Remove link", key="unlink_btn"):
            with session_scope(ctx.session_factory) as session:
                svc.unlink_identifier(session, target)
            _flash("Link removed.")


# --- export ------------------------------------------------------------------------------------------

def _export(ctx: AppContext) -> None:
    st.subheader("Export reports")
    sales, expenses, payments, rates = _load(ctx)
    start, end, books, markets, formats = _filters(sales, "exp", expenses, payments)
    if start > end:
        st.error("The start date is after the end date.")
        return
    chosen = agg.filter_sales(sales, start=start, end=end, books=books, marketplaces=markets, formats=formats)
    exp = agg.filter_by_month(expenses, "spent_on", start, end)
    pay = agg.filter_by_month(payments, "month", start, end)
    markdown = export.business_report_markdown(sales=chosen, expenses=exp, payments=pay, rates=rates, start=start,
                                               end=end)
    stamp = f"{start:%Y%m%d}-{end:%Y%m%d}"
    c1, c2 = st.columns(2)
    c1.download_button("Business report (Markdown)", markdown, file_name=f"business_report_{stamp}.md",
                       mime="text/markdown", key="dl_md")
    if c2.button("Make PDF report", key="make_pdf"):
        st.session_state["analytics_pdf"] = render_report_pdf(markdown, title="Business report")
    if st.session_state.get("analytics_pdf"):
        c2.download_button("Business report (PDF)", st.session_state["analytics_pdf"],
                           file_name=f"business_report_{stamp}.pdf", mime="application/pdf", key="dl_pdf")
    monthly, _ = agg.monthly(chosen, rates)
    tables = {
        "monthly_performance": monthly,
        "royalties_by_title": agg.by_book(chosen, rates),
        "formats": agg.by_format(chosen, rates),
        "marketplaces": agg.by_marketplace(chosen, rates),
        "niches": agg.by_niche(chosen, rates),
        "daily_performance": agg.daily(chosen, rates),
        "profit_by_month_usd": agg.profit_frame(agg.profit_by_month(chosen, exp, pay, rates)),
        "sales_lines": chosen,
        "royalty_checks": agg.royalty_checks(chosen),
        "expenses": exp,
        "payments": pay,
    }
    st.caption("CSV files: money is in each line's own currency; a blank cell means unknown, never zero.")
    cols = st.columns(3)
    for i, (name, table) in enumerate(tables.items()):
        cols[i % 3].download_button(f"{name.replace('_', ' ').capitalize()} (CSV)", export.table_csv(table),
                                    file_name=f"{name}_{stamp}.csv", mime="text/csv", key=f"dl_{name}")
    with st.expander("Preview the report"):
        st.markdown(theme.no_images(markdown))
