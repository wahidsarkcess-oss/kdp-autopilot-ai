"""People and events that change from one place to another: ages, marks, family ties and years.

It adds to the check of eyes, hair and ages in ``bookcraft.checks.fiction``: it follows "he" and "she" back to the one
person named just before, reads ages up to ninety-nine in words, holds the text against the marks in the plan (which
hand, which ear), and compares who is whose sister and when things happened. It reads patterns, not meaning, so the
owner may keep a place that is right with a word of explanation.
"""

from __future__ import annotations

import re
from collections import defaultdict

from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import BookText
from kdp_autopilot.bookcraft.checks.fiction import _names
from kdp_autopilot.quality.text import prose_paragraphs
from kdp_autopilot.verify import timeline
from kdp_autopilot.verify.model import BLOCKER, CONSISTENCY, Problem

_ONES = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = {x: 10 * i for i, x in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_WORDS = {x: i for i, x in enumerate(_ONES, 1)} | _TENS | {f"{t}-{o}": n + i for t, n in _TENS.items() for i, o in enumerate(_ONES[:9], 1)}
_AGE = r"(\d{1,2}|" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")"
_AFTER = r"(?= years? old\b|[.,;!]| and\b| now\b| when\b| that\b| last\b| this\b|$)"
_FAMILY = "mother|father|sister|brother|daughter|son|aunt|uncle|cousin|niece|nephew|grandmother|grandfather|wife|husband"
_GROUPS = ({"mother", "father"}, {"wife", "husband"})  # the other parent is another person, not a contradiction
_BODY = {"hand": "hand", "finger": "hand", "thumb": "hand", "wrist": "hand", "arm": "arm", "elbow": "arm", "ear": "ear", "eye": "eye", "leg": "leg",
         "knee": "leg", "foot": "leg", "ankle": "leg", "cheek": "face", "eyebrow": "face", "shoulder": "arm"}
_MARK = re.compile(r"\b(?:missing|lost|deaf|blind|scar\w*|limp\w*|tattoo\w*|birthmark|wooden|false|glass|burn(?:ed|t)?|broken)\b", re.I)
_SIDE = re.compile(rf"\b(left|right) (?:little |index |ring |middle |big |upper |lower )?({'|'.join(_BODY)})\b", re.I)
_EVENT = re.compile(r"\b((?:the |a )?[A-Z][\w'’-]*(?: (?:of |the )?[A-Z][\w'’-]*){0,4}|[Tt]he [a-z]+(?: [a-z]+)?) (?:was|were|had been) (?:first )?"
                    r"(built|born|founded|opened|closed|invented|launched|finished|destroyed|married|elected|sunk|discovered|published) in ((?:1\d|20)\d{2})\b")


def _age(text: str) -> int:
    return int(text) if text.isdigit() else _WORDS[text.lower()]


def _sentences(book: BookText):
    """(chapter title, sentence, the person it is about or None): a sentence that starts with "he" or "she" belongs to the
    only person named in the sentence before it, in the same paragraph, whoever it names later."""
    names = _names(book)
    for c in book.chapters:
        for paragraph in prose_paragraphs(c.content):
            last = None
            for s in w.sentence_list(w.straight(w.plain_text(paragraph))):
                here = [n for n in names if re.search(rf"\b{re.escape(n)}\b", s)]
                pronoun = re.match(r"\W*(?:He|She|His|Her)\b", w.narration(s))
                who = last if pronoun else here[0] if len(here) == 1 else None
                yield c.title, s, who
                last = who if pronoun or not here else here[0] if len(here) == 1 else None


def _problem(check: str, what: str, chapter: str, quote: str, other: str, mark: str, said: str = "", where: str = "") -> Problem:
    return Problem(check, CONSISTENCY, BLOCKER, what, "A reader who notices it stops believing the rest of the book.",
                   "Decide which is right and change the other.", chapter, quote=quote[:300], detail=other, mark=mark,
                   keeps="why both are right (for example, years have passed, or it is another person)", old_books=False, other=said[:300], other_chapter=where)


def ages(book: BookText) -> list[Problem]:
    known: dict[str, tuple[int, str, str]] = {}
    for p in (book.craft.characters if book.craft else []):
        if p.name and (m := re.search(r"\d{1,2}", p.age)):
            known[p.name.split()[0]] = (int(m.group(0)), "the plan", f"{p.name}: {p.age}")
    out, told = [], set()
    for chapter, s, who in _sentences(book):
        if who is None:
            continue
        text = w.narration(s)
        m = re.search(rf"\b(?:{re.escape(who)}|[Hh]e|[Ss]he)(?:,)? (?:was|is|had (?:just )?turned|turned|had been) (?:only |just |about |nearly |almost |now )?{_AGE}{_AFTER}", text) \
            or re.search(rf"\b{re.escape(who)}, (?:who (?:was|is) )?{_AGE},", text)
        if not m or re.search(r"\b(?:when|once|had been|back then|years ago|as a (?:boy|girl|child))\b", text[:m.end() + 25], re.I) and "now" not in text[m.start():m.end() + 6]:
            continue
        value = _age(m.group(1))
        if value < 2 and "year" not in text[m.end(1):m.end(1) + 10]:
            continue  # "he was one of them"
        first = known.setdefault(who, (value, chapter, s))
        if value - first[0] not in (0, 1) and who not in told:
            told.add(who)
            out.append(_problem("age_changes", f"{who} is {first[0]} in {_place(first[1])}, but {value} here", chapter, s,
                                f"{first[0]} in {_place(first[1])}.", f"age {who}", first[2], first[1]))
    return out


def _place(where: str) -> str:
    return where if where.startswith("the ") else f"'{where}'"


def marks(book: BookText) -> list[Problem]:
    """Left and right of a scar, a missing finger or a deaf ear."""
    known: dict[tuple[str, str], tuple[str, str, str]] = {}
    for p in (book.craft.characters if book.craft else []):
        if p.name and _MARK.search(p.looks):
            for m in _SIDE.finditer(p.looks):
                known[p.name.split()[0], _BODY[m.group(2).lower()]] = (m.group(1).lower(), "the plan", p.looks)
    out, told = [], set()
    for chapter, s, who in _sentences(book):
        if who is None or not _MARK.search(s):
            continue
        for m in _SIDE.finditer(s):
            part = _BODY[m.group(2).lower()]
            side, first = m.group(1).lower(), known.get((who, part))
            if first is None:
                known[who, part] = (side, chapter, s)
            elif first[0] != side and (who, part) not in told:
                told.add((who, part))
                out.append(_problem("mark_changes", f"{who}'s {m.group(2).lower()}: {first[0]} in {_place(first[1])}, but {side} here", chapter, s,
                                    f"{first[0].capitalize()} in {_place(first[1])}.", f"mark {who} {part}", first[2], first[1]))
    return out


def family(book: BookText) -> list[Problem]:
    """"Mara's sister Ann" in one place and "Mara's cousin Ann" in another."""
    seen: dict[tuple[str, str], tuple[str, str, str]] = {}
    out = []
    names = "|".join(re.escape(n) for n in _names(book))
    if not names:
        return []
    ties = (re.compile(rf"\b({names})'s (?:older |younger |little |big |elder |twin )?({_FAMILY}),? ({names})\b"),
            re.compile(rf"\b({names})(?:,| was| is) ({names})'s (?:older |younger |little |big |elder |twin )?({_FAMILY})\b"))
    for c in book.chapters:
        for s in w.sentence_list(w.straight(w.prose(c.content))):
            found = [(m.group(1), m.group(3), m.group(2)) for m in ties[0].finditer(s)] + [(m.group(2), m.group(1), m.group(3)) for m in ties[1].finditer(s)]
            for whose, who, tie in found:
                first, where, said = seen.setdefault((whose, who), (tie, c.title, s))
                if first != tie and not any({first, tie} <= g for g in _GROUPS):
                    out.append(_problem("family_changes", f"{who} is {whose}'s {first} in {_place(where)}, but {whose}'s {tie} here", c.title, s,
                                        f"{first.capitalize()} in {_place(where)}.", f"family {whose} {who}", said, where))
    return out


def years(book: BookText) -> list[Problem]:
    """The same thing built, born or founded in two different years."""
    seen: dict[tuple[str, str], tuple[str, str, str]] = {}
    out = []
    for c in book.chapters:
        for s in w.sentence_list(w.straight(w.plain_text(c.content))):
            for m in _EVENT.finditer(s):
                name = re.sub(r"^(?:the|a) ", "", m.group(1), flags=re.I).lower()
                if name in ("he", "she", "it", "they", "this", "that", "i", "we"):
                    continue
                year, where, said = seen.setdefault((name, m.group(2)), (m.group(3), c.title, s))
                if year != m.group(3):
                    out.append(_problem("year_changes", f"{m.group(1)} was {m.group(2)} in {year} in {_place(where)}, but in {m.group(3)} here", c.title, s,
                                        f"{year} in {_place(where)}.", f"year {name} {m.group(2)}", said, where))
    return out


def problems(book: BookText) -> list[Problem]:
    """All of them, one for each person and detail."""
    out = years(book) + timeline.problems(book)
    if book.kind.fiction:
        out += ages(book) + marks(book) + family(book)
    unique: dict[str, Problem] = defaultdict()
    for p in out:
        unique.setdefault(p.key, p)
    return list(unique.values())


def looked_at(book: BookText) -> str:
    """What was compared, in one line for the evidence."""
    names = _names(book)
    if not book.kind.fiction or not names:
        return "Years of the same event were compared."
    days = timeline.calendar_of(book)
    return f"Ages, marks, family ties and years of {len(names)} people were compared ({', '.join(names[:6])})." + (
        f" The days of the week were followed through {len(days)} of {len(book.chapters)} chapters, to see who is away and who is there." if days else "")
