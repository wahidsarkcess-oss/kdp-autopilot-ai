"""Who is where on which day: a story held against its own calendar.

The day of every scene is read from the words of the narrator ("on Thursday I went ..."), and followed forward from chapter
to chapter. Against that day three things are held:

* **Absence**: somebody says that they are away until a day, and stands in a scene before it.
* **Days**: "tomorrow is Friday" on a Wednesday, and dates whose weekday can't be right.
* **Death**: somebody who has died speaks or acts later on.

These are patterns, not understanding. A flashback, a dream, a lie or a change of plan can make two such places right, so what the
app sees is never changed by it: the author looks at both places and may say why they agree. What these patterns can't see
(promises, objects, motives, who knows what) is the job of the second reading (``verify.second_read``).
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass

from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import BookText
from kdp_autopilot.bookcraft.checks.fiction import _names
from kdp_autopilot.quality.text import prose_paragraphs, sentences
from kdp_autopilot.verify.model import BLOCKER, CONSISTENCY, WARNING, Problem

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = tuple(calendar.month_name)[1:]
_DAY = "|".join(DAYS)
_TITLE = r"(?:Mrs?|Miss|Ms|Dr|Doctor|Captain|Aunt|Uncle|Father|Sister|Professor|Sergeant|Constable|Lady|Lord|Sir)"
# "On Thursday I went": the scene is on that day. Not "since Tuesday", "every Friday", "last Sunday", nor what had happened before.
_ANCHOR = re.compile(rf"(?<!\w)(?:(?:[Oo]n|[Bb]y|[Cc]ame|[Ww]as(?: now)?|[Dd]awned) )(?:the )?({_DAY})\b(?! (?:before|last))")
_ALONE = re.compile(rf"^\W*({_DAY})(?: (?:morning|afternoon|evening|night))?(?:\W|$)")
_NEXT = re.compile(r"^\W*(?:The|That) (?:next|following) (?:day|morning|afternoon|evening)\b")
# What had happened before, what would happen, and what happens again and again: none of it tells when the scene is.
_BEFORE = re.compile(r"\b(?:had|hadn't|he'd|she'd|I'd|they'd|we'd|you'd|it'd)(?: not| never| already| just| only| \w+ly)? (?:been|gone|done|come|made|left|told|said|heard|seen|had|put|got|taken|given|written|found|lost|kept|met|brought|"
                     r"bought|thought|known|sent|hung|sold|held|stood|sat|run|read|begun|\w+ed|\w+en)\b|\b(?:would|wouldn't|used to|since|if|until|till|ago|once|always|remember\w*|dream\w*|was to|were to|going to)\b", re.I)
_CLAUSE = re.compile(r" (?:that|which|who|whom|because|and which|where|as if) ")
# "He's fetching me back on Sunday", "I'm away until Friday", "won't be home before Monday"
_BACK = re.compile(rf"\b(?:back|return(?:ing|s)?|home)\b[^.!?]{{0,40}}?\b(?:on|until|till)\s+({_DAY})\b|"
                   rf"\b(?:won't|not|never) be (?:back|home)\b[^.!?]{{0,20}}?\bbefore\s+({_DAY})\b", re.I)
_AWAY = re.compile(rf"\b(?:away|gone|off|staying|stays?|out of town|abroad|in hospital)\b[^.!?]{{0,50}}?\b(?:until|till)\s+({_DAY})\b", re.I)
_SELF = re.compile(r"\b(?:I|I'm|I'll|me|my|myself|we|we're|we'll|us)\b")
_UNSURE = re.compile(r"\b(?:if|might|maybe|perhaps|could|should|unless|wish|hope)\b|\?", re.I)
_CANCEL = re.compile(r"\b(?:changed (?:his|her|their|my|the) minds?|came back|come back early|was back|were back|back early|back already|returned|came home|hadn't gone|had not gone|hadn't left|didn't go|did not go|"
                     r"stayed after all|never (?:went|left)|missed the (?:boat|train|bus|ferry|plane|flight)|cancell?ed|called off|turned (?:back|round|around))\b", re.I)
_DOES = r"(?:was|were|is|sat|stood|said|asked|came|went|walked|looked|smiled|laughed|nodded|ran|took|gave|held|put|turned|spoke|told|cried|shouted|waved|drank|ate|had to|began|got|opened|closed|shook|\w{2,}ed)"
_OTHER_PLACE = re.compile(r"\b(?:telephone\w*|phone\w*|rang|letter|wrote|written|photograph|picture|portrait|imagin\w*|dream\w*|remember\w*|thought of|ghost|postcard|email\w*|texted|message)\b", re.I)
_DIED = r"(?:had died|died|was dead|is dead|had been dead|has been dead|was buried|had been killed|was killed|had drowned|drowned)"
_MUST = "A reader who notices it stops believing the rest of the book."


@dataclass(frozen=True)
class Line:
    """One sentence of the book, with the day it is set on and who speaks in its paragraph."""

    chapter: int  # its place in the book
    title: str
    paragraph: int
    text: str
    day: int | None  # counted from the Monday of the first week
    speaker: str | None
    spoken: str  # the words in quotation marks
    told: str  # the rest


def day_name(day: int) -> str:
    return DAYS[day % 7]


def people(book: BookText) -> list[str]:
    """The people of the story, as the text calls them ("Mrs. Abernathy", "Ivo")."""
    text = w.straight(book.text)
    titled = {f"{m.group(1)} {m.group(2)}" for m in re.finditer(rf"\b({_TITLE}\.?) ([A-Z][a-z]{{2,}})\b", text)}
    known = [n for n in _names(book) if n not in DAYS and n not in MONTHS]
    talk = {a or b for a, b in re.findall(r"\b(?:said|asked|answered|whispered) ([A-Z][a-z]{2,})\b|\b([A-Z][a-z]{2,}) (?:said|asked|answered|whispered)\b", w.narration(text))}
    talk -= {*known, *DAYS, *MONTHS, "Mrs", "Miss", *(t.split()[-1] for t in titled), *(t.split()[0].rstrip(".") for t in titled)}
    talk = {n for n in talk if not re.search(rf"\b{n.lower()}\b", text)}  # "People said" names nobody
    return [*known, *sorted(talk), *sorted(t for t in titled if not any(t.endswith(" " + n) for n in _names(book)))]


def _named(name: str, text: str) -> bool:
    return bool(re.search(rf"\b{re.escape(name)}\b", text))


def _speaker(paragraph: str, told: str, who: list[str]) -> str | None:
    """Who says the quoted words: "said Ivo", "Mrs. Abernathy said", "I said" ("I")."""
    verbs = r"(?:said|asked|answered|replied|told|cried|shouted|whispered|called|muttered|added|went on)"
    for name in who:
        if re.search(rf"\b{verbs} {re.escape(name)}\b|\b{re.escape(name)}(?: [a-z]+ly)? {verbs}\b", told):
            return name
    return "I" if re.search(rf"\bI {verbs}\b|\b{verbs} I\b", told) else None


def lines(book: BookText) -> list[Line]:
    who, out = people(book), []
    day: int | None = None
    for n, c in enumerate(book.chapters):
        if (m := _ALONE.match(c.title)) and len(c.title.split()) <= 3:
            day = _forward(day, DAYS.index(m.group(1)))
        last: list[str | None] = [None, None]  # the speakers of the two paragraphs before
        for p, paragraph in enumerate(prose_paragraphs(c.content)):
            text = " ".join(w.straight(w.plain_text(paragraph)).split())
            told_all = w.narration(text)
            speaks = '"' in text
            speaker = _speaker(text, told_all, who) if speaks else None
            if speaks and speaker is None and last[1] is not None and last[0] is not None and last[0] != last[1]:
                speaker = last[0]  # two people take turns
            at = 0
            for s in sentences(text):
                at = max(text.find(s, at), at)
                told, spoken = _split(s, text[:at].count('"') % 2 == 1)  # a speech often runs over several sentences
                if not w.count(s):
                    continue
                if _NEXT.match(told) and day is not None:
                    day += 1
                elif (m := (_ANCHOR.search(told) or _ALONE.match(told))) and not _BEFORE.search(told[:m.end()] + _CLAUSE.split(told[m.end():], maxsplit=1)[0][:90]):
                    day = _forward(day, DAYS.index(m.group(1)))
                out.append(Line(n, c.title, p, s, day, speaker, spoken, told))
            last = [last[1], speaker] if speaks else [None, None] if len(told_all.split()) > 60 else last
    return out


def _split(sentence: str, inside: bool) -> tuple[str, str]:
    """(what the narrator tells, what is said). ``inside``: the sentence starts within a speech."""
    told, spoken = [], []
    for n, piece in enumerate(sentence.split('"')):
        if n:
            inside = not inside
        (spoken if inside else told).append(piece)
    return " ".join(" ".join(told).split()), " ".join(" ".join(spoken).split())


def _forward(day: int | None, weekday: int) -> int:
    """The next such weekday, unless that lies most of a week ahead: then the words speak of the past and the day stays."""
    if day is None:
        return weekday
    ahead = (weekday - day) % 7
    return day + ahead if ahead <= 4 else day


def _first(m: re.Match) -> str:
    return next(g for g in m.groups() if g)


def absences(book: BookText, rows: list[Line] | None = None) -> list[Problem]:
    """Somebody who is away until a day, and is there before it."""
    rows, who, out = rows if rows is not None else lines(book), people(book), []
    done = set()
    for i, r in enumerate(rows):
        for text, own in ((r.spoken, True), (r.told, False)):
            m = (_BACK.search(text) or _AWAY.search(text)) if text else None
            if not m or _UNSURE.search(text) or r.day is None:
                continue
            around = " ".join(x.text for x in rows[max(0, i - 2):i + 3] if (x.chapter, x.paragraph) == (r.chapter, r.paragraph))
            name = next((n for n in who if _named(n, text)), None) or (r.speaker if own and r.speaker != "I" and _SELF.search(text) else None)
            if name is None or name in done:
                continue
            goes = bool(_AWAY.search(text)) or bool(re.search(r"\b(?:Single|one[- ]way|going|off to|leav\w+|fetch\w*|pick\w* (?:me|us) up)\b", around)) or "won't" in text
            if not goes:
                continue
            until = _forward_to(r.day, DAYS.index(_first(m).capitalize()))
            later = rows[i + 1:]
            there = []
            for x in later:
                if x.day is None or x.day >= until or x.day < r.day:
                    break
                if (x.chapter, x.paragraph) == (r.chapter, r.paragraph):
                    continue
                if _named(name, x.text) and _CANCEL.search(x.text) or x.speaker == name and _CANCEL.search(x.spoken):
                    break
                if x.chapter > r.chapter and _acts(name, x.told) and not _OTHER_PLACE.search(x.told):
                    there.append(x)
            if not there:
                continue
            done.add(name)
            first = there[0]
            more = [x for x in there[1:] if x.chapter != first.chapter]
            more = list({x.chapter: x for x in more}.values())
            out.append(Problem(
                "timeline_absent", CONSISTENCY, BLOCKER, f"{name} is away until {day_name(until)}, but is there on {day_name(first.day)}", _MUST,
                f"Choose one: change the day or the journey in '{r.title}', take {name} out of the later scene, or add a sentence that says why {name} came back.", first.title, quote=first.text[:300],
                detail=f"In '{r.title}', on {day_name(r.day)}, {name} says that the way back is on {day_name(until)}." if own else f"In '{r.title}' the story says that {name} is away until {day_name(until)}.",
                items=tuple(f"Also there in '{x.title}', on {day_name(x.day)}: “{x.text[:160]}”" for x in more[:4]),
                keeps="why both places are right (for example, a change of plan that the reader learns of)", mark=f"absent {name}", old_books=False, other=r.text[:300], other_chapter=r.title))
    return out


def _forward_to(day: int, weekday: int) -> int:
    return day + ((weekday - day) % 7 or 7)


def _acts(name: str, told: str) -> bool:
    """The narrator sees this person do something, now and here."""
    if re.search(rf"\b{re.escape(name)}(?:,[^,]{{1,60}},)?(?: [a-z]+ly)? (?:had (?!to\b|a\b|the\b|his\b|her\b|on\b|hold\b)|would\b|hadn't|used to)", told) or re.search(r"\b(?:years ago|once|had been|as a (?:girl|boy|child))\b", told):
        return False
    return bool(re.search(rf"\b{re.escape(name)}(?:,[^,]{{1,60}},)?(?: [a-z]+ly)? {_DOES}\b|\b(?:said|asked|came|sat|stood) {re.escape(name)}\b", told))


def deaths(book: BookText, rows: list[Line] | None = None) -> list[Problem]:
    """Somebody who has died speaks or acts in a later chapter."""
    rows, out = rows if rows is not None else lines(book), []
    for name in people(book):
        gone = next((r for r in rows if re.search(rf"\b{re.escape(name)}(?:,[^,]{{1,40}},)? {_DIED}\b", r.told) and not re.search(r"\b(?:nearly|almost|thought|if|could have|as if|like)\b", r.told)), None)
        if gone is None:
            continue
        again = next((r for r in rows if r.chapter > gone.chapter and re.search(rf"\b(?:said|asked|answered) {re.escape(name)}\b|\b{re.escape(name)} (?:said|asked|walked|smiled|nodded|laughed|sat|stood|came|ran|looked)\b", r.told)
                      and not _BEFORE.search(r.told) and not _OTHER_PLACE.search(r.told)), None)
        if again is not None:
            out.append(Problem("timeline_dead", CONSISTENCY, WARNING, f"{name} has died, and acts again later", _MUST, "Move the later scene to an earlier time and say so, or take this person out of it.", again.title, quote=again.text[:300],
                               detail="The app can't tell a flashback, a dream or a ghost from a mistake.", keeps="why both places are right (for example, a memory or a dream)", mark=f"dead {name}", old_books=False,
                               other=gone.text[:300], other_chapter=gone.title, on_purpose=True))
    return out


_TOMORROW = re.compile(rf"\b(?:[Tt]omorrow(?:'s| is|,| will be) ({_DAY})|({_DAY}) tomorrow|[Ii]t's ({_DAY}) tomorrow)\b")
_TODAY = re.compile(rf"\b(?:[Tt]oday(?:'s| is| was) (?:a )?({_DAY})|[Ii]t(?:'s| is| was) (?:only |already |still )?({_DAY})(?: today)?)\b(?! (?:morning|evening|night|afternoon)? ?when)")


def weekdays(book: BookText, rows: list[Line] | None = None) -> list[Problem]:
    """"Tomorrow is Friday" in a scene that is not on a Thursday."""
    rows, out = rows if rows is not None else lines(book), []
    for i, r in enumerate(rows):
        if r.day is None or _BEFORE.search(r.told):
            continue
        for pattern, shift, word in ((_TOMORROW, 1, "tomorrow"), (_TODAY, 0, "today")):
            m = pattern.search(r.spoken)
            if not m:
                continue
            said = _first(m)
            if DAYS.index(said) == (r.day + shift) % 7:
                continue
            anchor = next((x for x in reversed(rows[:i]) if x.chapter == r.chapter and re.search(rf"\b{day_name(r.day)}\b", x.told)), None)
            if anchor is None:
                continue  # the day of this scene was read from another chapter: too thin to say anything
            out.append(Problem("timeline_weekday", CONSISTENCY, WARNING, f"The scene is on {day_name(r.day)}, but somebody says that {word} is {said}", _MUST, "Change one of the two days.", r.title, quote=r.text[:300],
                               keeps="why both are right", mark=f"weekday {r.text[:80]}", old_books=False, other=anchor.text[:300], other_chapter=anchor.title))
    return out


_DATE = re.compile(rf"\b({_DAY}),? (?:the )?(?:(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({'|'.join(MONTHS)})|({'|'.join(MONTHS)}) (\d{{1,2}})(?:st|nd|rd|th)?)(?:,? ((?:1[6-9]|20)\d{{2}}))?\b")


def dates(book: BookText) -> list[Problem]:
    """A date with its weekday that the calendar doesn't have, or two dates that can't both be in one year."""
    out, first = [], None
    for c in book.chapters:
        for s in w.sentence_list(w.straight(w.plain_text(c.content))):
            for m in _DATE.finditer(s):
                day, month = int(m.group(2) or m.group(5)), MONTHS.index(m.group(3) or m.group(4)) + 1
                if day > calendar.monthrange(2024, month)[1]:
                    continue
                if m.group(6):
                    year = int(m.group(6))
                    if day <= calendar.monthrange(year, month)[1] and (real := DAYS[calendar.weekday(year, month, day)]) != m.group(1):
                        out.append(Problem("date_weekday", CONSISTENCY, BLOCKER, f"{day} {MONTHS[month - 1]} {year} was a {real}, not a {m.group(1)}", "Anybody with a calendar can see it.", f"Write {real}, or change the date.",
                                           c.title, quote=s[:300], keeps="why the weekday is right (for example, another calendar)", mark=f"date {m.group(0)}", old_books=False))
                    continue
                at = (sum(calendar.monthrange(2023, x)[1] for x in range(1, month)) + day - DAYS.index(m.group(1))) % 7
                if first is None:
                    first = (at, m.group(0), c.title, s, month)
                elif at != first[0] and not (min(month, first[4]) <= 2 < max(month, first[4]) and (at - first[0]) % 7 in (1, 6)):
                    out.append(Problem("date_pair", CONSISTENCY, WARNING, f"'{first[1]}' and '{m.group(0)}' can't be in the same year", "A careful reader counts the days.", "Change one of the two, or say that years lie between them.", c.title,
                                       quote=s[:300], keeps="why both are right (for example, they are in different years)", mark=f"dates {first[1]} {m.group(0)}", old_books=False, other=first[3][:300], other_chapter=first[2]))
    return out


def problems(book: BookText) -> list[Problem]:
    out = dates(book)
    if book.kind.fiction and len(book.chapters) > 1 and book.kind.key != "stories":  # a collection has a calendar for each story
        rows = lines(book)
        out += absences(book, rows) + deaths(book, rows) + weekdays(book, rows)
    return out


def calendar_of(book: BookText) -> list[tuple[str, str]]:
    """(chapter, the days it is set on), as the app read them: for the report."""
    days: dict[str, list[str]] = {}
    for r in lines(book):
        if r.day is not None and day_name(r.day) not in days.setdefault(r.title, []):
            days[r.title].append(day_name(r.day))
    return [(t, ", ".join(d)) for t, d in days.items() if d]
