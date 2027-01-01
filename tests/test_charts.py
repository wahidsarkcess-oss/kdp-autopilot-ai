"""Figures and tables against the numbers in the text beside them."""

from __future__ import annotations

from kdp_autopilot.verify import charts
from kdp_autopilot.verify.model import BLOCKER, WARNING
from tests.test_sample_books import SAMPLES
from tests.test_timeline import book

DOTS = "## Waits\n\nMia waited {text} minutes.\n\n```figure\ntype: dots\ntitle: Mia's {n} waits\nunit: minutes\n- 4: 2\n- 7: 3\n- 12: 1\n```\n"
LINE = "## Middle\n\nThe median is {m}. The mean is 20.\n\n```figure\ntype: numberline\ntitle: Pay\nfrom: 10\nto: 50\nstep: 5\n- 13: median\n- 20: mean\n```\n"


def checks(text: str) -> list[str]:
    return [p.check for p in charts.problems(book("# One\n\n" + text, kind="textbook"))]


def test_the_sample_course_book_agrees_with_its_figures():
    texts = [(SAMPLES / "stats" / f"ch{n}.md").read_text() for n in range(1, 4)]
    b = book(*texts, kind="textbook")
    assert charts.problems(b) == [] and charts.compared(b) >= 5


def test_dots_that_are_not_the_values_of_the_text():
    assert checks(DOTS.format(text="4, 7, 7, 12, 4 and 7", n="six")) == []
    assert checks(DOTS.format(text="4, 7, 7, 12, 4 and 8", n="six")) == ["chart_values"]
    assert checks(DOTS.format(text="a few", n="six")) == []  # nothing to compare with


def test_a_label_on_the_wrong_number():
    assert checks(LINE.format(m="13")) == [] and checks(LINE.format(m="15")) == ["chart_label"]


def test_parts_that_do_not_add_up_to_the_title():
    bars = "```figure\ntype: bars\ntitle: How {n} people get home\nunit: people\n- Bus: 8\n- Walk: 5\n```\n"
    assert checks(bars.format(n=13)) == []
    more, = charts.problems(book("# One\n\n" + bars.format(n=12), kind="textbook"))
    fewer, = charts.problems(book("# One\n\n" + bars.format(n=20), kind="textbook"))
    assert more.severity == BLOCKER and fewer.severity == WARNING and "on purpose" in fewer.detail


def test_the_total_of_a_table():
    table = "| Month | Cost |\n|---|---|\n| May | $12.50 |\n| June | $7.50 |\n| Total | ${n} |\n"
    assert checks(table.format(n="20.00")) == [] and checks(table.format(n="21.00")) == ["table_total"]
    assert checks("| Plant | Light |\n|---|---|\n| Basil | 6 |\n| Mint | 4 |\n| Thyme | 6 |\n") == []
