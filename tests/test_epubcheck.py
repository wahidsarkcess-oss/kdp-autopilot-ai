"""Optional W3C EPUBCheck: the owner's report is matched to the exact EPUB, and only then read."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.models import AuditLog
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import AssetKind, CheckStatus
from kdp_autopilot.services import epubcheck as ec
from kdp_autopilot.services import production as prod
from tests import kdp_flow as kf
from tests.test_production_services import DESIGN, build, design_id, locked_version
from tests.test_production_ui import SCRIPT, env  # noqa: F401  (env is a fixture)
from tests.test_quality_ui import widget

REAL_JAR = os.environ.get("EPUBCHECK_JAR")  # optional: run the real tool too (needs Java)


def built_epub(factory, root) -> tuple[str, bytes, Path]:
    pid = kf.new_project(factory)
    vid = locked_version(factory, pid)
    bid = build(factory, root, vid, design_id(factory, pid), copyright_holder=DESIGN.author)
    with session_scope(factory) as s:
        asset = prod.build_files(s.get(prod.ProductionBuild, bid))[AssetKind.EPUB]
        path = prod.asset_path(root, asset)
        return asset.filename, path.read_bytes(), path


def report_for(epub: bytes, messages=(), *, version="5.1.0", tamper=None) -> bytes:
    """A report shaped like EPUBCheck 5.1's --json output (checksums written as EPUBCheck writes them)."""
    archive = zipfile.ZipFile(io.BytesIO(epub))
    items = [{"id": i.filename, "fileName": i.filename,
              "checkSum": "".join(format(b, "x") for b in hashlib.sha256(archive.read(i.filename)).digest())}
             for i in archive.infolist() if not i.is_dir()]
    if tamper:
        tamper(items)
    return json.dumps({"messages": list(messages), "customMessageFileName": None,
                       "checker": {"path": "./book.epub", "filename": "book.epub", "checkerVersion": version,
                                   "nFatal": 0, "nError": 0, "nWarning": 0},
                       "publication": {"title": "x"}, "items": items}).encode()


def message(severity, text="Something", path="EPUB/ch1.xhtml", line=4):
    return {"ID": "RSC-005", "severity": severity, "message": text, "locations": [{"path": path, "line": line}]}


@pytest.fixture
def epub(session_factory, tmp_path):
    return built_epub(session_factory, tmp_path / "files")


def test_clean_matching_report_passes(epub):
    name, data, _ = epub
    result = ec.read_report(report_for(data), data, name)
    assert result.status == CheckStatus.PASS and "5.1.0" in result.detail and "exact EPUB" in result.detail


def test_errors_fail_warnings_warn_and_usage_is_ignored(epub):
    name, data, _ = epub
    result = ec.read_report(report_for(data, [message("ERROR", "Bad nav"), message("WARNING"), message("USAGE")]),
                            data, name)
    assert result.status == CheckStatus.FAIL and "1 error(s)" in result.detail
    assert result.messages == ("Error: Bad nav (EPUB/ch1.xhtml, line 4)", "Warning: Something (EPUB/ch1.xhtml, line 4)")
    result = ec.read_report(report_for(data, [message("WARNING", line=-1)]), data, name)
    assert result.status == CheckStatus.WARNING and result.messages == ("Warning: Something (EPUB/ch1.xhtml)",)
    assert ec.read_report(report_for(data, [message("FATAL")]), data, name).status == CheckStatus.FAIL


def changed_copy(epub: bytes) -> bytes:
    """The same EPUB with one page changed by one word: what a report from another build would describe."""
    source, out = zipfile.ZipFile(io.BytesIO(epub)), io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename.endswith("title.xhtml"):
                data = data.replace(b"</body>", b"<p>changed</p></body>")
            target.writestr(info, data)
    return out.getvalue()


def test_report_for_another_file_is_refused(epub):
    name, data, _ = epub
    other = changed_copy(data)
    result = ec.read_report(report_for(other), data, name)
    assert result.status == CheckStatus.NOT_EVALUABLE and "different file" in result.detail and name in result.detail

    def drop_one(items):
        items.pop()

    def change_one(items):
        items[0]["checkSum"] = "0" + items[0]["checkSum"]
    for tamper in (drop_one, change_one):
        assert ec.read_report(report_for(data, tamper=tamper), data, name).status == CheckStatus.NOT_EVALUABLE


def test_unreadable_reports_are_not_evaluable_never_a_pass(epub):
    name, data, _ = epub
    for report in (b"", b"not json", b"[1, 2]", json.dumps({"messages": []}).encode(), b"\xff\xfe\x00",
                   b"{" + b" " * (ec.MAX_REPORT_BYTES + 1) + b"}"):
        assert ec.read_report(report, data, name).status == CheckStatus.NOT_EVALUABLE
    assert ec.read_report(report_for(data), b"not a zip", name).status == CheckStatus.NOT_EVALUABLE


def test_command_shows_the_file_and_cannot_be_broken_by_quotes():
    assert ec.command_for('My "Book".epub') == 'java -jar epubcheck.jar "My Book.epub" --json epubcheck-report.json'


def test_cover_page_is_in_the_reading_order(epub):
    """EPUBCheck refuses a non-linear page nothing links to (found by running EPUBCheck 5.1.0 on this EPUB)."""
    _, data, _ = epub
    opf = zipfile.ZipFile(io.BytesIO(data)).read("EPUB/content.opf").decode()
    cover = re.search(r'<itemref[^>]*idref="cover"[^>]*/>', opf)
    assert cover and 'linear="no"' not in cover.group(0)


@pytest.mark.xfail(
    not (REAL_JAR and shutil.which("java")),
    reason="Optional real EPUBCheck integration needs local Java and EPUBCHECK_JAR; report parsing is tested without them.",
    strict=False,
)
def test_real_epubcheck_report_is_matched_and_clean(epub, tmp_path):
    name, data, path = epub
    out = tmp_path / "report.json"
    subprocess.run(["java", "-jar", REAL_JAR, str(path), "--json", str(out)], check=False, timeout=300,
                   capture_output=True)
    result = ec.read_report(out.read_bytes(), data, name)
    assert result.status == CheckStatus.PASS, (result.detail, result.messages)


def test_cover_studio_reads_the_report_for_the_newest_build(env):  # noqa: F811  (the imported fixture)
    name, data, _ = built_epub(env.session_factory, env.settings.resolved_data_dir)
    at = AppTest.from_string(SCRIPT, default_timeout=120).run()
    assert not at.exception, at.exception
    assert any(name in c.value and "epubcheck.jar" in c.value for c in at.code)
    assert any("No EPUBCheck report for this build yet" in c.value for c in at.caption)
    widget(at.file_uploader, "EPUBCheck report (.json)").set_value(("epubcheck-report.json", report_for(data, [message("WARNING")]),
                                          "application/json")).run()
    widget(at.button, "Read the EPUBCheck report").click().run()
    assert not at.exception, at.exception
    assert any("found no errors and 1 warning" in m.value for m in at.markdown)
    with session_scope(env.session_factory) as s:
        assert s.query(AuditLog).filter_by(action="epubcheck_report_read").count() == 1
