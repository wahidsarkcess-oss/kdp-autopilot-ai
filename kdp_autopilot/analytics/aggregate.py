"""Dashboard numbers from the sales, expense and payment frames built by ``services.sales``.

Rules kept here:
* Missing figures stay missing. Every sum carries how many lines had no value, and a sum with no
  known value at all is ``None`` (shown as "unknown"), never 0.
* Money is summed per currency only. Profit is worked out in USD only; other currencies are listed
  and left out, with a note, because the app does no currency conversion.
* Estimated royalties (from sales reports and KENP reads) and paid royalties (payments the owner
  records) are kept in separate columns.
* Units from the royalty report and units from the orders report are separate columns, because the
  two reports describe the same sales and adding them would count sales twice.
* When a month has both daily and monthly lines for the same book, marketplace and format, monthly
  views use the monthly lines and ignore the daily ones for that group.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from kdp_autopilot.analytics import values as v
from kdp_autopilot.analytics.royalties import expected_royalty
from kdp_autopilot.domain.enums import BookFormat

ROYALTY = "ROYALTY"
KENP = "KENP"
ORDERS = "ORDERS"
NO_NICHE = "No niche linked"
NO_BOOK = "Unknown book"


# --- filters and preparation ----------------------------------------------------------------------

def filter_sales(frame: pd.DataFrame, *, start: date | None = None, end: date | None = None,
                 books: list[str] | None = None, marketplaces: list[str] | None = None,
                 formats: list[str] | None = None) -> pd.DataFrame:
    """Lines inside a date range and the chosen books, marketplaces and formats.

    A monthly line belongs to the month it covers, so a range that starts mid-month keeps it.
    """
    out = frame
    if start is not None:
        month_ok = (out["granularity"] == "MONTH") & (out["period_start"] >= v.month_start(start))
        out = out[(out["period_start"] >= start) | month_ok]
    if end is not None:
        out = out[out["period_start"] <= end]
    if books:
        out = out[out["book"].isin(books)]
    if marketplaces:
        out = out[out["marketplace"].isin(marketplaces)]
    if formats:
        out = out[out["book_format"].isin(formats)]
    return out


def _prepare(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    if out.empty:
        return out
    # KENP lines have no currency column; the marketplace decides it.
    missing = out["currency"].isna()
    out.loc[missing, "currency"] = out.loc[missing, "marketplace"].map(lambda m: v.currency_for(m))
    out["currency"] = out["currency"].fillna("unknown")
    out["book"] = out["book"].fillna(NO_BOOK)
    out["niche"] = out["niche"].fillna(NO_NICHE)
    out["book_format"] = out["book_format"].fillna("unknown")
    out["marketplace"] = out["marketplace"].fillna("unknown")
    return out


def currencies(frame: pd.DataFrame) -> list[str]:
    return sorted(set(_prepare(frame)["currency"])) if not frame.empty else []


@dataclass
class MonthlyLines:
    frame: pd.DataFrame
    dropped_daily: int = 0


def prefer_monthly(frame: pd.DataFrame) -> MonthlyLines:
    """Drop daily lines where monthly lines exist for the same kind, month, book, marketplace and format."""
    if frame.empty:
        return MonthlyLines(frame, 0)
    key = (frame["kind"].astype(str) + "|" + frame["month"].astype(str) + "|"
           + frame["identifier"].fillna(frame["title"]).fillna("").astype(str) + "|"
           + frame["marketplace"].fillna("").astype(str) + "|" + frame["book_format"].fillna("").astype(str))
    monthly_keys = set(key[frame["granularity"] == "MONTH"])
    drop = (frame["granularity"] == "DAY") & key.isin(monthly_keys)
    return MonthlyLines(frame[~drop], int(drop.sum()))


# --- known sums ------------------------------------------------------------------------------------

def _known(series: pd.Series) -> tuple[int | None, int]:
    """(sum of known values or None if none is known, number of missing values)."""
    known = series.dropna()
    missing = int(series.isna().sum())
    return (int(known.sum()) if len(known) else None), missing


def _kenp_royalty(row, rates: dict) -> int | None:
    pages = row["kenp_pages"]
    rate = rates.get((row["month"], row["marketplace"]))
    if pd.isna(pages) or rate is None:
        return None
    return int(pages) * int(rate)


_NULLABLE_INTS = ("net_units", "units_ordered", "free_units", "kenp_pages", "sales_royalty_micros",
                  "kenp_royalty_micros", "estimated_royalty_micros")


def _int_columns(frame: pd.DataFrame) -> pd.DataFrame:
    """Whole numbers stay whole; unknown stays <NA> (pandas would otherwise turn them into floats)."""
    for column in _NULLABLE_INTS:
        if column in frame.columns:
            frame[column] = pd.array([None if x is None or pd.isna(x) else int(x) for x in frame[column]],
                                     dtype="Int64")
    return frame


PERFORMANCE_COLUMNS = ["currency", "net_units", "net_units_missing", "units_ordered", "free_units", "kenp_pages",
                       "kenp_pages_missing", "sales_royalty_micros", "sales_royalty_missing",
                       "kenp_royalty_micros", "kenp_royalty_missing", "estimated_royalty_micros",
                       "estimated_complete", "lines"]


def performance(frame: pd.DataFrame, keys: list[str], rates: dict | None = None) -> pd.DataFrame:
    """Units and estimated royalties grouped by ``keys`` and currency."""
    rates = rates or {}
    data = _prepare(frame)
    columns = keys + [c for c in PERFORMANCE_COLUMNS]
    if data.empty:
        return pd.DataFrame(columns=columns)
    data = data.assign(kenp_royalty_micros=data.apply(lambda r: _kenp_royalty(r, rates)
                                                      if r["kind"] == KENP else None, axis=1))
    rows = []
    for group, part in data.groupby(keys + ["currency"], dropna=False, sort=True):
        group = group if isinstance(group, tuple) else (group,)
        royalty = part[part["kind"] == ROYALTY]
        kenp = part[part["kind"] == KENP]
        orders = part[part["kind"] == ORDERS]
        units, units_missing = _known(royalty["net_units"])
        pages, pages_missing = _known(kenp["kenp_pages"])
        sales, sales_missing = _known(royalty["royalty_micros"])
        kenp_money, kenp_missing = _known(kenp["kenp_royalty_micros"])
        ordered, _ = _known(orders["units_ordered"])
        free, _ = _known(orders["free_units"])
        if sales is None and kenp_money is None:
            estimated = None
        else:
            estimated = (sales or 0) + (kenp_money or 0)
        rows.append(dict(zip(keys + ["currency"], group, strict=True)) | {
            "net_units": units, "net_units_missing": units_missing, "units_ordered": ordered, "free_units": free,
            "kenp_pages": pages, "kenp_pages_missing": pages_missing, "sales_royalty_micros": sales,
            "sales_royalty_missing": sales_missing, "kenp_royalty_micros": kenp_money,
            "kenp_royalty_missing": kenp_missing, "estimated_royalty_micros": estimated,
            "estimated_complete": estimated is not None and sales_missing == 0 and kenp_missing == 0
            and not (len(royalty) == 0 and len(kenp) == 0),
            "lines": len(part),
        })
    return _int_columns(pd.DataFrame(rows, columns=columns))


def units(frame: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Units by ``keys`` across currencies (units are not money, so currencies can be added)."""
    data = _prepare(frame)
    columns = keys + ["net_units", "net_units_missing", "units_ordered", "free_units", "kenp_pages"]
    if data.empty:
        return pd.DataFrame(columns=columns)
    rows = []
    for group, part in data.groupby(keys, dropna=False, sort=True):
        group = group if isinstance(group, tuple) else (group,)
        net, missing = _known(part.loc[part["kind"] == ROYALTY, "net_units"])
        rows.append(dict(zip(keys, group, strict=True)) | {
            "net_units": net, "net_units_missing": missing,
            "units_ordered": _known(part.loc[part["kind"] == ORDERS, "units_ordered"])[0],
            "free_units": _known(part.loc[part["kind"] == ORDERS, "free_units"])[0],
            "kenp_pages": _known(part.loc[part["kind"] == KENP, "kenp_pages"])[0],
        })
    return _int_columns(pd.DataFrame(rows, columns=columns))


# --- the views the spec asks for ----------------------------------------------------------------------

def daily(frame: pd.DataFrame, rates: dict | None = None) -> pd.DataFrame:
    """Daily performance from daily lines only (monthly lines have no day)."""
    day = frame[frame["granularity"] == "DAY"]
    return performance(day, ["period_start"], rates)


def monthly(frame: pd.DataFrame, rates: dict | None = None) -> tuple[pd.DataFrame, int]:
    chosen = prefer_monthly(frame)
    return performance(chosen.frame, ["month"], rates), chosen.dropped_daily


def by_book(frame: pd.DataFrame, rates: dict | None = None) -> pd.DataFrame:
    return performance(prefer_monthly(frame).frame, ["book"], rates)


def by_format(frame: pd.DataFrame, rates: dict | None = None) -> pd.DataFrame:
    return performance(prefer_monthly(frame).frame, ["book_format"], rates)


def by_marketplace(frame: pd.DataFrame, rates: dict | None = None) -> pd.DataFrame:
    return performance(prefer_monthly(frame).frame, ["marketplace"], rates)


def by_niche(frame: pd.DataFrame, rates: dict | None = None) -> pd.DataFrame:
    """Niches ranked by estimated royalties, USD first. Books with no niche are grouped together."""
    table = performance(prefer_monthly(frame).frame, ["niche"], rates)
    if table.empty:
        return table
    table = table.assign(_usd=table["currency"] != v.PRIMARY_CURRENCY,
                         _money=table["estimated_royalty_micros"].fillna(-1))
    return table.sort_values(["_usd", "currency", "_money"], ascending=[True, True, False]).drop(
        columns=["_usd", "_money"]).reset_index(drop=True)


def report_months(frame: pd.DataFrame, kind: str = ROYALTY) -> set[date]:
    """Months that have at least one imported line of this report kind."""
    part = frame[frame["kind"] == kind]
    return set(part["month"])


def months_between(start: date, end: date) -> list[date]:
    months, current = [], v.month_start(start)
    while current <= end:
        months.append(current)
        current = v.month_start(date(current.year + (current.month == 12), current.month % 12 + 1, 1))
    return months


def missing_months(frame: pd.DataFrame, start: date, end: date, kind: str = ROYALTY) -> list[date]:
    """Months in the range with no imported report of this kind: their figures are unknown, not zero."""
    have = report_months(frame, kind)
    return [m for m in months_between(start, end) if m not in have]


# --- royalty checks ---------------------------------------------------------------------------------

def royalty_checks(frame: pd.DataFrame) -> pd.DataFrame:
    """Recalculate each royalty line from its prices and plan, and compare with what KDP reported."""
    columns = ["record_id", "period_start", "book", "marketplace", "book_format", "royalty_type", "status",
               "expected_micros", "reported_micros", "currency", "detail"]
    part = frame[frame["kind"] == ROYALTY]
    rows = []
    for _, r in part.iterrows():
        fmt = BookFormat(r["book_format"]) if isinstance(r["book_format"], str) and \
            r["book_format"] in BookFormat.__members__ else None

        def val(name, r=r):
            return None if pd.isna(r[name]) else int(r[name])

        check = expected_royalty(book_format=fmt, royalty_type=r["royalty_type"], net_units=val("net_units"),
                                 list_price_micros=val("list_price_micros"),
                                 offer_price_micros=val("offer_price_micros"),
                                 delivery_cost_micros=val("delivery_cost_micros"),
                                 manufacturing_cost_micros=val("manufacturing_cost_micros"),
                                 reported_micros=val("royalty_micros"), currency=r["currency"],
                                 transaction_type=r["transaction_type"])
        rows.append({"record_id": r["record_id"], "period_start": r["period_start"], "book": r["book"],
                     "marketplace": r["marketplace"], "book_format": r["book_format"],
                     "royalty_type": r["royalty_type"], "status": check.status.value,
                     "expected_micros": check.expected_micros, "reported_micros": check.reported_micros,
                     "currency": r["currency"], "detail": check.detail})
    return pd.DataFrame(rows, columns=columns)


# --- expenses, payments and profit -----------------------------------------------------------------------

def filter_by_month(frame: pd.DataFrame, column: str, start: date | None, end: date | None) -> pd.DataFrame:
    out = frame
    if start is not None:
        out = out[out[column] >= v.month_start(start) if column == "month" else out[column] >= start]
    if end is not None:
        out = out[out[column] <= end]
    return out


def expenses_by(frame: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    columns = keys + ["currency", "amount_micros", "entries"]
    if frame.empty:
        return pd.DataFrame(columns=columns)
    data = frame.assign(book=frame["book"].fillna("Not for one book"))
    grouped = data.groupby(keys + ["currency"], dropna=False, sort=True).agg(
        amount_micros=("amount_micros", "sum"), entries=("expense_id", "count")).reset_index()
    grouped["amount_micros"] = grouped["amount_micros"].astype("int64")
    return grouped[columns]


@dataclass
class ProfitMonth:
    month: date
    estimated_royalty_micros: int | None  # None = no royalty report imported for this month
    estimated_complete: bool
    paid_royalty_micros: int | None  # None = no payment recorded for this month
    expenses_micros: int
    estimated_profit_micros: int | None
    paid_profit_micros: int | None
    notes: list[str] = field(default_factory=list)


def profit_by_month(sales: pd.DataFrame, expenses: pd.DataFrame, payments: pd.DataFrame,
                    rates: dict | None = None, currency: str = v.PRIMARY_CURRENCY) -> list[ProfitMonth]:
    """Monthly profit in one currency, on two bases: estimated royalties and paid royalties."""
    rates = rates or {}
    chosen = prefer_monthly(sales).frame
    perf = performance(chosen, ["month"], rates)
    perf = perf[perf["currency"] == currency].set_index("month") if not perf.empty else perf
    covered = report_months(chosen, ROYALTY)
    kenp_months = report_months(chosen, KENP)
    other_sales = chosen[(_prepare(chosen)["currency"] != currency)] if not chosen.empty else chosen
    exp_same = expenses[expenses["currency"] == currency]
    exp_other = expenses[expenses["currency"] != currency]
    pay_same = payments[payments["currency"] == currency]
    months = sorted(covered | kenp_months | set(expenses["month"]) | set(payments["month"]))
    out = []
    for month in months:
        notes: list[str] = []
        row = perf.loc[month] if (not perf.empty and month in perf.index) else None
        if month in covered or month in kenp_months:
            if row is None:
                estimated, complete = 0, True
                notes.append(f"The imported reports for this month have no {currency} lines")
            else:
                estimated = row["estimated_royalty_micros"]
                estimated = None if pd.isna(estimated) else int(estimated)
                complete = bool(row["estimated_complete"])
                if int(row["sales_royalty_missing"]):
                    notes.append(f"{int(row['sales_royalty_missing'])} sales line(s) have no royalty figure")
                if int(row["kenp_royalty_missing"]):
                    notes.append("KENP pages were read but the per-page rate is not entered, so that part is "
                                 "unknown")
            if month not in covered:
                complete = False
                notes.append("No royalty report is imported for this month; only KENP reads are counted")
        else:
            estimated, complete = None, False
            notes.append("No sales report is imported for this month, so royalties are unknown")
        if month not in kenp_months and month in covered:
            notes.append("No KENP report is imported for this month; page-read royalties are not included")
        other_count = int((other_sales["month"] == month).sum()) if not other_sales.empty else 0
        if other_count:
            notes.append(f"{other_count} line(s) in other currencies are left out (no currency conversion)")
        spent = int(exp_same.loc[exp_same["month"] == month, "amount_micros"].sum())
        skipped = int((exp_other["month"] == month).sum())
        if skipped:
            notes.append(f"{skipped} expense(s) in other currencies are left out")
        paid_rows = pay_same.loc[pay_same["month"] == month, "amount_micros"]
        paid = int(paid_rows.sum()) if len(paid_rows) else None
        out.append(ProfitMonth(
            month=month, estimated_royalty_micros=estimated, estimated_complete=complete and estimated is not None,
            paid_royalty_micros=paid, expenses_micros=spent,
            estimated_profit_micros=None if estimated is None else estimated - spent,
            paid_profit_micros=None if paid is None else paid - spent, notes=notes))
    return out


def profit_frame(months: list[ProfitMonth]) -> pd.DataFrame:
    return pd.DataFrame([{
        "month": m.month, "estimated_royalty_micros": m.estimated_royalty_micros,
        "estimated_complete": m.estimated_complete, "paid_royalty_micros": m.paid_royalty_micros,
        "expenses_micros": m.expenses_micros, "estimated_profit_micros": m.estimated_profit_micros,
        "paid_profit_micros": m.paid_profit_micros, "notes": "; ".join(m.notes)} for m in months],
        columns=["month", "estimated_royalty_micros", "estimated_complete", "paid_royalty_micros", "expenses_micros",
                 "estimated_profit_micros", "paid_profit_micros", "notes"])


@dataclass
class ProfitTotal:
    currency: str
    estimated_royalty_micros: int | None
    estimated_complete: bool
    paid_royalty_micros: int | None
    expenses_micros: int
    estimated_profit_micros: int | None
    paid_profit_micros: int | None
    unknown_months: list[date]


def profit_total(months: list[ProfitMonth], currency: str = v.PRIMARY_CURRENCY) -> ProfitTotal:
    known_est = [m.estimated_royalty_micros for m in months if m.estimated_royalty_micros is not None]
    unknown = [m.month for m in months if m.estimated_royalty_micros is None]
    paid = [m.paid_royalty_micros for m in months if m.paid_royalty_micros is not None]
    spent = sum(m.expenses_micros for m in months)
    est = sum(known_est) if known_est else None
    complete = bool(months) and not unknown and all(m.estimated_complete for m in months)
    return ProfitTotal(currency, est, complete, sum(paid) if paid else None, spent,
                       None if est is None else est - spent, None if not paid else sum(paid) - spent, unknown)


def is_missing(value) -> bool:
    return value is None or value is pd.NA or (isinstance(value, float) and pd.isna(value))


def money_cell(micros, currency) -> str:
    """Display helper: 'unknown' for missing values."""
    if is_missing(micros):
        return "unknown"
    return v.format_money(int(micros), currency)


def count_cell(value, missing: int = 0) -> str:
    """Display helper: '-' when there were no lines of that kind, 'unknown' when lines had no figure."""
    if is_missing(value):
        return "unknown" if missing else "-"
    text = f"{int(value):,}"
    if missing:
        text += f" (+{missing} line(s) unknown)"
    return text
