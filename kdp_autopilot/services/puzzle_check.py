"""The puzzle check of a made puzzle book: every puzzle solved again from the printed PDF (``verify.puzzle_file``).

The result is kept in one row of the settings table, tied to the file it was read from, and made again when the file or
the check changes.
"""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy.orm import Session

from kdp_autopilot.db.models import ColoringBook
from kdp_autopilot.makers.kinds import PUZZLE
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import page_look as pl
from kdp_autopilot.verify import contents, puzzle_file

_KEY = "gate-puzzles:"
PREFIX = "Puzzle check, "  # every line it adds to a book's open items starts so
MOST = 8


def applies(book: ColoringBook) -> bool:
    return book.kind == PUZZLE


def report_for(session: Session, files: pl.PrintFiles, book: ColoringBook) -> contents.FileReport:
    """The kept result for exactly this file, or a new one, which is then kept."""
    data = cr.read_json(session, _KEY + book.id)
    if data.get("sha") == files.interior_sha and data.get("report", {}).get("version") == contents.VERSION:
        try:
            return contents.FileReport.from_dict(data["report"])
        except (KeyError, TypeError):
            pass
    report = puzzle_file.check(Path(files.interior), tuple(p.style for p in cs.pages_of(book)))
    cr.write_setting(session, _KEY + book.id, json.dumps({"sha": files.interior_sha, "report": report.to_dict()}, ensure_ascii=False))
    return report


def problem_lines(report: contents.FileReport) -> list[str]:
    lines = [f"{PREFIX}{p.title[:1].lower()}{p.title[1:]} Press 'Make the book files' again; if it stays, take that puzzle out." for p in report.problems if p.holds]
    return lines if len(lines) <= MOST else [*lines[:MOST], f"{PREFIX}{len(lines) - MOST} more puzzles have a problem."]


def report_markdown(book: ColoringBook, report: contents.FileReport) -> str:
    out = [f"# Puzzle check: {book.title}", "", f"**{'Passed' if report.ok else 'Blocked'}.** {report.facts.get('right', 0)} of {report.facts.get('puzzles', 0)} puzzles were read from the printed "
           "PDF, solved again without the app's own answers, and match the answer pages.", ""]
    out += [f"- {x.status.lower()}: {x.label}. {x.detail}" for x in report.lines]
    out += [f"- **{p.title}** (page {p.page})" for p in report.problems]
    out += ["", "## What this check can't tell", ""] + [f"- {x}" for x in report.limits]
    return "\n".join(out) + "\n"
