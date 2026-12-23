"""v0.20.1: a bulleted or numbered list is not one long sentence in the grammar check, while claims keep their
sentences (the owner's decisions on claims are stored by sentence). Counts read naturally ("1 fix", "4 findings")."""

from __future__ import annotations

from kdp_autopilot.quality.checks import QualityInput, check_grammar
from kdp_autopilot.quality.text import ChapterText, sentences
from kdp_autopilot.ui.theme import plural


def grammar(text: str) -> tuple[str, ...]:
    data = QualityInput(title="T", subtitle=None, book_type=None, chapters=[ChapterText(1, "One", text)],
                        toc_titles=["One"])
    return check_grammar(data).evidence


def long_ones(evidence: tuple[str, ...]) -> list[str]:
    return [e for e in evidence if "longer than" in e or e.startswith("Long sentence")]


BULLETS = ("**On the page:**\n"
           "- The title in big rounded letters across the top of the page for everyone to see.\n"
           "- The subtitle underneath in smaller type, so it is easy to read at a glance.\n"
           "- The smiling mascot in the middle of the page, waving at the reader.\n"
           "- A large rounded box at the bottom with plenty of space for a name.")
NUMBERED = ("**For grown-ups:**\n"
            "1. **Warm up.** Wiggle fingers, clap, or draw in the air with a finger for a while.\n"
            "2. **Trace.** Follow the dotted lines with a pencil or crayon, slowly and gently.\n"
            "3. **Try.** Have a go in the empty space below the dotted lines on the page.\n"
            "4. **Celebrate.** Colour the little star at the bottom of the page when you finish.")
TIPS = ("**Helpful habits:**\n• Keep sessions short: 5–10 minutes is plenty.\n• Stop while your child is still "
        "enjoying it.\n• Praise effort more than neatness, and keep every practice calm and happy.\n"
        "• A thick pencil or chunky crayon is often easier for small hands to hold and control.")


def test_bulleted_and_numbered_lists_are_not_long_sentences():
    for text in (BULLETS, NUMBERED, TIPS):
        assert len(text.split()) > 45
        assert long_ones(grammar(text)) == [], text
    assert long_ones(grammar("\n\n".join((BULLETS, NUMBERED, TIPS)))) == []


def test_real_long_sentences_are_still_found_in_prose_and_in_one_list_item():
    long = "This sentence " + "goes on and on " * 12 + "until it finally reaches the end."
    assert len(long.split()) > 45
    assert long_ones(grammar("A short opening line.\n\n" + long))
    assert long_ones(grammar("**Tips:**\n- " + long + "\n- A short one."))


def test_list_items_in_lower_case_are_not_sentences_starting_in_lower_case():
    assert not [e for e in grammar("**Icons:**\n- pencil, line and wave\n- a, b and c") if "lower case" in e]
    assert [e for e in grammar("The end is near.\n\nthen it stops.") if "lower case" in e]  # prose still is


def test_claims_keep_their_sentences():
    """The claim screen and the writing check still read a list block as before, so claim keys do not change."""
    text = "Habits:\n- Keep sessions short: 5–10 minutes is plenty.\n- Stop while it is fun."
    assert sentences(text) == ["Habits: - Keep sessions short: 5–10 minutes is plenty. - Stop while it is fun."]
    assert sentences(text, items=True) == ["Habits:", "- Keep sessions short: 5–10 minutes is plenty.",
                                           "- Stop while it is fun."]
    emphasis = "Intro line.\n*Pages 1–6.* More text.\n**Bold** words here, written in\n1990 by the author."
    assert sentences(emphasis, items=True) == sentences(emphasis)  # emphasis and years are not list items
    assert len(sentences(emphasis)) == 1


def test_chapters_are_listed_with_a_natural_count():
    from kdp_autopilot.services.proofread import Chapter
    from kdp_autopilot.ui.proofread_panel import chapter_label

    assert chapter_label(Chapter(1, "Welcome", "x", ("a", "b", "c", "d"))) == "Welcome (4 findings)"
    assert chapter_label(Chapter(2, "Shapes", "x", ("a",))) == "Shapes (1 finding)"
    assert chapter_label(Chapter(3, "Lines", "x", ())) == "Lines (nothing found by the rule checks)"


def test_counts_read_naturally():
    assert [plural(1, "fix", "fixes"), plural(2, "fix", "fixes"), plural(0, "fix", "fixes"), plural(1, "finding"),
            plural(4, "finding"), plural(1200, "word")] == ["1 fix", "2 fixes", "0 fixes", "1 finding", "4 findings",
                                                            "1,200 words"]
