"""The days of a story: who is away, who is there, and which calendar can't be right."""

from __future__ import annotations

import pytest

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks.base import BookText, ChapterText
from kdp_autopilot.verify import story, timeline
from kdp_autopilot.verify.model import BLOCKER, WARNING
from tests.test_sample_books import SAMPLES


def book(*chapters: str, kind: str = "novel") -> BookText:
    rows = tuple(ChapterText(n, text.split("\n")[0].lstrip("# "), text, 500) for n, text in enumerate(chapters, 1))
    return BookText(title="A test", subtitle=None, kind=k.get(kind), craft=None, chapters=rows, chapter_ids=tuple(range(1, len(rows) + 1)), missing=(), points={}, target_reader="", age_range=None,
                    outcomes=(), sources=(), pictures={}, clinical=False)


def ferry(**changed: tuple[str, str]) -> BookText:
    """The novella as it was written, with a few words of some chapters changed."""
    texts = []
    for n in range(1, 13):
        text = (SAMPLES / "ferry" / f"ch{n:02d}.md").read_text().split('{"chapters"')[0]
        if (c := changed.get(f"ch{n}")) is not None:
            assert c[0] in text, c[0]
            text = text.replace(*c)
        texts.append(text)
    return book(*texts)


def found(b: BookText, check: str):
    return [p for p in timeline.problems(b) if p.check == check]


def test_the_novella_has_somebody_who_left_and_is_still_there():
    """The benchmark: Mrs. Abernathy takes a single ticket until Sunday, and sits in the hall on Thursday."""
    p, = found(ferry(), "timeline_absent")
    assert p.severity == BLOCKER and p.title == "Mrs. Abernathy is away until Sunday, but is there on Thursday"
    assert (p.chapter, p.other_chapter) == ("Any Other Business", "Things People Tell a Window")
    assert p.quote == "Mrs. Abernathy was in the second row in a hat." and "fetching me back in the car on Sunday" in p.other
    assert "on Saturday" in p.items[0] and "The Last Crossing" in p.items[0]
    assert "Things People Tell a Window" in p.fix and p.keeps
    assert {p.check for p in timeline.problems(ferry())} == {"timeline_absent"}  # and nothing else is claimed about a book that is right


def test_it_is_gone_when_either_place_is_put_right():
    line = "He's fetching me back in the car on Sunday, over that thing."
    assert not found(ferry(ch3=(line, "He's fetching me back in the car tonight.")), "timeline_absent")
    sunday = ferry(ch3=(line, "I'll be back on Thursday."))
    assert not found(sunday, "timeline_absent")
    told = ferry(ch6=("Mrs. Abernathy was in the second row in a hat.", "Mrs. Abernathy had changed her mind about her grandson, and was in the second row in a hat."))
    assert not found(told, "timeline_absent")


def test_the_days_of_the_novella_are_followed():
    days = dict(timeline.calendar_of(ferry()))
    assert days["The Flat Note"] == "Monday, Tuesday" and days["Any Other Business"] == "Thursday" and days["The Last Crossing"] == "Saturday"


ONE = "# One\n\nOn Monday I opened the shop.\n\n\"I'm off to my sister's until Friday,\" said Tom. He took his hat.\n"


@pytest.mark.parametrize(("second", "there"), [
    ("On Wednesday I swept the floor. Tom stood at the counter.", True),
    ("On Wednesday I swept the floor. Tom had stood at that counter for years.", False),  # before
    ("On Wednesday I swept the floor and thought of Tom.", False),
    ("On Wednesday a letter came. Tom asked for his coat.", True),
    ("On Wednesday Tom telephoned from the station.", False),  # not here
    ("On Wednesday Tom came back early, with a cold.", False),  # the change of plan is told
    ("On Friday I swept the floor. Tom stood at the counter.", False),  # he is back
    ("On Wednesday I swept the floor. \"Tom stood here,\" said Ann.", False),  # somebody only speaks of him
])
def test_who_is_away_and_who_is_there(second, there):
    assert bool(found(book(ONE, f"# Two\n\n{second}\n"), "timeline_absent")) is there


def test_a_question_or_a_wish_is_no_plan():
    for said in ("\"Will you be away until Friday?\" said Tom.", "\"I wish I could stay away until Friday,\" said Tom.", "\"I may be back on Friday,\" said Ann. \"If I am away until Friday, so be it.\""):
        assert not found(book(f"# One\n\nOn Monday I opened the shop.\n\n{said}\n", "# Two\n\nOn Wednesday Tom stood at the counter. Ann sat down.\n"), "timeline_absent")


def test_somebody_who_died_and_speaks_again_may_be_meant():
    p, = found(book("# One\n\nIt rained. Mr. Hale died in the night.\n", "# Two\n\n\"Good morning,\" said Mr. Hale.\n"), "timeline_dead")
    assert p.severity == WARNING and p.on_purpose and "flashback" in p.detail and p.other.startswith("Mr. Hale died")
    assert not found(book("# One\n\nMr. Hale nearly died of laughing.\n", "# Two\n\n\"Good morning,\" said Mr. Hale.\n"), "timeline_dead")


def test_tomorrow_is_the_wrong_day():
    p, = found(book("# One\n\nOn Wednesday we met at the gate.\n\n\"Tomorrow is Friday,\" said Ann.\n", "# Two\n\nWe met again.\n"), "timeline_weekday")
    assert "Wednesday" in p.title and "Friday" in p.title and p.other
    assert not found(book("# One\n\nOn Thursday we met at the gate.\n\n\"Tomorrow is Friday,\" said Ann.\n", "# Two\n\nWe met again.\n"), "timeline_weekday")


def test_dates_are_held_against_the_calendar():
    p, = found(book("# One\n\nThe bridge opened on Monday, 4 June 1985.\n", kind="nonfiction"), "date_weekday")
    assert "Tuesday" in p.title and p.severity == BLOCKER
    assert not found(book("# One\n\nThe bridge opened on Tuesday, 4 June 1985.\n", kind="nonfiction"), "date_weekday")
    p, = found(book("# One\n\nWe left on Monday, 3 June.\n", "# Two\n\nWe came home on Wednesday, 12 July.\n"), "date_pair")
    assert p.other and p.severity == WARNING
    assert not found(book("# One\n\nWe left on Monday, 3 June.\n", "# Two\n\nWe came home on Friday, 12 July.\n"), "date_pair")


def test_a_memory_does_not_move_the_day():
    rows = timeline.lines(book("# One\n\nOn Tuesday I opened the shop. On Sunday she had fallen down the stairs. I knew it by the look on her face. \"Come on Saturday,\" she said. I had been waiting since Monday.\n"))
    assert {timeline.day_name(r.day) for r in rows if r.day is not None} == {"Tuesday"}


def test_a_collection_has_a_calendar_for_each_story():
    assert not found(book(ONE, "# Two\n\nOn Wednesday Tom stood at the counter.\n", kind="stories"), "timeline_absent")


def test_both_places_are_named_for_people_who_change():
    b = book("# One\n\nAnna was forty years old that spring. We heard Anna laugh, and Anna sang, and we let Anna talk, and so did Anna, and then Anna, and I saw Anna.\n", "# Two\n\nAnna was fifty years old that spring.\n")
    p = next(p for p in story.problems(b) if p.check == "age_changes")
    assert "forty" in p.other and p.other_chapter == "One" and "fifty" in p.quote
