"""Stories: people and facts that stay the same, a steady point of view and tense, scenes, talk and pace."""

from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, MINOR, BookText, Finding, Outcome, check, outcome
from kdp_autopilot.bookcraft.checks.structure import key_stems
from kdp_autopilot.quality.text import prose_paragraphs

_COLOURS = "blue|green|brown|gray|grey|hazel|black|amber|violet|dark"
_HAIR = "black|brown|blond|blonde|red|gray|grey|white|silver|auburn|ginger|dark|fair"
_STORY = (k.FICTION,)


def _names(book: BookText) -> list[str]:
    if book.craft and book.craft.characters:
        return [p.name.split()[0] for p in book.craft.characters if p.name]
    found = Counter(re.findall(r"(?<=[a-z,] )([A-Z][a-z]{2,})\b", w.narration(book.text)))
    return [n for n, c in found.most_common(12) if c >= 6]


def _facts(book: BookText) -> dict[tuple[str, str], list[tuple[str, str, str]]]:
    """(name, what) -> [(value, chapter, sentence)] for eyes, hair and age, from the plan and the text."""
    out = defaultdict(list)
    names = _names(book)
    for p in (book.craft.characters if book.craft else []):
        first = p.name.split()[0] if p.name else ""
        for what, colours in (("eyes", _COLOURS), ("hair", _HAIR)):
            if m := re.search(rf"\b({colours})\b(?:[- ]\w+)? {what}\b", p.looks, re.I):
                out[first, what].append((m.group(1).lower(), "the plan", p.looks))
    for c in book.chapters:
        for s in w.sentence_list(w.straight(w.prose(c.content))):
            here = [n for n in names if re.search(rf"\b{re.escape(n)}\b", s)]
            if len(here) != 1:
                continue
            n = here[0]
            for what, colours in (("eyes", _COLOURS), ("hair", _HAIR)):
                for m in re.finditer(rf"\b{n}'s (?:\w+,? ){{0,2}}?({colours})\b(?: \w+)? {what}\b|\b{n}'s {what} (?:was|were) (?:\w+ )?({colours})\b", s, re.I):
                    out[n, what].append(((m.group(1) or m.group(2)).lower(), c.title, s))
            for m in re.finditer(rf"\b{n}(?:, (?:who )?(?:was |is )?| was | is | turned |, just turned )(\d{{1,2}}|{'|'.join(_AGES)})"
                                 rf"(?:,| years? old|\.| and | when )", s):
                out[n, "age"].append((str(_AGES.get(m.group(1).lower(), m.group(1))), c.title, s))
    return out


_AGES = {x: i for i, x in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                   "fifteen sixteen seventeen eighteen nineteen twenty".split())}
_SAME = ({"gray", "grey", "silver", "white"}, {"blond", "blonde", "fair"}, {"red", "auburn", "ginger"}, {"brown", "dark", "hazel"},
         {"black", "dark"})


@check("continuity", "People stay the same", k.STRUCTURE, CRITICAL, families=_STORY)
def continuity(book: BookText) -> Outcome | None:
    """Eyes, hair and age that change, and names spelled two ways."""
    if len(book.chapters) < 2:
        return None
    found = []
    for (name, what), items in _facts(book).items():
        if book.kind.key == "stories" and what == "age":
            continue
        first, where, there = items[0]
        for value, chapter, sentence in items[1:]:
            if value == first or any(value in g and first in g for g in _SAME):
                continue
            if what == "age" and int(value) - int(first) in (0, 1):
                continue  # a birthday
            found.append(Finding(f"{name}'s {what}: {first} in {where}, but {value} here.", chapter, sentence[:240],
                                 "Choose one.", there[:240], where))
            break
    counts = Counter(re.findall(r"\b[A-Z][a-z]{3,}\b", w.narration(w.straight(book.text))))
    for n in _names(book):
        for other, times in counts.items():
            if other != n and other not in _names(book) and len(n) > 3 and abs(len(other) - len(n)) <= 1 and \
                    other[0] == n[0] and _one_apart(n, other) and times <= max(3, counts[n] // 6):
                where = next(c.title for c in book.chapters if re.search(rf"\b{other}\b", c.content))
                found.append(Finding(f"'{other}' ({times} times) may be '{n}' spelled wrong.", where, fix=f"Use {n}."))
    made = outcome(found, "Eyes, hair, ages and names stay the same, as far as the app can see.", each=45)
    return made


def _one_apart(a: str, b: str) -> bool:
    if a + "s" == b or b + "s" == a:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1 and a[1:3] == b[1:3]
    short, long = sorted((a, b), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


@check("point_of_view", "One point of view", k.STRUCTURE, MAJOR, kinds=("novel",))
def point_of_view(book: BookText) -> Outcome | None:
    planned = (book.craft.pov if book.craft else "").lower()
    if re.search(r"\b(?:two|both|alternat\w+|several|multiple|dual)\b", planned):
        return None
    rates = []
    for c in book.chapters:
        text = w.narration(w.straight(w.prose(c.content)))
        if w.count(text) >= 150:
            rates.append((w.per_thousand(len(re.findall(r"\b(?:I|me|my|I'm|I'd|I've)\b", text)), w.count(text)), c.title))
    if len(rates) < 2:
        return None
    first = "first" in planned if planned else statistics.median(r for r, _ in rates) > 12
    wrong = [Finding("Told as 'I', unlike the rest of the book." if not first else "Not told as 'I', unlike the rest.", t,
                     fix="Tell it from the same point of view, or make the change plain to the reader.")
             for r, t in rates if (r > 12) != first]
    return outcome(wrong, f"Told in the {'first' if first else 'third'} person throughout.", each=90, per=max(1, len(rates) / 2))


_PAST = re.compile(r"\b(?:was|were|had|did|said|went|came|took|looked|asked|made|knew|thought|saw|felt|got|stood|turned|gave|found|left|told|walked|heard|put|sat|ran)\b")
_PRESENT = re.compile(r"\b(?:is|are|has|does|says|goes|comes|takes|looks|asks|makes|knows|thinks|sees|feels|gets|stands|turns|gives|finds|leaves|tells|walks|hears|puts|sits|runs)\b")


@check("tense", "One tense", k.STRUCTURE, MAJOR, families=_STORY)
def tense(book: BookText) -> Outcome | None:
    shares = []
    for c in book.chapters:
        text = w.narration(w.straight(w.prose(c.content)))
        past, now = len(_PAST.findall(text)), len(_PRESENT.findall(text))
        if past + now >= 15:
            shares.append((past / (past + now), c.title))
    if len(shares) < 2:
        return None
    main = statistics.median(s for s, _ in shares) >= 0.5
    if book.kind.key == "stories":
        found = [Finding("Past and present tense are mixed in one story.", t) for s, t in shares if 0.3 < s < 0.7]
    else:
        found = [Finding(f"Told in the {'present' if main else 'past'} tense, unlike the rest.", t) for s, t in shares
                 if (s >= 0.5) != main] + [Finding("Past and present tense are mixed.", t) for s, t in shares
                                           if 0.3 < s < 0.7 and (s >= 0.5) == main]
    return outcome(found, f"Told in the {'past' if main else 'present'} tense." if book.kind.key != "stories"
                   else "Each story keeps to one tense.", each=80, per=max(1, len(shares) / 2))


@check("dialogue", "People talk, and sound natural", k.CONTENT, MAJOR, families=_STORY)
def dialogue(book: BookText) -> Outcome | None:
    text = w.straight("\n\n".join("\n\n".join(prose_paragraphs(c.content)) for c in book.chapters))
    total = w.count(text)
    if total < 1200:
        return None
    lines = w.dialogue(text)
    share = sum(w.count(x) for x in lines) / total
    found = []
    if share < 0.08:
        found.append(Finding(f"Only {share:.0%} of the words are spoken.", fix="Turn some summary into scenes with talk."))
    if share > 0.72:
        found.append(Finding(f"{share:.0%} of the words are spoken.", fix="Show what people do and what is around them."))
    fancy = re.findall(r"[\"”],? (?:\w+ )?(exclaimed|opined|retorted|quipped|interjected|chortled|mused|uttered|proclaimed|declared|"
                       r"breathed|hissed|growled|chuckled|gushed|intoned)\b", text)
    if len(fancy) > max(4, len(lines) // 12):
        found.append(Finding(f"{len(fancy)} fancy words for 'said' ({', '.join(sorted(set(fancy))[:5])}).", fix="Use 'said', or none."))
    adverbs = re.findall(r"\b(?:said|asked|replied|whispered) (\w+ly)\b", text)
    if len(adverbs) > max(5, len(lines) // 15):
        found.append(Finding(f"{len(adverbs)} times 'said ...ly' ({', '.join(sorted(set(adverbs))[:5])}).",
                             fix="Let the words show the tone."))
    speeches = [x for x in lines if w.count(x) > 90]
    found += [Finding(f"A speech of {w.count(x)} words without a break.", None, x[:200]) for x in speeches[:4]]
    return outcome(found, f"{share:.0%} of the words are spoken, with plain tags.", each=28)


@check("show", "Shown, not explained", k.CONTENT, MINOR, families=_STORY)
def show(book: BookText) -> Outcome | None:
    found, total = [], 0
    for c in book.chapters:
        text = w.narration(w.straight(w.prose(c.content)))
        n = w.count(text)
        total += n
        told = [w.around(text, *m.span()) for m in re.finditer(
            r"\b(?:he|she|they|I|[A-Z][a-z]+) (?:felt|was|were|seemed) (?:so |very |a little |suddenly |deeply )?(?:angry|sad|happy|nervous|"
            r"scared|afraid|excited|worried|relieved|jealous|proud|ashamed|lonely|anxious|frustrated|confused|surprised|"
            r"overwhelmed|determined)\b|\bcould(?:n't help but)? (?:feel|sense) (?:a|the)\b", text)]
        if n and w.per_thousand(len(told), n) > 4:
            found.append(Finding(f"{len(told)} feelings are named in this chapter.", c.title, told[0], "Show some through what people do."))
    return None if total < 800 else outcome(found, "Feelings are mostly shown.", each=70, per=len(book.chapters))


@check("pace", "Scenes and pace", k.CONTENT, MINOR, kinds=("novel",))
def pace(book: BookText) -> Outcome | None:
    found = []
    for c in book.chapters:
        paras = prose_paragraphs(c.content)
        if w.count(c.content) < 600:
            continue
        run = longest = 0
        for p in paras:
            run = 0 if '"' in w.straight(p) else run + w.count(p)
            longest = max(longest, run)
        if longest > 900:
            found.append(Finding(f"{longest:,} words in a row without anyone speaking.", c.title, fix="Break it with a scene."))
        last = w.straight(w.plain_text(paras[-1])) if paras else ""
        if re.search(r"\b(?:and (?:she|he|they|I) (?:knew|realized|realised) (?:that )?(?:everything|nothing|it) would|"
                     r"everything (?:had changed|would be (?:all right|okay))|for the first time in (?:a long time|years)|"
                     r"little did)\b", last, re.I):
            found.append(Finding("Ends on a stock line.", c.title, last[-200:], "End on what happens."))
    return outcome(found, "No long stretch without a scene.", each=60, per=max(1, len(book.chapters) / 2))


@check("threads", "Every promise is kept", k.STRUCTURE, MAJOR, kinds=("novel",))
def threads(book: BookText) -> Outcome | None:
    """Each planned clue or question must show up again in the part of the book where it was to end."""
    planned = book.craft.threads if book.craft else []
    if not planned or book.missing:
        return None
    found = []
    for t in planned:
        need = key_stems(t.what)
        if len(need) < 2 or not t.closes:
            continue
        late = " ".join(c.content for i, c in enumerate(book.chapters, 1) if i >= max(1, t.closes - 1))
        if len(need & key_stems(late)) / len(need) < 0.34:
            found.append(Finding(f"'{t.what}' should end in chapter {t.closes}, but its words don't come back there.",
                                 fix="Check that the reader gets an answer."))
    return outcome(found, f"All {len(planned)} planned threads come back where they should end.", each=70, per=max(1, len(planned) / 2))


@check("planned_people", "The planned people are in the book", k.COMPLETENESS, MINOR, families=(k.FICTION, k.CHILDREN))
def planned_people(book: BookText) -> Outcome | None:
    people = book.craft.characters if book.craft else []
    if not people or book.missing:
        return None
    found = [Finding(f"{p.name} is planned but never appears.") for p in people
             if p.name and not re.search(rf"\b{re.escape(p.name.split()[0])}\b", book.text, re.I)]
    return outcome(found, "Everyone who was planned appears.", each=60, per=max(1, len(people) / 2))


