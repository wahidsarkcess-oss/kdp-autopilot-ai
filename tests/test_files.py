import pytest

from kdp_autopilot.files import UploadError, check_text_upload, sanitize_filename, spreadsheet_safe


@pytest.mark.parametrize("raw, expected", [
    ("../../etc/passwd", "passwd"),
    ("C:\\Users\\me\\research.csv", "research.csv"),
    ("my file (1).csv", "my file _1_.csv"),
    ("café résumé.csv", "cafe resume.csv"),
    ("....", "file"),
    ("", "file"),
])
def test_sanitize_filename(raw, expected):
    assert sanitize_filename(raw) == expected


def test_sanitize_filename_limits_length_and_keeps_extension():
    name = sanitize_filename("a" * 300 + ".csv")
    assert len(name) <= 120 and name.endswith(".csv")


def test_upload_checks():
    ok = check_text_upload("data.CSV", "\ufefftitle\nX\n".encode("utf-8"), allowed_extensions=["csv"], max_bytes=100)
    assert ok.text.startswith("title") and ok.filename == "data.CSV"
    cases = [
        ("data.exe", b"title\n", "Only .csv"),
        ("data.csv", b"", "empty"),
        ("data.csv", b"x" * 200, "larger"),
        ("data.csv", b"ti\x00tle", "binary"),
        ("data.csv", b"PK\x03\x04rest", "Excel"),
        ("data.csv", "titre\n".encode("utf-16"), "binary|UTF-8"),
        ("data.csv", b"\xff\xfe\xfa", "UTF-8"),
    ]
    for name, data, msg in cases:
        with pytest.raises(UploadError, match=msg):
            check_text_upload(name, data, allowed_extensions=["csv"], max_bytes=100)


def test_spreadsheet_formula_injection_is_neutralised():
    assert spreadsheet_safe("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert spreadsheet_safe("+1") == "'+1" and spreadsheet_safe("@cmd") == "'@cmd"
    assert spreadsheet_safe("Normal title") == "Normal title"
    assert spreadsheet_safe(12) == 12
