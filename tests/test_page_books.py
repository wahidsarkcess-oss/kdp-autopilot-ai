"""v0.22: the page books beside Why books (life lessons, fun facts, Would you rather), their optional pictures and
black-and-white pages, and the warning for titles that may be trademarks. Synthetic text and pictures only, no
network."""

from __future__ import annotations

import io
import json
import random

import pytest
import streamlit as st
from PIL import Image, ImageDraw
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from kdp_autopilot.coloring.book import margins_for
from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import AIDisclosure, CheckStatus, PaperType, PublicationStatus
from kdp_autopilot.factory.parsing import ParseError
from kdp_autopilot.listing.coloring import ai_items, rights_items, validate_coloring_listing
from kdp_autopilot.makers import why_book as wb
from kdp_autopilot.makers.kinds import FACTS, KINDS, LESSONS, PAGE_KINDS, WHY, WYR, get_kind
from kdp_autopilot.production.fonts import get_family
from kdp_autopilot.production.kdp_specs import spec_from_json
from kdp_autopilot.quality import picture_books
from kdp_autopilot.quality.reference_lists import CHECK_FIRST_PHRASES, check_first, check_first_note
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import home, sales
from kdp_autopilot.services import library as lib
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import why_books as wbs
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import open_items
from kdp_autopilot.ui.pages import SELECT_KEYS

NEW = (LESSONS, FACTS, WYR)
TOPICS = ("School", "Home", "Friends")
STORY = "Sam packed a bag and forgot the one thing that mattered. Everybody laughed, Sam too. " * 3


def page_data(kind: str, i: int) -> dict:
    base = {"topic": TOPICS[i % 3], "picture": f"A friendly scene number {i}."}
    return base | {
        LESSONS: {"rule": f"The synthetic thing number {i} always breaks on a Monday.", "story": STORY,
                  "why_it_happens": "You notice it more when you are in a hurry.",
                  "fix_it": "Take a breath and pack the night before.", "try_this": "Pack one bag tonight.",
                  "facts_to_check": []},
        FACTS: {"headline": f"Synthetic animal number {i} sleeps standing up.",
                "more": "It locks its knees so it can rest and still get away quickly. " * 4,
                "did_you_know": "It also naps in the sun.", "facts_to_check": [f"Fact {i} to check."]},
        WYR: {"choice_a": f"eat synthetic soup number {i}", "choice_b": f"wear a hat made of jelly number {i}",
              "why": "Which one is sillier?"},
        WHY: {"question": f"Why does the synthetic thing number {i} happen", "answer": "Because of a reason. " * 10,
              "quick_fact": "A short fact.", "myth": "A wrong idea.", "truth": "The right idea.",
              "facts_to_check": [f"Fact {i} to check."]},
    }[kind]


def plan(kind: str, n: int = 4, *, start: int = 0, title: str = "A Quiet Test Title", **changes) -> dict:
    return {"title": title, "subtitle": "One idea on every page, for ages 8-12", "back_text": "Look inside.",
            "picture_style": "bright cartoon", "pages": [page_data(kind, i) | changes for i in range(start, start + n)]}


def picture(seed: int = 1, size=(1536, 1024)) -> bytes:
    rng = random.Random(seed)
    img = Image.new("RGB", size, (rng.randrange(60, 200), rng.randrange(60, 200), 230))
    ImageDraw.Draw(img).ellipse([200, 200, 500, 500], fill=(240, 60, 60))
    out = io.BytesIO()
    img.save(out, "PNG")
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


def make_book(env, kind: str, n: int = 4, *, title: str = "A Quiet Test Title", **kwargs) -> str:
    kwargs.setdefault("paper", PaperType.PREMIUM_COLOR_WHITE)
    with session_scope(env.session_factory) as s:
        return wbs.create_from_plan(s, json.dumps(plan(kind, n, title=title)), author="Test Author",
                                    subject="everyday life", fmt=kind, **kwargs).id


def finish(env, book_id: str, *, pictures: bool | None = None) -> None:
    root = env.settings.resolved_data_dir
    with session_scope(env.session_factory) as s:
        book = wbs.get(s, book_id)
        want = wbs.fmt_of(book).picture_required if pictures is None else pictures
        for i in range(len(wbs.pages(book))):
            wbs.set_checked(s, book, i, True)
            if want:
                wbs.set_picture(s, book, i, "p.png", picture(i), root)


def build(env, book_id: str):
    with session_scope(env.session_factory) as s:
        return cs.build_files(s, wbs.get(s, book_id), env.settings.resolved_data_dir)


def interior(env, book_id: str) -> PdfReader:
    with session_scope(env.session_factory) as s:
        _, data, _ = cs.read_file(env.settings.resolved_data_dir, wbs.get(s, book_id), "interior")
    return PdfReader(io.BytesIO(data))


def ready_listing(env, book_id: str):
    root = env.settings.resolved_data_dir
    with session_scope(env.session_factory) as s:
        data = cp.draft_for(s, book_id, root).listing
        kind = wbs.get(s, book_id).kind
    return data.model_copy(update={"rights_checklist": {k: True for k, _ in rights_items(kind)},
                                   "ai_checklist": {k: True for k, _ in ai_items(data.ai_text, data.ai_images)},
                                   "description_confirmed": True})


def listing_checks(env, book_id: str, data) -> dict:
    with session_scope(env.session_factory) as s:
        facts = cp.facts_for(s, wbs.get(s, book_id), env.settings.resolved_data_dir)
        return {c.key: c for c in validate_coloring_listing(data, facts, lst.load_rules(s))}


# --- plans ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", PAGE_KINDS)
def test_the_prompt_asks_for_exactly_what_the_answer_is_read_for(kind):
    fmt = wb.get_format(kind)
    for request in (wb.plan_request("rainy days", wb.get_ages("teens"), 7, avoid_titles=["A Best Seller"], fmt=kind),
                    wb.more_request("My Book", "rainy days", wb.get_ages("teens"), 7, ["One already there"],
                                    fmt=kind)):
        shape = request.prompt[request.prompt.rindex('"pages"'):]
        for slot in fmt.slots:
            assert f"- {slot.plan_key}: " in request.prompt and f'"{slot.plan_key}": "..."' in shape
        assert ("facts_to_check" in request.prompt) == fmt.facts
        assert "7" in request.prompt and "rainy days" in request.prompt and "{" not in fmt.intro.format(readers="x")
        assert "{lo}" not in request.prompt and "{readers}" not in request.prompt
    parsed = wb.parse_plan(json.dumps(plan(kind, 2)), fmt=kind)
    assert len(parsed.pages) == 2 and all(getattr(parsed.pages[0], s.field) for s in fmt.slots)


def test_an_answer_with_other_names_for_the_parts_is_still_read():
    raw = {"title": "T", "pages": [{"topic": "School", "law": "Bread lands jam side down.", "what_happened": STORY,
                                    "why": "It turns once.", "cheat_code": "Make a new one.",
                                    "activity": "Carry a plate."}]}
    page = wb.parse_plan(json.dumps(raw), fmt=LESSONS).pages[0]
    assert (page.question, page.fact, page.myth, page.truth) == (
        "Bread lands jam side down.", "It turns once.", "Make a new one.", "Carry a plate.")
    raw = {"title": "T", "pages": [{"option_a": "Would you rather eat a sock?", "option_b": "or lick a lamp post?"}]}
    page = wb.parse_plan(json.dumps(raw), fmt=WYR).pages[0]
    assert (page.question, page.answer) == ("eat a sock", "lick a lamp post")
    assert wb.get_format(WYR).title_of(page) == "Eat a sock or lick a lamp post?"


@pytest.mark.parametrize("kind,missing", [(LESSONS, "story"), (LESSONS, "fix_it"), (FACTS, "more"),
                                          (WYR, "choice_b")])
def test_a_page_without_a_needed_part_is_refused_with_its_number(kind, missing):
    data = plan(kind, 3)
    data["pages"][1].pop(missing)
    with pytest.raises(ParseError, match=f"page 2: .*{missing} is missing"):
        wb.parse_plan(json.dumps(data), fmt=kind)


def test_life_lessons_ask_for_kind_advice_and_no_borrowed_name():
    prompt = wb.plan_request("", wb.get_ages("teens"), 10, fmt=LESSONS).prompt
    assert "do not use the name \"Murphy's Law\"" in prompt and "trusted adult" in prompt
    assert "do not copy laws or stories" in prompt


# --- the page layouts -------------------------------------------------------------------------------------------

PLAIN = ("the a to and it was he she in on of his her that for you when with dog cat mom one day ran home some very "
         "big little water friend school because nothing morning teacher lunch fell wanted looked under").split()


def _full_page(kind: str, ages: str, rng: random.Random, with_picture: bool) -> wb.WhyPage:
    values = dict(topic="Animals", question="", answer="", fact="", myth="", truth="", picture_idea="")
    for slot in wb.get_format(kind).slots:
        most, text = slot.limits[ages][1], ""
        while (len(text) < most) if slot.unit == "chars" else (len(text.split()) < most):
            text = f"{text} {rng.choice(PLAIN)}".strip()
        values[slot.field] = text[:most] if slot.unit == "chars" else text
    return wb.WhyPage(**values, picture=wb.Picture("x.jpg", "0" * 64, 1536, 1024) if with_picture else None)


def _live(trim_key: str) -> tuple[float, float]:
    spec = spec_from_json(None)
    trim, m = spec.trim(trim_key), margins_for(spec, 200)
    return (trim.width_in - m.inside - m.outside) * 72, (trim.height_in - m.top - m.bottom) * 72


@pytest.mark.parametrize("kind", NEW)
@pytest.mark.parametrize("ages", list(wb.AGES))
def test_the_longest_text_the_prompt_allows_fits_on_every_page_size(kind, ages):
    family, rng = get_family("vera"), random.Random(5)
    for trim_key in get_kind(kind).trims:
        w, h = _live(trim_key)
        for with_picture in (False, True):
            if with_picture and kind == LESSONS and trim_key == "6x9":
                continue  # the smallest page with every text at its limit and a picture: the app asks for a cut
            for _ in range(6):
                layout = wb.layout_page(_full_page(kind, ages, rng, with_picture), w, h, ages=wb.get_ages(ages),
                                        color="#2a9d8f", family=family, page_no=9, fmt=kind)
                assert layout.overflow == [], (kind, ages, trim_key, with_picture)
                x0, y0, x1, y1 = wb._ops_bounds(layout.ops)
                assert x0 >= -0.5 and y0 >= -0.5 and x1 <= w + 0.5 and y1 <= h + 0.5


def test_a_lesson_page_shows_every_part_and_teens_get_a_cheat_code():
    page = wb.parse_plan(json.dumps(plan(LESSONS, 1)), fmt=LESSONS).pages[0]
    w, h = _live("8.5x11")

    def words(ages: str, p: wb.WhyPage = page) -> list[str]:
        layout = wb.layout_page(p, w, h, ages=wb.get_ages(ages), color="#2a9d8f", family=get_family("vera"),
                                fmt=LESSONS)
        assert not any(isinstance(op, wb.Frame) for op in layout.ops)  # no picture, so no empty frame
        return [op.text for op in layout.ops if isinstance(op, wb.Words)]

    young = words("young")
    assert {"What happened", "Why it happens", "Fix it", "Try this"} <= set(young) and "Cheat code" not in young
    assert "Cheat code" in words("teens") and "Fix it" not in words("teens")
    from dataclasses import replace

    bare = words("young", replace(page, fact="", truth=""))
    assert "Why it happens" not in bare and "Try this" not in bare and "Fix it" in bare


def test_a_would_you_rather_page_has_both_choices_or_and_lines():
    page = wb.parse_plan(json.dumps(plan(WYR, 1)), fmt=WYR).pages[0]
    w, h = _live("8x10")
    layout = wb.layout_page(page, w, h, ages=wb.get_ages("older"), color="#2a9d8f", family=get_family("vera"),
                            fmt=WYR)
    text = " ".join(op.text for op in layout.ops if isinstance(op, wb.Words))
    assert "Would you rather..." in text and "OR" in text and "Which one is sillier?" in text
    assert "Eat synthetic soup number 0" in text and "made of jelly number 0?" in text
    assert sum(1 for op in layout.ops if isinstance(op, wb.Box) and op.h < 2) == 3  # lines to write on


def test_a_why_page_that_fits_keeps_its_layout_and_a_long_one_gets_room():
    family, ages = get_family("vera"), wb.get_ages("older")
    w, h = _live("8x10")
    spec = wb.get_format(WHY)
    short = wb.parse_plan(json.dumps(plan(WHY, 1))).pages[0]
    full = _full_page(WHY, "older", random.Random(2), True)
    fixed = [wb._classic_layout(p, w, h, ages, "#2a9d8f", family, 7, spec, flexible=False) for p in (short, full)]
    now = [wb.layout_page(p, w, h, ages=ages, color="#2a9d8f", family=family, page_no=7) for p in (short, full)]
    assert fixed[0].overflow == [] and now[0].ops == fixed[0].ops
    assert fixed[1].overflow and now[1].overflow == []


# --- books --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", NEW)
def test_a_book_of_each_format_is_made_checked_and_built(env, kind):
    fmt = wb.get_format(kind)
    book_id = make_book(env, kind)
    failed = {c.name for c in build(env, book_id).checks if c.status == CheckStatus.FAIL}
    assert fmt.check_name in failed
    assert (f"Every {fmt.one} has its picture" in failed) == fmt.picture_required
    finish(env, book_id)
    summary = build(env, book_id)
    assert summary.passed, [(c.name, c.detail) for c in summary.checks if c.status == CheckStatus.FAIL]
    text = " ".join((p.extract_text() or "") for p in interior(env, book_id).pages)
    assert ("What's inside" in text) == fmt.contents and "Your turn!" in text and fmt.turn[0] in text
    if not fmt.picture_required:
        checks = {c.name: c for c in summary.checks}
        assert checks["Pictures"].status == CheckStatus.PASS and "0 of 4" in checks["Pictures"].detail
        assert checks["Cover picture"].status == CheckStatus.WARNING
    with session_scope(env.session_factory) as s:
        book = wbs.get(s, book_id)
        assert cs.page_count_preview(s, book)[0] == summary.page_count == 24
        assert wbs.default_back_text(book) and str(4) in wbs.default_back_text(book)
        with pytest.raises(cs.ColoringError, match="Why book page"):
            cs.redraw_page(s, book, 0)
        with pytest.raises(cs.ColoringError, match="new plan"):
            cs.make_another(s, book, title="Next")
    with session_scope(env.session_factory) as s, pytest.raises(cs.ColoringError, match="Why book page"):
        cs.create_book(s, kind=kind, title="T", author="A")


def test_a_book_without_a_contents_list_counts_its_pages_right(env):
    book_id = make_book(env, WYR, 30)
    finish(env, book_id)
    with session_scope(env.session_factory) as s:
        assert cs.page_count_preview(s, wbs.get(s, book_id)) == (32, 0)  # title, copyright and 30 questions
    assert build(env, book_id).page_count == 32


def _has_color(page) -> bool:
    """Whether a PDF page sets any color operator (rg/RG) that is not grey."""
    ops = page.get_contents().get_data().decode("latin-1").split("\n")
    for line in ops:
        parts = line.split()
        for i, token in enumerate(parts):
            if token in ("rg", "RG") and i >= 3 and len(set(parts[i - 3:i])) > 1:
                return True
    return False


def test_black_and_white_paper_prints_the_pages_and_pictures_in_grey(env):
    book_id = make_book(env, LESSONS, paper=PaperType.BW_CREAM, trim_key="6x9")
    finish(env, book_id, pictures=True)
    assert build(env, book_id).passed
    reader = interior(env, book_id)
    assert not any(_has_color(p) for p in reader.pages)
    images = [im.image for p in reader.pages for im in p.images]
    assert images and all(im.mode == "L" for im in images)
    color_id = make_book(env, LESSONS, title="Another Quiet Title")
    finish(env, color_id)
    assert build(env, color_id).passed and any(_has_color(p) for p in interior(env, color_id).pages)
    for kind in (WHY, FACTS):  # these need their pictures in color
        with pytest.raises(cs.ColoringError, match="color paper"):
            make_book(env, kind, paper=PaperType.BW_WHITE)


def test_a_cover_picture_is_used_checked_and_tidied_away(env):
    root = env.settings.resolved_data_dir
    book_id = make_book(env, WYR)
    finish(env, book_id)
    with session_scope(env.session_factory) as s:
        book = wbs.get(s, book_id)
        plain = wbs.cover_preview_png(root, spec_from_json(None), book)
        small = wbs.set_cover_picture(s, book, "c.png", picture(3, size=(600, 400)), root)
        assert wbs.cover_preview_png(root, spec_from_json(None), book) != plain
    assert {c.name: c.status for c in build(env, book_id).checks}["Cover picture"] == CheckStatus.FAIL
    with session_scope(env.session_factory) as s:
        book = wbs.get(s, book_id)
        big = wbs.set_cover_picture(s, book, "c.png", picture(4), root)
        folder = wbs.pictures_dir(root, book_id)
        assert not (folder / small.name).exists() and (folder / big.name).is_file()
        assert book.built_at is None  # the files must be made again
        wbs.set_picture(s, book, 0, "same.png", picture(4), root)  # the same picture on a page
        wbs.remove_cover_picture(s, book, root)
        assert (folder / big.name).is_file()  # still used by the page
        wbs.set_cover_picture(s, book, "c.png", picture(4), root)
        wbs.remove_picture(s, book, 0, root)
        assert (folder / big.name).is_file()  # still used by the cover
    checks = {c.name: c.status for c in build(env, book_id).checks}
    assert checks["Cover picture"] in (CheckStatus.PASS, CheckStatus.WARNING)
    with session_scope(env.session_factory) as s:
        assert wbs.picture_count(wbs.get(s, book_id)) == 1


def test_changed_words_need_a_new_tick_and_repeats_are_refused(env):
    book_id = make_book(env, LESSONS)
    finish(env, book_id)
    with session_scope(env.session_factory) as s:
        book = wbs.get(s, book_id)
        page = wbs.pages(book)[0]
        same = dict(topic=page.topic, question=page.question, answer=page.answer, fact=page.fact, myth=page.myth,
                    truth=page.truth, facts=[], picture_idea="A new idea")
        assert wbs.update_page(s, book, 0, **same).checked
        assert not wbs.update_page(s, book, 0, **{**same, "myth": "Ask a friend for help."}).checked
        with pytest.raises(wbs.WhyError, match="already has that lesson"):
            wbs.update_page(s, book, 1, **same)
        added, skipped = wbs.add_from_plan(s, book, json.dumps({"pages": plan(LESSONS, 3, start=3)["pages"]}))
        assert (added, skipped) == (2, 1)


def test_a_page_too_full_for_its_picture_says_the_picture_can_go(env):
    book_id = make_book(env, LESSONS, trim_key="6x9")
    root = env.settings.resolved_data_dir
    with session_scope(env.session_factory) as s:
        book = wbs.get(s, book_id)
        page = wbs.pages(book)[0]
        wbs.update_page(s, book, 0, topic="", question=page.question, answer="Many words go on here. " * 45,
                        fact=page.fact, myth=page.myth, truth=page.truth, picture_idea="", facts=[])
        wbs.set_picture(s, book, 0, "p.png", picture(), root)
        problems = wbs.page_problems(spec_from_json(None), book, 0, root)
    assert any("the story is too long" in p for p in problems) and any("remove its picture" in p for p in problems)


# --- listing, publishing, Home, My books and sales ----------------------------------------------------------------

@pytest.mark.parametrize("kind", NEW)
def test_the_listing_draft_describes_the_book_and_passes(env, kind):
    root = env.settings.resolved_data_dir
    fmt = wb.get_format(kind)
    book_id = make_book(env, kind, ages_key="teens")
    finish(env, book_id)
    assert build(env, book_id).passed
    data = ready_listing(env, book_id)
    assert f"4 {fmt.many}" in data.description and (data.reading_age_min, data.reading_age_max) == (12, 17)
    assert data.ai_text == AIDisclosure.AI_GENERATED
    assert data.ai_images == (AIDisclosure.AI_GENERATED if fmt.picture_required else AIDisclosure.NONE)
    assert data.keywords and any("teens" in k for k in data.keywords) and "kids" not in " ".join(data.keywords)
    assert all("Children" not in c for c in data.categories) and data.paperback_price >= 12.99
    checks = listing_checks(env, book_id, data)
    assert not [c for c in checks.values() if c.blocks_approval], checks
    assert checks["description_accuracy"].status == CheckStatus.PASS
    assert checks["keywords"].status == CheckStatus.PASS, checks["keywords"].evidence
    with session_scope(env.session_factory) as s:
        cp.save_listing(s, root, book_id, data)
    with session_scope(env.session_factory) as s:
        snap = cp.current_items(s, book_id, root)
        assert snap.problems == [] and cp.status_of(s, book_id) != PublicationStatus.OWNER_APPROVED
        steps = " ".join(cp.guided_steps(data, {"book_kind": cp.BOOK_KINDS[kind],
                                                "paperback": {"paper": "PREMIUM_COLOR_WHITE"}}))
        assert f"A {get_kind(kind).name} is not made as a Kindle" in steps
        assert home.made_book_card(s, wbs.get(s, book_id)).detail == f"{get_kind(kind).label} · 4 {fmt.many}"
        name, zipped = lib.package(s, root, kind, book_id)
        assert name.endswith(".zip") and len(zipped) > 1000


def test_descriptions_that_do_not_match_the_book_are_caught(env):
    book_id = make_book(env, LESSONS, paper=PaperType.BW_WHITE)
    finish(env, book_id)
    build(env, book_id)
    data = ready_listing(env, book_id)
    assert "black and white" in data.description and data.paperback_price < 12.99

    def accuracy(text: str):
        return listing_checks(env, book_id, data.model_copy(update={"description": f"<p>{text}</p>"})
                              )["description_accuracy"]

    assert accuracy("4 lessons for ages 8 to 12 and rules to live by.").status == CheckStatus.PASS
    wrong = accuracy("50 funny life lessons with full color pictures, on Kindle too.")
    said = " ".join(wrong.evidence)
    assert wrong.status == CheckStatus.FAIL
    assert "50 lessons" in said and "black and white" in said and "Kindle" in said and "Mentions pictures" in said
    assert accuracy("4 lessons for ages 2-5.").status == CheckStatus.WARNING


def test_every_page_book_kind_is_known_everywhere():
    from kdp_autopilot.ui import coloring_kdp_pages as ckp
    from kdp_autopilot.ui import library_page, why_book_page

    assert len(set(cp.BOOK_KINDS.values())) == len(KINDS)
    for kind in PAGE_KINDS:
        info = get_kind(kind)
        assert info.page_key == "why-book" and SELECT_KEYS[(kind, "why-book")] == "wb_select_next"
        assert kind in home.MADE and kind in ckp.MADE_KINDS and ckp.KIND_LABELS[kind] == info.label
        assert ckp.KIND_ICONS[kind] and library_page.OPEN_PAGES[kind] == "why-book"
        assert library_page.KIND_LABELS[kind] == info.label and sales.MADE_LABELS[kind] == info.label
        assert sales.MADE_NICHES[kind] == info.plural
        assert why_book_page.CHECK_HELP[kind] and why_book_page.SUBJECTS[kind]
        assert set(wb.AGES) == set(info.level_labels) and wb.get_format(kind).max_pages == info.max_count
        assert home.activity_label(f"{kind}.book_created") == f"Started a {info.name}"
        assert "_" not in home.activity_label(f"{kind}.cover_picture_added")
        fix = open_items.fix_for("Make the book files on the Why book page.", kind)
        assert fix is not None and fix.page == "why-book"


# --- titles that may be trademarks ----------------------------------------------------------------------------------

@pytest.mark.parametrize("title,found", [
    ("Murphy's Law for Teens", ["Murphy's Law"]), ("MURPHY\u2019S LAWS of School", ["Murphy's Laws"]),
    ("Murphys Law at Home", ["Murphy's Law"]), ("Would You Rather? 200 Silly Questions", ["Would You Rather"]),
    ("Gardening for Dummies", ["For Dummies"]), ("The Law of Toast", []), ("Rather Nice Birds", []),
    ("Things Olympians Eat", []), ("If It Can Go Wrong: Funny Rules for Teens", []),
])
def test_phrases_to_check_first_are_spotted(title, found):
    assert check_first(title, None) == found
    note = check_first_note(title)
    assert (note is None) == (not found)
    if found:
        assert found[0] in note and "tmsearch.uspto.gov" in note and "may be" in note


def test_every_phrase_on_the_list_finds_itself():
    for phrase in CHECK_FIRST_PHRASES:
        assert phrase in check_first(f"The {phrase.upper()} Book")
        assert check_first(None, f"a book, {phrase.lower()} style") and not check_first("A Plain Title")


def test_the_listing_check_warns_about_the_title_but_does_not_block(env):
    book_id = make_book(env, LESSONS, title="Murphy's Law for Kids")
    finish(env, book_id)
    build(env, book_id)
    title = listing_checks(env, book_id, ready_listing(env, book_id))["title_match"]
    assert title.status == CheckStatus.WARNING and not title.blocks_approval
    assert "trademark" in title.evidence[0] and "Murphy's Law" in title.evidence[0]
    plain = make_book(env, LESSONS)
    finish(env, plain)
    build(env, plain)
    assert listing_checks(env, plain, ready_listing(env, plain))["title_match"].status == CheckStatus.PASS


def test_a_written_book_gets_the_same_title_warning():
    from kdp_autopilot.listing.validate import check_title_match
    from tests.test_listing_logic import RULES, ctx, good

    assert check_title_match(good(), ctx(), RULES).status == CheckStatus.PASS
    title = "Murphy's Law at Work"
    check = check_title_match(good(title=title), ctx(version_title=title), RULES)
    assert check.status == CheckStatus.WARNING and "Murphy's Law" in check.evidence[0]


@pytest.mark.parametrize("title,key", [
    ("Would You Rather for Kids", "wyr"), ("101 Fun Facts About Frogs", "facts"), ("Space Facts for Kids", "facts"),
    ("Life Lessons for Teens", "lessons"), ("Life Lessons from My Grandfather", None),
    ("The Facts of the Case", None),
])
def test_create_a_book_points_these_titles_to_the_why_book_page(title, key):
    found = picture_books.find(title)
    assert (found.key if found else None) == key
    if key:
        assert found.page_key == "why-book" and not found.blocks and wb.get_format(key).name in found.advice


# --- the page ---------------------------------------------------------------------------------------------------------

PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import why_book_page
why_book_page.render_why_book(bootstrap())
"""
LISTING = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import kdp_pages
kdp_pages.render_listing_builder(bootstrap())
"""
MANAGER = LISTING.replace("render_listing_builder", "render_publishing_manager")


def _ok(at: AppTest) -> AppTest:
    assert not at.exception, at.exception
    return at


@pytest.mark.parametrize("kind", NEW)
def test_the_page_makes_each_format_from_a_pasted_plan(env, kind):
    fmt = wb.get_format(kind)
    at = _ok(AppTest.from_string(PAGE, default_timeout=120).run())
    _ok(at.radio(key="wb_format").set_value(kind).run())
    assert any(f'"{fmt.slots[0].plan_key}"' in c.value for c in at.code)  # the prompt changed with the format
    at.text_area(key="wb_answer").set_value(json.dumps(plan(kind, 3, title="Murphy's Law for Kids")))
    at.text_input(key="wb_author").set_value("Test Author")
    _ok(at.button(key="wb_create").click().run())
    assert any(f"Your {get_kind(kind).name} has 3 {fmt.many}" in s.value for s in at.success)
    assert any("trademark" in w.value for w in at.warning)
    with session_scope(env.session_factory) as s:
        book_id = wbs.list_books(s)[0].id
        assert wbs.get(s, book_id).kind == kind
    labels = [t.label for t in list(at.text_input) + list(at.text_area)]
    assert all(slot.label_for("older") in labels for slot in fmt.slots)
    assert ("Facts to check (one per line)" in labels) == fmt.facts
    if kind != FACTS:
        assert "Myth (a common wrong idea)" not in labels
    _ok(next(c for c in at.checkbox if c.label == fmt.check_label).check().run())
    with session_scope(env.session_factory) as s:
        assert wbs.fact_summary(wbs.get(s, book_id)) == (1, 3)
    _ok(at.button(key=f"wb_next_{book_id}").click().run())  # the next page, then change its words
    first = next(t for t in at.text_input if t.label == fmt.slots[0].label)
    first.set_value("change this one page")
    save = [b for b in at.button if b.label == "Save this page"]
    _ok(save[0].click().run())
    with session_scope(env.session_factory) as s:
        assert "change this one page" in wbs.pages(wbs.get(s, book_id))[1].question
    _ok(at.button(key=f"wb_build_{book_id}").click().run())
    assert any("some checks failed" in s.value for s in at.success)


def test_the_new_book_form_offers_paper_by_format(env):
    at = _ok(AppTest.from_string(PAGE, default_timeout=120).run())
    assert len(at.selectbox(key="wb_paper").options) == 2 and any("Every question needs a picture" in c.value
                                                                  for c in at.caption)
    _ok(at.radio(key="wb_format").set_value(WYR).run())
    assert len(at.selectbox(key="wb_paper_wyr").options) == 4
    assert any("Pictures are optional" in c.value for c in at.caption)
    _ok(at.selectbox(key="wb_paper_wyr").set_value(PaperType.BW_WHITE).run())
    assert any("shades of grey" in c.value for c in at.caption)
    _ok(at.text_input(key="wb_title_idea").set_value("Would you rather for kids").run())
    assert any("tmsearch.uspto.gov" in w.value for w in at.warning)
    _ok(at.radio(key="wb_format").set_value(WHY).run())
    assert len(at.selectbox(key="wb_paper").options) == 2


@pytest.mark.parametrize("kind", NEW)
def test_the_listing_builder_and_publishing_manager_open_each_format(env, kind):
    fmt = wb.get_format(kind)
    book_id = make_book(env, kind)
    finish(env, book_id)
    assert build(env, book_id).passed
    at = _ok(AppTest.from_string(LISTING, default_timeout=120).run())
    assert next(r for r in at.radio if r.label == "Which book?").value == kind
    assert f"4 {fmt.many}" in " ".join(m.value for m in at.markdown)
    at = _ok(AppTest.from_string(MANAGER, default_timeout=120).run())
    assert any("Save the book's listing" in m.value for m in at.markdown)
    with session_scope(env.session_factory) as s:
        cp.save_listing(s, env.settings.resolved_data_dir, book_id, ready_listing(env, book_id))
    at = _ok(AppTest.from_string(MANAGER, default_timeout=120).run())
    from tests import kdp_flow as kf
    from tests.page_flow import look_through

    assert any("Look at the printed pages, then approve." in x.value for x in at.success)
    look_through(env.session_factory, env.settings.resolved_data_dir, book_id, kf.owner_token(env.session_factory))
    at = AppTest.from_string(MANAGER, default_timeout=120)
    at.session_state["owner_session_token"] = kf.owner_token(env.session_factory)
    at = _ok(at.run())
    assert f"4 {fmt.one} pages" in " ".join(m.value for m in at.markdown)
