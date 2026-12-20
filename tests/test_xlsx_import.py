"""KDP sales reports imported straight from Excel (.xlsx): same lines and rules as CSV. Synthetic data only."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import func, select

from kdp_autopilot.analytics import xlsx
from kdp_autopilot.analytics.kdp_reports import ReportError, parse_sales_report, workbook_sheets
from kdp_autopilot.db.models import SalesRecord
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BookFormat, SalesReportKind
from kdp_autopilot.files import UploadError
from kdp_autopilot.services import sales as svc
from tests.xlsx_data import DATE, workbook

TODAY = date(2026, 12, 15)
HEADER = ["Royalty Date", "Title", "Author Name", "ASIN/ISBN", "Marketplace", "Format", "Royalty Type",
          "Transaction Type", "Units Sold", "Units Refunded", "Net Units Sold", "Avg. List Price without tax",
          "Avg. Offer Price without tax", "Avg. Delivery Cost", "Avg. Manufacturing Cost", "Royalty", "Currency"]
KINDLE = ["2026-11", "Garden Log", "A. Writer", "B0TESTAAAA", "Amazon.com", "Kindle eBook", "70%", "Standard",
          10, 0, 10, 4.99, 4.99, 0.05, None, 34.58, "USD"]
PAPER = ["2026-11", "Pond Book", "A. Writer", "9781234567897", "Amazon.com", "Paperback", "60%", "Standard",
         3, 1, 2, 9.99, 9.99, None, 3.5, 4.99, "USD"]
KENP_HEADER = ["Date", "Title", "Author Name", "ASIN", "Marketplace",
               "Kindle Edition Normalized Pages (KENP) Read"]
SERIAL_NOV_3 = (date(2026, 11, 3) - date(1899, 12, 30)).days


def download(**extra) -> bytes:
    """Like KDP's monthly download: a title line, the royalty sheet, a KENP sheet and a notes sheet."""
    return workbook({
        "eBook Royalty": [["Sales Period: November 2026"], [], HEADER, KINDLE, PAPER,
                          ["Total", None, None, None, None, None, None, None, 13, 1, 12]],
        "KENP Read": [KENP_HEADER, [(DATE, SERIAL_NOV_3), "Garden Log", "A. Writer", "B0TESTAAAA", "Amazon.com",
                                    1200]],
        "Notes": [["Exported for the owner"]],
    }, **extra)


def csv_twin() -> bytes:
    def cell(v):
        return "" if v is None else str(v)
    rows = [HEADER, KINDLE, PAPER]
    return ("\n".join(",".join(cell(v) for v in r) for r in rows) + "\n").encode()


def test_sheets_are_listed_with_their_report_kind():
    assert workbook_sheets("report.xlsx", download()) == [
        ("eBook Royalty", SalesReportKind.ROYALTY), ("KENP Read", SalesReportKind.KENP), ("Notes", None)]


def test_a_sheet_gives_the_same_lines_as_the_same_report_saved_as_csv():
    from_excel = parse_sales_report("Nov.xlsx", download(), sheet="eBook Royalty", today=TODAY)
    from_csv = parse_sales_report("Nov.csv", csv_twin(), today=TODAY)
    assert from_excel.kind == SalesReportKind.ROYALTY and not from_excel.errors
    assert [line.line_key for line in from_excel.lines] == [line.line_key for line in from_csv.lines]
    assert [line.value_hash for line in from_excel.lines] == [line.value_hash for line in from_csv.lines]
    kindle, paper = from_excel.lines
    assert kindle.net_units == 10 and kindle.royalty_micros == 34_580_000 and kindle.book_format == BookFormat.KINDLE
    assert paper.manufacturing_cost_micros == 3_500_000 and paper.units_refunded == 1
    assert from_excel.header_row == 3 and any("total" in w.lower() for w in from_excel.warnings)
    assert from_excel.filename == "Nov.xlsx [eBook Royalty]"


def test_excel_dates_and_empty_or_error_cells():
    kenp = parse_sales_report("Nov.xlsx", download(), sheet="KENP Read", today=TODAY)
    assert kenp.kind == SalesReportKind.KENP and kenp.lines[0].period_start == date(2026, 11, 3)
    broken = list(KINDLE)
    broken[15] = ("error", "#N/A")  # the royalty cell shows an Excel error
    broken[9] = None
    preview = parse_sales_report("b.xlsx", workbook({"R": [HEADER, broken]}), today=TODAY)
    line = preview.lines[0]
    assert line.royalty_micros is None and line.units_refunded is None  # unknown, never zero


def test_each_sheet_is_its_own_import_and_cannot_be_imported_twice(session_factory):
    data = download()
    royalty = parse_sales_report("Nov.xlsx", data, sheet="eBook Royalty", today=TODAY)
    kenp = parse_sales_report("Nov.xlsx", data, sheet="KENP Read", today=TODAY)
    assert royalty.file_sha256 != kenp.file_sha256
    with session_scope(session_factory) as s:
        svc.commit_import(s, royalty)
        svc.commit_import(s, kenp)
    again = parse_sales_report("Nov-copy.xlsx", data, sheet="eBook Royalty", today=TODAY)
    with session_scope(session_factory) as s:
        plan = svc.plan_import(s, again)
        assert plan.same_file_import is not None and not plan.new and len(plan.duplicates) == 2
        assert s.scalar(select(func.count()).select_from(SalesRecord)) == 3
    # The same lines saved as CSV are recognised as already counted, too.
    with session_scope(session_factory) as s:
        plan = svc.plan_import(s, parse_sales_report("Nov.csv", csv_twin(), today=TODAY))
        assert not plan.new and len(plan.duplicates) == 2


def test_a_workbook_with_several_sheets_needs_a_sheet_choice():
    with pytest.raises(ReportError, match="Choose the sheet"):
        parse_sales_report("Nov.xlsx", download(), today=TODAY)
    with pytest.raises(ReportError, match="no sheet named"):
        parse_sales_report("Nov.xlsx", download(), sheet="Missing", today=TODAY)
    single = workbook({"Only": [HEADER, KINDLE]})
    assert len(parse_sales_report("one.xlsx", single, today=TODAY).lines) == 1


def test_rows_excel_left_out_are_kept_in_place():
    data = workbook({"R": [HEADER, ["x"], KINDLE]}, skip_row=2)
    preview = parse_sales_report("gap.xlsx", data, today=TODAY)
    assert len(preview.lines) == 1 and preview.lines[0].royalty_micros == 34_580_000


@pytest.mark.parametrize("data, message", [
    (b"not a zip at all", "not an Excel workbook"),
    (b"", "empty"),
])
def test_files_that_are_not_workbooks_are_refused(data, message):
    with pytest.raises((UploadError, ReportError), match=message):
        parse_sales_report("fake.xlsx", data, today=TODAY)


def test_unsafe_or_oversized_workbooks_are_refused(monkeypatch):
    with pytest.raises(ReportError, match="not allowed"):
        parse_sales_report("x.xlsx", workbook({"R": [HEADER, KINDLE]}, doctype=True), today=TODAY)
    monkeypatch.setattr(xlsx, "MAX_UNPACKED_BYTES", 500)
    with pytest.raises(ReportError, match="too large"):
        parse_sales_report("big.xlsx", download(), sheet="eBook Royalty", today=TODAY)


def test_a_damaged_archive_is_refused():
    data = bytearray(download())
    data[len(data) // 2: len(data) // 2 + 40] = b"\x00" * 40
    with pytest.raises((ReportError, UploadError)):
        parse_sales_report("broken.xlsx", bytes(data), sheet="eBook Royalty", today=TODAY)


def test_csv_upload_still_refuses_an_excel_file_named_csv():
    with pytest.raises(UploadError, match="Excel workbook saved with another name"):
        parse_sales_report("report.csv", download(), today=TODAY)
