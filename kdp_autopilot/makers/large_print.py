"""What counts as large print, and which words claim it (v0.30).

A book may only call itself "large print" when all of its text is large, not just the puzzles:

* **KDP** has a "Large-print book" box on the paperback details page for books whose content is 16 point or bigger.
* The **American Council of the Blind** and the **American Printing House for the Blind** set body text at 18 point, in
  black, in a plain letter without serifs. The UK Association for Accessible Formats asks for at least 16 and prefers
  18; it calls 24 point giant print.

The app uses 18 point as the smallest size for everything printed inside: puzzles, word lists, titles, the how to play
page, the copyright line and the answers. ``measure`` reads the sizes that were really drawn, so the cover, the listing
and KDP's box never rest on the setting alone. Sources read December 2026.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

KDP_POINTS = 16  # KDP's own box
POINTS = 18.0  # the smallest text in a large-print book of this app
GIANT_POINTS = 24
TRIMS = ("8.5x11", "8x10")  # a 6 x 9 page is too narrow for a word search with letters this big
LABEL = "Large print"

CLAIM = re.compile(r"\b(?:large|larger|big|bigger|giant|jumbo|huge)[\s-]*(?:print|type)\b", re.I)
GIANT_CLAIM = re.compile(r"\b(?:(?:extra|very|super)[\s-]*(?:large|big)|giant|jumbo|huge)[\s-]*(?:print|type)\b", re.I)


@dataclass(frozen=True)
class Measured:
    """The text of a printed book, as it was drawn."""

    smallest: float  # points
    all_black: bool

    @property
    def ok(self) -> bool:
        return self.smallest >= POINTS - 0.01 and self.all_black


def measure(sizes: Iterable[tuple[float, float]]) -> Measured:
    """From (size, gray) of every line of text; gray 0 is black."""
    sizes = list(sizes)
    return Measured(min((s for s, _ in sizes), default=0.0), all(g == 0 for _, g in sizes))


def claims(*texts: str | None) -> list[str]:
    """The words in these texts that promise large print."""
    return [m.group(0) for t in texts for m in CLAIM.finditer(t or "")]


def giant_claims(*texts: str | None) -> list[str]:
    return [m.group(0) for t in texts for m in GIANT_CLAIM.finditer(t or "")]
