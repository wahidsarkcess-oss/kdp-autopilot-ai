"""The checks. Importing this package registers all of them; ``base.run`` picks the ones for a kind of book."""

from kdp_autopilot.bookcraft.checks import base  # noqa: F401


def load() -> None:
    """Import every module of checks (kept apart from the package import, so ``plan`` can use ``base``)."""
    from kdp_autopilot.bookcraft.checks import (  # noqa: F401
        accuracy, childrens, fiction, language, practice, publishing, repetition, structure, teaching, visuals)


def run(book, keys=None):
    load()
    return base.run(book, keys)
