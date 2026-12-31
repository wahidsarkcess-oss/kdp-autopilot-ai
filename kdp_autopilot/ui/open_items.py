"""What still stops a book from being approved, with a button under each item that opens the page that fixes it.

The items are the sentences the services write: ``publishing.current_items`` and ``quality.readiness`` for a
written book, ``coloring_publishing.current_items`` for a coloring book, puzzle book or journal. ``fix_for``
knows them by their wording. An item it doesn't know is still listed, only without a button, so rewording a
message can cost a button but never hides an item.

A button leaves the book, and for the quality pages the approved version, where the page it opens looks first
(``take_next``), so that page opens on the same book with nothing to choose.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

import streamlit as st

from kdp_autopilot.listing.coloring import maker_page
from kdp_autopilot.makers.kinds import get_kind
from kdp_autopilot.ui import theme

WRITTEN = "written"
ON_REPORT_RUN = "On this page: the Report tab, Run quality checks."


@dataclass(frozen=True)
class Fix:
    page: str  # the menu page that fixes it
    label: str  # the button: what to do there
    here: str = ""  # where to look on that page, shown instead of the button when the list is on that page


def _rule(pattern: str, page: str, label: str, here: str = "") -> tuple[re.Pattern[str], Fix]:
    return re.compile(pattern), Fix(page, label, here)


# First match wins, so the narrow wordings come before the wide ones.
PAGE_CHECK_COVER = r"^Page check, .*(The cover's font|The interior PDF )"
_WRITTEN_RULES = (
    # What the check of the printed pages stopped. First, because it can quote words from the book.
    _rule(r"^Page check, no real author name", "cover-studio", "Type the author name in Cover Studio"),
    _rule(r"^Page check, no real title", "book-factory", "Choose the title in Book Factory"),
    _rule(PAGE_CHECK_COVER, "cover-studio", "Correct it in Cover Studio"),
    _rule(r"^Page check, ", "manuscript-editor", "Correct the text in the Manuscript Editor"),
    _rule(r"^Publication check: ", "edit-and-score", "See it under 'Is it ready?'"),
    # Placeholder text left in a chapter (from the gate, or the report's content policy check). First, because a
    # chapter title quoted in it can contain any words.
    _rule(r"Placeholder text in '", "manuscript-editor", "Delete it in the Manuscript Editor"),
    _rule(r"no manuscript yet", "create-book", "Write it on Create a book"),
    _rule(r"^Approve the newest manuscript version", "manuscript-editor", "Approve it in the Manuscript Editor"),
    _rule(r"^Chapters changed after the manuscript was approved", "manuscript-editor",
          "Save and approve it in the Manuscript Editor"),
    # The quality report is out of date: something it was made from changed after it ran.
    _rule(r"after this report\.$|^A newer (originality report|production build) exists\.$", "quality-control",
          "Run the quality checks again", ON_REPORT_RUN),
    _rule(r"^Run the originality review", "originality-guard", "Run it in Originality Guard"),
    _rule(r"serious originality finding", "originality-guard", "Resolve them in Originality Guard"),
    _rule(r"^Review the originality report", "originality-guard", "Review it in Originality Guard"),
    _rule(r"^Run the quality checks", "quality-control", "Run them in Quality Control", ON_REPORT_RUN),
    _rule(r"^Review the quality report", "quality-control", "Review it in Quality Control",
          "On this page: the Report tab, Your review at the bottom."),
    _rule(r"rights and AI declaration", "quality-control", "Record it in Quality Control",
          "On this page: the Rights and AI declaration tab."),
    _rule(r"of listing \d+ (is missing|changed on disk)|^Unsafe listing file path", "kdp-listing-builder",
          "Save the listing again in the KDP Listing Builder"),
    _rule(r"KDP listing", "kdp-listing-builder", "Save it in the KDP Listing Builder"),
    _rule(r"production files", "cover-studio", "Build them in Cover Studio"),
    _rule(r"^The build has no |since it was stored|is missing from the data folder\.$", "cover-studio",
          "Make the files again in Cover Studio"),
    # A check in the quality report that failed or could not run: "<check>: FAIL. <detail>". A check's own name
    # can hold a colon ("Metadata: description, keywords and categories").
    _rule(r"^Metadata: [^.]{1,80}: (FAIL|NOT_EVALUABLE)\. ", "kdp-listing-builder",
          "Complete it in the KDP Listing Builder"),
    _rule(r"^(Rights ownership|AI-generated content disclosure): (FAIL|NOT_EVALUABLE)\. ", "quality-control",
          "Record it in Quality Control", "On this page: the Rights and AI declaration tab."),
    _rule(r"^[^.]{1,90}: (FAIL|NOT_EVALUABLE)\. ", "quality-control", "See it in Quality Control",
          "On this page: the Report tab."),
)


def _made_rules(kind: str) -> tuple[tuple[re.Pattern[str], Fix], ...]:
    make = f"Make the book files on the {maker_page(kind)} page"
    return (  # a listing check can quote any words ("money making"), so it goes first
        _rule(r"^(Page|Puzzle) check, ", get_kind(kind).page_key, f"Correct it on the {maker_page(kind)} page"),
        _rule(r"^Listing check ", "kdp-listing-builder", "Fix it in the KDP Listing Builder"),
        _rule(r"^Save the book's listing", "kdp-listing-builder", "Save it in the KDP Listing Builder"),
        _rule(r"[Mm]ake the (book )?files|making|been made yet|outside the book's folder|changed after it was made",
              get_kind(kind).page_key, make),
        _rule(r"[Ll]isting", "kdp-listing-builder", "Save the listing again in the KDP Listing Builder"),
    )


def fix_for(problem: str, kind: str = WRITTEN) -> Fix | None:
    """The page that fixes this item, or None for an item this list doesn't know."""
    rules = _WRITTEN_RULES if kind == WRITTEN else _made_rules(kind)
    return next((fix for pattern, fix in rules if pattern.search(problem)), None)


def page_problem_fix(kind: str) -> Fix:
    """Where the owner corrects something they saw on a printed page."""
    if kind == WRITTEN:
        return Fix("manuscript-editor", "Correct the text in the Manuscript Editor")
    return Fix(get_kind(kind).page_key, f"Correct it on the {maker_page(kind)} page")


# --- opening a page on the same book ------------------------------------------------------------------------

# The book picker of each written-book page, and its version picker where it has one.
_PICKERS = {"quality-control": ("qc_project", "qc_version"), "originality-guard": ("og_project", "og_version"),
            "cover-studio": ("cs_project", "cs_version"), "manuscript-editor": ("editor_project", None),
            "book-factory": ("factory_project", None), "kdp-listing-builder": ("lb_project", None),
            "publishing-manager": ("pm_project", None)}
# The page that picks its book straight from its own key.
_DIRECT = {"edit-and-score": "er_project"}


def next_key(widget_key: str) -> str:
    return f"{widget_key}_select_next"


def take_next(widget_key: str, options: Iterable) -> None:
    """Call before drawing a picker: it opens on the book (or version) a button on another page chose, once."""
    wanted = st.session_state.pop(next_key(widget_key), None)
    if wanted is not None and wanted in list(options):
        st.session_state[widget_key] = wanted


def aim(page: str, kind: str, book_id: str, version_id: int | None = None) -> dict[str, object]:
    """What to leave in the session so ``page`` opens on this book (and version)."""
    from kdp_autopilot.ui.coloring_kdp_pages import OPEN_BOOK_KEYS  # imported here: that module imports this one
    from kdp_autopilot.ui.pages import SELECT_KEYS

    out: dict[str, object] = {}
    if page in OPEN_BOOK_KEYS:  # also picks the page's "Which book?" choice
        out[OPEN_BOOK_KEYS[page]] = (kind, book_id)
    select = SELECT_KEYS.get(("text" if kind == WRITTEN else kind, page))
    if select:
        out[select] = book_id
    elif kind == WRITTEN and page in _DIRECT:
        out[_DIRECT[page]] = book_id
    elif kind == WRITTEN and page in _PICKERS:
        project_key, version_key = _PICKERS[page]
        out[next_key(project_key)] = book_id
        if version_key and version_id is not None:
            out[next_key(version_key)] = version_id
    return out


def open_button(page: str, label: str, *, kind: str, book_id: str, key: str, version_id: int | None = None,
                primary: bool = False) -> None:
    """A button that opens ``page`` on this book (plain text where the menu isn't built, as in tests)."""
    nav = st.session_state.get("_nav_pages") or {}
    if page not in nav:
        st.caption(f"→ {label}")
        return
    if st.button(label, key=key, icon=":material/arrow_forward:", type="primary" if primary else "secondary",
                 width="stretch"):
        st.session_state.update(aim(page, kind, book_id, version_id))
        st.switch_page(nav[page])


def render(problems: Iterable[str], *, kind: str, book_id: str, key: str, version_id: int | None = None,
           here: str | None = None) -> None:
    """Each open item, followed by a button that opens the page that fixes it; the first button is the
    primary one. Items in a row that the same button fixes share it. On the page that fixes an item (``here``)
    the button is replaced by where to look on it."""
    groups: list[tuple[Fix | None, list[str]]] = []
    for item in dict.fromkeys(problems):
        fix = fix_for(item, kind)
        if groups and fix is not None and groups[-1][0] == fix:
            groups[-1][1].append(item)
        else:
            groups.append((fix, [item]))
    first = True
    for n, (fix, items) in enumerate(groups):
        for item in items:
            st.markdown(f"- {theme.no_images(item)}")  # items can quote a listing's own words
        if fix is None:
            continue
        if fix.page == here:
            if fix.here:
                st.caption(fix.here)
            continue
        open_button(fix.page, fix.label, kind=kind, book_id=book_id, key=f"{key}_{n}", version_id=version_id,
                    primary=first)
        first = False
