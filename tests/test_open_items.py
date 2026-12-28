"""v0.20.2: every "not ready" item has a button that opens the page that fixes it, on the same book, and the
quality report says which checks only the owner's review can cover. Synthetic data, no network."""

from __future__ import annotations

import ast
import inspect
import textwrap

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.models import Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus, PublicationStatus, RevisionSource
from kdp_autopilot.listing.coloring import maker_page
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import quality as qc
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import open_items as oi
from kdp_autopilot.ui.quality_pages import badge_note
from tests import coloring_flow as cf
from tests import kdp_flow as kf
from tests.book_data import seed_scored_niche
from tests.test_book_factory import build_to_briefs, write_all
from tests.test_kdp_ui import LISTING, texts
from tests.test_production_services import DESIGN, build, design_id, locked_version
from tests.test_quality_ui import widget


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    yield ctx
    ctx.engine.dispose()


# The real pages, in a menu like the app's, so the buttons can switch pages.
NAV = """
from functools import partial

import streamlit as st

from kdp_autopilot.ui import factory_pages, kdp_pages, quality_pages
from kdp_autopilot.ui.shell import _get_context

ctx = _get_context()
renderers = {"publishing-manager": kdp_pages.render_publishing_manager,
             "quality-control": quality_pages.render_quality_control,
             "originality-guard": quality_pages.render_originality_guard,
             "kdp-listing-builder": kdp_pages.render_listing_builder,
             "manuscript-editor": factory_pages.render_manuscript_editor}
pages = {key: st.Page(partial(render, ctx), title=key, url_path=key, default=key == "@DEFAULT@")
         for key, render in renderers.items()}
st.session_state["_nav_pages"] = pages
st.navigation(list(pages.values())).run()
"""

WRITTEN_ITEMS = {
    "Approve the newest manuscript version in the Manuscript Editor first.":
        ("manuscript-editor", "Approve it in the Manuscript Editor"),
    "Chapters changed after the manuscript was approved. Save and approve a new version.":
        ("manuscript-editor", "Save and approve it in the Manuscript Editor"),
    "Build the production files in Cover Studio first.": ("cover-studio", "Build them in Cover Studio"),
    "The build has no paperback interior file.": ("cover-studio", "Make the files again in Cover Studio"),
    "interior.pdf changed on disk since it was stored (hash differs).":
        ("cover-studio", "Make the files again in Cover Studio"),
    "Save the KDP listing in the KDP Listing Builder first.":
        ("kdp-listing-builder", "Save it in the KDP Listing Builder"),
    "The description TXT of listing 2 changed on disk since it was saved.":
        ("kdp-listing-builder", "Save the listing again in the KDP Listing Builder"),
    "Record the rights and AI declaration in Quality Control first.":
        ("quality-control", "Record it in Quality Control"),
    "Run the originality review on the approved version.": ("originality-guard", "Run it in Originality Guard"),
    "2 serious originality finding(s) are still open.": ("originality-guard", "Resolve them in Originality Guard"),
    "Review the originality report.": ("originality-guard", "Review it in Originality Guard"),
    "Run the quality checks on the approved version.": ("quality-control", "Run them in Quality Control"),
    "Review the quality report.": ("quality-control", "Review it in Quality Control"),
    # The report is out of date: these are fixed by running it again, not where the change was made.
    "A newer KDP listing was saved after this report.": ("quality-control", "Run the quality checks again"),
    "Originality findings or their review changed after this report.":
        ("quality-control", "Run the quality checks again"),
    "The rights and AI declaration changed after this report.": ("quality-control", "Run the quality checks again"),
    "A newer production build exists.": ("quality-control", "Run the quality checks again"),
    "Spelling: FAIL. 3 words are not in the dictionary.": ("quality-control", "See it in Quality Control"),
    # A check whose own name holds a colon, and the two the owner's declaration answers.
    "Metadata: description, keywords and categories: FAIL. Not saved yet. Write them in the KDP Listing Builder.":
        ("kdp-listing-builder", "Complete it in the KDP Listing Builder"),
    "Rights ownership: NOT_EVALUABLE. No rights declaration is recorded.":
        ("quality-control", "Record it in Quality Control"),
    "AI-generated content disclosure: NOT_EVALUABLE. No declaration is recorded.":
        ("quality-control", "Record it in Quality Control"),
    "Audience suitability: NOT_EVALUABLE. No target reader is recorded for this book.":
        ("quality-control", "See it in Quality Control"),
}
MADE_ITEMS = {
    "The book files are not made for the current designs. Press 'Make the book files' on the Coloring book page.":
        "maker",
    "Mandala 1 is missing from the data folder. Make the files again.": "maker",
    "The file checks after making failed: Page size.": "maker",
    "The designs or details changed after the listing was saved, and the book files need making again.": "maker",
    "Save the book's listing in the KDP Listing Builder first.": "Save it in the KDP Listing Builder",
    "The book or its files changed after the listing was saved; save the listing again.":
        "Save the listing again in the KDP Listing Builder",
    "Your listing rules changed after the listing was saved.": "Save the listing again in the KDP Listing Builder",
    "Listing check 'Keywords': 'best ever' uses promotional wording.": "Fix it in the KDP Listing Builder",
    "Listing check 'Keywords': 'money making' uses promotional wording.": "Fix it in the KDP Listing Builder",
}


def test_each_written_item_has_its_page():
    for item, (page, label) in WRITTEN_ITEMS.items():
        fix = oi.fix_for(item)
        assert fix is not None, item
        assert (fix.page, fix.label) == (page, label), item


def test_each_made_item_has_its_page():
    for kind, page in (("coloring", "coloring-book"), ("puzzle", "puzzle-book"), ("journal", "journal-maker")):
        for item, label in MADE_ITEMS.items():
            fix = oi.fix_for(item, kind)
            assert fix is not None, item
            if label == "maker":
                assert (fix.page, fix.label) == (page, f"Make the book files on the {maker_page(kind)} page"), item
            else:
                assert (fix.page, fix.label) == ("kdp-listing-builder", label), item


def test_an_unknown_item_is_still_listed_without_a_button():
    assert oi.fix_for("Something new that no rule knows about.") is None


# --- the services' own messages ---------------------------------------------------------------------------

SOURCES = ((qc, ("readiness", "stale_reasons"), oi.WRITTEN), (pub, ("current_items",), oi.WRITTEN),
           (prod, ("integrity_problems", "verify_asset"), oi.WRITTEN), (lst, ("file_problems",), oi.WRITTEN),
           (cp, ("current_items", "stale_reasons", "outdated_reasons", "made_file_problems", "listing_file_problems"), "coloring"))
NOT_MESSAGES = {"description TXT", "listing metadata JSON"}  # labels the messages are built from


def _sample(node: ast.expr) -> str:
    """A message as the service writes it, each {…} filled in with something likely."""
    if isinstance(node, ast.Constant):
        return node.value
    out = []
    for part in node.values:
        if isinstance(part, ast.Constant):
            out.append(part.value)
        else:
            source = ast.unparse(part.value)
            out.append("FAIL" if "status" in source else "Spelling" if "name" in source else "1")
    return "".join(out)


def _messages(func) -> list[str]:
    tree = ast.parse(textwrap.dedent(inspect.getsource(func))).body[0]
    body = tree.body[1:] if isinstance(tree.body[0], ast.Expr) else tree.body  # not the docstring
    nodes = [n for stmt in body for n in ast.walk(stmt)]
    inner = {id(c) for n in nodes if isinstance(n, ast.JoinedStr) for c in ast.walk(n) if c is not n}
    texts_ = [_sample(n) for n in nodes if id(n) not in inner and (
        isinstance(n, ast.JoinedStr) or isinstance(n, ast.Constant) and isinstance(n.value, str))]
    return [t for t in texts_ if len(t.split()) >= 3 and t not in NOT_MESSAGES]


def test_every_message_the_services_write_has_a_button():
    """A new reason in the services fails here until the open-items list knows where it is fixed."""
    seen = 0
    for module, names, kind in SOURCES:
        for name in names:
            for message in _messages(getattr(module, name)):
                seen += 1
                assert oi.fix_for(message, kind) is not None, f"{module.__name__}.{name}: {message!r}"
    assert seen >= 25  # the scan found the messages (it would pass vacuously if it found none)


# --- opening a page on the same book ---------------------------------------------------------------------

def test_aim_leaves_what_each_page_reads():
    assert oi.aim("quality-control", oi.WRITTEN, "p1", 7) == {"qc_project_select_next": "p1",
                                                               "qc_version_select_next": 7}
    assert oi.aim("originality-guard", oi.WRITTEN, "p1") == {"og_project_select_next": "p1"}
    assert oi.aim("manuscript-editor", oi.WRITTEN, "p1", 7) == {"editor_project_select_next": "p1"}
    assert oi.aim("kdp-listing-builder", oi.WRITTEN, "p1") == {"lb_open_book": (oi.WRITTEN, "p1"),
                                                                "lb_project_select_next": "p1"}
    assert oi.aim("publishing-manager", oi.WRITTEN, "p1") == {"pm_open_book": (oi.WRITTEN, "p1"),
                                                               "pm_project_select_next": "p1"}
    assert oi.aim("kdp-listing-builder", "coloring", "b1") == {"lb_open_book": ("coloring", "b1")}
    assert oi.aim("coloring-book", "coloring", "b1") == {"cl_select_next": "b1"}
    assert oi.aim("puzzle-book", "puzzle", "b1") == {"pz_select_next": "b1"}
    assert oi.aim("create-book", oi.WRITTEN, "p1") == {"cb_select_next": "p1"}


def _almost_ready(env) -> tuple[str, int]:
    """A written book with everything done but the owner's review of the quality report."""
    factory, root = env.session_factory, env.settings.resolved_data_dir
    pid = kf.new_project(factory)
    vid = locked_version(factory, pid)
    build(factory, root, vid, design_id(factory, pid), copyright_holder=DESIGN.author)
    kf.declare(factory, pid)
    kf.save_listing(factory, root, pid)
    with session_scope(factory) as s:
        og.mark_reviewed(s, og.run_review(s, vid).id, note="Read every check.")
        qc.run_review(s, vid, files_root=root)
    return pid, vid


def _another_book(env) -> str:
    niche = seed_scored_niche(env.session_factory, name="Synthetic balcony herbs")
    with session_scope(env.session_factory) as s:
        pid = bf.create_project(s, niche).id
    locked_version(env.session_factory, pid)
    return pid


def _new_unapproved_version(env) -> tuple[str, int, int]:
    """A book whose approved version 1 was edited and saved as version 2, not approved yet."""
    factory = env.session_factory
    pid = kf.new_project(factory)
    v1 = locked_version(factory, pid)
    with session_scope(factory) as s:
        manuscript = bf.get_project(s, pid).manuscript
        ms.add_revision(s, manuscript.chapters[0].id, "A synthetic new opening for this chapter. " * 30,
                        source=RevisionSource.OWNER_EDIT, acknowledge_locked=True)
        v2 = ms.create_version(s, manuscript.id).id
    return pid, v1, v2


def _nav(default: str = "publishing-manager") -> AppTest:
    return AppTest.from_string(NAV.replace("@DEFAULT@", default), default_timeout=120)


def _ok(at: AppTest) -> AppTest:
    assert not at.exception, at.exception
    return at


def test_publishing_manager_list_opens_by_itself_and_its_button_opens_the_report(env):
    pid, vid = _almost_ready(env)
    other = _another_book(env)
    with session_scope(env.session_factory) as s:
        assert pub.current_items(s, pid, env.settings.resolved_data_dir).problems == ["Review the quality report."]
    at = _nav()
    at.session_state["qc_project"] = other  # a choice left from an earlier visit must not win over the button
    _ok(at.run())
    _ok(widget(at.selectbox, "Book project").set_value(pid).run())
    box = next(e for e in at.expander if e.label.startswith("Not ready for approval"))
    assert box.label == "Not ready for approval (1 open item)"
    assert box.proto.expanded
    assert "Review the quality report." in texts(at)
    button = widget(at.button, "Review it in Quality Control")
    assert button.proto.type == "primary"  # the first thing to do
    _ok(button.click().run())
    assert at.title[0].value == "Quality Control"
    assert widget(at.selectbox, "Book project").value == pid
    assert widget(at.selectbox, "Manuscript version").value == vid
    # On Quality Control itself the same item says where to look instead of offering a button.
    assert "On this page: the Report tab, Your review at the bottom." in [c.value for c in at.caption]
    assert any(e.label == "Not ready for publishing approval (1 open item)" for e in at.expander)
    assert any("Nothing in this report blocks approval. Last step here: Your review" in s.value
               for s in at.success)
    assert any("Accuracy" in c.value and "confirm in Your review below" in c.value for c in at.caption)


def test_quality_control_sends_a_ready_book_to_publishing_manager(env):
    other = _another_book(env)
    book = kf.ready_book(env.session_factory, env.settings.resolved_data_dir)
    at = _nav("quality-control")
    at.session_state["pm_project"] = other
    _ok(at.run())
    _ok(widget(at.selectbox, "Book project").set_value(book["project"]).run())
    assert any("Ready for publishing approval" in s.value for s in at.success)
    assert any("so your review covers" in c.value for c in at.caption)  # reviewed: covered, nothing to do
    _ok(widget(at.button, "Approve it in Publishing Manager").click().run())
    assert at.title[0].value == "Publishing Manager"
    assert widget(at.selectbox, "Book project").value == book["project"]
    assert "Ready for your approval" in texts(at)


def test_an_unapproved_version_item_opens_the_manuscript_editor_on_that_book(env):
    other = _another_book(env)
    pid, _, _ = _new_unapproved_version(env)
    at = _nav()
    at.session_state["editor_project"] = other
    _ok(at.run())
    _ok(widget(at.selectbox, "Book project").set_value(pid).run())
    assert "Approve the newest manuscript version in the Manuscript Editor first." in texts(at)
    _ok(widget(at.button, "Approve it in the Manuscript Editor").click().run())
    assert at.title[0].value == "Manuscript Editor"
    assert widget(at.selectbox, "Book project").value == pid
    assert any(b.label == "Approve version 2" for b in at.button)


def test_a_book_still_being_written_shows_no_list(env):
    """Before any version is saved there is nothing to approve yet, so the page lists nothing."""
    pid = kf.new_project(env.session_factory)
    build_to_briefs(env.session_factory, pid)
    write_all(env.session_factory, pid)
    at = _ok(_nav().run())
    assert "Content in progress" in texts(at)
    assert not [e for e in at.expander if e.label.startswith("Not ready")]


def test_a_version_chosen_by_a_button_is_shown(env):
    pid, v1, _ = _new_unapproved_version(env)
    at = _nav("quality-control")
    at.session_state["qc_project_select_next"] = pid
    at.session_state["qc_version_select_next"] = v1
    _ok(at.run())
    assert widget(at.selectbox, "Book project").value == pid
    assert widget(at.selectbox, "Manuscript version").value == v1  # version 2, the newest, is shown first otherwise


def test_a_coloring_book_item_opens_the_listing_builder_on_that_book(env):
    root = env.settings.resolved_data_dir
    _another_book(env)  # a written book too, so the pages would otherwise open on it
    book_id = cf.built_book(env.session_factory, root)
    at = _ok(_nav().run())
    _ok(widget(at.radio, "Which book?").set_value("coloring").run())
    assert next(e for e in at.expander if e.label.startswith("Not ready")).label == \
        "Not ready for approval (1 open item)"
    _ok(widget(at.button, "Save it in the KDP Listing Builder").click().run())
    assert at.title[0].value == "KDP Listing Builder"
    assert widget(at.radio, "Which book?").value == "coloring"
    assert widget(at.selectbox, "Coloring book").value == book_id


def test_a_written_book_button_does_not_lock_the_book_choice(env):
    """The "open on this book" note for a written book is used once: the owner can still switch kinds."""
    root = env.settings.resolved_data_dir
    pid = _another_book(env)
    cf.built_book(env.session_factory, root)
    at = AppTest.from_string(LISTING, default_timeout=120)
    at.session_state["lb_kind"] = "coloring"  # left from an earlier visit
    at.session_state["lb_open_book"] = (oi.WRITTEN, pid)
    at.session_state["lb_project_select_next"] = pid
    _ok(at.run())
    assert widget(at.radio, "Which book?").value == oi.WRITTEN
    assert widget(at.selectbox, "Book project").value == pid
    assert "lb_open_book" not in at.session_state
    _ok(widget(at.radio, "Which book?").set_value("coloring").run())
    assert widget(at.radio, "Which book?").value == "coloring"


def test_items_the_same_button_fixes_share_it():
    at = AppTest.from_function(_render_three, default_timeout=60).run()
    _ok(at)
    assert [c.value for c in at.caption] == ["→ Review it in Originality Guard", "On this page: the Report tab."]
    assert len([m for m in at.markdown if m.value.startswith("- ")]) == 3


def _render_three():
    from kdp_autopilot.ui import open_items

    open_items.render(["Review the originality report.", "Spelling: FAIL. 3 words are not in the dictionary.",
                       "Grammar: FAIL. 2 sentences are too long."], kind=open_items.WRITTEN, book_id="p1",
                      key="t", here="quality-control")


def test_an_item_quoting_a_listing_cannot_load_a_picture():
    at = AppTest.from_function(_render_quote, default_timeout=60).run()
    _ok(at)
    item = next(m.value for m in at.markdown if m.value.startswith("- "))
    assert "![" not in item and "!\\[x]" in item  # shown as text, never fetched by the browser


def _render_quote():
    from kdp_autopilot.ui import open_items

    open_items.render(["Listing check 'Keywords': '![x](http://example.invalid/p.png)' uses promotional wording."],
                      kind="coloring", book_id="b1", key="t")


# --- the badge that always reads NOT EVALUABLE ------------------------------------------------------------

def _check(name: str, status: CheckStatus, *, blocks: bool = False, category: str = "CONTENT") -> dict:
    return {"name": name, "status": status.value, "category": category, "blocks_approval": blocks}


def test_badge_note_names_the_checks_left_for_the_owner():
    checks = [_check("Grammar", CheckStatus.PASS), _check("Accuracy", CheckStatus.NOT_EVALUABLE)]
    assert badge_note(checks, "CONTENT", reviewed=False) == (
        "Accuracy: the app can't check it. Check it yourself, then confirm in Your review below; that covers it.")
    assert badge_note(checks, "CONTENT", reviewed=True) == "Accuracy: the app can't check it, so your review covers it."
    assert badge_note(checks, "FORMATTING", reviewed=False) is None  # nothing in that category
    three = checks + [_check("Readability", CheckStatus.NOT_EVALUABLE), _check("Repetition", CheckStatus.NOT_EVALUABLE)]
    assert badge_note(three, "CONTENT", reviewed=True).startswith("Accuracy, Readability and Repetition: the app "
                                                                  "can't check them, so your review covers them.")


def test_badge_note_says_when_a_check_that_could_not_run_blocks_approval():
    checks = [_check("Accuracy", CheckStatus.NOT_EVALUABLE),
              _check("Audience suitability", CheckStatus.NOT_EVALUABLE, blocks=True),
              _check("Spelling", CheckStatus.FAIL, blocks=True)]
    note = badge_note(checks, "CONTENT", reviewed=False)
    assert note.endswith("Audience suitability: could not run, and this blocks approval.")
    assert "Spelling" not in note  # a failed check is listed with the blockers, not here
    assert badge_note([checks[1]], "CONTENT", reviewed=True) == \
        "Audience suitability: could not run, and this blocks approval."


def test_running_the_checks_says_what_is_left(env):
    pid, _ = _almost_ready(env)
    at = _nav("quality-control")
    at.session_state["qc_project_select_next"] = pid
    _ok(at.run())
    _ok(widget(at.button, "Run quality checks").click().run())
    assert any(s.value == "Quality checks finished. Nothing blocks approval: your review below is the last step."
               for s in at.success)


def test_blockers_are_counted_in_plain_words(env):
    """A book with no files built yet: the formatting checks cannot run, and that blocks approval."""
    pid = _another_book(env)
    at = _nav("quality-control")
    at.session_state["qc_project_select_next"] = pid
    _ok(at.run())
    _ok(widget(at.button, "Run quality checks").click().run())
    assert any(s.value.startswith("Quality checks finished. ") and s.value.endswith(" items block approval.")
               for s in at.success)
    assert any(m.value.startswith("**") and m.value.endswith(" items block publishing approval**")
               for m in at.markdown)
    assert any("could not run, and this blocks approval." in c.value for c in at.caption)
    assert not any("Nothing in this report blocks approval" in s.value for s in at.success)


def test_an_almost_ready_book_is_not_offered_for_approval(env):
    """The list only shows the gate's reasons: it approves nothing and leaves the status as the gate set it."""
    pid, _ = _almost_ready(env)
    at = _ok(_nav().run())
    with session_scope(env.session_factory) as s:
        assert s.get(Project, pid).status == PublicationStatus.QUALITY_REVIEW
    assert "Ready for your approval" not in texts(at)
    assert not [b for b in at.button if b.label.startswith("Approve")]
