"""Optional W3C EPUBCheck: read the report the owner made with it, and check it belongs to this exact EPUB.

The app's own EPUB check (in production/validate.py) is a structural check written for this app. EPUBCheck is the
official validator. It needs Java, and the app never starts other programs (a hardening test forbids it), so the
owner runs it on their own computer::

    java -jar epubcheck.jar "My-Book.epub" --json epubcheck-report.json

and uploads the JSON report in Cover Studio. The report lists a SHA-256 for every file inside the EPUB; the app
compares each with the EPUB of the build, so a report made for another file or an earlier build is refused. With no
report, or one that can't be read or matched, the answer is NOT_EVALUABLE, never a pass. A pass needs a matched
report with no fatal errors and no errors. The result is shown (and audited); it does not change the build's saved
checks.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from dataclasses import dataclass, field

from kdp_autopilot.domain.enums import CheckStatus

MAX_REPORT_BYTES = 5 * 1024 * 1024
MAX_MESSAGES = 50
MAX_ENTRY_BYTES = 80 * 1024 * 1024
DOWNLOAD_URL = "https://www.w3.org/publishing/epubcheck/"


@dataclass(frozen=True)
class EpubcheckResult:
    status: CheckStatus
    detail: str
    version: str | None = None
    messages: tuple[str, ...] = field(default_factory=tuple)


def command_for(filename: str) -> str:
    """The command the owner runs on their own computer, in the folder holding the downloaded EPUB."""
    safe = filename.replace('"', "")
    return f'java -jar epubcheck.jar "{safe}" --json epubcheck-report.json'


def _epubcheck_sha(data: bytes) -> str:
    """SHA-256 written the way EPUBCheck writes it: each byte in hex without a leading zero."""
    return "".join(format(b, "x") for b in hashlib.sha256(data).digest())


def _not_evaluable(detail: str) -> EpubcheckResult:
    return EpubcheckResult(CheckStatus.NOT_EVALUABLE, detail)


def read_report(report: bytes, epub: bytes, filename: str) -> EpubcheckResult:
    """Check an uploaded EPUBCheck JSON report against the EPUB it should describe, then read its findings."""
    if not report:
        return _not_evaluable("The report is empty.")
    if len(report) > MAX_REPORT_BYTES:
        return _not_evaluable("The report is larger than an EPUBCheck report of a book can be.")
    try:
        data = json.loads(report.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return _not_evaluable("This is not an EPUBCheck JSON report. Make it with --json, as shown.")
    if not isinstance(data, dict) or not isinstance(data.get("messages"), list) \
            or not isinstance(data.get("checker"), dict) or not isinstance(data.get("items"), list):
        return _not_evaluable("This is not an EPUBCheck JSON report (version 4 or newer). Make it with --json.")
    problem = _match(data["items"], epub, filename)
    if problem:
        return _not_evaluable(problem)
    return _findings(data)


def _match(items: list, epub: bytes, filename: str) -> str | None:
    other = (f"This report is for a different file. Run EPUBCheck on {filename}, downloaded from this build, "
             "and upload the new report.")
    try:
        archive = zipfile.ZipFile(io.BytesIO(epub))
        names = {i.filename for i in archive.infolist() if not i.is_dir()}
        listed = {}
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("fileName"), str) \
                    or not isinstance(item.get("checkSum"), str):
                return other
            listed[item["fileName"]] = item["checkSum"]
        if not listed or set(listed) != names:
            return other
        for name, checksum in listed.items():
            if archive.getinfo(name).file_size > MAX_ENTRY_BYTES:
                return "The EPUB has a file too large to compare."
            if _epubcheck_sha(archive.read(name)) != checksum:
                return other
    except (zipfile.BadZipFile, KeyError, OSError, EOFError, NotImplementedError, RuntimeError):
        return "The build's EPUB could not be opened to compare with the report."
    return None


def _findings(data: dict) -> EpubcheckResult:
    checker = data["checker"]
    version = checker.get("checkerVersion") if isinstance(checker.get("checkerVersion"), str) else None
    counts = {"FATAL": 0, "ERROR": 0, "WARNING": 0}
    lines = []
    for item in data["messages"]:
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity", "")).upper()
        if severity not in counts:
            continue  # USAGE and INFO notes are advice, not problems
        counts[severity] += 1
        if len(lines) < MAX_MESSAGES:
            where = ""
            locations = item.get("locations")
            if isinstance(locations, list) and locations and isinstance(locations[0], dict):
                loc = locations[0]
                line = loc.get("line")
                where = f" ({loc.get('path', '')}" + (f", line {line}" if isinstance(line, int) and line > 0 else "") + ")"
            lines.append(f"{severity.title()}: {str(item.get('message', ''))[:300]}{where}")
    label = f"EPUBCheck {version}" if version else "EPUBCheck"
    if counts["FATAL"] or counts["ERROR"]:
        return EpubcheckResult(CheckStatus.FAIL, f"{label} found {counts['FATAL']} fatal error(s), {counts['ERROR']} "
                               f"error(s) and {counts['WARNING']} warning(s). KDP may reject this EPUB.",
                               version, tuple(lines))
    if counts["WARNING"]:
        return EpubcheckResult(CheckStatus.WARNING, f"{label} found no errors and {counts['WARNING']} warning(s).",
                               version, tuple(lines))
    return EpubcheckResult(CheckStatus.PASS, f"{label} found no errors or warnings in this exact EPUB.", version,
                           tuple(lines))
