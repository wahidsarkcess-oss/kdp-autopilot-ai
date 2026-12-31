"""The new screens: a kind of book, the outline, the report, an editing round, pictures and the page of its own."""

from __future__ import annotations


from streamlit.testing.v1 import AppTest

from kdp_autopilot.bookcraft import kinds as bk
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import editorial as el
from kdp_autopilot.services import quick_book as qb
from tests.test_create_book_ui import SCRIPT, env, ok, widget  # noqa: F401 - env is a fixture
from tests.test_editorial import KIND, begin, body_of, own_line, text_of, write
from tests.test_quick_book import CHAPTER_TITLES, plan_json
from tests.test_sample_books import SAMPLES, edit, walk

PAGE = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import editorial_panel
editorial_panel.render_page(bootstrap())
"""


def words(at: AppTest) -> str:
    return " ".join(str(e.value) for kind in (at.markdown, at.caption, at.info, at.warning, at.success) for e in kind)


def start(env) -> str:  # noqa: F811
    with session_scope(env.session_factory) as session:
        return qb.start_book(session, topic="Small garden ponds", accept_unscored=True).id


def test_every_kind_of_book_can_be_chosen(env):  # noqa: F811
    start(env)
    at = ok(AppTest.from_string(SCRIPT, default_timeout=60).run())
    seen = set()
    for key, spec in bk.KINDS.items():
        widget(at.selectbox, "Kind of book").set_value(key).run()
        ok(at)
        prompt = at.code[0].value
        assert f"Kind of book: {spec.label}" in prompt and spec.plan_rules[:40] in prompt
        assert prompt.startswith("You are helping an independent author")  # the fixed rules come along
        seen.add(prompt)
    assert len(seen) == len(bk.KINDS)
    for key, made in bk.MADE.items():
        widget(at.selectbox, "Kind of book").set_value(key).run()
        ok(at)
        assert not at.code and made.label in words(at)


def test_a_guide_from_plan_to_report(env):  # noqa: F811
    pid = start(env)
    at = ok(AppTest.from_string(SCRIPT, default_timeout=60).run())
    widget(at.selectbox, "Kind of book").set_value("guide").run()
    widget(at.text_input, "Who is it for? (optional)").input("renters with a balcony").run()
    assert "renters with a balcony" in at.code[0].value
    widget(at.number_input, "Number of chapters").set_value(len(CHAPTER_TITLES)).run()
    widget(at.number_input, "Words in each").set_value(300).run()
    widget(at.text_area, "Paste Claude's answer here").input(plan_json()).run()
    widget(at.button, "Save the plan").click().run()
    ok(at)

    # The outline comes first, and can be changed.
    assert "Look at the outline before Claude writes" in words(at) and not at.code
    widget(at.text_input, "Title").input("Where a pond can stand").run()
    widget(at.button, "Save the outline").click().run()
    ok(at)
    widget(at.button, "The outline is good: start writing").click().run()
    ok(at)
    assert "# Where a pond can stand" in at.code[0].value
    with session_scope(env.session_factory) as session:
        assert cr.stored(session, pid).kind == "guide"
        titles = [c.title for c in bf.get_project(session, pid).manuscript.chapters]
    widget(at.text_area, "Paste Claude's answer here").input("\n\n".join(f"# {t}\n\n{body_of(t)}" for t in titles)).run()
    widget(at.button, "Save these chapters").click().run()
    ok(at)

    # Step 4 starts with the answer to one question and what to do about it.
    assert "Is it ready?" in words(at) and "**Next:**" in words(at) and "Quality score" in words(at)
    assert "Publication-ready" not in words(at)


def test_an_editing_round_in_the_page(env):  # noqa: F811
    pid = begin(env.session_factory, KIND)
    write(env.session_factory, pid)
    at = AppTest.from_string(PAGE, default_timeout=60).run()
    ok(at)
    assert "Practical guide" in words(at)
    box = widget(at.text_area, "Paste Claude's edits here")
    sentence = own_line(CHAPTER_TITLES[0])
    box.input(f"=== RATINGS ===\ncontent: 7 | {sentence}\n=== FIX 1 | chapter 1 | language ===\nFIND: {sentence}\nREPLACE: We measured the edge twice.\nWHY: shorter\n").run()
    widget(at.button, "Show me the changes").click().run()
    ok(at)
    assert "We measured the edge twice" in words(at)
    widget(at.button, "Put the ticked changes in").click().run()
    ok(at)
    with session_scope(env.session_factory) as session:
        assert "We measured the edge twice." in text_of(session, pid, 0)
        assert el.report(session, pid).read_share == 1.0


def test_the_picture_panel_asks_for_three_pages_at_a_time(env):  # noqa: F811
    pid = walk(env.session_factory, "otter")
    edit(env.session_factory, pid, "otter")
    at = ok(AppTest.from_string(SCRIPT, default_timeout=60).run())
    assert "Pictures: 0 of 12 pages have one" in words(at)
    widget(at.text_area, "Paste Claude's drawings here").input((SAMPLES / "otter" / "draw1.txt").read_text()).run()
    widget(at.button, "Save the drawings").click().run()
    ok(at)
    assert "Pictures: 3 of 12 pages have one" in words(at)
    assert "(Mud nose)" in at.code[0].value


def test_books_from_before_open_on_the_page_as_advice(env):  # noqa: F811
    with session_scope(env.session_factory) as session:
        pid = qb.start_book(session, topic="Small garden ponds", accept_unscored=True).id
    options = qb.PlanOptions(chapters=len(CHAPTER_TITLES), words_per_chapter=400)
    with session_scope(env.session_factory) as session:
        qb.apply_plan(session, pid, qb.plan_request(session, pid, options), plan_json(), options=options)
    write(env.session_factory, pid)
    at = ok(AppTest.from_string(PAGE, default_timeout=60).run())
    assert "Most checks only advise here" in words(at)


def test_no_books_yet(env):  # noqa: F811
    ok(AppTest.from_string(PAGE, default_timeout=60).run())


def test_two_books_with_one_title_can_both_be_opened(env):  # noqa: F811
    pids = [begin(env.session_factory, KIND) for _ in range(2)]
    write(env.session_factory, pids[0])
    at = ok(AppTest.from_string(SCRIPT, default_timeout=60).run())
    shown = []
    for pid in pids:
        widget(at.selectbox, "Book").set_value(pid).run()
        ok(at)
        shown.append("Is it ready?" in words(at))
    assert shown == [True, False]
