"""Every check of the new quality report, with a text it must catch and a text it must let through."""

from __future__ import annotations

import pytest

from kdp_autopilot.bookcraft import checks as ck
from kdp_autopilot.bookcraft import kinds as bk
from kdp_autopilot.bookcraft import plan as pl
from kdp_autopilot.bookcraft import score as sc
from kdp_autopilot.bookcraft.checks.base import CRITICAL, REGISTRY, BookText, Status
from kdp_autopilot.quality.text import ChapterText

FILLER = ("Fold the towel in three because a thick edge dries last, and hang it where air can reach both sides. "
          "On a damp day, for example, a towel on a hook needs about twelve hours, while one spread over a rail needs six. ")


def book(kind: str, *chapters: tuple[str, str], craft: pl.Craft | None = None, **over) -> BookText:
    texts = tuple(ChapterText(i, title, f"# {title}\n\n{body}") for i, (title, body) in enumerate(chapters, 1))
    values = dict(title="A Dry Towel Every Morning", kind=bk.get(kind), chapters=texts, craft=craft, chapter_ids=tuple(range(1, len(texts) + 1)),
                  target_reader="People who share one bathroom with a large family") | over
    return BookText(**values)


def result(key: str, made: BookText):
    ck.run(made)  # loads every check
    return next(r for r in ck.run(made, {key}) if r.key == key)


# key, kind, a chapter that must be caught, a chapter that must pass (None: nothing to judge or tested elsewhere)
CASES = [
    ("source_markers", "nonfiction", FILLER + "Towels last nine years [SOURCE NEEDED: towel life].", FILLER),
    ("made_up_authority", "nonfiction", FILLER + "Studies show that 73% of people dry their hands badly.", FILLER),
    ("made_up_authority", "self_help", FILLER + "Experts agree that a dry towel changes your mood.",
     FILLER + 'An advert that says "nine out of ten customers are happy" should make you ask how many were asked, and by whom.'),
    ("credentials", "business", FILLER + "In my twenty years as a consultant I have helped hundreds of clients.", FILLER),
    ("promises", "self_help", FILLER + "This method is guaranteed to cure your anxiety in seven days.", FILLER),
    ("arithmetic", "textbook", FILLER + "Add them up: 12 + 13 + 14 = 40.", FILLER + "Add them up: 12 + 13 + 14 = 39, and 39 ÷ 3 = 13."),
    ("arithmetic", "nonfiction", FILLER + "The shop keeps 15% of 80 = 14 dollars.", FILLER + "The shop keeps 15% of 80 = 12 dollars."),
    ("safe_for_children", "childrens", "Bear climbed on the stove and struck a match all by himself.", "Bear blew on his soup until it was cool."),
    ("read_aloud", "childrens", None, "Tap, tap, tap.\n\"Who is there?\" said Bear.\nTap, tap, tap."),
    ("grammar", "nonfiction", "He went to the the shop .  it was shut.He had a apple and an banana. " + "She had an pear ,and a orange. " * 3 + FILLER, FILLER),
    ("spelling", "nonfiction", FILLER + "The towle was accidently droped in the watter and recieved a stian. " * 2, FILLER),
    ("worn_phrases", "nonfiction", "In today's fast-paced world, let's delve into the rich tapestry of towels. It is a testament to craft. "
     "This game-changer will unlock and elevate your bathroom journey. It's important to note that towels are more than cloth. " + FILLER * 3, FILLER * 3),
    ("empty_sentences", "nonfiction", "There are many things to consider. It is important to think about everything. Every situation is different. "
     "Success takes time. There are many ways to do this. Everyone is unique. It really is very, very simple, and basically just quite easy. " * 6, FILLER * 6),
    ("steps", "guide", FILLER * 3, FILLER + "\n\n1. Shake the towel twice.\n2. Fold it in three.\n3. Hang it over the rail.\n4. Turn it at noon.\n"),
    ("safety_first", "guide", "Rewire the lamp.\n\n1. Cut the mains cable.\n2. Join the wiring by hand.\n3. Push the electrical plug in.\n",
     "> **Warning:** Unplug the lamp first. Mains electricity can kill.\n\n1. Unplug it.\n2. Open the electrical plug.\n3. Check the wiring.\n"),
    ("room_to_write", "workbook", "What dries first in your house? Why? Write down three reasons and a plan for the week. " * 3,
     "What dries first in your house?\n\n[lines: 4]\n\nWhy?\n\n[lines: 4]\n"),
    ("tools", "business", FILLER * 3, FILLER + "\n\n| Task | Who | When |\n|---|---|---|\n| Wash | Ana | Friday |\n"),
    ("buzzwords", "business", "We leverage synergy to move the needle and circle back on the low-hanging fruit in a best-in-class paradigm shift. " * 3, FILLER),
    ("figures_work", "nonfiction", FILLER + "\n\n```figure\ntype: hologram\ntitle: Towels\n- one\n- two\n```\n",
     FILLER + "\n\n```figure\ntype: steps\ntitle: Drying\n- Shake\n- Hang\n```\n"),
    ("figures_honest", "nonfiction", FILLER + "\n\n```figure\ntype: bars\ntitle: Drying time in homes\n- Hook: 12\n- Rail: 6\n```\n",
     FILLER + "\n\n```figure\ntype: bars\ntitle: Drying time (example)\ncaption: The rail wins.\n- Hook: 12\n- Rail: 6\n```\n"),
    ("tables_fit", "nonfiction", FILLER + "\n\n| a | b | c | d | e | f | g | h |\n|---|---|---|---|---|---|---|---|\n| 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |\n",
     FILLER + "\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"),
    ("placeholders", "nonfiction", FILLER + "Write to [Your Name] at [insert address here].", FILLER),
    ("whole_chapters", "nonfiction", FILLER + "The last thing to remember when you hang a towel is that the", FILLER),
    ("reading_level", "childrens", "Notwithstanding considerable meteorological uncertainty, the anthropomorphic protagonist contemplated evaporation. " * 4,
     "Bear had a wet towel. He hung it up. It was still wet. " * 6),
]


@pytest.mark.parametrize("key,kind,bad,good", CASES, ids=[f"{c[0]}-{c[1]}" for c in CASES])
def test_each_check_catches_the_bad_text_and_passes_the_good(key, kind, bad, good):
    age = {"age_range": "3-6"} if kind in ("childrens", "activity") else {}
    if bad is not None:
        got = result(key, book(kind, ("Drying", bad), ("Hanging", bad.replace("Ana", "Mia"))) if key == "steps" else book(kind, ("Drying", bad), **age))
        assert got.status in (Status.FAIL, Status.WARN), got
        assert got.findings and got.findings[0].message
        if got.severity == CRITICAL:
            assert got.status == Status.FAIL, got
    if good is not None:
        got = result(key, book(kind, ("Drying", good), **age))
        assert got.status in (Status.PASS, Status.SKIP), got


def test_a_check_that_breaks_is_shown_and_hides_nothing(monkeypatch):
    ck.run(book("nonfiction", ("Drying", FILLER)))

    def broken(_):
        raise RuntimeError("no")
    monkeypatch.setitem(REGISTRY, "grammar", REGISTRY["grammar"].__class__(**{**REGISTRY["grammar"].__dict__, "function": broken}))
    made = ck.run(book("nonfiction", ("Drying", FILLER)))
    assert next(r for r in made if r.key == "grammar").detail == "This check could not run (RuntimeError)."
    assert len(made) > 20


# --- whole chapters against each other -----------------------------------------------------------------------------------

def test_a_repeated_passage_is_critical():
    same = "The rail beside the window dries a towel twice as fast as the hook behind the door does. " * 4
    got = result("repeated_passages", book("nonfiction", ("Drying", same + FILLER), ("Hanging", "Open the window. " + same)))
    assert got.status == Status.FAIL and got.severity == CRITICAL


def test_people_must_stay_the_same():
    craft = pl.Craft(kind="novel", characters=[pl.Person(name="Ana", looks="green eyes, black hair", age="34")])
    changed = book("novel", ("One", "Ana rubbed her green eyes. She was thirty-four."), ("Two", "Ana's blue eyes were wet. Ana was 41 years old."), craft=craft)
    got = result("continuity", changed)
    assert got.status == Status.FAIL and any("blue" in f.message + f.quote for f in got.findings)
    kept = book("novel", ("One", "Ana rubbed her green eyes."), ("Two", "Ana's green eyes were wet."), craft=craft)
    assert result("continuity", kept).status == Status.PASS


def test_every_question_needs_its_own_answer():
    unit = "## Practice\n\n1. What is 2 + 2?\n2. What is 3 + 3?\n"
    right = "## Adding\n\n### Practice\n\n1. 4\n2. 6\n"
    assert result("answers_match", book("textbook", ("Adding", unit), ("Answers", right))).status == Status.PASS
    for wrong in ("## Adding\n\n### Practice\n\n1. 4\n", "## Taking away\n\n### Practice\n\n1. 4\n2. 6\n", "Nothing here."):
        got = result("answers_match", book("textbook", ("Adding", unit), ("Answers", wrong)))
        assert got.status == Status.FAIL and got.severity == CRITICAL, wrong


def test_a_scramble_must_use_the_letters_of_its_answer():
    items = "Unscramble each word.\n\n1. TOWLE = ____\n2. Bathroom thing: PSOA = ____\n"
    good = book("activity", ("Scrambles", items), ("Answers", "## Scrambles\n\n1. TOWEL\n2. SOAP\n"), age_range="7-9")
    bad = book("activity", ("Scrambles", items), ("Answers", "## Scrambles\n\n1. TOWEL\n2. SOAPS\n"), age_range="7-9")
    assert result("puzzles_right", good).status == Status.PASS
    assert result("puzzles_right", bad).status == Status.FAIL


def test_a_story_keeps_one_tense():
    past, now = "Ana walked in and sat down. She looked at the towel and sighed. " * 8, "Ana walks in and sits down. She looks at the towel and sighs. " * 8
    assert result("tense", book("novel", ("One", past), ("Two", past), ("Three", now))).status != Status.PASS
    assert result("tense", book("novel", ("One", past), ("Two", past), ("Three", past))).status == Status.PASS


def test_a_multiple_choice_answer_must_name_an_option():
    unit = "## Practice\n\n1. Which is wet?\n   a) Sand\n   b) Water\n   c) Dust\n"
    good = book("textbook", ("Water", unit), ("Answers", "## Water\n\n### Practice\n\n1. b) Water is wet.\n"))
    bad = book("textbook", ("Water", unit), ("Answers", "## Water\n\n### Practice\n\n1. e) None.\n"))
    assert result("answers_match", good).status == Status.PASS
    assert result("answers_match", bad).status == Status.FAIL


def test_same_prompt_twice_in_a_journal():
    got = result("same_prompts", book("journal", ("One", "What did you eat for breakfast today?\n\n[lines: 6]\n\nWho made it for you?\n\n[lines: 6]"),
                                      ("Two", "What did you eat for breakfast today?\n\n[lines: 6]\n\nWhich cup did you use?\n\n[lines: 6]")))
    assert got.status in (Status.FAIL, Status.WARN)


def test_reference_entries_have_the_same_parts():
    craft = pl.Craft(kind="reference", entry_parts=["What it is", "Use"])
    good = "### Hook\n\n**What it is:** a bent nail.\n\n**Use:** hang it.\n\n### Rail\n\n**What it is:** a bar.\n\n**Use:** spread it.\n\n### Ring\n\n" \
           "**What it is:** a hoop.\n\n**Use:** thread it.\n\n### Shelf\n\n**What it is:** a board.\n\n**Use:** stack it.\n"
    assert result("entries", book("reference", ("Fittings", good), craft=craft)).status == Status.PASS
    assert result("entries", book("reference", ("Fittings", good.replace("**Use:** spread it.", "It is nice.")), craft=craft)).status != Status.PASS


def test_a_page_of_a_picture_story_can_hold_too_many_words():
    long = "Bear went to the river and then to the wood and then to the hill. " * 14
    got = result("page_words", book("childrens", ("One", long), age_range="3-5"))
    assert got.status != Status.PASS
    assert result("page_words", book("childrens", ("One", "Plop."), age_range="3-5")).status == Status.PASS


def test_openings_that_repeat_are_named():
    same = [(f"Chapter {i}", f"In this chapter, we will look at towel number {i}. " + FILLER) for i in range(1, 5)]
    assert result("openings", book("nonfiction", *same)).status == Status.FAIL


# --- the registry can grow --------------------------------------------------------------------------------------------------

def test_every_kind_has_checks_of_its_own_and_every_category_is_covered():
    ck.run(book("nonfiction", ("Drying", FILLER)))
    keys = {kind: {c.key for c in REGISTRY.values() if c.applies(bk.get(kind))} for kind in bk.KINDS}
    assert len(set(map(frozenset, keys.values()))) >= 9  # most kinds are judged by a set of their own
    categories = {c.category for c in REGISTRY.values()}
    assert categories == {k for k, _ in sc.CATEGORIES}
    assert all(any(c.severity == CRITICAL for c in REGISTRY.values() if c.applies(bk.get(kind))) for kind in bk.KINDS)


def test_a_new_check_joins_by_being_registered(monkeypatch):
    from kdp_autopilot.bookcraft.checks.base import Outcome, check

    monkeypatch.setattr("kdp_autopilot.bookcraft.checks.base.REGISTRY", dict(REGISTRY))

    @check("towels", "Speaks of towels", bk.CONTENT, "MINOR", kinds=("guide",))
    def towels(made):
        return Outcome(100 if "towel" in made.text else 0, "Counted.")

    from kdp_autopilot.bookcraft.checks import base
    assert "towels" in {r.key for r in base.run(book("guide", ("Drying", FILLER)))}
    assert "towels" not in {r.key for r in base.run(book("novel", ("Drying", FILLER)))}
    with pytest.raises(ValueError):
        check("towels", "Again", bk.CONTENT, "MINOR")(towels)


# --- the score ---------------------------------------------------------------------------------------------------------------

POOR = ("In today's fast-paced world, towels are more important than ever. Studies show that 87% of people struggle with towels. "
        "Experts agree that this game-changer will unlock your potential. As a certified coach with 20 years of experience, I have helped "
        "thousands of clients. This method is guaranteed to change your life in 7 days. It is important to note that every situation is different. ")


def test_a_poor_book_never_scores_well_however_much_of_it_there_is():
    many = book("self_help", *[(f"Part {i}", POOR * 12) for i in range(1, 9)])
    made = sc.build(many.kind, ck.run(many), read_share=0.0, unfinished=("everything",))
    assert made.status == sc.STOPPED and made.overall <= 34  # four serious problems or more
    broken = {r.key for r in made.critical}
    assert {"made_up_authority", "credentials", "promises", "repeated_passages"} <= broken
    assert made.todos[0].severity == CRITICAL


def test_no_editors_praise_lifts_a_critical_failure():
    from kdp_autopilot.bookcraft.edits import Rating
    many = book("self_help", ("Part 1", POOR * 5))
    praise = [Rating(area, 100, "x y z") for area in (bk.CONTENT, bk.STRUCTURE, bk.AUDIENCE, bk.READABILITY)]
    made = sc.build(many.kind, ck.run(many), ratings=praise, read_share=1.0)
    assert made.status == sc.STOPPED and made.overall <= 49


def test_an_empty_book_is_not_a_good_book():
    empty = book("guide", missing=("One", "Two"))
    made = sc.build(empty.kind, ck.run(empty), unfinished=("Drafting",))
    assert made.overall <= 49 and made.status in (sc.UNFINISHED, sc.STOPPED) and made.status != sc.READY


def test_content_is_capped_until_every_chapter_was_edited():
    fine = book("guide", ("Drying", FILLER * 6))
    unread, read = (sc.build(fine.kind, ck.run(fine), read_share=s).category(bk.CONTENT).score for s in (0.0, 1.0))
    assert unread <= 70 and read >= unread


def test_a_rating_can_lower_a_score_all_the_way_and_no_rating_holds_it_down():
    from kdp_autopilot.bookcraft.edits import Rating
    fine = book("guide", ("Drying", FILLER * 6))
    results = ck.run(fine)

    def structure(*ratings):
        return sc.build(fine.kind, results, ratings=ratings, read_share=1.0).category(bk.STRUCTURE).score

    assert structure(Rating(bk.STRUCTURE, 20, "x y z")) == 20
    assert structure() <= sc.UNRATED_CAP
    assert structure(Rating(bk.STRUCTURE, 100, "x y z")) <= 100
