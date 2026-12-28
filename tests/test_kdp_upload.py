"""From an approval to KDP: the sheet of details, the files one by one, the listing pictures and "I submitted it"."""

from __future__ import annotations

import io
import json

import pytest
from PIL import Image
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import AIDisclosure, PaperType, RightsBasis
from kdp_autopilot.domain.enums import PublicationStatus as S
from kdp_autopilot.listing import kdp_sheet as ks
from kdp_autopilot.listing.coloring import ColoringListingData
from kdp_autopilot.listing.model import ListingData
from kdp_autopilot.production import listing_pictures as lp
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import kdp_upload as ku
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.ui.kdp_pages import TOKEN_KEY
from tests import kdp_flow as kf
from tests import upload_flow as uf
from tests.test_kdp_ui import MANAGER, env, submit, texts  # noqa: F401  (env is a fixture)


@pytest.fixture
def root(settings):
    return settings.resolved_data_dir


def listing(**changes) -> ColoringListingData:
    base = dict(title="Calm Patterns", subtitle="Relaxing designs", author="Mary Ann Smith",
                description="<p>30 designs &amp; more.</p><p><b>Inside:</b></p><ul><li>Big shapes</li>"
                            "<li>One per page</li></ul>",
                keywords=["calm", "", "mandala"], categories=["Crafts > Coloring", "Art > Pattern"],
                paperback_price=7.99, rights_checklist={"hold_rights": True})
    return ColoringListingData(**{**base, **changes})


def made(data=None, kind="coloring", **paperback) -> ks.Sheet:
    snapshot = {"paperback": {"trim": "8.5x11", "paper": "BW_WHITE", "pages": 64, **paperback}}
    data = data or listing()
    return ks.sheets(data, ks.facts_from_made(data, snapshot, kind=kind, ai_note="KDP asks. Drawn by code. You choose "
                                                                                 "the answers; read KDP's page."))[0]


def keys(page: ks.Page) -> list[str]:
    return [n.key for n in page.lines]


# --- the sheet ----------------------------------------------------------------------------------------------------

def test_the_paperback_sheet_follows_kdps_pages():
    sheet = made()
    assert [p.title for p in sheet.pages] == ["Details", "Content", "Pricing"]
    details, content, pricing = sheet.pages
    assert keys(details) == [
        "language", "title", "subtitle", "empty", "first", "last", "description", "description-code", "rights",
        "explicit", "age", "store", "category-1", "category-2", "low-content", "large-print", "keyword-1",
        "keyword-2", "publication", "release"]
    assert keys(content) == ["isbn", "paper", "trim", "bleed", "finish", "inside", "cover", "barcode", "ai", "preview"]
    assert keys(pricing) == ["territories", "price", "expanded", "publish"]
    value = {n.key: n.value for p in sheet.pages for n in p.lines}
    assert (value["first"], value["last"]) == ("Mary Ann", "Smith")
    assert value["description"] == "30 designs & more.\nInside:\n• Big shapes\n• One per page"
    assert sheet.line("description").rich.startswith("<p>30 designs") and value["keyword-2"] == "mandala"
    assert value["paper"] == "Black & white interior with white paper" and value["trim"] == "8.5 x 11 in"
    assert value["bleed"] == "No bleed" and value["price"] == "7.99" and value["store"] == "Amazon.com"
    assert value["inside"] == "calm-patterns-inside.pdf" and value["cover"] == "calm-patterns-cover.pdf"
    assert all(n.value for p in sheet.pages for n in p.lines)


def test_only_the_owner_answers_what_attests_something():
    sheet = made()
    yours = {n.key for p in sheet.pages for n in p.lines if n.kind == ks.YOURS}
    assert yours == {"rights", "explicit", "low-content", "finish", "ai", "preview", "territories", "expanded",
                     "publish"}
    assert "You ticked in the app that you hold" in sheet.line("rights").value
    assert "not ticked" in made(listing(rights_checklist={})).line("rights").value
    ai = made(listing(ai_text=AIDisclosure.AI_GENERATED)).line("ai")
    assert "Text: AI-generated" in ai.value and "Images: no AI tool" in ai.value and "not translated" in ai.value
    assert ai.value.endswith("Drawn by code.")  # only how the book was made, not the advice around it


def test_a_journal_has_no_free_isbn_and_no_expanded_distribution():
    sheet = made(kind="journal", bleed=True, paper="STANDARD_COLOR_WHITE")
    assert "journals" in sheet.line("low-content").value and sheet.line("low-content").kind == ks.YOURS
    assert sheet.line("isbn").value == "Publish without an ISBN" and sheet.line("isbn").kind == ks.CHOOSE
    assert sheet.line("expanded").value == "Leave unticked" and sheet.line("bleed").value == "Bleed (PDF only)"
    assert sheet.line("paper").value == "Standard color interior with white paper"
    own = made(listing(paperback_isbn="9780306406157"), kind="journal").line("isbn")
    assert own.kind == ks.COPY and own.value == "9780306406157"
    assert made().line("isbn").value == "Get a free KDP ISBN"


def test_small_cases_of_the_sheet():
    sheet = made(listing(subtitle=None, author="Prince", description="Plain words only.", paperback_price=None,
                         reading_age_min=0, reading_age_max=3))
    assert sheet.line("subtitle") is None and sheet.line("first") is None and sheet.line("last").value == "Prince"
    assert sheet.line("description-code") is None and sheet.line("description").rich == ""
    assert sheet.line("price") is None and sheet.line("age").value == "0 to 3"
    assert ks.sheets(None, None) == [] and ks.split_author("") == ("", "")
    assert ks.slug("Shift by Shift: A Nurse's Year!") == "shift-by-shift-a-nurse-s-year" and ks.slug("本") == "book"
    assert ks.plain_description("<h4>Inside</h4><p>One<br>two</p>") == "Inside\nOne\ntwo"


def test_a_written_book_gets_a_sheet_for_each_format_it_sells():
    data = ListingData(title="Pond Care", author="Ama Mensah", description="Words.", kindle_price=4.99,
                       paperback_price=12.99)
    snapshot = {"production_build": {"trim": "6x9", "paper": "BW_CREAM", "bleed": False, "pages": 120},
                "declaration": {"rights_basis": "OWN_ORIGINAL", "ai_text": "AI_ASSISTED", "ai_images": "NONE",
                                "ai_translation": "NONE"}}
    facts = ks.facts_from_written(data, snapshot)
    assert facts.rights_basis == RightsBasis.OWN_ORIGINAL and not facts.low_content
    kindle, paper = ks.sheets(data, facts)
    assert (kindle.book_format, paper.book_format) == (ks.KINDLE, ks.PAPERBACK)
    assert keys(kindle.pages[1]) == ["inside", "drm", "cover", "ai", "preview", "isbn"]
    assert keys(kindle.pages[2]) == ["select", "territories", "royalty", "price", "publish"]
    assert kindle.line("low-content") is None and kindle.line("inside").value == "pond-care-kindle.epub"
    assert kindle.line("price").value == "4.99" and paper.line("price").value == "12.99"
    assert "I hold the rights" in paper.line("rights").value and "you made it and AI only" in paper.line("ai").value
    assert paper.line("paper").value == "Black & white interior with cream paper"
    assert ks.file_keys(data) == [ks.EPUB, ks.KINDLE_COVER, ks.INSIDE, ks.COVER]
    only = data.model_copy(update={"sell_paperback": False})
    assert len(ks.sheets(only, facts)) == 1 and ks.file_keys(only) == [ks.EPUB, ks.KINDLE_COVER]


# --- every kind of book, from approval to submitted ---------------------------------------------------------------

@pytest.mark.parametrize("kind", uf.KINDS)
def test_every_kind_of_book_goes_from_approval_to_submitted(session_factory, root, kind):
    book_id, token = uf.approved(session_factory, root, kind)
    with session_scope(session_factory) as s:
        service = ku.service_for(s, book_id)
        assert service is (pub if kind == uf.WRITTEN else cp)
        files = ku.upload_files(s, book_id, root)
        sheets = ku.sheets(s, book_id)
        shown = {n.value for sheet in sheets for p in sheet.pages for n in p.lines if n.kind == ks.FILE}
        assert {f.name for f in files} == shown  # each file has a button, and the sheet calls it the same
        for file in files:
            assert file.data[:4] in (b"%PDF", b"PK\x03\x04", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1"), file.name
        pages = len(PdfReader(io.BytesIO(next(f.data for f in files if f.key == ks.INSIDE))).pages)
        assert f"It has {pages} pages." in sheets[-1].line("inside").hint
        journal = kind in ("journal", uf.DESIGNED)
        assert (sheets[-1].line("isbn").value == "Publish without an ISBN") is journal
        printed, bleed = ku.print_files(s, book_id, root)
        assert bleed is (kind == uf.DESIGNED)
        chosen = lp.choose_pages(printed.interior)
        pictures = lp.make(printed.interior, chosen, bleed=bleed)
    assert 1 <= len(chosen) <= 4 and chosen == sorted(set(chosen)) and 1 not in chosen
    for name, data in pictures.items():
        image = Image.open(io.BytesIO(data))
        assert (image.format, image.mode, image.size) == ("JPEG", "RGB", (1940, 600) if name == "wide" else (600, 600))
        assert len(data) < 2_000_000
    with session_scope(session_factory) as s, pytest.raises(service.ERROR, match="checklist"):
        ku.record_submitted(s, book_id, token, root)
    with session_scope(session_factory) as s:
        items = service.checklist_items(kf_listing(s, service, book_id)) if service is pub else service.checklist_items(
            kind=cs.get_book(s, book_id).kind)
        service.save_checklist(s, book_id, {k: True for k, _ in items}, token)
        assert ku.record_submitted(s, book_id, token, root) == S.SUBMITTED


def kf_listing(session, service, book_id):
    return service.approved_listing_data(session, service.current_approval(session, book_id))


def test_nothing_is_handed_out_without_an_approval_that_stands(session_factory, root):
    book_id = uf.ready(session_factory, root, "coloring")
    with session_scope(session_factory) as s:
        assert ku.sheets(s, book_id) == []
        for call in (ku.upload_files, ku.print_files):
            with pytest.raises(ku.KdpUploadError, match="no valid approval"):
                call(s, book_id, root)
        with pytest.raises(ku.KdpUploadError, match="does not exist"):
            ku.sheets(s, "nothing")


def test_a_file_changed_after_the_approval_is_refused(session_factory, root):
    book_id, _ = uf.approved(session_factory, root, "coloring")
    with session_scope(session_factory) as s:
        build = cs.last_build(cs.get_book(s, book_id))
    path = root / build["files"]["interior"]["rel_path"]
    path.write_bytes(path.read_bytes() + b"x")
    with session_scope(session_factory) as s, pytest.raises(ku.KdpUploadError, match="no valid approval"):
        ku.upload_files(s, book_id, root)


# --- the pictures -------------------------------------------------------------------------------------------------

def test_pictures_leave_out_front_matter_answers_and_the_same_form_twice(tmp_path):
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "book.pdf"
    canvas = Canvas(str(path), pagesize=(432, 648))
    for lines in (["Title"], ["Copyright 2026"], ["Plan of day 1"] * 9, ["Plan of day 2"] * 9, ["Maze"] * 14,
                  ["Puzzle 1", "Puzzle 2"], ["Answers"] * 9, ["Notes"], []):
        for i, line in enumerate(lines):
            canvas.drawString(60, 580 - 30 * i, line)
        canvas.showPage()
    canvas.save()
    assert lp.choose_pages(path) in ([3, 5], [4, 5])  # one plan page and the maze


def test_the_part_that_is_cut_off_after_printing_is_not_shown():
    page = Image.new("RGB", (490, 740), "white")  # 6.125 x 9.25 in at 80 dots an inch: 0.125 in is 10 dots
    assert lp._cut(page, 1, 6.125).size == (480, 720)
    page.putpixel((489, 20), (255, 0, 0))
    assert (255, 0, 0) in {p for _, p in lp._cut(page, 2, 6.125).getcolors(400_000)}  # outer edge is on the left
    assert (255, 0, 0) not in {p for _, p in lp._cut(page, 1, 6.125).getcolors(400_000)}


# --- on screen ----------------------------------------------------------------------------------------------------

def sheets_on_screen(at) -> dict[str, dict]:
    """{"details": {line key: line}, ...} as the copy component receives them."""
    out = {}
    for element in at.get("bidi_component"):
        data = json.loads(element.proto.json)
        out[data["id"].rsplit(":", 1)[-1]] = {n["key"]: n for n in data["lines"]}
    return out


def manager(token) -> AppTest:
    at = AppTest.from_string(MANAGER, default_timeout=120)
    at.session_state[TOKEN_KEY] = token
    at.run()
    assert not at.exception, at.exception
    return at


@pytest.mark.parametrize("kind", [uf.WRITTEN, uf.DESIGNED])
def test_publishing_manager_shows_files_details_and_pictures(env, kind):  # noqa: F811
    root = env.settings.resolved_data_dir
    book_id, token = uf.approved(env.session_factory, root, kind)
    at = manager(token)
    downloads = [d.label for d in at.get("download_button")]
    assert "Save: Inside pages (PDF)" in downloads and "Save: Paperback cover (PDF)" in downloads
    assert ("Save: Kindle eBook (EPUB)" in downloads) is (kind == uf.WRITTEN)
    shown = sheets_on_screen(at)
    assert set(shown) == {"details", "content", "pricing"}
    if kind == uf.WRITTEN:
        assert "drm" in shown["content"]  # the eBook comes first
        next(r for r in at.radio if r.label == "Which one are you entering?").set_value(ks.PAPERBACK).run()
        assert "trim" in sheets_on_screen(at)["content"]
    else:
        assert shown["details"]["title"] == {"key": "title", "label": "Book title", "value": "Shift by Shift",
                                             "hint": "", "rich": "", "kind": "copy"}
    next(b for b in at.button if b.label == "Make the pictures").click().run()
    assert not at.exception and "Save the wide picture" in [d.label for d in at.get("download_button")]
    labels = [b.label for b in at.button]
    assert "I am starting the upload on KDP" not in labels and "Withdraw my approval" in labels
    for box in at.checkbox:
        if box.key and "_ck_" in box.key:
            box.check()
    submit(at, "I submitted it on KDP")
    assert "Recorded as submitted." in texts(at)
    assert "Pictures for the book's Amazon page" in [h.value for h in at.subheader]
    assert "Save the wide picture" in [d.label for d in at.get("download_button")]


def test_nothing_to_copy_before_approval_or_signed_out(env):  # noqa: F811
    root = env.settings.resolved_data_dir
    uf.ready(env.session_factory, root, "coloring")
    token = kf.owner_token(env.session_factory)
    at = manager(token)
    assert not at.get("bidi_component") and "Put it on KDP" not in [h.value for h in at.subheader]


def test_the_copy_component_puts_values_in_as_text():
    from kdp_autopilot.ui import copy_sheet

    assert "innerHTML" not in copy_sheet.JS and "insertAdjacentHTML" not in copy_sheet.JS
    assert "localStorage" in copy_sheet.JS and "line.value" not in copy_sheet.JS.split("const write")[1].split(";")[0]


def test_paper_names_cover_every_paper():
    assert set(ks.INK_AND_PAPER) == {p.value for p in PaperType}
