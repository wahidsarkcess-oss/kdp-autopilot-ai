"""Read the sheets of an Excel workbook (.xlsx) as rows of text, with Python's standard library only.

KDP offers its sales reports as Excel downloads. This reader turns each sheet into the same rows of text a
CSV file gives, so the CSV report parser is used unchanged and every rule it keeps (unknown stays unknown,
duplicate protection) holds for Excel files too.

Safety: an .xlsx file is a zip archive of XML files. Before anything is parsed the archive is checked: a
limited number of entries, a limited unpacked size (so a small "zip bomb" cannot fill the memory), no
encrypted entries, and no XML document type declarations (so no entity tricks). Formulas are never
evaluated: the value Excel saved with the cell is used, and a cell without one stays empty.
"""

from __future__ import annotations

import re
import zipfile
import zlib
from dataclasses import dataclass
from datetime import date, timedelta
from io import BytesIO
from posixpath import dirname, join, normpath
from xml.etree import ElementTree as ET

MAX_ENTRIES = 2_000
MAX_UNPACKED_BYTES = 150 * 1024 * 1024
MAX_PART_BYTES = 80 * 1024 * 1024
MAX_SHEETS = 50

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
       "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
       "pr": "http://schemas.openxmlformats.org/package/2006/relationships"}
_REL_ID = "{%s}id" % _NS["r"]
# Excel's built-in number formats that show a date (ECMA-376, part 1, 18.8.30).
_DATE_FORMAT_IDS = set(range(14, 23)) | {27, 30, 36, 45, 46, 47, 50, 57}
_CELL_REF = re.compile(r"^([A-Z]{1,3})(\d+)$")


class XlsxError(ValueError):
    """The workbook cannot be read; the message is shown to the owner."""


@dataclass(frozen=True)
class Sheet:
    name: str
    rows: list[list[str]]


def is_xlsx(data: bytes) -> bool:
    return data[:4] == b"PK\x03\x04"


def _archive(data: bytes) -> zipfile.ZipFile:
    try:
        archive = zipfile.ZipFile(BytesIO(data))
    except (zipfile.BadZipFile, ValueError):
        raise XlsxError("The file is not a readable Excel workbook (.xlsx)") from None
    infos = archive.infolist()
    if len(infos) > MAX_ENTRIES:
        raise XlsxError("The workbook has too many parts to be a sales report")
    if sum(i.file_size for i in infos) > MAX_UNPACKED_BYTES:
        raise XlsxError("The workbook is too large once unpacked. Split it by month")
    if any(i.flag_bits & 0x1 for i in infos):
        raise XlsxError("The workbook is password-protected. Open it in Excel and save it without a password")
    return archive


def _xml(archive: zipfile.ZipFile, name: str, *, required: bool = True) -> ET.Element | None:
    try:
        info = archive.getinfo(name)
    except KeyError:
        if required:
            raise XlsxError(f"The workbook is missing its '{name}' part") from None
        return None
    if info.file_size > MAX_PART_BYTES:
        raise XlsxError("A sheet is too large once unpacked. Split the report by month")
    try:
        with archive.open(info) as handle:
            raw = handle.read(MAX_PART_BYTES + 1)
    except (zipfile.BadZipFile, zlib.error, OSError, EOFError, NotImplementedError):
        raise XlsxError(f"The workbook part '{name}' is damaged or uses an unsupported compression") from None
    if len(raw) > MAX_PART_BYTES:
        raise XlsxError("A sheet is too large once unpacked. Split the report by month")
    if b"<!DOCTYPE" in raw[:4096].upper() or b"<!ENTITY" in raw.upper():
        raise XlsxError("The workbook contains XML declarations that are not allowed")
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        raise XlsxError(f"The workbook part '{name}' is damaged") from None


def _shared_strings(archive: zipfile.ZipFile, path: str | None) -> list[str]:
    root = _xml(archive, path, required=False) if path else None
    if root is None:
        return []
    return ["".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")) for si in root.findall("m:si", _NS)]


def _date_styles(archive: zipfile.ZipFile, path: str | None) -> set[int]:
    """The style indexes (cell ``s`` attribute) whose number format shows a date."""
    root = _xml(archive, path, required=False) if path else None
    if root is None:
        return set()
    custom = {}
    for fmt in root.findall("m:numFmts/m:numFmt", _NS):
        code = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", fmt.get("formatCode", "")).lower()
        custom[int(fmt.get("numFmtId", "0"))] = bool(re.search(r"[dy]", code))  # "m" alone may be minutes
    out = set()
    for index, xf in enumerate(root.findall("m:cellXfs/m:xf", _NS)):
        fmt_id = int(xf.get("numFmtId", "0"))
        if fmt_id in _DATE_FORMAT_IDS or custom.get(fmt_id):
            out.add(index)
    return out


def _column(ref: str | None, fallback: int) -> int:
    if not ref:
        return fallback
    match = _CELL_REF.match(ref)
    if not match:
        return fallback
    number = 0
    for ch in match.group(1):
        number = number * 26 + (ord(ch) - 64)
    return number - 1


def _serial_date(value: str, date1904: bool) -> str:
    serial = float(value)
    if serial < 1 or serial > 2_958_465:  # Excel's own date range
        return value
    start = date(1904, 1, 1) if date1904 else date(1899, 12, 30)
    return (start + timedelta(days=int(serial))).isoformat()


def _number(text: str) -> str:
    """Excel stores numbers as text already; drop a needless '.0' so whole numbers read as counts."""
    if re.fullmatch(r"-?\d+\.0+", text):
        return text.split(".")[0]
    return text


def _cell_text(cell: ET.Element, strings: list[str], date_styles: set[int], date1904: bool) -> str:
    kind = cell.get("t", "n")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in cell.iter(f"{{{_NS['m']}}}t"))
    raw = cell.find("m:v", _NS)
    text = raw.text if raw is not None and raw.text is not None else ""
    if not text:
        return ""
    if kind == "s":
        try:
            return strings[int(text)]
        except (ValueError, IndexError):
            raise XlsxError("A cell points at text the workbook does not have") from None
    if kind == "b":
        return "TRUE" if text == "1" else "FALSE"
    if kind == "e":
        return ""  # an Excel error such as #N/A stays empty (unknown), never zero
    if kind in ("str", "d"):
        return text[:10] if kind == "d" else text
    try:
        if int(cell.get("s", "0")) in date_styles:
            return _serial_date(text, date1904)
    except ValueError:
        return text
    return _number(text)


def _rows(root: ET.Element, strings: list[str], date_styles: set[int], date1904: bool,
          max_rows: int) -> list[list[str]]:
    rows: list[list[str]] = []
    for row in root.iterfind("m:sheetData/m:row", _NS):
        try:
            number = int(row.get("r", "0")) or len(rows) + 1
        except ValueError:
            number = len(rows) + 1
        while len(rows) < number - 1:  # rows Excel left out because they are empty
            rows.append([])
        if len(rows) > max_rows:
            raise XlsxError(f"A sheet has more than {max_rows:,} rows; split it by month")
        values: list[str] = []
        for position, cell in enumerate(row.findall("m:c", _NS)):
            column = _column(cell.get("r"), len(values) if values else position)
            if column > 500:
                raise XlsxError("A sheet is wider than a sales report can be")
            while len(values) < column:
                values.append("")
            values.append(_cell_text(cell, strings, date_styles, date1904))
        rows.append(values)
    return rows


def _target(base: str, target: str) -> str:
    target = target.lstrip("/") if target.startswith("/") else normpath(join(dirname(base), target))
    return target


def read_sheets(data: bytes, *, max_rows: int = 100_000) -> list[Sheet]:
    """Every worksheet of the workbook, in workbook order, as rows of text."""
    archive = _archive(data)
    book = _xml(archive, "xl/workbook.xml")
    rels = _xml(archive, "xl/_rels/workbook.xml.rels")
    pr = book.find("m:workbookPr", _NS)
    date1904 = pr is not None and pr.get("date1904", "0").lower() in ("1", "true")
    targets: dict[str, str] = {}
    shared = styles = None
    for rel in rels.findall("pr:Relationship", _NS):
        kind = rel.get("Type", "").rsplit("/", 1)[-1]
        target = _target("xl/workbook.xml", rel.get("Target", ""))
        if kind == "worksheet":
            targets[rel.get("Id", "")] = target
        elif kind == "sharedStrings":
            shared = target
        elif kind == "styles":
            styles = target
    strings = _shared_strings(archive, shared)
    date_styles = _date_styles(archive, styles)
    sheets = []
    for entry in book.findall("m:sheets/m:sheet", _NS)[:MAX_SHEETS]:
        target = targets.get(entry.get(_REL_ID, ""))
        if target is None:
            continue  # a chart sheet or a sheet without data
        root = _xml(archive, target)
        sheets.append(Sheet(entry.get("name", f"Sheet {len(sheets) + 1}")[:100],
                            _rows(root, strings, date_styles, date1904, max_rows)))
    if not sheets:
        raise XlsxError("The workbook has no sheets with data")
    return sheets
