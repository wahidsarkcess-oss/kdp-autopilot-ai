"""The title and the rules of the shop: what KDP refuses, and what a buyer is told."""

from __future__ import annotations

import re

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, MINOR, BookText, Finding, Outcome, check, outcome
from kdp_autopilot.quality.originality import _term_hits
from kdp_autopilot.quality.reference_lists import BUILTIN_CHARACTERS, BUILTIN_TRADEMARKS


@check("title_rules", "The title follows KDP's rules", k.PUBLISHING, CRITICAL)
def title_rules(book: BookText) -> Outcome | None:
    from kdp_autopilot.factory.guards import is_stand_in
    title, sub = book.title.strip(), (book.subtitle or "").strip()
    whole = f"{title} {sub}"
    found = []
    if not title or is_stand_in(title, title=True):
        found.append(Finding("The book has no real title yet."))
    if len(title) + len(sub) > 200:
        found.append(Finding(f"Title and subtitle have {len(title) + len(sub)} characters; KDP allows fewer than 200."))
    for m in re.finditer(r"\b(?:best[- ]?sell(?:er|ing)|#\s?1|number one|free|bonus|on sale|limited time|kindle|amazon|new release)\b", whole, re.I):
        found.append(Finding(f"KDP does not allow '{m.group(0)}' in a title.", quote=whole))
    found += [Finding(f"'{t}' may be a trademark.", quote=whole) for t in BUILTIN_TRADEMARKS if _term_hits(t, whole)]
    return outcome(found, "Nothing in the title breaks KDP's rules, as far as the app knows them.", each=50)


@check("title_clear", "The title says what it is", k.PUBLISHING, MINOR, not_kinds=("novel", "stories", "childrens"))
def title_clear(book: BookText) -> Outcome | None:
    from kdp_autopilot.bookcraft.checks.structure import key_stems
    if not book.chapters:
        return None
    found = []
    if not (book.subtitle or "").strip():
        found.append(Finding("There is no subtitle.", fix="Say who it is for and what they get."))
    elif len(book.subtitle) > 150:
        found.append(Finding("The subtitle is very long.", quote=book.subtitle))
    names = key_stems(f"{book.title} {book.subtitle or ''}")
    if names and len(names & key_stems(book.text)) / len(names) < 0.5:
        found.append(Finding("The title promises things the text hardly mentions.", quote=book.title))
    return outcome(found, "Title and subtitle fit the text.", each=35)


@check("other_peoples_characters", "No borrowed characters or brands", k.ORIGINALITY, CRITICAL)
def other_peoples_characters(book: BookText) -> Outcome | None:
    found = []
    for c in book.chapters:
        found += [Finding(f"'{n}' belongs to someone else.", c.title, fix="Use a character of your own.")
                  for n in BUILTIN_CHARACTERS if _term_hits(n, c.content)]
    return outcome(found, "No well-known protected character is used.", each=60) if book.chapters else None


@check("audience_known", "The reader is clear", k.AUDIENCE, MAJOR)
def audience_known(book: BookText) -> Outcome | None:
    who = book.target_reader.strip()
    found = []
    if w.count(who) < 6:
        found.append(Finding("The target reader is not described.", fix="Say who they are and what they struggle with."))
    elif re.match(r"^(?:anyone|everyone|people of all ages|all readers)\b", who, re.I):
        found.append(Finding("The book is meant for everyone.", quote=who, fix="Choose one reader."))
    return outcome(found, f"Written for: {who[:140]}", each=55)


@check("outcomes_met", "It gives what it promises", k.AUDIENCE, MAJOR, families=(k.PROSE, k.PRACTICE, k.TEACHING, k.REFERENCE),
       not_kinds=("activity", "journal"))
def outcomes_met(book: BookText) -> Outcome | None:
    from kdp_autopilot.bookcraft.checks.structure import key_stems
    if not book.outcomes or not book.chapters:
        return None
    have = [(c.title, key_stems(c.content)) for c in book.chapters]
    found = []
    for o in book.outcomes:
        need = key_stems(re.sub(r"^(?:by the end[^,]*,\s*)?(?:the )?(?:reader|readers|you)\s+(?:can|will(?: be able to)?)\s+", "", o, flags=re.I))
        if len(need) >= 2 and max(len(need & s) / len(need) for _, s in have) < 0.5:
            found.append(Finding(f"No chapter clearly delivers: {o}", fix="Add it to a chapter, or take the promise out."))
    return Outcome(100 - 120 * len(found) / len(book.outcomes), f"{len(book.outcomes) - len(found)} of {len(book.outcomes)} promised results are "
                                                                "covered.", tuple(found))


