"""Phase 7: number, date and KDP report parsing, and royalty calculations. Synthetic data only."""

from datetime import date
from decimal import Decimal

import pytest

from kdp_autopilot.analytics import values as v
from kdp_autopilot.analytics.kdp_reports import (
    MAX_REPORT_ROWS,
    ReportError,
    parse_sales_report,
    template_csv,
)
from kdp_autopilot.analytics.ledger_csv import (
    LedgerError,
    expense_template_csv,
    parse_expenses_csv,
    parse_payments_csv,
    payment_template_csv,
)
from kdp_autopilot.analytics.royalties import KnownSum, expected_royalty, kenp_royalty, royalty_rate
from kdp_autopilot.domain.enums import BookFormat, CheckStatus, ExpenseCategory, SalesReportKind
from kdp_autopilot.files import UploadError

TODAY = date(2026, 12, 15)
ROYALTY_HEADER = ("Royalty Date,Title,Author Name,ASIN/ISBN,Marketplace,Format,Royalty Type,Transaction Type,"
                  "Units Sold,Units Refunded,Net Units Sold,Avg. List Price without tax,Avg. Offer Price without tax,"
                  "Avg. Delivery Cost,Avg. Manufacturing Cost,Royalty,Currency\n")


def royalty_csv(*rows: str, preamble: str = "") -> bytes:
    return (preamble + ROYALTY_HEADER + "".join(r + "\n" for r in rows)).encode()


def parse(data: bytes, **kw):
    return parse_sales_report("report.csv", data, today=TODAY, **kw)


# --- values ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("1,234.50", Decimal("1234.50")), ("$3.99", Decimal("3.99")), ("(1.20)", Decimal("-1.20")),
    ("-1.20", Decimal("-1.20")), ("USD 2.5", Decimal("2.5")), ("0", Decimal("0")), (".5", Decimal(".5")),
])
def test_parse_decimal_reads_us_style_numbers(text, expected):
    assert v.parse_decimal(text) == expected


@pytest.mark.parametrize("blank", ["", "  ", "-", "N/A", "null", None, "nan"])
def test_blank_numbers_are_unknown_not_zero(blank):
    assert v.parse_decimal(blank) is None
    assert v.parse_int(blank) is None
    assert v.parse_money_micros(blank) is None


@pytest.mark.parametrize("bad", ["3,50", "12abc", "1.2.3", "1,23"])
def test_ambiguous_or_bad_numbers_are_refused(bad):
    with pytest.raises(ValueError):
        v.parse_decimal(bad)


def test_ints_and_money():
    assert v.parse_int("1,200") == 1200
    with pytest.raises(ValueError):
        v.parse_int("1.5")
    with pytest.raises(ValueError):
        v.parse_int("-2")
    assert v.parse_int("-2", allow_negative=True) == -2
    assert v.parse_money_micros("$34.58") == 34_580_000
    assert v.format_money(34_580_000, "USD") == "$34.58"
    assert v.format_money(-5_530_000, "GBP") == "-5.53 GBP"
    assert v.format_money(None, "USD") == "unknown"


@pytest.mark.parametrize("text,expected", [
    ("2026-11-14", (date(2026, 11, 14), date(2026, 11, 14), "DAY")),
    ("2026-11-14T00:00:00", (date(2026, 11, 14), date(2026, 11, 14), "DAY")),
    ("11/14/2026", (date(2026, 11, 14), date(2026, 11, 14), "DAY")),
    ("2026-11", (date(2026, 11, 1), date(2026, 11, 30), "MONTH")),
    ("2026/02", (date(2026, 2, 1), date(2026, 2, 28), "MONTH")),
    ("Nov 2026", (date(2026, 11, 1), date(2026, 11, 30), "MONTH")),
    ("November-2026", (date(2026, 11, 1), date(2026, 11, 30), "MONTH")),
])
def test_parse_period(text, expected):
    assert v.parse_period(text, today=TODAY) == expected


@pytest.mark.parametrize("bad", ["2027-01-01", "1999-05", "13/45/2026", "Smarch 2026", "yesterday"])
def test_parse_period_refuses_future_old_and_unreadable(bad):
    with pytest.raises(ValueError):
        v.parse_period(bad, today=TODAY)


def test_marketplace_currency_and_identifier_normalising():
    assert v.normalize_marketplace("Amazon.co.uk") == "amazon.co.uk"
    assert v.currency_for("amazon.de") == "EUR"
    with pytest.raises(ValueError):
        v.normalize_marketplace("ebay")
    with pytest.raises(ValueError):
        v.normalize_currency("dollars")
    assert v.normalize_identifier("b0test aaaa") == "B0TESTAAAA"
    assert v.normalize_identifier("978-1-23456-789-7") == "9781234567897"
    assert v.normalize_identifier("9781234567897.0") == "9781234567897"
    with pytest.raises(ValueError):
        v.normalize_identifier("12345")


# --- royalty report parsing -----------------------------------------------------------------------------

GOOD = "2026-11,Garden Log,A. Writer,B0TESTAAAA,Amazon.com,Kindle eBook,70%,Standard,10,0,10,4.99,4.99,0.05,,34.58,USD"


def test_royalty_report_is_read_with_aliases_and_preamble():
    data = royalty_csv(GOOD, "2026-11,Garden Log,A. Writer,9781234567897,Amazon.com,Paperback,60%,Standard,3,1,2,"
                             "9.99,9.99,,3.50,4.99,USD",
                       preamble="Sales Period,November 2026\nGenerated,2026-12-01\n\n")
    preview = parse(data)
    assert preview.kind == SalesReportKind.ROYALTY
    assert preview.header_row == 4 and preview.ok and not preview.errors
    kindle, paperback = preview.lines
    assert kindle.book_format == BookFormat.KINDLE and kindle.net_units == 10 and kindle.royalty_micros == 34_580_000
    assert kindle.granularity == "MONTH" and kindle.period_end == date(2026, 11, 30)
    assert paperback.book_format == BookFormat.PAPERBACK and paperback.units_refunded == 1
    assert paperback.manufacturing_cost_micros == 3_500_000
    assert preview.period_range == (date(2026, 11, 1), date(2026, 11, 30))


def test_total_rows_are_skipped_not_counted():
    data = royalty_csv(GOOD, "Total,,,,,,,,10,0,10,,,,,34.58,USD", ",Grand total,,,,,,,10,0,10,,,,,34.58,USD")
    preview = parse(data)
    assert len(preview.lines) == 1


def test_missing_figures_stay_unknown():
    data = royalty_csv("2026-11,Garden Log,A. Writer,B0TESTAAAA,Amazon.com,Kindle eBook,70%,Standard,10,,10,"
                       ",,,,,USD")
    preview = parse(data)
    line = preview.lines[0]
    assert line.royalty_micros is None and line.units_refunded is None and line.offer_price_micros is None
    assert any("royalty" in w.lower() for w in preview.warnings)


def test_bad_rows_are_reported_with_row_numbers():
    data = royalty_csv(GOOD,
                       "2026-11,Garden Log,A. Writer,B0TESTAAAA,Amazon.com,Kindle eBook,70%,Standard,10,0,9,4.99,4.99,"
                       "0.05,,34.58,USD",
                       "2026-11,Garden Log,A. Writer,B0TESTAAAA,Amazon.co.uk,Kindle eBook,70%,Standard,1,0,1,,,,,"
                       "1.00,USD",
                       "2027-03,Garden Log,A. Writer,B0TESTAAAA,Amazon.com,Kindle eBook,70%,Standard,1,0,1,,,,,"
                       "1.00,USD",
                       "2026-11,Garden Log,A. Writer,B0TESTAAAA,Amazon.com,Kindle eBook,70%,Standard,x,0,1,,,,,"
                       "1.00,USD")
    preview = parse(data)
    assert len(preview.lines) == 1
    assert [e.row for e in preview.errors] == [3, 4, 5, 6]
    messages = " ".join(e.message for e in preview.errors)
    assert "future" in messages and "currency" in messages.lower()


def test_exact_repeated_line_in_one_file_is_skipped():
    preview = parse(royalty_csv(GOOD, GOOD))
    assert len(preview.lines) == 1
    assert "Same line as row 2" in preview.errors[0].message


def test_same_book_period_with_different_figures_is_kept_as_second_occurrence():
    other = GOOD.replace(",10,0,10,", ",2,0,2,").replace("34.58", "6.92")
    preview = parse(royalty_csv(GOOD, other))
    assert [line.occurrence for line in preview.lines] == [1, 2]
    assert preview.lines[0].line_key != preview.lines[1].line_key
    assert preview.warnings


def test_format_and_marketplace_defaults_for_reports_without_those_columns():
    data = (b"Date,Title,ASIN,Units Sold,Units Refunded,Net Units Sold,Royalty,Currency\n"
            b"2026-11-03,Garden Log,B0TESTAAAA,1,0,1,3.46,USD\n")
    with pytest.raises(ReportError, match="marketplace"):
        parse(data)
    preview = parse(data, default_marketplace="amazon.com", default_format=BookFormat.KINDLE)
    assert preview.lines[0].marketplace == "amazon.com" and preview.lines[0].book_format == BookFormat.KINDLE


def test_kenp_and_orders_reports():
    kenp = parse(b"Date,Title,Author Name,ASIN,Marketplace,Kindle Edition Normalized Pages (KENP) Read\n"
                 b"2026-11-03,Garden Log,A,B0TESTAAAA,Amazon.com,1200\n")
    assert kenp.kind == SalesReportKind.KENP and kenp.lines[0].kenp_pages == 1200
    assert kenp.lines[0].book_format == BookFormat.KINDLE and kenp.lines[0].granularity == "DAY"
    orders = parse(b"Date,Title,ASIN/ISBN,Marketplace,Format,Paid Units,Free Units\n"
                   b"2026-11-03,Garden Log,B0TESTAAAA,Amazon.com,Kindle eBook,4,10\n")
    assert orders.kind == SalesReportKind.ORDERS
    assert (orders.lines[0].units_ordered, orders.lines[0].free_units) == (4, 10)


def test_unusable_files_are_refused():
    with pytest.raises(UploadError):
        parse_sales_report("report.xlsx", b"PK\x03\x04", today=TODAY)
    with pytest.raises((UploadError, ReportError)):
        parse(b"")
    with pytest.raises(ReportError):
        parse(b"Name,Colour\nA,blue\n")
    many = ROYALTY_HEADER + (GOOD + "\n") * (MAX_REPORT_ROWS + 1)
    with pytest.raises(ReportError):
        parse(many.encode())


def test_templates_are_readable_headers():
    for kind in SalesReportKind:
        header = template_csv(kind)
        assert header.count("\n") == 1 and "," in header
    assert expense_template_csv().startswith("date,amount")
    assert payment_template_csv().startswith("royalty_month,marketplace")


# --- royalty calculations ----------------------------------------------------------------------------------

def test_royalty_rates():
    assert royalty_rate("70%") == Decimal("0.70")
    assert royalty_rate("35% royalty") == Decimal("0.35")
    assert royalty_rate("Standard") is None


def test_kindle_70_percent_royalty_is_recalculated():
    check = expected_royalty(book_format=BookFormat.KINDLE, royalty_type="70%", net_units=10,
                             list_price_micros=4_990_000, offer_price_micros=4_990_000, delivery_cost_micros=50_000,
                             manufacturing_cost_micros=None, reported_micros=34_580_000)
    assert check.status == CheckStatus.PASS and check.expected_micros == 34_580_000


def test_kindle_35_percent_and_paperback_60_percent():
    k35 = expected_royalty(book_format=BookFormat.KINDLE, royalty_type="35%", net_units=2, list_price_micros=None,
                           offer_price_micros=1_990_000, delivery_cost_micros=None, manufacturing_cost_micros=None,
                           reported_micros=1_393_000)
    assert k35.status == CheckStatus.PASS
    paper = expected_royalty(book_format=BookFormat.PAPERBACK, royalty_type="60%", net_units=2,
                             list_price_micros=9_990_000, offer_price_micros=None, delivery_cost_micros=None,
                             manufacturing_cost_micros=3_500_000, reported_micros=4_988_000)
    assert paper.status == CheckStatus.PASS and paper.expected_micros == 4_988_000


def test_royalty_difference_is_a_warning_and_missing_inputs_are_not_guessed():
    off = expected_royalty(book_format=BookFormat.KINDLE, royalty_type="70%", net_units=10,
                           list_price_micros=4_990_000, offer_price_micros=4_990_000, delivery_cost_micros=50_000,
                           manufacturing_cost_micros=None, reported_micros=30_000_000)
    assert off.status == CheckStatus.WARNING
    unknown = expected_royalty(book_format=BookFormat.KINDLE, royalty_type="70%", net_units=10,
                               list_price_micros=None, offer_price_micros=None, delivery_cost_micros=None,
                               manufacturing_cost_micros=None, reported_micros=30_000_000)
    assert unknown.status == CheckStatus.NOT_EVALUABLE and unknown.expected_micros is None
    free = expected_royalty(book_format=BookFormat.KINDLE, royalty_type="70%", net_units=50,
                            list_price_micros=None, offer_price_micros=None, delivery_cost_micros=None,
                            manufacturing_cost_micros=None, reported_micros=0, transaction_type="Free - Promotion")
    assert free.status == CheckStatus.PASS and free.expected_micros == 0


def test_kenp_royalty_needs_both_pages_and_rate():
    assert kenp_royalty(1200, 4_500) == 5_400_000
    assert kenp_royalty(None, 4_500) is None
    assert kenp_royalty(1200, None) is None


def test_known_sum_keeps_missing_apart():
    total = KnownSum().extend([None, None])
    assert total.total is None and total.missing == 2 and not total.complete
    total.add(5).add(None)
    assert total.total == 5 and total.known == 1 and total.missing == 3


# --- expense and payment CSVs ---------------------------------------------------------------------------

def test_expenses_csv():
    data = (b"date,amount,currency,category,book,description,vendor\n"
            b"2026-11-02,25.00,USD,Advertising,Garden Log,Ads,AdCo\n"
            b"2026-11-02,10,USD,Mystery,,Something,\n"
            b"2027-11-02,10,USD,Editing,,Future,\n"
            b"2026-11-03,-5,USD,Editing,,Negative,\n")
    preview = parse_expenses_csv("e.csv", data, today=TODAY)
    assert [r.category for r in preview.rows] == [ExpenseCategory.ADVERTISING, ExpenseCategory.OTHER]
    assert preview.rows[0].amount_micros == 25_000_000 and preview.rows[0].book == "Garden Log"
    assert len(preview.errors) == 2 and preview.warnings
    with pytest.raises(LedgerError):
        parse_expenses_csv("e.csv", b"when,how much\n2026-11-02,3\n", today=TODAY)


def test_payments_csv_refuses_account_like_references():
    data = (b"royalty_month,marketplace,amount,currency,payment_date,reference\n"
            b"2026-10,amazon.com,12.00,USD,2026-12-29,EFT 1\n"
            b"2026-10,amazon.com,12.00,USD,2026-12-29,4111111111111111\n")
    preview = parse_payments_csv("p.csv", data, today=date(2026, 12, 31))
    assert len(preview.rows) == 1 and preview.rows[0].royalty_month == date(2026, 10, 1)
    assert len(preview.errors) == 1
