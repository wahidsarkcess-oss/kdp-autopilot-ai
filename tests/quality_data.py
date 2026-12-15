"""Synthetic text for the Phase 4 originality and quality tests. Nothing here is real book content."""

from __future__ import annotations

from kdp_autopilot.quality.text import ChapterText

CHAPTER_A = """# Choosing a Spot

A pond does best where it gets around six hours of sun. Look at your garden in the morning and again in the
late afternoon before you pick a place.

Keep the pond away from large trees. Falling leaves rot in the water, and roots can push through a liner over
the years.

Check where rain runs when it storms. A low corner can flood the pond with soil and fertilizer from the lawn.
"""

CHAPTER_B = """# Digging and Lining

Mark the outline with a hose, then live with the shape for a few days. Dig a shelf about a hand deep for
marginal plants.

Remove stones from the hole and spread a layer of sand or an old carpet. This underlay protects the liner from
sharp edges below.

Lay the liner loosely, fill slowly with water, and let the weight settle the folds before you trim the edges.
"""

CHAPTER_C = """# Plants and Wildlife

Native plants give insects shelter and keep the water cool. A mix of floating, submerged and edge plants works
well in most climates.

Frogs and dragonflies will usually arrive on their own within a season. Leave one side of the pond shallow so
small animals can climb out.

Avoid adding fish to a small wildlife pond, because they eat the tadpoles and larvae you want to protect.
"""


def clean_chapters() -> list[ChapterText]:
    return [ChapterText(1, "Choosing a Spot", CHAPTER_A, 60), ChapterText(2, "Digging and Lining", CHAPTER_B, 60),
            ChapterText(3, "Plants and Wildlife", CHAPTER_C, 60)]


OLD_TEXT = ("In the long summer of that year the farmer built a small round pool beside the orchard wall and filled "
            "it with water carried from the river in wooden buckets, one heavy load after another until dusk.")
