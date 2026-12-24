"""v0.21: Why books (full-color question-and-answer pages with the owner's pictures) and the warning that a
written book can't be a coloring or tracing book. Synthetic text and pictures only, no network."""

from __future__ import annotations

import io
import json
import random

import pytest
import streamlit as st
from PIL import Image, ImageDraw
from streamlit.testing.v1 import AppTest

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import AIDisclosure, CheckStatus, PaperType
from kdp_autopilot.factory.parsing import ParseError
from kdp_autopilot.listing.coloring import WHY_RIGHTS_CHECKLIST, ai_items, rights_items, validate_coloring_listing
from kdp_autopilot.makers import why_book as wb
from kdp_autopilot.makers.kinds import KINDS, WHY
from kdp_autopilot.production.fonts import get_family
from kdp_autopilot.production.kdp_specs import spec_from_json
from kdp_autopilot.quality import picture_books
from kdp_autopilot.quality.checks import check_picture_pages
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import home
from kdp_autopilot.services import library as lib
from kdp_autopilot.services import why_books as wbs
from kdp_autopilot.services.bootstrap import bootstrap
from tests.book_data import COMPETITOR_AUTHOR, seed_scored_niche
from tests.test_quality_checks import data as quality_data

TOPICS = ["Animals", "Space", "Weather", "Human body"]


def plan(n: int = 6, *, start: int = 0, title: str = "Curious Kids Ask Why", **page_changes) -> dict:
    pages = [{"topic": TOPICS[i % 4], "question": f"Why does the synthetic thing number {i} happen",
              "answer": "Because of a simple reason that children can understand and enjoy. " * 4,
              "quick_fact": "A short and surprising true fact.", "myth": "A common wrong idea.",
              "truth": "What is really true instead.", "picture": f"A friendly scene number {i}.",
              "facts_to_check": [f"Fact {i} to check."], **page_changes} for i in range(start, start + n)]
    return {"title": title, "subtitle": "Big questions about animals and space, for ages 8-12",
            "back_text": "Find out on every page.", "picture_style": "bright cartoon with bold outlines",
            "pages": pages}


def answer(data: dict) -> str:
    return "Here is the plan you asked for:\n```json\n" + json.dumps(data) + "\n```\nI hope this helps!"


def picture(seed: int = 1, size=(1536, 1024), fmt: str = "PNG") -> bytes:
    rng = random.Random(seed)
    img = Image.new("RGB", size, (rng.randrange(60, 200), rng.randrange(60, 200), 230))
    draw = ImageDraw.Draw(img)
    for _ in range(6):
        x, y = rng.randrange(0, size[0] - 100), rng.randrange(0, size[1] - 100)
        draw.ellipse([x, y, x + 100, y + 100], fill=(rng.randrange(256), rng.randrange(256), rng.randrange(256)))
    out = io.BytesIO()
    img.save(out, fmt)
    return out.getvalue()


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


def make_book(env, n: int = 6, **kwargs) -> str:
    with session_scope(env.session_factory) as s:
        return wbs.create_from_plan(s, answer(plan(n)), author="Test Author", subject="animals and space",
                                    **kwargs).id


def finish_pages(env, book_id: str) -> None:
    root = env.settings.resolved_data_dir
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id, WHY)
        for i in range(len(wbs.pages(book))):
            wbs.set_picture(s, book, i, f"p{i}.png", picture(i), root)
            wbs.set_checked(s, book, i, True)


# --- the plan -----------------------------------------------------------------------------------------------

def test_a_pasted_answer_is_read_with_its_remarks_and_fences():
    parsed = wb.parse_plan(answer(plan(3)))
    assert parsed.title == "Curious Kids Ask Why" and len(parsed.pages) == 3
    pages = wb.plan_pages(parsed)
    assert pages[0].question.endswith("?") and pages[0].topic == "Animals" and pages[0].facts == ("Fact 0 to check.",)
    assert wb.parse_plan(json.dumps(plan(2)["pages"]), need_title=False).pages  # just a list of pages
    with pytest.raises(ParseError, match="no title"):
        wb.parse_plan(json.dumps({"pages": plan(1)["pages"]}))
    with pytest.raises(ParseError, match="format"):
        wb.parse_plan(json.dumps({"title": "T", "pages": [{"question": "Why?"}]}))


def test_the_prompts_ask_for_what_the_pages_need():
    request = wb.plan_request("oceans", wb.get_ages("young"), 12, avoid_titles=["A Best Seller About Oceans"])
    for words in ("12", "oceans", "ages 4-7", "facts_to_check", "picture_style", "A Best Seller About Oceans",
                  "no words, letters or numbers"):
        assert words in request.prompt, words
    page = wb.plan_pages(wb.parse_plan(answer(plan(1))))[0]
    prompt = wb.picture_prompt(page, "soft watercolor", wb.get_ages("older"))
    assert "soft watercolor" in prompt and "friendly scene number 0" in prompt and "3:2" in prompt
    assert "Do not put any words, letters, numbers" in prompt and page.answer not in prompt
    more = wb.more_request("My Book", "space", wb.get_ages("older"), 5, ["Why is the sky blue?"])
    assert "Why is the sky blue?" in more.prompt and "5 more" in more.prompt


def test_sentences_with_numbers_or_superlatives_are_picked_out_to_check():
    page = wb.WhyPage("Animals", "Why are whales big?", "Blue whales are the biggest animals ever. They swim.",
                      "A blue whale's heart weighs 180 kilograms.", "", "", "")
    found = wb.sentences_to_check(page)
    assert "Blue whales are the biggest animals ever." in found and "They swim." not in found
    assert any("180" in s for s in found)


# --- the page layout ------------------------------------------------------------------------------------------

def _page(**changes) -> wb.WhyPage:
    base = dict(topic="Animals", question="Why are flamingos pink?", answer="Flamingos get their color from food. " * 6,
                fact="A group of flamingos is called a flamboyance.", myth="Flamingos are born pink.",
                truth="Chicks are grey and turn pink from their food.", picture_idea="A flamingo",
                picture=wb.Picture("x.jpg", "0" * 64, 1536, 1024))
    base.update(changes)
    return wb.WhyPage(**base)


def test_a_page_fits_and_knows_how_sharp_its_picture_prints():
    family = get_family("vera")
    w, h = 7.375 * 72, 10 * 72
    layout = wb.layout_page(_page(), w, h, ages=wb.get_ages("older"), color="#e63946", family=family)
    assert layout.overflow == []
    assert layout.picture_dpi == pytest.approx(256, abs=1) and layout.picture_cut == 0
    square = wb.layout_page(_page(picture=wb.Picture("x.jpg", "0" * 64, 1024, 1024)), w, h,
                            ages=wb.get_ages("older"), color="#e63946", family=family)
    assert square.picture_cut == pytest.approx(1 / 3, abs=0.01)
    long = wb.layout_page(_page(answer="Many words go on and on here. " * 60), w, h, ages=wb.get_ages("older"),
                          color="#e63946", family=family)
    assert long.overflow == ["the answer is too long for its box"]
    words = [op.text for op in layout.ops if isinstance(op, wb.Words)]
    assert "The answer" in words and "Quick fact" in words and "Myth:" in words and "Truth:" in words
    assert any(isinstance(op, wb.Frame) for op in layout.ops)


def test_the_preview_shows_the_band_in_its_color():
    family = get_family("vera")
    w, h = 7.375 * 72, 10 * 72
    layout = wb.layout_page(_page(picture=None), w, h, ages=wb.get_ages("young"), color="#2a9d8f", family=family)
    image = wb.render_png(layout.ops, w, h, family, None, width_px=300)
    assert image.width == 300
    assert image.getpixel((150, 12)) == pytest.approx(wb._rgb("#2a9d8f"), abs=6)
    assert wb.text_on("#1d3557") == "#ffffff" and wb.text_on("#fff3b0") == "#1d1d1f"


def test_the_book_reaches_the_papers_minimum_with_your_turn_pages():
    spec = spec_from_json(None)
    trim = spec.trim("8.5x11")
    assert wb.page_count_for(spec, trim, 40, PaperType.STANDARD_COLOR_WHITE)[0] == 72
    total, contents, padding = wb.page_count_for(spec, trim, 40, PaperType.PREMIUM_COLOR_WHITE)
    assert total == 2 + contents + 40 + padding and total % 2 == 0 and padding <= 1


# --- the service ------------------------------------------------------------------------------------------------

def test_a_book_is_made_from_the_plan_and_shared_lists_see_its_pages(env):
    book_id = make_book(env, 6)
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id, WHY)
        assert book.kind == WHY and book.paper == PaperType.STANDARD_COLOR_WHITE and book.level == "older"
        assert [p.style for p in cs.pages_of(book)] == ["question"] * 6
        assert [p.theme for p in cs.pages_of(book)][:2] == ["Animals", "Space"]
        assert wbs.options(book)["picture_style"] == "bright cartoon with bold outlines"
        assert cs.page_count_preview(s, book) == (72, 72 - 2 - 1 - 6)
        assert wbs.fact_summary(book) == (0, 6) and wbs.picture_summary(book) == (0, 6)
        with pytest.raises(cs.ColoringError):
            cs.set_design_count(s, book, 10)  # a Why book's pages are written, not drawn
        with pytest.raises(cs.ColoringError):
            cs.redraw_page(s, book, 0)
    with session_scope(env.session_factory) as s, pytest.raises(cs.ColoringError, match="Why book page"):
        cs.create_book(s, kind=WHY, title="T", author="A")


def test_unsafe_answers_are_refused_and_nothing_is_stored(env):
    with session_scope(env.session_factory) as s:
        with pytest.raises(wbs.WhyError, match="placeholder"):
            wbs.create_from_plan(s, answer(plan(2, answer="Write about [insert animal here] in this space.")),
                                 author="Test Author")
        with pytest.raises(cs.ColoringError, match="color paper"):
            wbs.create_from_plan(s, answer(plan(2)), author="Test Author", paper=PaperType.BW_WHITE)
    seed_scored_niche(env.session_factory)
    with session_scope(env.session_factory) as s, pytest.raises(wbs.WhyError, match="refused"):
        wbs.create_from_plan(s, answer(plan(2, quick_fact=f"{COMPETITOR_AUTHOR} says so.")), author="Test Author")
    with session_scope(env.session_factory) as s:
        assert cs.list_books(s, WHY) == []


def test_more_questions_skip_the_ones_already_in_the_book(env):
    book_id = make_book(env, 4)
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id, WHY)
        added, skipped = wbs.add_from_plan(s, book, json.dumps({"pages": plan(4, start=2)["pages"]}))
        assert (added, skipped) == (2, 2) and len(wbs.pages(book)) == 6


def test_changing_the_words_asks_for_the_facts_to_be_checked_again(env):
    book_id = make_book(env, 3)
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id, WHY)
        wbs.set_checked(s, book, 0, True)
        page = wbs.pages(book)[0]
        same = dict(topic=page.topic, question=page.question, answer=page.answer, fact=page.fact, myth=page.myth,
                    truth=page.truth, facts=list(page.facts))
        assert wbs.update_page(s, book, 0, picture_idea="A new picture idea", **same).checked  # words unchanged
        changed = wbs.update_page(s, book, 0, picture_idea="A new picture idea",
                                  **{**same, "answer": "A different answer that is still long enough."})
        assert not changed.checked
        with pytest.raises(wbs.WhyError, match="already asks"):
            wbs.update_page(s, book, 1, picture_idea="", **{**same, "answer": "x" * 20})
        with pytest.raises(wbs.WhyError, match="still has"):
            wbs.update_page(s, book, 1, picture_idea="", **{**same, "question": "Why do we use TODO?",
                                                                 "answer": "TODO write this answer later."})


def test_pictures_are_checked_kept_by_their_hash_and_tidied_away(env):
    root = env.settings.resolved_data_dir
    book_id = make_book(env, 3)
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id, WHY)
        with pytest.raises(wbs.WhyError, match="png"):
            wbs.set_picture(s, book, 0, "notes.txt", b"hello", root)
        with pytest.raises(wbs.WhyError):
            wbs.set_picture(s, book, 0, "broken.png", b"\x89PNG not really", root)
        first = wbs.set_picture(s, book, 0, "a.png", picture(1), root)
        folder = wbs.pictures_dir(root, book_id)
        assert (folder / first.name).is_file() and first.name == f"{first.sha256}.jpg"
        assert (first.width, first.height) == (1536, 1024)
        second = wbs.set_picture(s, book, 0, "b.jpg", picture(2, fmt="JPEG"), root)
        assert not (folder / first.name).exists() and (folder / second.name).is_file()  # the old one was unused
        assert wbs.picture_data(root, book, second) is not None
        (folder / second.name).write_bytes(b"changed")
        assert wbs.picture_data(root, book, second) is None  # a changed file is never used
        assert wbs.page_problems(spec_from_json(None), book, 0, root)[0].startswith("Its picture is missing")
        wbs.set_picture(s, book, 1, "c.png", picture(3), root)
        wbs.remove_page(s, book, 1, root)
        assert len(list(folder.iterdir())) == 1


def test_the_files_are_made_only_when_every_page_is_ready(env):
    root = env.settings.resolved_data_dir
    book_id = make_book(env, 4, paper=PaperType.PREMIUM_COLOR_WHITE)
    with session_scope(env.session_factory) as s:
        summary = cs.build_files(s, cs.get_book(s, book_id, WHY), root)
    failed = {c.name for c in summary.checks if c.status == CheckStatus.FAIL}
    assert {"Every question has its picture", "Facts checked"} <= failed and not summary.passed
    finish_pages(env, book_id)
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id, WHY)
        summary = cs.build_files(s, book, root)
        names = {c.name: c.status for c in summary.checks}
        assert summary.passed, [(c.name, c.detail) for c in summary.checks if c.status == CheckStatus.FAIL]
        assert names["Every page printed"] == CheckStatus.PASS and names["Pictures print sharp"] == CheckStatus.PASS
        assert names["All text fits"] == CheckStatus.PASS and names["Facts checked"] == CheckStatus.PASS
        assert summary.page_count == 24  # premium color allows 24 pages
        for kind in cs.FILE_KINDS:
            assert cs.read_file(root, book, kind)[1]
        assert wbs.pictures_for(root, book)[1] == []  # making the files leaves the pictures alone


def test_soft_pictures_and_padding_are_flagged(env):
    root = env.settings.resolved_data_dir
    book_id = make_book(env, 2)
    finish_pages(env, book_id)
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id, WHY)
        wbs.set_picture(s, book, 0, "small.png", picture(5, size=(900, 600)), root)
        wbs.set_picture(s, book, 1, "tiny.png", picture(6, size=(600, 400)), root)
        checks = {c.name: c for c in cs.build_files(s, book, root).checks}
    assert checks["Pictures print sharp"].status == CheckStatus.FAIL  # 600 px over 6 inches
    assert "question(s) 2 " in checks["Pictures print sharp"].detail
    assert checks["Pages of questions"].status == CheckStatus.WARNING
    assert "premium color" in checks["Pages of questions"].detail


def test_deleting_the_book_deletes_its_pictures(env):
    root = env.settings.resolved_data_dir
    book_id = make_book(env, 2)
    finish_pages(env, book_id)
    folder = wbs.pictures_dir(root, book_id)
    assert folder.is_dir()
    with session_scope(env.session_factory) as s:
        cs.delete_book(s, cs.get_book(s, book_id, WHY), root)
    assert not folder.exists()


# --- listing, publishing, Home and My books -------------------------------------------------------------------

def built_book(env, n: int = 4) -> str:
    book_id = make_book(env, n, paper=PaperType.PREMIUM_COLOR_WHITE)
    finish_pages(env, book_id)
    with session_scope(env.session_factory) as s:
        assert cs.build_files(s, cs.get_book(s, book_id, WHY), env.settings.resolved_data_dir).passed
    return book_id


def test_the_listing_draft_fits_a_why_book(env):
    root = env.settings.resolved_data_dir
    book_id = built_book(env)
    with session_scope(env.session_factory) as s:
        draft = cp.draft_for(s, book_id, root)
        facts = cp.facts_for(s, cs.get_book(s, book_id, WHY), root)
    data = draft.listing
    assert "4 questions" in data.description and "Ages 8-12" not in data.description
    assert (data.reading_age_min, data.reading_age_max) == (8, 12)
    assert data.ai_text == AIDisclosure.AI_GENERATED and data.ai_images == AIDisclosure.AI_GENERATED
    assert data.keywords and data.categories and data.paperback_price >= 12.99
    assert facts.topics[:2] == ("Animals", "Space")
    ready = data.model_copy(update={"rights_checklist": {k: True for k, _ in WHY_RIGHTS_CHECKLIST},
                                    "ai_checklist": {k: True for k, _ in ai_items(data.ai_text, data.ai_images)},
                                    "description_confirmed": True})
    from kdp_autopilot.services import listing as lst

    with session_scope(env.session_factory) as s:
        rules = lst.load_rules(s)
    checks = {c.key: c for c in validate_coloring_listing(ready, facts, rules)}
    assert checks["description_accuracy"].status == CheckStatus.PASS
    wrong = ready.model_copy(update={"description": "<p>50 questions in black and white.</p>"})
    accuracy = {c.key: c for c in validate_coloring_listing(wrong, facts, rules)}["description_accuracy"]
    assert accuracy.status == CheckStatus.FAIL and any("50 questions" in e for e in accuracy.evidence)
    assert "facts_checked" in dict(rights_items(WHY))


def test_a_why_book_is_approved_like_the_other_made_books(env):
    root = env.settings.resolved_data_dir
    book_id = built_book(env)
    with session_scope(env.session_factory) as s:
        data = cp.draft_for(s, book_id, root).listing
        data = data.model_copy(update={"rights_checklist": {k: True for k, _ in WHY_RIGHTS_CHECKLIST},
                                       "ai_checklist": {k: True for k, _ in ai_items(data.ai_text, data.ai_images)},
                                       "description_confirmed": True})
        cp.save_listing(s, root, book_id, data)
    with session_scope(env.session_factory) as s:
        snap = cp.current_items(s, book_id, root)
        assert snap.problems == []
        steps = " ".join(cp.guided_steps(data, {"book_kind": "why_book", "paperback": {"paper": "PREMIUM_COLOR_WHITE"}}))
        assert "A Why book" in steps and "premium color interior" in steps
        card = home.made_book_card(s, cs.get_book(s, book_id, WHY))
        assert card.detail == "Why book · 4 questions" and card.page_key == "publishing-manager"
        name, zipped = lib.package(s, root, WHY, book_id)
        assert name.endswith(".zip") and len(zipped) > 1000


def test_every_made_kind_has_its_words():
    for kind in KINDS:
        assert rights_items(kind) and cp.BOOK_KINDS[kind] and cp.LOW_CONTENT_TICKS[kind]
        assert home._MADE_WORDS[kind]


# --- a written book can't be a coloring or tracing book ---------------------------------------------------------

@pytest.mark.parametrize("title,key", [
    ("Calm Mandalas Coloring Book for Adults", "coloring"), ("Color by Number for Kids", "coloring"),
    ("Letter Tracing Workbook for Preschool", "tracing"), ("Dot to Dot Animals", "tracing"),
    ("Wiggle Lines: Pencil Control Practice", "tracing"), ("100 Whys for Kids", "why"),
    ("Questions and Answers About Space", "why"), ("My First Picture Book of Farm Animals", "picture"),
    ("Hair Coloring at Home", None), ("Tracing Your Family History", None), ("Contact Tracing Explained", None),
    ("Garden Ponds for Beginners", None),
])
def test_picture_books_are_spotted_from_the_title(title, key):
    found = picture_books.find(title)
    assert (found.key if found else None) == key
    assert bool(picture_books.blocking(title)) == (key in ("coloring", "tracing"))


def test_quality_control_stops_a_written_coloring_or_tracing_book():
    failed = check_picture_pages(quality_data(title="Letter Tracing Workbook", subtitle="Trace and write"))
    assert failed.status == CheckStatus.FAIL and "trace" in failed.detail
    coloring = check_picture_pages(quality_data(title="Dinosaur Coloring Book"))
    assert coloring.status == CheckStatus.FAIL and "Coloring book page" in coloring.detail
    assert check_picture_pages(quality_data()).status == CheckStatus.PASS


CREATE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import create_book_page
create_book_page.render_create_book(bootstrap())
"""


def test_create_a_book_warns_before_a_coloring_book_is_written(env):
    at = AppTest.from_string(CREATE, default_timeout=60).run()
    assert not at.exception
    at.text_input(key="cb_topic").set_value("dinosaur coloring book for kids").run()
    warnings = [w.value for w in at.warning]
    assert any("nothing to color" in w for w in warnings)
    assert any("Open the Coloring book page" in m.value for m in at.markdown)
    at.text_input(key="cb_topic").set_value("big questions and answers for kids").run()
    assert any("Why book page" in i.value for i in at.info)


# --- the page -------------------------------------------------------------------------------------------------

PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import why_book_page
why_book_page.render_why_book(bootstrap())
"""


def _run(at: AppTest) -> AppTest:
    at.run()
    assert not at.exception, at.exception
    return at


def _click(at: AppTest, key: str) -> AppTest:
    at.button(key=key).click().run()
    assert not at.exception, at.exception
    return at


def test_the_page_makes_a_book_from_a_pasted_plan_and_checks_facts(env):
    at = _run(AppTest.from_string(PAGE, default_timeout=120))
    assert any("facts_to_check" in c.value for c in at.code)  # the prompt to copy
    at.text_area(key="wb_answer").set_value(answer(plan(3)))
    _click(at, "wb_create")
    assert any("Type the author name" in e.value for e in at.error)
    at.text_input(key="wb_author").set_value("Test Author")
    _click(at, "wb_create")
    assert any("Your Why book has 3 questions" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        book_id = cs.list_books(s, WHY)[0].id
    assert any("Do not put any words" in c.value for c in at.code)  # the first page's picture prompt
    assert [u for u in at.get("file_uploader")]  # where its picture goes
    box = next(c for c in at.checkbox if c.label.startswith("I checked the facts on this page"))
    box.check().run()
    assert not at.exception, at.exception
    with session_scope(env.session_factory) as s:
        assert wbs.fact_summary(cs.get_book(s, book_id, WHY)) == (1, 3)
    _click(at, f"wb_build_{book_id}")
    assert any("some checks failed" in s.value for s in at.success)
    assert any("Every question has its picture" in m.value for m in at.markdown)


LISTING = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import kdp_pages
kdp_pages.render_listing_builder(bootstrap())
"""
MANAGER = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import kdp_pages
kdp_pages.render_publishing_manager(bootstrap())
"""


def test_the_listing_builder_and_publishing_manager_open_a_why_book(env):
    book_id = built_book(env)
    at = _run(AppTest.from_string(LISTING, default_timeout=120))
    assert next(r for r in at.radio if r.label == "Which book?").value == WHY  # the only book, so it is chosen
    text = " ".join(m.value for m in at.markdown)
    assert "4 questions" in text and "premium color" in text.lower()
    assert next(s for s in at.selectbox if s.label == "Why book").value == book_id
    at = _run(AppTest.from_string(MANAGER, default_timeout=120))
    assert any("Save the book's listing" in m.value for m in at.markdown)
