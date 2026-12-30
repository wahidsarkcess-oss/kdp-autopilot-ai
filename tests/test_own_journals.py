"""Designed journals for any readers and topic (v0.35): the words from Claude, their checks, the pages, the files, the
listing and the app's page. Ready-made journals and everything saved before stay the same."""

from __future__ import annotations

import io
import json
import random
import zipfile
from datetime import datetime, timezone

import pytest
from pypdf import PdfReader
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.models import Competitor, Niche
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus, PaperType, PublicationStatus
from kdp_autopilot.factory.parsing import ParseError
from kdp_autopilot.listing import designed_journals as djl
from kdp_autopilot.listing.coloring import ai_items, rights_items
from kdp_autopilot.makers.designed import own, pages, plans, sheet, themes
from kdp_autopilot.makers.journal_book import SPACING_IN
from kdp_autopilot.makers.kinds import JOURNAL
from kdp_autopilot.research.amazon_urls import bestseller_pages
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import coloring_publishing as cp
from kdp_autopilot.services import designed_journals as dj
from kdp_autopilot.services import drafts, kept_forms, research, templates
from tests import kdp_flow as kf
from tests.own_journal_data import ALL, ANGLERS, FISHING, PUPPY, RAISING, answer
from tests.page_flow import look_through
from tests.test_coloring_ui import env, ok, widget  # noqa: F401  (env is a fixture)
from tests.test_kdp_ui import texts
from tests.test_maker_ui import JOURNAL_PAGE

SMALL = {"months": 1, "weeks": 2, "front": ["welcome", "about_me"], "month_start": ["month_overview"],
         "week": ["weekly_reflection"], "daily": "own_day", "days": 5, "month_end": ["own_table", "month_review"],
         "back": ["letter"], "notes": 4}


def fishing(**changes) -> own.Words:
    return own.parse(answer(FISHING, **changes), *ANGLERS).words


def journal(s, words=None, **overrides):
    words = words or fishing()
    values = dict(preset=own.KEY, words=words, title=words.title, subtitle=words.subtitle, author="Ama Mensah",
                  plan=SMALL, paper=PaperType.BW_WHITE, rng=random.Random(5))
    values.update(overrides)
    return dj.create(s, **values)


def ticked(listing):
    return listing.model_copy(update={
        "rights_checklist": {k: True for k, _ in rights_items("journal")}, "description_confirmed": True,
        "ai_checklist": {k: True for k, _ in ai_items(listing.ai_text, listing.ai_images)}})


# --- what Claude writes -------------------------------------------------------------------------------

@pytest.mark.parametrize("who,data", ALL)
def test_a_good_answer_is_used_whole(who, data):
    result = own.parse(answer(data), *who)
    words = result.words
    assert not result.left_out and words.source == own.CLAUDE and not own.problems(words)
    assert list(words.questions) == data["questions"] and list(words.day_prompts) == data["log_page"]["prompts"]
    assert (words.title, list(words.table_columns)) == (data["title"], data["table"]["columns"])
    assert list(words.keywords) == data["keywords"] and list(words.categories) == data["categories"]
    assert own.from_dict(json.loads(json.dumps(words.to_dict()))) == words
    ready = own.preset(words)
    asked = [q for week in range(1, 13) for q in plans.week_questions(ready, week)]
    assert len(set(asked)) == 36 and set(asked) == set(data["questions"])  # none of the general ones, none twice
    assert plans.weeks_before_repeat(ready) == 12 and 75 <= plans.page_count(ready.plan) <= 200


@pytest.mark.parametrize("bad,why", [
    ("“Fishing is a jerk on one end of the line” said who?", "quotation"),
    ("Give a man a fish - Some Body", "quotation"),
    ("What does John 21:6 say to me?", "verse"),
    ("How does fishing reduce anxiety for me?", "promise"),
    ("What did the treats and the diet of my dog do this week?", None),
    ("Did this journal guarantee me a bigger fish?", "promise"),
    ("Did I take 50 mg before the trip?", "dose"),
    ("What did I read on www.bassfish.com?", "address"),
    ("What do I want from 2027?", "year"),
    ("Which Disney film was on in the cabin?", "trademark"),
    ("What did I " + "really " * 20 + "learn?", "longer than"),
])
def test_a_question_that_should_not_be_printed_is_left_out_and_named(bad, why):
    result = own.parse(answer(FISHING, questions=[bad, *FISHING["questions"][1:]]), *ANGLERS, brands=("Disney",))
    if why is None:
        assert not result.left_out and bad in result.words.questions
        return
    assert len(result.words.questions) == 35 and bad not in result.words.questions
    assert len(result.left_out) == 1 and why in result.left_out[0]


def test_dashes_numbers_and_missing_question_marks_are_tidied():
    words = own.parse(answer(FISHING, questions=["1. What did I see — and where", "**Who was there**",
                                                 *FISHING["questions"][2:]], lines=["One More Cast.", *FISHING["lines"][1:]]),
                      *ANGLERS).words
    assert words.questions[:2] == ("What did I see, and where?", "Who was there?") and words.lines[0] == "one More Cast"


def test_missing_or_odd_parts_get_the_apps_own_words():
    base = own.general(*ANGLERS)
    for change in ({"log_page": None}, {"log_page": "a page"}, {"table": []}, {"lines": 7}, {"about": ["one"]},
                   {"welcome": "One paragraph only."}, {"categories": ["Kindle Best Sellers"]}, {"hook": {"a": 1}}):
        words = own.parse(answer(FISHING, **change), *ANGLERS).words
        assert len(words.questions) == 36 and not own.crowded(words) and own.preset(words).lines
    assert own.parse(answer(FISHING, log_page=None), *ANGLERS).words.day_prompts == base.day_prompts
    half = own.parse(answer(FISHING, log_page={**FISHING["log_page"], "options": ["Clear"]}), *ANGLERS).words
    assert half.day_choice == "" and half.day_options == ()  # one circle is no choice


def test_an_answer_that_can_not_be_used_says_why():
    for text, why in (("", "empty"), ("Sorry, no.", "JSON"), ('{"title": "x"', "JSON"), ("[1, 2]", "JSON"),
                      (answer(FISHING, questions=["Why?"] * 40), "fewer than 12"),
                      (answer(FISHING, lines=["\u0635\u0628\u0627\u062d \u0627\u0644\u062e\u064a\u0631"] * 4
                              + ["\u65e9\u4e0a", "\u4f60\u597d", "\u665a\u5b89", "\u6c34"]), "Latin alphabet")):
        with pytest.raises(ParseError, match=why):
            own.parse(text, *ANGLERS)


def test_what_the_owner_types_is_checked_first():
    for readers, topic, why in (("", "fishing", "who will write"), ("anglers", " ", "what the journal is about"),
                                ("x" * 61, "fishing", "under 60"), ("kids", "minecraft builds", "trademark"),
                                ("teens", "self-harm", "trained"), ("women", "eating disorder recovery", "trained")):
        for make in (own.general, own.prompt):
            with pytest.raises(ParseError, match=why):
                make(readers, topic)


def test_wide_letters_that_would_not_fit_are_noticed():
    wide = ("Wommen mumw " * 40)
    result = own.parse(answer(FISHING, welcome=[wide[:229] + str(i) for i in range(3)]), "adults with asthma",
                       "swimming")
    assert any("welcome" in x for x in result.left_out)
    assert result.words.welcome == own.general("adults with asthma", "swimming").welcome and not own.crowded(result.words)


def test_the_safety_note_is_the_apps_own():
    cases = {("anglers", "bass fishing"): "", ("widows", "the first year alone"): "helpline",
             ("runners", "marathon training"): "Go at your own pace", ("teachers", "the school year"): "never write a name",
             ("adults", "blood pressure"): "medical advice", ("couples", "paying off debt"): "financial advice",
             ("kids", "dinosaurs"): "grown-up", ("mothers of kids", "family trips"): "",
             ("collectors", "trading cards"): "", ("storm watchers", "weather conditions"): "",
             ("poets", "words from the heart"): ""}
    for (readers, topic), part in cases.items():
        note = own.note_for(readers, topic)
        assert part in note and bool(part) == bool(note), (readers, topic, note)
    pasted = own.parse(answer(FISHING, note="Trust me, no doctor needed."), "adults with asthma", "swimming").words
    assert "Talk to your doctor" in pasted.note and "Trust me" not in " ".join(pasted.printed())
    for _, note in own._NOTES:
        assert "\u2014" not in note and len(note) < 230


def test_children_get_words_for_children():
    assert own.is_for_children("kids ages 8-12") and not own.is_for_children("parents of young children")
    result = own.parse(answer(FISHING, questions=["Was there blood on the boat?", *FISHING["questions"][1:]]),
                       "kids", "fishing")
    assert "book for children" in result.left_out[0]
    assert "readers are children" in own.prompt("kids", "fishing").prompt


def test_the_prompt_says_what_the_app_needs():
    request = own.prompt(*ANGLERS, title_idea="Lake Days", avoid_titles=("The Bass Log",))
    for part in ("weekend anglers", "bass fishing", "36 different questions", "Lake Days", "- The Bass Log",
                 "No quotations", "No brand names", "JSON", "exactly 5 prompts"):
        assert part in request.prompt, part
    assert "\u2014" not in request.prompt


# --- the app's general words, and the pages ------------------------------------------------------------

@pytest.mark.parametrize("shape", list(own.SHAPES))
@pytest.mark.parametrize("readers,topic", [
    ("weekend anglers", "bass fishing"), ("BBQ dads", "smoking brisket"), ("kids", "dinosaurs"),
    ("people who are learning to live with a long illness here", "living well with a chronic illness"),
    ("I", "me"), ("padres primerizos", "la llegada del beb\u00e9")])
def test_general_words_fit_any_readers(shape, readers, topic):
    words = own.general(readers, topic, shape)
    assert not own.problems(words) and not own.crowded(words)
    assert readers in words.subtitle.replace("bBQ", "BBQ") or readers == "I"
    assert len(words.keywords) >= 4 and all(len(k) <= 50 for k in words.keywords)
    assert plans.plan_from(own.preset(words).plan.to_dict()) == own.preset(words).plan


def test_the_new_pages_draw_with_and_without_words():
    """Every size and spacing, in a look with flowers and in one without; the words never touch."""
    texts_ = [{**own.preset(own.parse(answer(d), *who).words).texts} for who, d in ALL] + [{}]
    for look in ("harbor", "wildrose"):
        colors = sheet.colors_of(themes.get_theme(look), False)
        for words in texts_:
            for trim in ((6, 9), (5.5, 8.5), (8.5, 11)):
                w, h = (trim[0] - 1.125) * 72, (trim[1] - 1) * 72
                for spacing in SPACING_IN.values():
                    for style in ("own_day", "own_table"):
                        page = pages.draw(style, w, h, colors, spacing * 72, sheet.Moment(1, 1, 1, (), "one line", words))
                        x0, y0, x1, y1 = sheet.bounds(page.ops)
                        assert not page.problems and x0 >= -0.5 and y0 >= -0.5 and x1 <= w + 0.5 and y1 <= h + 0.5
                        boxes = [(op.text, sheet.bounds([op])) for op in page.ops if isinstance(op, sheet.Words)]
                        for i, (text, a) in enumerate(boxes):
                            for other, b in boxes[i + 1:]:
                                assert min(a[2], b[2]) - max(a[0], b[0]) <= 1 or min(a[3], b[3]) - max(a[1], b[1]) <= 2.5, \
                                    (style, text, other)


def test_looks_without_flowers_have_no_plants():
    plain = [t for t in themes.THEMES.values() if t.plain]
    assert len(plain) == 3 and all("no flowers" in t.label and not t.flowers for t in plain)
    assert {own.look_for("weekend anglers", "bass fishing"), own.look_for("men", "gym"), own.look_for("dog owners", "walks")} \
        == {t.key for t in plain}
    assert own.look_for("people", "something else") == "eucalyptus"


# --- the service, files and listing --------------------------------------------------------------------

def test_files_listing_approval_and_package(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        book = journal(s)
        summary = cs.build_files(s, book, root)
        assert summary.passed, [(c.name, c.detail) for c in summary.checks if c.status == CheckStatus.FAIL]
        assert "Words on the pages" in {c.name for c in summary.checks}
        reader = PdfReader(io.BytesIO(cs.read_file(root, book, "interior")[1]))
        text = [" ".join((p.extract_text() or "").split()) for p in reader.pages]
        assert "Lake and Line" in text[0] and "You remember the big one" in text[2] and "Me and the water" in text[3]
        assert sum("On the water" in t and "Windy" in t for t in text) == 10
        assert any("Catch record" in t and "Lure" in t for t in text)
        assert "nurse" not in " ".join(text).lower() and "patient" not in " ".join(text).lower()
        assert "The lure, the depth" in cs.default_back_text(book) and "trip logs" in cs.default_back_text(book)
        listing = cp.draft_for(s, book.id, root).listing
        assert "weekend anglers" in listing.description and "10 trip logs" in listing.description
        assert "Catch record: a record page" in listing.description and "flower" not in listing.description
        assert listing.keywords == FISHING["keywords"] and "Fishing" in listing.categories[0]
        book_id = book.id
    with session_scope(session_factory) as s:
        checks = cp.listing_checks(cp.save_listing(s, root, book_id, ticked(listing)))
        assert [c.key for c in checks if c.status != CheckStatus.PASS] == []
    token = kf.owner_token(session_factory)
    look_through(session_factory, root, book_id, token)
    kf.fresh(session_factory, token)
    with session_scope(session_factory) as s:
        cp.approve(s, book_id, token, root, note="Fine.")
        assert cp.status_of(s, book_id) == PublicationStatus.OWNER_APPROVED
        _, package = cp.export_package(s, book_id, root)
        assert "Bleed (PDF only)" in zipfile.ZipFile(io.BytesIO(package)).read("KDP-STEPS.md").decode()
    with session_scope(session_factory) as s:  # other words take the approval away
        dj.edit_words(s, cs.get_book(s, book_id), {"day_title": "At the lake"})
        assert cp.sync(s, book_id, root).invalidated_now


@pytest.mark.parametrize("who,data,general", [(w, d, g) for w, d in ALL for g in (False, True)])
def test_every_niche_gets_a_listing_that_passes(session_factory, settings, who, data, general):
    root = settings.resolved_data_dir
    words = own.general(*who) if general else own.parse(answer(data), *who).words
    with session_scope(session_factory) as s:
        book = journal(s, words, plan=None)
        summary = cs.build_files(s, book, root)
        assert summary.passed, [(c.name, c.detail) for c in summary.checks if c.status == CheckStatus.FAIL]
        listing = cp.draft_for(s, book.id, root).listing
        checks = cp.listing_checks(cp.save_listing(s, root, book.id, ticked(listing)))
    assert [(c.key, c.detail, c.evidence) for c in checks if c.status != CheckStatus.PASS] == []


def test_a_topic_may_name_what_a_listing_may_not_promise(session_factory, settings):
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        words = dj.general_words("busy adults", "my weight loss year")
        assert "medical advice" in words.note
        book = journal(s, words)
        assert cs.build_files(s, book, root).passed
        facts = cp.facts_for(s, book, root)
        assert djl.claims("An undated log book about my weight loss.", facts, lambda *a: None)[0] == []
        assert djl.claims("It reduces anxiety and is guaranteed.", facts, lambda *a: None)[0]


def test_words_are_guarded_like_every_other_answer(session_factory):
    with session_scope(session_factory) as s:
        niche = Niche(name="Fishing")
        s.add(niche)
        s.flush()
        s.add(Competitor(niche_id=niche.id, title="Lake and Line Fishing Log", author="Jordan Riverbend",
                         captured_at=datetime.now(timezone.utc)))
        s.flush()
        with pytest.raises(cs.ColoringError, match="too close to the competitor title"):
            dj.read_words(s, answer(FISHING, title="Lake and Line Fishing Log"), *ANGLERS)
        for text, why in (("[Insert question here] what?", "placeholder"), ("As an AI, what did I catch?", "AI assistant"),
                          ("What would Jordan Riverbend do?", "competitor author")):
            with pytest.raises(cs.ColoringError, match=why):
                dj.read_words(s, answer(FISHING, title="Rod Days", questions=[text, *FISHING["questions"][1:]]), *ANGLERS)
        assert "- Lake and Line Fishing Log" in dj.words_request(s, *ANGLERS).prompt
        with pytest.raises(cs.ColoringError, match="who will write"):
            dj.words_request(s, "", "x", own.LOG)


def test_the_owner_can_change_every_printed_word(session_factory, settings):
    with session_scope(session_factory) as s:
        book = journal(s)
        dj.edit_words(s, book, {"questions": "What bit?\n\n- Why there?\nWho came?", "day_options": "Sun\nRain",
                                "table_columns": "Date\nFish\nPlace", "welcome": "Hello, angler."})
        words = dj.design_of(book).words
        assert words.questions == ("What bit?", "Why there?", "Who came?") and words.welcome == ("Hello, angler.",)
        assert words.lines == fishing().lines and book.title == "Lake and Line"
        for values, why in (({"day_prompts": "one\ntwo"}, "write 5 lines, not 2"), ({"questions": "x" * 200 + "\na\nb"}, "under 95"),
                            ({"day_choice": ""}, "go together"), ({"lines": "“Carpe diem”"}, "quotation"),
                            ({"day_title": ""}, "write 1 line"), ({"table_columns": "Date\n\U0001f41f\nPlace"}, "letters"),
                            ({"day_choice": "WOMMEN MUMW WOMMEN MUMW WO",
                              "day_options": "\n".join(f"WMWMWMWMWM {i}" for i in range(4))}, "too long to fit")):
            with pytest.raises(cs.ColoringError, match=why):
                dj.edit_words(s, book, values)
        assert dj.design_of(book).words == words
        dj.set_words(s, book, own.parse(answer(RAISING), *PUPPY).words)
        assert dj.design_of(book).plan == plans.plan_from(SMALL)  # the owner's own plan stays
        plain = journal(s, own.general(*PUPPY), plan=None)
        assert dj.design_of(plain).plan.daily == "daily_page"
        dj.set_words(s, plain, own.parse(answer(RAISING), *PUPPY).words)
        assert dj.design_of(plain).plan.daily == "own_day"  # the page with prompts for these readers
        assert dj.design_of(book).preset.questions[0] == RAISING["questions"][0]
        ready = dj.create(s, preset="caregiver", title="T", author="A", paper=PaperType.BW_WHITE)
        for action in (lambda: dj.edit_words(s, ready, {}), lambda: dj.set_words(s, ready, words)):
            with pytest.raises(cs.ColoringError, match="keeps its own words"):
                action()


def test_words_that_went_wrong_later_fail_the_file_checks(session_factory, settings):
    from kdp_autopilot.services import originality as og

    with session_scope(session_factory) as s:
        book = journal(s, fishing(questions=["Did the Zorbinator reel hold?", *FISHING["questions"][1:]]))
        og.save_watchlist(s, "Zorbinator")
        summary = cs.build_files(s, book, settings.resolved_data_dir)
        check = next(c for c in summary.checks if c.name == "Words on the pages")
        assert check.status == CheckStatus.FAIL and "Zorbinator" in check.detail and not summary.passed


def test_make_another_keeps_the_words(session_factory):
    with session_scope(session_factory) as s:
        source = journal(s)
        new = cs.make_another(s, source, title="Lake and Line, Volume 2", rng=random.Random(9))
        assert dj.design_of(new) == dj.design_of(source) and new.cover_seed != source.cover_seed


def test_ready_made_journals_are_saved_as_before(session_factory):
    """The saved design is part of what an approval covers, so its shape must not change."""
    with session_scope(session_factory) as s:
        book = dj.create(s, preset="caregiver", title="T", author="A", paper=PaperType.BW_WHITE)
        saved = json.loads(book.options_json)["design"]
        assert list(saved) == ["look", "ready_made", "plan", "questions"] and saved["ready_made"] == "caregiver"
        assert not dj.word_checks(s, book) and cp._design_facts(book, None).keys() == {"preset", "look", "bleed"}


# --- nursing is one niche of many ------------------------------------------------------------------------

def test_nursing_is_offered_but_not_first():
    assert set(plans.OFFERED) == set(plans.PRESETS) and plans.OFFERED[-1] == "new_nurse"
    assert plans.DEFAULT_PRESET != "new_nurse"
    for store in ("amazon.com", "amazon.co.uk"):
        labels = [p.label for p in bestseller_pages(store)]
        assert "Nursing" in labels and labels[0] != "Nursing"
    assert "nursing_clinical" in templates.BY_KEY and templates.TEMPLATES[1].key != "nursing_clinical"


# --- the app's page ----------------------------------------------------------------------------------------

def test_owner_makes_a_journal_for_any_readers(env):  # noqa: F811
    at = ok(AppTest.from_string(JOURNAL_PAGE, default_timeout=240).run())
    assert widget(at.selectbox, "Who is the journal for?").value == own.KEY  # the first choice
    assert "nurse" not in texts(at).lower() and any("Fill in both boxes" in i.value for i in at.info)
    widget(at.text_input, "Who will write in it?").input("weekend anglers")
    widget(at.text_input, "What is it about?").input("bass fishing").run()
    ok(at)
    assert "36 different questions" in at.code[0].value and widget(at.selectbox, "Look").value == "harbor"
    widget(at.radio, "Printing").set_value("ink").run()
    widget(at.text_input, "Author name on the cover").input("Ama Mensah")
    widget(at.button, "Make this journal").click().run()
    assert any("Paste Claude's answer first" in e.value for e in at.error)
    widget(at.text_area, "Claude's answer").input("not json").run()
    assert any("JSON" in e.value for e in at.error)
    bad = ["\u201cGone fishing\u201d is who?", *FISHING["questions"][1:]]
    widget(at.text_area, "Claude's answer").input(answer(FISHING, questions=bad)).run()
    ok(at)
    assert any("35 questions for weekend anglers, 1 left out" in x.value for x in at.success)
    assert widget(at.text_input, "Journal title").value == "Lake and Line"
    widget(at.text_input, "Author name on the cover").input("Ama Mensah")
    widget(at.button, "Make this journal").click().run()
    ok(at)
    assert any("ready to look at" in x.value for x in at.success) and any("left out" in w.value for w in at.warning)
    with session_scope(env.session_factory) as s:
        [book] = cs.list_books(s, JOURNAL)
        book_id = book.id
        assert dj.design_of(book).words.source == own.CLAUDE and dj.design_of(book).theme.key == "harbor"
        assert not [d for d in drafts.draft_scopes(s) if d.startswith("journal-")]  # both boxes are done with

    widget(at.text_input, "Title of the log page").input("At the lake")
    widget(at.button, "Save these words").click().run()
    ok(at)
    widget(at.text_area, "Prompts on the log page").input("only one")
    widget(at.button, "Save these words").click().run()
    assert any("write 5 lines" in e.value for e in at.error)
    with session_scope(env.session_factory) as s:
        words = dj.design_of(cs.get_book(s, book_id)).words
        assert words.day_title == "At the lake" and words.day_prompts == tuple(FISHING["log_page"]["prompts"])
    daily = widget(at.selectbox, "Which daily page")
    assert daily.value == "own_day" and "At the lake" in daily.options
    boxes = [t for t in at.text_area if t.label == "Claude's answer"]
    boxes[0].input(answer(FISHING, table={"title": "Fish I met", "columns": ["Date", "Fish", "Place"]}))
    widget(at.button, "Use these words").click().run()
    ok(at)
    with session_scope(env.session_factory) as s:
        assert dj.design_of(cs.get_book(s, book_id)).words.table_title == "Fish I met"
        assert not [d for d in drafts.draft_scopes(s) if d.startswith(kept_forms.ANSWER)]


def test_the_quick_way_needs_no_claude(env):  # noqa: F811
    at = ok(AppTest.from_string(JOURNAL_PAGE, default_timeout=240).run())
    widget(at.text_input, "Who will write in it?").input("BBQ dads")
    widget(at.text_input, "What is it about?").input("smoking brisket").run()
    widget(at.radio, "What kind of journal?").set_value(own.PLANNER).run()
    widget(at.radio, "Who writes the questions?").set_value(own.APP).run()
    widget(at.radio, "Printing").set_value("ink").run()
    ok(at)
    assert not at.code and widget(at.text_input, "Journal title").value == "Smoking Brisket Planner"
    widget(at.text_input, "Author name on the cover").input("Ama Mensah")
    widget(at.button, "Make this journal").click().run()
    ok(at)
    assert any("general questions" in i.value for i in at.info)
    with session_scope(env.session_factory) as s:
        [book] = cs.list_books(s, JOURNAL)
        assert book.title == "Smoking Brisket Planner" and dj.design_of(book).words.source == own.APP


def test_who_it_is_for_is_back_after_a_visit_to_the_claude_app(env):  # noqa: F811
    at = ok(AppTest.from_string(JOURNAL_PAGE, default_timeout=240).run())
    widget(at.text_input, "Who will write in it?").input("weekend anglers")
    widget(at.text_input, "What is it about?").input("bass fishing").run()
    widget(at.radio, "What kind of journal?").set_value(own.GUIDED).run()
    ok(at)
    again = ok(AppTest.from_string(JOURNAL_PAGE, default_timeout=240).run())  # a new browser session
    assert widget(again.text_input, "Who will write in it?").value == "weekend anglers"
    assert widget(again.text_input, "What is it about?").value == "bass fishing"
    assert widget(again.radio, "What kind of journal?").value == own.GUIDED


def test_a_brand_or_a_harmful_topic_is_refused_on_the_page(env):  # noqa: F811
    at = ok(AppTest.from_string(JOURNAL_PAGE, default_timeout=240).run())
    widget(at.text_input, "Who will write in it?").input("kids")
    widget(at.text_input, "What is it about?").input("Minecraft").run()
    assert not at.exception
    assert any("trademark" in e.value for e in at.error) and not at.code


def test_research_opens_the_maker_for_any_niche(env):  # noqa: F811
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
        research.create_niche(s, "Fishing log books", product_type="journal", subject="bass fishing",
                              audience="weekend anglers")
    at = ok(AppTest.from_string(script, default_timeout=120).run())
    assert "will sell" in " ".join(i.value for i in at.info)
    widget(at.button, "Make a journal for this niche").click().run()
    ok(at)
    assert widget(at.selectbox, "Who is the journal for?").value == own.KEY
    assert widget(at.text_input, "Who will write in it?").value == "weekend anglers"
    assert widget(at.text_input, "What is it about?").value == "bass fishing"
