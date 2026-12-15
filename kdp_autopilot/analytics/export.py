"""Report export: CSV tables and a Markdown or PDF business report. Unknown values stay "unknown"."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timezone

import pandas as pd

from kdp_autopilot.analytics import aggregate as agg
from kdp_autopilot.analytics import values as v
from kdp_autopilot.files import spreadsheet_safe

MONEY_SUFFIX = "_micros"


def table_csv(frame: pd.DataFrame) -> bytes:
    """A table as CSV. Money columns are written as decimals; blank means unknown, never zero."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    headers = [c[: -len(MONEY_SUFFIX)] if c.endswith(MONEY_SUFFIX) else c for c in frame.columns]
    writer.writerow(headers)
    for _, row in frame.iterrows():
        cells = []
        for column in frame.columns:
            value = row[column]
            if agg.is_missing(value):
                cells.append("")
            elif column.endswith(MONEY_SUFFIX):
                cells.append(str(v.micros_to_decimal(int(value))))
            elif isinstance(value, date):
                cells.append(value.isoformat())
            else:
                cells.append(spreadsheet_safe(str(value) if not isinstance(value, str) else value))
        writer.writerow(cells)
    return out.getvalue().encode("utf-8")


def _md_escape(text) -> str:
    return str(text).replace("|", "/").replace("\n", " ")


def _money(value, currency) -> str:
    return agg.money_cell(value, currency)


def _perf_table(title: str, table: pd.DataFrame, key: str, label: str) -> list[str]:
    lines = [f"## {title}", ""]
    if table.empty:
        return lines + ["No data in this period.", ""]
    lines += [f"| {label} | Currency | Net units | KENP pages | Est. royalties | Complete |",
              "|---|---|---|---|---|---|"]
    for _, r in table.iterrows():
        key_value = r[key].strftime("%b %Y") if isinstance(r[key], date) and key == "month" else r[key]
        lines.append(f"| {_md_escape(key_value)} | {r['currency']} | "
                     f"{agg.count_cell(r['net_units'], int(r['net_units_missing']))} | "
                     f"{agg.count_cell(r['kenp_pages'], int(r['kenp_pages_missing']))} | "
                     f"{_money(r['estimated_royalty_micros'], r['currency'])} | "
                     f"{'yes' if r['estimated_complete'] else 'no'} |")
    return lines + [""]


def business_report_markdown(*, sales: pd.DataFrame, expenses: pd.DataFrame, payments: pd.DataFrame,
                             rates: dict, start: date | None, end: date | None,
                             generated_at: datetime | None = None) -> str:
    generated_at = generated_at or datetime.now(timezone.utc)
    period = (f"{start:%Y-%m-%d} to {end:%Y-%m-%d}" if start and end else "all imported data")
    lines = ["# Business report", "",
             f"Period: {period}. Made {generated_at:%Y-%m-%d %H:%M} UTC by KDP Autopilot AI from the reports, "
             "expenses and payments you entered. Nothing was fetched from Amazon or KDP.", "",
             "Unknown figures are shown as unknown, never as zero. Estimated royalties come from your sales "
             "reports and KENP rates; paid royalties are the payments you recorded. Money is never converted "
             "between currencies, and profit is worked out in USD only. A dash means no lines of that kind "
             "were imported.", ""]
    months = agg.profit_by_month(sales, expenses, payments, rates)
    total = agg.profit_total(months)
    lines += ["## Profit (USD)", "",
              f"- Estimated royalties: {_money(total.estimated_royalty_micros, 'USD')}"
              f"{'' if total.estimated_complete else ' (incomplete)'}",
              f"- Paid royalties recorded: {_money(total.paid_royalty_micros, 'USD')}",
              f"- Expenses: {_money(total.expenses_micros, 'USD')}",
              f"- Estimated profit: {_money(total.estimated_profit_micros, 'USD')}",
              f"- Profit on paid royalties: {_money(total.paid_profit_micros, 'USD')}", ""]
    if total.unknown_months:
        lines += ["Months with no sales report (royalties unknown): "
                  + ", ".join(m.strftime("%b %Y") for m in total.unknown_months) + ".", ""]
    if months:
        lines += ["| Month | Est. royalties | Paid | Expenses | Est. profit | Notes |", "|---|---|---|---|---|---|"]
        for m in months:
            lines.append(f"| {m.month:%b %Y} | {_money(m.estimated_royalty_micros, 'USD')} | "
                         f"{_money(m.paid_royalty_micros, 'USD')} | {_money(m.expenses_micros, 'USD')} | "
                         f"{_money(m.estimated_profit_micros, 'USD')} | {_md_escape('; '.join(m.notes)) or '-'} |")
        lines.append("")
    monthly, dropped = agg.monthly(sales, rates)
    lines += _perf_table("Monthly performance", monthly, "month", "Month")
    if dropped:
        lines += [f"{dropped} daily line(s) were left out of monthly totals because monthly lines cover the same "
                  "book and month.", ""]
    lines += _perf_table("Royalties by title", agg.by_book(sales, rates), "book", "Book")
    lines += _perf_table("By format", agg.by_format(sales, rates), "book_format", "Format")
    lines += _perf_table("By marketplace", agg.by_marketplace(sales, rates), "marketplace", "Marketplace")
    lines += _perf_table("Niches", agg.by_niche(sales, rates), "niche", "Niche")
    lines += ["## Expenses", ""]
    by_cat = agg.expenses_by(expenses, ["category"])
    if by_cat.empty:
        lines += ["No expenses recorded in this period.", ""]
    else:
        lines += ["| Category | Currency | Amount | Entries |", "|---|---|---|---|"]
        for _, r in by_cat.iterrows():
            lines.append(f"| {_md_escape(r['category'])} | {r['currency']} | "
                         f"{_money(int(r['amount_micros']), r['currency'])} | {int(r['entries'])} |")
        lines.append("")
    checks = agg.royalty_checks(sales)
    if not checks.empty:
        counts = checks["status"].value_counts().to_dict()
        lines += ["## Royalty checks", "",
                  f"Recalculated from list price, delivery and printing cost and royalty plan: "
                  f"{counts.get('PASS', 0)} matched, {counts.get('WARNING', 0)} differ, "
                  f"{counts.get('NOT_EVALUABLE', 0)} could not be checked. A difference can come from KDP's own "
                  "rounding, taxes or price changes in the period, so check the line in KDP before acting.", ""]
    return "\n".join(lines)
