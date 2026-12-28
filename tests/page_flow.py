"""Shared helper: the owner looks through every printed page and the cover, as the Publishing Manager asks."""

from __future__ import annotations

from kdp_autopilot.db.models import Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import page_look as pl
from kdp_autopilot.services import publishing as pub


def printed(session, root, book_id):
    """(files, report) of a written or a made book."""
    service = pub if session.get(Project, book_id) is not None else cp
    snap = service.current_items(session, book_id, root)
    return snap.print_files, snap.page_report


def look_through(factory, root, book_id, token) -> None:
    with session_scope(factory) as s:
        files, report = printed(s, root, book_id)
        pl.mark_looked(s, files, report.page_count, token, pages=range(1, report.page_count + 1), cover=True)


def look_on_screen(at) -> int:
    """Press through the cover and every set of pages, as the owner does. Returns how many presses it took."""
    presses = 0
    while True:
        assert not at.exception, at.exception
        button = next((b for b in at.button if b.label.startswith("I looked at ")), None)
        if button is None:
            return presses
        assert not any(t.label.startswith("Re-enter your owner password") for t in at.text_input)
        button.click().run()
        presses += 1
