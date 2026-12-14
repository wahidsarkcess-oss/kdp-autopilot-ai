import pytest

from kdp_autopilot.research.csv_import import (
    MAX_CSV_ROWS,
    CsvImportError,
    map_columns,
    normalize_header,
    parse_competitor_csv,
)
from kdp_autopilot.files import UploadError
from tests.factories import csv_bytes, fake_asin


def test_valid_rows_and_aliases():
    data = csv_bytes([
        {"Book Title": "Synthetic A", "Price": "$9.99", "Reviews": "1,020", "BSR": "#3,400", "Format": "Kindle",
         "URL": f"https://www.amazon.com/x/dp/{fake_asin(1)}?ref=y", "Stars": "4.2"},
        {"Book Title": "Synthetic B", "Price": "", "Reviews": "", "BSR": "", "Format": "", "URL": "", "Stars": ""},
    ])
    preview = parse_competitor_csv("research.csv", data)
    assert preview.total_rows == 2 and len(preview.valid_rows) == 2 and not preview.errors
    first = preview.valid_rows[0][1]
    assert first.price_cents == 999 and first.review_count == 1020 and first.best_sellers_rank == 3400
    assert first.asin == fake_asin(1) and first.rating == 4.2
    second = preview.valid_rows[1][1]
    assert second.price_cents is None and second.best_sellers_rank is None  # unknown, not zero


def test_row_errors_use_spreadsheet_row_numbers_and_header_names():
    data = csv_bytes([
        {"title": "Good", "rating": "4"},
        {"title": "Bad rating", "rating": "7"},
        {"title": "", "rating": "3"},
    ])
    preview = parse_competitor_csv("r.csv", data)
    assert [r for r, _ in preview.valid_rows] == [2]
    assert [e.row for e in preview.errors] == [3, 4]
    assert preview.errors[0].message.startswith("rating:")


def test_duplicate_asin_in_one_file_is_an_error():
    data = csv_bytes([{"title": "A", "asin": fake_asin(5)}, {"title": "A again", "asin": fake_asin(5).lower()}])
    preview = parse_competitor_csv("r.csv", data)
    assert len(preview.valid_rows) == 1
    assert "already appears on row 2" in preview.errors[0].message


@pytest.mark.parametrize("header", ["Review Text", "Description", "Customer Review", "Look Inside Excerpt",
                                    "Chapter 1", "book_content"])
def test_columns_with_reviews_or_book_content_are_refused(header):
    data = csv_bytes([{"title": "A", header: "copied words"}])
    with pytest.raises(CsvImportError, match="must not be copied"):
        parse_competitor_csv("r.csv", data)


def test_unknown_columns_are_ignored_with_a_warning():
    preview = parse_competitor_csv("r.csv", csv_bytes([{"title": "A", "my_flag": "y"}]))
    assert preview.warnings == ["Ignored columns: my_flag"]


def test_file_level_refusals():
    with pytest.raises(CsvImportError, match="title"):
        parse_competitor_csv("r.csv", csv_bytes([{"author": "x"}]))
    with pytest.raises(CsvImportError, match="Two columns"):
        parse_competitor_csv("r.csv", b"title,name\nA,B\n")
    with pytest.raises(UploadError):
        parse_competitor_csv("r.xlsx", b"title\nA\n")
    with pytest.raises(CsvImportError):
        parse_competitor_csv("r.csv", b'title\n"unclosed\n')
    too_many = b"title\n" + b"Synthetic\n" * (MAX_CSV_ROWS + 1)
    with pytest.raises(CsvImportError, match="limit"):
        parse_competitor_csv("r.csv", too_many)


def test_header_only_file_warns():
    preview = parse_competitor_csv("r.csv", b"title,price\n")
    assert not preview.ok and "no data rows" in preview.warnings[0]


def test_blank_rows_are_skipped():
    preview = parse_competitor_csv("r.csv", b"title,price\nA,1\n,\n,\nB,2\n")
    assert len(preview.valid_rows) == 2 and not preview.errors


def test_header_normalisation():
    assert normalize_header("  Best Sellers Rank ") == "best_sellers_rank"
    mapping, ignored = map_columns(["Title", "Print Length", "Foo"])
    assert mapping == {"Title": "title", "Print Length": "page_count"} and ignored == ["Foo"]


def test_formula_looking_text_is_kept_as_text():
    preview = parse_competitor_csv("r.csv", csv_bytes([{"title": "=1+1", "author": "@x"}]))
    assert preview.valid_rows[0][1].title == "=1+1"
