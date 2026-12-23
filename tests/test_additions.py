"""v0.20: AI answers are used without ever changing the owner's text (factory.additions). The answers below are the
shapes free models really send: placed additions, the whole chapter with small changes, remarks, fences, thinking."""

from __future__ import annotations

import pytest

from kdp_autopilot.factory import additions as ad

CHAPTER = """# First Words and Copying Practice

Now your child is ready to put letters together. Each page has one short word to trace and copy.

“Trace each letter from left to right. Leave a finger space before the next word.”

**cat** ★ Trace: c a t ➜ Copy: ________

**sun** ★ Trace: s u n ➜ Copy: ________

Well done! You wrote your first words. Colour the star when you finish each page."""

DOG = "**dog** ★ Trace: d o g ➜ Copy: ________"
HAT = "**hat** ★ Trace: h a t ➜ Copy: ________"


def kept_exactly(text: str) -> bool:
    return all(b.text in text for b in ad.blocks(CHAPTER))


def test_placed_additions_go_where_the_model_said_and_remarks_are_left_out():
    answer = (f"Here are the new pages for this chapter:\n\n>>> AFTER P5\n{DOG}\n\n{HAT}\n\n>>> AT THE END\n"
              "Write your name here: [Your name]\n\n[Insert picture of a dog]\n\nI hope this helps! Let me know if "
              "you want more pages.")
    plan = ad.plan_additions(CHAPTER, answer)
    assert plan.mode == "markers"
    assert [(p.after, p.text) for p in plan.parts] == [(4, f"{DOG}\n\n{HAT}"), (5, "Write your name here: ____________")]
    assert any("2 remarks to you" in n for n in plan.notes) and any("placeholder" in n for n in plan.notes)
    merged = ad.insert_parts(CHAPTER, plan.parts)
    assert kept_exactly(merged) and merged.index(HAT) < merged.index("Well done!")
    assert merged.startswith(CHAPTER[:CHAPTER.index("Well done!")].rstrip())


def test_a_whole_chapter_sent_back_with_small_changes_gives_only_the_new_parts():
    changed = (CHAPTER.replace("“", '"').replace("”", '"').replace("**cat**", "- **cat**")
               .replace("Each page has", "Every page has"))  # quotes straightened, a list mark, one word changed
    new = "**pig** ★ Trace: p i g ➜ Copy: ________\n\nColor the pig pink. What is your favorite color?"
    answer = ("Sure! Here's the expanded chapter:\n\n```markdown\n" + changed.replace(
        "\n\nWell done!", f"\n\n{new}\n\nWell done!") + "\n```\n\nThis expanded version adds a new practice page "
              "while keeping all of the original text.")
    plan = ad.plan_additions(CHAPTER, answer, uk=True)
    assert plan.mode == "chapter"
    assert [p.after for p in plan.parts] == [4]
    assert plan.parts[0].text == ("**pig** ★ Trace: p i g ➜ Copy: ________\n\nColour the pig pink. What is your "
                                  "favourite colour?")
    assert any("color → colour (2x)" in n for n in plan.notes) and any("2 remarks to you" in n for n in plan.notes)
    merged = ad.insert_parts(CHAPTER, plan.parts)
    assert kept_exactly(merged) and "Every page" not in merged and '"Trace' not in merged


def test_new_paragraphs_without_places_go_at_the_end_and_thinking_is_removed():
    plan = ad.plan_additions(CHAPTER, f"<think>They want more pages.</think>\n{DOG}\n\n{HAT}")
    assert plan.mode == "additions" and [(p.after, p.text) for p in plan.parts] == [(5, f"{DOG}\n\n{HAT}")]
    assert ad.insert_parts(CHAPTER, plan.parts) == CHAPTER + f"\n\n{DOG}\n\n{HAT}"


def test_similar_short_pages_are_new_not_repeats():
    """Workbook pages differ by one word; they must not be taken for the page they look like."""
    answer = CHAPTER.replace("\n\nWell done!", f"\n\n{DOG}\n\nWell done!")
    plan = ad.plan_additions(CHAPTER, answer)
    assert [p.text for p in plan.parts] == [DOG]


def test_dropped_split_or_reworded_paragraphs_never_change_or_repeat_the_chapter():
    long_para = ("Hold the pencil between your thumb and first finger, resting it on the middle finger. Sit up tall, "
                 "keep the paper straight and press gently so the line stays smooth and even.")
    chapter = f"# Grip\n\n{long_para}\n\nTrace the line from the star to the moon.\n\nGreat work today!"
    first, second = long_para.split(". ", 1)
    reworded = "Trace the line from the star all the way to the moon."
    answer = (f"# Grip\n\n{first}.\n\n{second}\n\n{reworded}\n\nNow trace the wavy line to the boat.\n\n"
              "Great work today!")
    plan = ad.plan_additions(chapter, answer)
    assert [p.text for p in plan.parts] == ["Now trace the wavy line to the boat."]
    merged = ad.insert_parts(chapter, plan.parts)
    assert merged.count(long_para) == 1 and "all the way" not in merged
    dropped = ad.plan_additions(chapter, f"# Grip\n\n{long_para}\n\nNow trace the wavy line to the boat.")
    merged = ad.insert_parts(chapter, dropped.parts)
    assert "Trace the line from the star to the moon." in merged and merged.endswith("Great work today!")


def test_unsafe_paragraphs_are_left_out_and_a_second_heading_is_not_added():
    answer = (">>> AFTER P2\n# First Words and Copying Practice\n\n# Bonus Pages\n\nAs an AI, I cannot draw "
              "pictures.\n\nWrite in the style of Julia Donaldson.\n\nTODO: add a page\n\n" + DOG)
    plan = ad.plan_additions(CHAPTER, answer)
    assert [p.text for p in plan.parts] == [DOG]  # the chapter's own heading is a repeat: dropped without a note
    assert {"A second chapter heading in the answer was left out.", "A paragraph with an AI remark was left out.",
            "A paragraph with placeholder text was left out."} <= set(plan.notes)


@pytest.mark.parametrize(("line", "after"), [(">>> AFTER P2: " + DOG, 1), ("**After paragraph 3:**\n" + DOG, 2),
                                             (">>> BEFORE P3\n" + DOG, 1), (">>> AFTER P99\n" + DOG, 5),
                                             ("### AT THE END\n" + DOG, 5), (">>> AFTER [P4]\n" + DOG, 3)])
def test_place_lines_in_the_forms_models_write_them(line, after):
    plan = ad.plan_additions(CHAPTER, line)
    assert [(p.after, p.text) for p in plan.parts] == [(after, DOG)]


def test_echoed_paragraphs_after_a_place_line_are_not_added_again():
    answer = f">>> AFTER P4\n[P4] **cat** ★ Trace: c a t ➜ Copy: ________\n\n{DOG}"
    assert [p.text for p in ad.plan_additions(CHAPTER, answer).parts] == [DOG]


@pytest.mark.parametrize("text", ["Here are the new pages:", "I hope this helps! Let me know if you need more.",
                                  "This expanded version adds three new practice pages.", "Sure! Here's the chapter:",
                                  "I've added two pages and kept all the existing text.", "(Word count: 420)",
                                  "Note: I kept every existing paragraph."])
def test_remarks_are_recognised(text):
    assert ad.is_chatter(text)


@pytest.mark.parametrize("text", ["Here is a page to colour.", "Great job! Now trace the word sun.",
                                  "I have a cat. Can you write cat?", "Note for grown-ups: help your child hold the "
                                  "pencil.", "Well done! You finished the chapter.", "The End"])
def test_book_lines_are_not_taken_for_remarks(text):
    assert not ad.is_chatter(text)


def test_corrections_are_small_unique_and_apply_in_turn():
    repeated = "# Strokes\n\nstrokes: ★1 slide down.\n\nTrace X.\n\nstrokes: ★1 slide down.\n\nTrace x."
    parts = [ad.Part(1, "Page A."), ad.Part(3, "Page B."), ad.Part(4, "Page C.")]
    pairs = ad.correction_groups(repeated, parts)
    assert ad.simulate(repeated, pairs) == ad.insert_parts(repeated, parts)
    assert all(repeated.count(old) == 1 for old, _ in pairs)
    assert pairs == [("# Strokes\n\nstrokes: ★1 slide down.", "# Strokes\n\nstrokes: ★1 slide down.\n\nPage A."),
                     ("Trace X.\n\nstrokes: ★1 slide down.", "Trace X.\n\nstrokes: ★1 slide down.\n\nPage B."),
                     ("Trace x.", "Trace x.\n\nPage C.")]  # the repeated line is widened until it is unique
    # a new part that repeats a later passage would make it appear twice: one pair for the whole chapter instead
    tricky = [ad.Part(0, "Trace x. Then rest."), ad.Part(4, "More.")]
    pairs = ad.correction_groups(repeated, tricky)
    assert len(pairs) == 1 and ad.simulate(repeated, pairs) == ad.insert_parts(repeated, tricky)


def test_quote_marks_follow_the_book():
    assert ad.match_quotes('He said "hi," and it\'s \'fun\'.', CHAPTER) == "He said “hi,” and it’s ‘fun’."
    assert ad.match_quotes("“Hi,” it’s me.", 'Plain "straight" quotes, it\'s') == '"Hi," it\'s me.'


def test_uk_spelling_for_new_text_keeps_capitals_and_leaves_other_words_alone():
    text, changes = ad.uk_spelling("Color my favorite COLORS, Mom! Recognize the gray center. Size, prize, "
                                   "Colorado, momentum, mathematics, seize.")
    assert text == ("Colour my favourite COLOURS, Mum! Recognise the grey centre. Size, prize, Colorado, momentum, "
                    "mathematics, seize.")
    assert changes[("color", "colour")] == 1 and ("colors", "colours") in changes
    assert ad.spelling_note({}) is None


def test_locate_finds_a_quoted_passage_despite_quote_marks_spacing_and_emphasis():
    span = ad.locate(CHAPTER, '"Trace each letter  from left to right.')
    assert span and CHAPTER[span[0]:span[1]] == "“Trace each letter from left to right."
    span = ad.locate(CHAPTER, "cat ★ Trace")
    assert span and CHAPTER[span[0]:span[1]] == "cat** ★ Trace"
    assert ad.locate(CHAPTER, "Copy: ________") is None  # more than once
    assert ad.occurrences(CHAPTER, "copy:") == 0 and ad.occurrences(CHAPTER, "Copy:") == 2
    assert ad.locate(CHAPTER, "not in the chapter") is None and ad.locate(CHAPTER, "   ") is None


def test_new_parts_use_the_books_quote_marks():
    plan = ad.plan_additions(CHAPTER, '>>> AT THE END\n"Can you write dog?" asks Ted. It\'s fun!')
    assert [p.text for p in plan.parts] == ["“Can you write dog?” asks Ted. It’s fun!"]


def test_one_remark_is_counted_in_the_singular():
    plan = ad.plan_additions(CHAPTER, f"Here are the new pages:\n\n>>> AT THE END\n{DOG}")
    assert "1 remark to you (such as 'Here are the new pages') was left out." in plan.notes
