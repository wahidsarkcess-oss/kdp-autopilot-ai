"""Named word lists: one theme for each word search, on any topic."""

import random

import pytest

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.makers import puzzle_book as pb
from kdp_autopilot.makers import wordlists as wl
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services.coloring import PUZZLE, ColoringError
from tests.test_maker_ui import PUZZLE_PAGE, AppTest, env, ok, widget  # noqa: F401  (env is a fixture)

ANSWER = """Here are your lists:
1. **Famous rivers**: Nile, Volta, Amazon, Danube, Ganges, Mekong, Thames, Niger
2. **Kitchen garden**: tomato, okra, basil, spinach, pepper, onion, carrot,
cabbage, Bitter Leaf
"""


def _book(session, own, **kw):
    options = {"styles": ["word_search"], "designs": 6, "themes": ["animals"], "rng": random.Random(3)} | kw
    return cs.create_book(session, kind=PUZZLE, title="Garden and River Words", author="W. Test", custom_words=own, **options)


def test_claudes_answer_is_read_with_its_usual_marks():
    rows, dropped = wl.read_named(ANSWER)
    assert dropped == []
    assert [wl.named(r)[0] for r in rows if wl.named(r)[1]] == ["Famous rivers", "Kitchen garden"]
    assert "BITTERLEAF" in rows[-1] and "CABBAGE" in rows[-1]


def test_each_puzzle_takes_its_own_list_in_order(session_factory):
    with session_scope(session_factory) as session:
        book = _book(session, ANSWER.split("\n", 1)[1])
        pages = cs.pages_of(book)
        assert [p.theme for p in pages] == ["own:Famous rivers", "own:Kitchen garden"] * 3  # the ticked built-in list is not mixed in
        content = cs.puzzle_content(book)
        for page in content.pages:
            words = pb.words_for(page, content.custom_words)
            shown = pb.pz.word_search(page.seed, content.level, words).words
            assert set(shown) <= set(words) and len(shown) >= 4
        assert pb.subtitle_for(content.pages[0], "easy").endswith("Famous rivers")
        assert cs.lists_text(cs.options_of(book)["custom_words"]).startswith("Famous rivers: NILE, VOLTA")


def test_words_in_two_lists_are_named(session_factory):
    with session_scope(session_factory) as session:
        book = _book(session, ANSWER.split("\n", 1)[1].replace("onion", "Nile"))
        assert "NILE (Famous rivers, Kitchen garden)" in cs.list_hints(book)[0]


def test_a_copy_and_a_change_back_to_loose_words(session_factory):
    with session_scope(session_factory) as session:
        book = _book(session, ANSWER.split("\n", 1)[1])
        text = cs.lists_text(cs.options_of(book)["custom_words"])
        before = book.pages_json
        cs.set_word_lists(session, book, [], text)
        assert book.pages_json == before  # nothing changed, so no puzzle is made again
        cs.set_word_lists(session, book, ["animals"], "")
        assert {p.theme for p in cs.pages_of(book)} == {"animals"}


@pytest.mark.parametrize("own,phrase", [
    ("Rivers: Nile, Volta", "at least 6 words"),
    ("Rivers: N1le, Volta, Amazon, Danube, Ganges, Mekong, Thames", "N1le"),
    ("Long: understanding, extraordinary, responsibility, acknowledgment, representative, administrative", "short words"),
])
def test_lists_that_cannot_work_are_refused(session_factory, own, phrase):
    with session_scope(session_factory) as session, pytest.raises(ColoringError, match=phrase):
        _book(session, own, level="easy")


def test_a_whole_book_with_named_lists_is_built(session_factory, tmp_path):
    with session_scope(session_factory) as session:
        book = _book(session, ANSWER.split("\n", 1)[1])
        made = cs.build_files(session, book, tmp_path / "files")
        assert made is not None and list((tmp_path / "files").rglob("*.pdf"))


def test_the_prompt_asks_for_the_format_the_app_reads():
    text = cs.word_lists_prompt("Ghana", 25, readers="older adults")
    assert "exactly 25 lists" in text and "Ghana" in text and "Theme name: word, word, word" in text


def test_the_puzzle_page_writes_the_prompt(env):  # noqa: F811
    at = ok(AppTest.from_string(PUZZLE_PAGE, default_timeout=60).run())
    widget(at.text_input, "Topic of the book").input("Rivers of Africa").run()
    ok(at)
    assert "Rivers of Africa" in at.code[0].value and "30" in at.code[0].value
