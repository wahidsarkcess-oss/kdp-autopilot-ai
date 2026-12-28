"""Designed journals (v0.23): the drawings, the guided pages, the ready-made plans, the files, the KDP listing and
the pages of the app. Plain journals must stay exactly as they were."""

from __future__ import annotations

import io
import json
import random
import re
import zipfile

import numpy as np
import pytest
from PIL import Image
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import AIDisclosure, CheckStatus, PaperType, PublicationStatus
from kdp_autopilot.listing import designed_journals as djl
from kdp_autopilot.listing.coloring import ai_items, rights_items
from kdp_autopilot.makers import designed
from kdp_autopilot.makers.designed import book as db
from kdp_autopilot.makers.designed import cover as dc
from kdp_autopilot.makers.designed import flora, pages, paint, plans, sheet, themes
from kdp_autopilot.makers.journal_book import SPACING_IN
from kdp_autopilot.makers.kinds import JOURNAL, KINDS
from kdp_autopilot.production.cover import CoverDesign
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC, barcode_box, cover_geometry
from kdp_autopilot.research.feasibility import feasibility_hints
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import designed_journals as dj
from tests import kdp_flow as kf
from tests.test_coloring_ui import env, ok, widget  # noqa: F401  (env is a fixture)
from tests.test_kdp_ui import LISTING, run, texts
from tests.test_maker_ui import JOURNAL_PAGE
from tests.page_flow import look_through

PLAN = {"months": 1, "weeks": 2, "front": ["welcome", "about_me"], "month_start": ["month_overview", "mood_tracker"],
        "week": ["weekly_reflection", "weekly_checkin"], "daily": "shift_log", "days": 5, "month_end": ["month_review"],
        "back": ["letter"], "notes": 2}


def journal(s, **overrides):
    values = dict(preset="new_nurse", title="Shift by Shift", author="Test Author", plan=PLAN,
                  paper=PaperType.BW_WHITE, rng=random.Random(5))
    values.update(overrides)
    return dj.create(s, **values)


def failed(checks):
    return [(c.name, c.detail) for c in checks if c.status == CheckStatus.FAIL]


# --- the drawings -----------------------------------------------------------------------------------

def test_every_look_draws_every_arrangement_the_same_way_each_time():
    for theme in themes.THEMES.values():
        for name in themes.ARRANGEMENTS:
            shapes = themes.arrange(theme, name, 441, 666, 3)
            assert len(shapes) > 10, (theme.key, name)
            assert shapes == themes.arrange(theme, name, 441, 666, 3)
            assert shapes != themes.arrange(theme, name, 441, 666, 4)
            roles = {r for s in shapes for r in (s.role, s.mix) if r}
            assert roles <= set(theme.colors) | {"paper"}, roles - set(theme.colors)


def test_plants_leave_the_writing_area_free():
    """The middle of the page, where people write, has no plants at any size."""
    for w, h in ((441, 666), (405, 630), (621, 810)):
        for theme in themes.THEMES.values():
            for name in ("corner", "opposite", "vine", "quiet", "meadow"):
                for seed in (1, 2):
                    for shape in themes.arrange(theme, name, w, h, seed):
                        for x, y in shape.points:
                            assert not (52 < x < w - 72 and 135 < y < h - 130), (theme.key, name, w, round(x), round(y))


def test_watercolor_and_ink_pictures():
    theme = themes.get_theme("lavender")
    shapes = themes.arrange(theme, "corner", 441, 666, 2)
    painted = np.asarray(paint.Painter(441, 666, 72, theme.tint, theme.colors).paint(shapes).image()).astype(int)
    paper = np.array([int(theme.tint[i:i + 2], 16) for i in (1, 3, 5)])
    assert painted.shape == (666, 441, 3)
    assert abs(painted[330, 200] - paper).max() <= 2  # the middle is bare paper
    assert (abs(painted - paper).sum(axis=2) > 60).mean() > 0.02  # and the corner is painted
    ink = np.asarray(paint.ink_image(shapes, 441, 666, 1323))
    assert ink.ndim == 2 and ink[990, 600] == 255
    assert (ink[:300, -300:] < 120).mean() > 0.03  # lines in the corner, none in the middle
    assert ink[700:1300, 300:1000].min() == 255


def test_mirrored_shapes_stay_the_same_size():
    shapes = flora.wild_rose(100, 100, 30, random.Random(1))
    x0, y0, x1, y1 = flora.extent(shapes)
    m0, n0, m1, n1 = flora.extent(flora.mirrored(shapes, 400))
    assert m0 == pytest.approx(400 - x1) and m1 == pytest.approx(400 - x0) and (n0, n1) == (y0, y1)


# --- the pages --------------------------------------------------------------------------------------

@pytest.mark.parametrize("trim", [(6, 9), (5.5, 8.5), (7, 10), (8, 10), (8.5, 11)])
def test_every_page_fits_at_every_size_and_spacing(trim):
    w, h = (trim[0] - 0.625 - 0.5) * 72, (trim[1] - 1) * 72
    colors = sheet.colors_of(themes.get_theme("wildrose"), False)
    assert set(pages.DRAW) == set(plans.PAGES) == set(dict(KINDS[JOURNAL].designed_styles))
    for preset in plans.PRESETS.values():
        for spacing in SPACING_IN.values():
            for style in plans.PAGES:
                for week in range(1, 13) if style == "weekly_reflection" else (1,):
                    at = sheet.Moment(1, week, 1, plans.week_questions(preset, week), preset.lines[0],
                                      {**preset.texts, "note": preset.note})
                    page = pages.draw(style, w, h, colors, spacing * 72, at)
                    assert not page.problems, (preset.key, style, page.problems)
                    x0, y0, x1, y1 = sheet.bounds(page.ops)
                    assert x0 >= -0.5 and y0 >= -0.5 and x1 <= w + 0.5 and y1 <= h + 0.5, (preset.key, style, spacing)
                    assert min(op.size for op in page.ops if isinstance(op, sheet.Words)) >= 6, style


def test_words_on_a_page_do_not_run_into_each_other():
    """No two lines of print overlap (circle numbers inside their circles aside)."""
    w, h = 4.875 * 72, 8 * 72
    colors = sheet.colors_of(themes.get_theme("meadow"), False)
    for preset in plans.PRESETS.values():
        for style in plans.PAGES:
            at = sheet.Moment(1, 1, 1, plans.week_questions(preset, 1), preset.lines[1],
                              {**preset.texts, "note": preset.note})
            boxes = [(op.text, sheet.bounds([op])) for op in pages.draw(style, w, h, colors, 20.25, at).ops
                     if isinstance(op, sheet.Words) and not op.text.isdigit()]
            for i, (text, a) in enumerate(boxes):
                for other, b in boxes[i + 1:]:
                    across = min(a[2], b[2]) - max(a[0], b[0])
                    down = min(a[3], b[3]) - max(a[1], b[1])
                    assert across <= 1 or down <= 2.5, (preset.key, style, text, other)


# --- plans and words -------------------------------------------------------------------------------

def test_ready_made_journals_are_complete_and_safe():
    words = re.compile(r"\b(calori\w*|diet\w*|weigh\w*|lose|slim\w*|fat|bmi|cure\w*|heal(?:s|ing)?|treats?)\b", re.I)
    for preset in plans.PRESETS.values():
        assert plans.plan_from(preset.plan.to_dict()) == preset.plan
        assert 90 <= plans.page_count(preset.plan) <= 200
        listed = plans.expand(preset.plan, preset)
        assert len(listed) == plans.page_count(preset.plan)
        assert "measurements" not in {style for style, _ in listed}
        assert preset.note and preset.why and preset.buyers and len(preset.questions) == 24
        assert len(set(preset.questions)) == 24 and len(preset.keywords) == 7
        printed = " ".join([*preset.questions, *preset.lines, preset.note, json.dumps(preset.texts), preset.title,
                            preset.subtitle])
        assert not words.search(printed), (preset.key, words.search(printed))
        assert "—" not in printed and "–" not in printed
    assert "not medical advice" in plans.PRESETS["new_mother"].note
    assert "patient" in plans.PRESETS["new_nurse"].note


def test_no_question_repeats_in_the_first_twelve_weeks():
    for preset in plans.PRESETS.values():
        asked = [q for week in range(1, 13) for q in plans.week_questions(preset, week)]
        assert len(asked) == len(set(asked)) == 36
        assert plans.weeks_before_repeat(preset) == 12


def test_plan_limits_and_order():
    plan = plans.plan_from(PLAN)
    styles = [style for style, _ in plans.expand(plan, plans.PRESETS["new_nurse"])]
    week = ["weekly_reflection", "weekly_checkin", *["shift_log"] * 5]
    assert styles == ["welcome", "about_me", "month_overview", "mood_tracker", *week, *week, "month_review", "letter",
                      "notes_lined", "notes_lined"]
    for bad in ({"months": 0}, {"weeks": 6}, {"days": 9}, {"notes": "many"}, {"front": ["month_review"]},
                {"daily": "nope"}, {"daily": "", "days": 3}, {"notes_style": "grid"}):
        with pytest.raises(plans.PlanError):
            plans.plan_from({**PLAN, **bad})
    own = plans.week_questions(plans.PRESETS["caregiver"], 2, ("First?", "Second?"))
    assert own[0] == "Second?" and len(own) == 3


def test_a_niche_points_to_the_right_journal():
    assert plans.preset_for("gratitude journal for new moms").key in ("new_mother", "self_care")
    assert plans.preset_for("postpartum journal", "new mothers").key == "new_mother"
    assert plans.preset_for("nursing student notebook").key == "new_nurse"
    assert plans.preset_for("log book for family caregivers").key == "caregiver"
    assert plans.preset_for("chronic pain journal").key == "health_log"
    assert plans.preset_for("fishing log book") is None and plans.preset_for(None, "") is None
    assert "student and new nurses" in feasibility_hints("journal", "nurses")[0]
    assert "designed journals for nurses" in feasibility_hints("planner", "fishing")[0]


# --- files -----------------------------------------------------------------------------------------

def test_black_and_white_journal_files(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = journal(s)
        summary = cs.build_files(s, book, root)
        assert summary.passed, failed(summary.checks)
        assert cs.last_build(book)["bleed"] is True
        names = {c.name: c.detail for c in summary.checks}
        assert "bleed" in names["Page size"] and "vector" in names["Picture resolution"]
        assert (summary.page_count, summary.padded_pages) == cs.page_count_preview(s, book) == (24, 0)
        data = cs.read_file(root, book, "interior")[1]
        reader = PdfReader(io.BytesIO(data))
        assert [round(float(v), 2) for v in reader.pages[0].mediabox[2:]] == [6.125 * 72, 9.25 * 72]
        text = [" ".join((p.extract_text() or "").split()) for p in reader.pages]
        assert "Shift by Shift" in text[0] and "This journal belongs to" in text[1] and "©" in text[1]
        assert "Welcome to your shift journal" in text[2] and "never write a patient's name" in text[2]
        assert "Which moment with a patient" in text[6]
        assert sum("Shift reflection" in t for t in text) == 10
        assert not cs.last_build(book)["files"]["interior"]["size"] > 3_000_000
        front = Image.open(io.BytesIO(cs.read_file(root, book, "front")[1]))
        assert front.size == (1800, 2700)


def test_color_journal_is_painted_at_print_resolution_and_reaches_the_paper_minimum(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = journal(s, preset="new_mother", paper=PaperType.STANDARD_COLOR_WHITE,
                       plan={**PLAN, "daily": "baby_day"}, trim_key="5.5x8.5")
        summary = cs.build_files(s, book, root)
        assert summary.passed, failed(summary.checks)
        assert summary.page_count == 72 and summary.padded_pages == 48  # KDP's minimum for standard color
        assert "300 dpi" in {c.name: c.detail for c in summary.checks}["Picture resolution"]
        assert any("48 notes pages were added" in n for n in summary.notes)
        reader = PdfReader(io.BytesIO(cs.read_file(root, book, "interior")[1]))
        images = {ref.idnum for page in reader.pages for form in page["/Resources"]["/XObject"].values()
                  for ref in [form.raw_get("/Resources")["/XObject"].raw_get(k)
                              for k in form["/Resources"]["/XObject"]]}
        assert 5 <= len(images) <= 14  # each picture is stored once and used on many pages


def test_a_low_resolution_or_crowded_page_fails_the_file_checks(session_factory, settings, monkeypatch):
    root = settings.resolved_data_dir
    real = db.painted
    monkeypatch.setattr(db, "painted", lambda *a: real(*a[:-2], a[-2] / 2, a[-1]))
    monkeypatch.setitem(pages.DRAW, "letter", lambda s: s.problems.append("too long"))
    with session_scope(session_factory) as s:
        summary = cs.build_files(s, journal(s, paper=PaperType.PREMIUM_COLOR_WHITE), root)
    assert {name for name, _ in failed(summary.checks)} >= {"Picture resolution", "Everything fits on its page"}


def test_left_hand_pages_are_mirrored_and_words_stay_off_the_binding():
    preset = plans.PRESETS["self_care"]
    from kdp_autopilot.makers.layout import BookText

    content = db.DesignedContent(BookText("T", None, "A", "A", 2026), themes.get_theme("lavender"), preset,
                                 plans.plan_from({**PLAN, "daily": "daily_page"}), 20.25, 4)
    geometry, _, listed = db.sheets(content, DEFAULT_SPEC, DEFAULT_SPEC.trim("6x9"), PaperType.STANDARD_COLOR_WHITE)
    right, left = geometry.live_area(3), geometry.live_area(4)
    assert right.x == pytest.approx(0.625) and left.x == pytest.approx(0.125 + 0.5)
    daily = [i for i, (style, _, _) in enumerate(listed) if style == "daily_page"]
    odd, even = next(i for i in daily if i % 2 == 0), next(i for i in daily if i % 2)

    def margins(page):
        image = np.asarray(db.page_image(content, DEFAULT_SPEC, trim=DEFAULT_SPEC.trim("6x9"),
                                         paper=PaperType.STANDARD_COLOR_WHITE, page=page, width_px=300)).astype(int)
        paper = np.array([0xfa, 0xf7, 0xfb])
        ink = abs(image - paper).sum(axis=2) > 80
        return ink[:, :18].mean(), ink[:, -18:].mean()

    left_edge, right_edge = margins(odd)
    assert right_edge > 0.1 and left_edge < 0.01  # a right-hand page: plants on the right
    left_edge, right_edge = margins(even)
    assert left_edge > 0.1 and right_edge < 0.01


@pytest.mark.parametrize("ground", list(dc.GROUNDS))
def test_covers_keep_the_barcode_corner_clear(tmp_path, ground):
    spec, trim = DEFAULT_SPEC, DEFAULT_SPEC.trim("6x9")
    geometry = cover_geometry(spec, trim, 108, PaperType.STANDARD_COLOR_WHITE)
    look = dc.CoverLook(themes.get_theme("bluebell"), "corners", ground, 7)
    design = CoverDesign(title="A Rather Long Title for a Journal About Quiet Days", subtitle="With a subtitle too",
                         author="Test Author", back_text="One line.\nAnother line.")
    result = dc.render_full_cover(tmp_path / "c.pdf", look, design, spec, geometry)
    assert result.back_text_complete and result.dpi >= 300
    page = PdfReader(tmp_path / "c.pdf").pages[0]
    image = np.asarray(page.images[0].image.convert("RGB")).astype(int)
    box = barcode_box(spec, geometry)
    y0, y1 = int((geometry.height - box.top) * 300), int((geometry.height - box.y) * 300)
    corner = image[y0:y1, int(box.x * 300):int(box.right * 300)]
    paper = np.array([int(look.paper[i:i + 2], 16) for i in (1, 3, 5)])
    assert abs(corner - paper).max() < 12
    long = CoverDesign(title="T", author="A", back_text="word " * 390)
    assert not dc.render_full_cover(tmp_path / "d.pdf", look, long, spec, geometry).back_text_complete


# --- the service ------------------------------------------------------------------------------------

def test_changes_follow_the_plan_and_ask_for_new_files(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = journal(s)
        assert cs.is_designed(book) and cs.styles_of(book)[0] == "welcome" and len(cs.pages_of(book)) == 22
        cs.build_files(s, book, root)
        state = cp.book_state_hash(book)
        dj.set_look(s, book, "meadow")
        assert book.built_at is None and cp.book_state_hash(book) != state
        dj.set_plan(s, book, {**PLAN, "months": 2})
        assert len(cs.pages_of(book)) == 22 + 17
        dj.set_questions(s, book, "1. What did I learn today?\n\n- Who helped me?\nWho helped me?")
        assert dj.design_of(book).questions == ("What did I learn today?", "Who helped me?")
        seed = book.cover_seed
        cs.set_cover(s, book, style="wreath", palette="light", new_design=True, rng=random.Random(1))
        assert (book.cover_style, book.cover_palette) == ("wreath", "light") and book.cover_seed != seed
        cs.update_details(s, book, title="New", author="B", subtitle=None, level="wide", trim_key="7x10",
                          paper=PaperType.PREMIUM_COLOR_WHITE)
        spec = cs.load_spec(s)
        assert cs.page_preview_png(spec, book, 0).startswith(b"\x89PNG")
        assert cs.cover_preview_png(spec, book).startswith(b"\x89PNG")
        assert "undated" in cs.default_back_text(book)


def test_bad_choices_are_refused(session_factory):
    with session_scope(session_factory) as s:
        for bad in ({"preset": "nobody"}, {"look": "neon"}, {"trim_key": "5x8"}, {"level": "tiny"}, {"title": " "},
                    {"plan": {**PLAN, "days": 0, "notes": 0}}, {"plan": {**PLAN, "months": 12, "weeks": 5, "days": 7}},
                    {"plan": {**PLAN, "back": ["welcome"]}}, {"questions": "x" * 200}):
            with pytest.raises(cs.ColoringError):
                journal(s, **bad)
        book = journal(s)
        for action in (lambda: cs.set_styles(s, book, ["lined"]), lambda: cs.set_design_count(s, book, 50),
                       lambda: cs.redraw_page(s, book, 0), lambda: cs.set_cover(s, book, style="mandala"),
                       lambda: dj.page_png(cs.load_spec(s), book, 999)):
            with pytest.raises(cs.ColoringError):
                action()


def test_plain_journals_stay_plain(session_factory, settings):
    with session_scope(session_factory) as s:
        plain = cs.create_book(s, kind=JOURNAL, title="Notes", author="A", styles=["lined"], designs=30,
                               rng=random.Random(1))
        assert not cs.is_designed(plain) and plain.options_json is None
        assert "design" not in cp.book_state(plain)  # so earlier approvals still match
        with pytest.raises(cs.ColoringError):
            dj.design_of(plain)
        with pytest.raises(cs.ColoringError, match="black-and-white"):
            cs.create_book(s, kind=JOURNAL, title="N", author="A", paper=PaperType.STANDARD_COLOR_WHITE)
        with pytest.raises(cs.ColoringError, match="page type"):
            cs.create_book(s, kind=JOURNAL, title="N", author="A", styles=["weekly_reflection"])
        summary = cs.build_files(s, plain, settings.resolved_data_dir)
        assert summary.passed and "no bleed" in summary.checks[0].detail
        facts = cp.facts_for(s, plain, settings.resolved_data_dir)
        assert facts.preset == "" and facts.bleed is False
    assert "with no bleed" in dict(cp.checklist_items(kind=JOURNAL))["paper_content"]


def test_make_another_draws_new_flowers_for_the_same_plan(session_factory):
    with session_scope(session_factory) as s:
        source = journal(s, questions="My own question?")
        new = cs.make_another(s, source, title="Shift by Shift, Volume 2", rng=random.Random(9))
        assert dj.design_of(new) == dj.design_of(source) and new.cover_seed != source.cover_seed
        assert cs.based_on(s, new.id).id == source.id and cs.styles_of(new) == cs.styles_of(source)


# --- listing, approval and package -------------------------------------------------------------------

@pytest.mark.parametrize("preset", list(plans.PRESETS))
def test_listing_draft_passes_its_checks_for_every_ready_made_journal(session_factory, settings, preset):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        ready = plans.PRESETS[preset]
        book = journal(s, preset=preset, title=ready.title, subtitle=ready.subtitle, plan=None)
        cs.build_files(s, book, root)
        listing = cp.draft_for(s, book.id, root).listing
        assert listing.ai_text == AIDisclosure.AI_GENERATED and listing.ai_images == AIDisclosure.NONE
        assert listing.paperback_price >= 9.99 and len(listing.keywords) == 7
        data = listing.model_copy(update={
            "rights_checklist": {k: True for k, _ in rights_items("journal")}, "description_confirmed": True,
            "ai_checklist": {k: True for k, _ in ai_items(listing.ai_text, listing.ai_images)}})
        checks = cp.listing_checks(cp.save_listing(s, root, book.id, data))
    problems = [(c.key, c.detail, c.evidence) for c in checks if c.status != CheckStatus.PASS]
    assert not problems, problems


def test_listing_claims_are_compared_with_the_journal(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = journal(s)
        cs.build_files(s, book, root)
        data = cp.draft_for(s, book.id, root).listing.model_copy(update={
            "description": "<p>300 pages in full color. It reduces anxiety. With habit trackers for 2027 and a "
                           "Kindle edition.</p>"})
        accuracy = {c.key: c for c in cp.listing_checks(cp.save_listing(s, root, book.id, data))}[
            "description_accuracy"]
    evidence = " ".join(accuracy.evidence)
    assert accuracy.status == CheckStatus.FAIL
    for words in ("300 pages", "black and white", "health result", "habit trackers", "printed dates", "Kindle"):
        assert words in evidence, words


def test_designed_journal_is_approved_and_packaged_with_bleed(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = journal(s)
        cs.build_files(s, book, root)
        book_id = book.id
    with session_scope(session_factory) as s:
        listing = cp.draft_for(s, book_id, root).listing
        data = listing.model_copy(update={
            "rights_checklist": {k: True for k, _ in rights_items("journal")}, "description_confirmed": True,
            "ai_checklist": {k: True for k, _ in ai_items(listing.ai_text, listing.ai_images)}})
        cp.save_listing(s, root, book_id, data)
    token = kf.owner_token(session_factory)
    look_through(session_factory, root, book_id, token)
    kf.fresh(session_factory, token)
    with session_scope(session_factory) as s:
        cp.approve(s, book_id, token, root, note="Fine.")
        assert cp.status_of(s, book_id) == PublicationStatus.OWNER_APPROVED
        _, package = cp.export_package(s, book_id, root)
        snapshot = json.loads(cp.latest_listing(s, book_id).snapshot_json)
        fields = {f.label: f.value for f in cp.kdp_form_fields(data, snapshot)}
    with zipfile.ZipFile(io.BytesIO(package)) as zf:
        steps = zf.read("KDP-STEPS.md").decode()
    assert "Bleed (PDF only)" in steps and "No bleed" not in steps and "Claude" in steps
    assert fields["Bleed"] == "Bleed (PDF only)" and fields["Low-content book"] == "Tick it"
    assert "with bleed" in dict(cp.checklist_items(kind=JOURNAL, bleed=True))["paper_content"]
    with session_scope(session_factory) as s:  # a changed plan takes the approval away
        dj.set_plan(s, cs.get_book(s, book_id), {**PLAN, "notes": 4})
        assert cp.sync(s, book_id, root).invalidated_now


def test_descriptions_count_what_is_inside():
    from kdp_autopilot.listing.coloring import ColoringFacts

    facts = ColoringFacts(title="T", subtitle=None, author="A", style_labels=(), level="college", level_label="College",
                          designs=3, trim_key="6x9", paper=PaperType.BW_CREAM, built=True, build_passed=True,
                          files_ok=True, page_count=24, kind="journal", preset="caregiver", look="meadow",
                          type_counts=(("care_day", 1), ("visit_notes", 2), ("letter", 1)))
    text = djl.description(facts)
    assert "1 care day log<" in text and "2 sets of appointment notes" in text and "A letter to myself" in text
    assert "black and white" in text and "cream paper" in text


# --- the app's pages ---------------------------------------------------------------------------------

def test_owner_makes_a_designed_journal_from_the_page(env):  # noqa: F811
    at = ok(AppTest.from_string(JOURNAL_PAGE, default_timeout=240).run())
    assert [t.label for t in at.tabs] == ["Designed journal", "Simple pages"]
    widget(at.selectbox, "Who is the journal for?").set_value("caregiver").run()
    widget(at.radio, "Printing").set_value("ink").run()
    ok(at)
    assert widget(at.text_input, "Journal title").value == "Caring Days"
    widget(at.button, "Make this journal").click().run()
    assert any("author name is required" in e.value for e in at.error)
    widget(at.text_input, "Author name on the cover").input("Test Author")
    widget(at.button, "Make this journal").click().run()
    ok(at)
    assert any("114-page journal" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        [book] = cs.list_books(s, JOURNAL)
        book_id = book.id
        assert book.paper == PaperType.BW_WHITE and dj.design_of(book).preset.key == "caregiver"
    assert any("**118 pages**" in m.value or "**116 pages**" in m.value for m in at.markdown)

    widget(at.number_input, "Months in the journal").set_value(1)
    widget(at.selectbox, "Which daily page").set_value("daily_page")
    widget(at.button, "Save the page plan").click().run()
    ok(at)
    with session_scope(env.session_factory) as s:
        plan = dj.design_of(cs.get_book(s, book_id)).plan
        assert plan.months == 1 and plan.daily == "daily_page"
    widget(at.text_area, "Your questions, one on each line").input("What did we enjoy?")
    widget(at.button, "Save my questions").click().run()
    widget(at.selectbox, "Cover layout").set_value("meadow").run()
    widget(at.button, "Draw new flowers").click().run()
    ok(at)
    widget(at.button, "Make the book files").click().run()
    ok(at)
    assert any("The files are ready" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        book = cs.get_book(s, book_id)
        assert book.built_at is not None and book.cover_style == "meadow"
        assert dj.design_of(book).questions == ("What did we enjoy?",)
    widget(at.button, "Go back to the ready-made plan").click().run()
    ok(at)
    with session_scope(env.session_factory) as s:
        assert dj.design_of(cs.get_book(s, book_id)).plan == plans.PRESETS["caregiver"].plan

    widget(at.button, "Make the new book").click().run()  # "Make another like this"
    ok(at)
    with session_scope(env.session_factory) as s:
        assert sorted(b.title for b in cs.list_books(s, JOURNAL)) == ["Caring Days", "Caring Days, Volume 2"]


def test_listing_builder_knows_the_journal_has_bleed(env):  # noqa: F811
    with session_scope(env.session_factory) as s:
        cs.build_files(s, journal(s), env.settings.resolved_data_dir)
    at = run(LISTING)
    assert "· bleed · paperback only" in texts(at) and "written with an AI assistant" in texts(at)


def test_research_opens_the_matching_journal(env):  # noqa: F811
    from kdp_autopilot.services import research

    script = """
import streamlit as st
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import maker_pages, research_flow_page as rfp
ctx = bootstrap()
def journal():
    maker_pages.render_journal_maker(ctx)
def research():
    rfp._designed_journal_link(ctx, 1)
nav = {"journal-maker": st.Page(journal, title="Journal", url_path="journal-maker")}
st.session_state["_nav_pages"] = nav
st.navigation([st.Page(research, title="Research", url_path="research", default=True), nav["journal-maker"]]).run()
"""
    with session_scope(env.session_factory) as s:
        research.create_niche(s, "Journals for nursing students")
    at = ok(AppTest.from_string(script, default_timeout=120).run())
    assert "will sell" in " ".join(i.value for i in at.info)
    widget(at.button, "Make a journal for student and new nurses").click().run()
    ok(at)
    assert widget(at.selectbox, "Who is the journal for?").value == "new_nurse"


def test_fonts_ship_with_their_licenses():
    files = {p.name for p in sheet.FONT_DIR.iterdir()}
    assert {"Lora-OFL.txt", "NothingYouCouldDo-OFL.txt"} <= files
    for name in ("Lora-OFL.txt", "NothingYouCouldDo-OFL.txt"):
        assert "SIL Open Font License" in (sheet.FONT_DIR / name).read_text("utf-8")
    assert all(p.is_file() for p in (*sheet.LORA.files, sheet.SCRIPT_FILE))
    assert designed.__doc__


@pytest.mark.parametrize("look,trim_key", [("lavender", "6x9"), ("meadow", "5.5x8.5"), ("bluebell", "8.5x11")])
def test_no_leaf_covers_a_word(look, trim_key):
    """The month page's first field once sat under a lavender stem on left-hand pages."""
    from kdp_autopilot.makers.layout import BookText

    ready = plans.PRESETS["self_care"]
    trim = DEFAULT_SPEC.trim(trim_key)
    for seed in (3, 996, 1987):
        content = db.DesignedContent(BookText(ready.title, ready.subtitle, "A", "A", 2026), themes.get_theme(look),
                                     ready, ready.plan, 20.25, seed)
        geometry, _, listed = db.sheets(content, DEFAULT_SPEC, trim, PaperType.BW_WHITE)
        size = (geometry.page_width * db.PT, geometry.page_height * db.PT)
        for art in {db.art_for(style, index) for style, index, _ in listed}:
            words = db.words_on(art, geometry, listed)
            assert words or art.name == "title"
            shapes = db._shapes(content.theme, art, *size, seed, 9.0, words)
            assert db._covered(shapes, words) == 0, (art, seed)
