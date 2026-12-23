"""Using AI answers without ever changing the owner's text (v0.20).

Free models rarely copy text back exactly: they straighten curly quotes, change list marks, split or join
paragraphs, wrap the answer in code fences, think aloud in ``<think>`` blocks and add remarks such as "Here are
the new pages" or "I hope this helps". This module makes such answers usable while the chapter's own text stays
byte for byte as it was:

* ``plan_additions`` reads an answer that adds to a chapter, either only the new paragraphs placed with lines such
  as ``>>> AFTER P3``, or the whole chapter with new paragraphs in it, and returns just the NEW parts with the
  paragraph each goes after. Paragraphs that repeat existing text, with or without small changes, are recognised
  and left out: existing text is never taken from the answer.
* ``insert_parts`` puts the kept parts into the original at paragraph boundaries.
* ``correction_groups`` turns the insertions into small (original passage, passage with the new part) pairs that
  apply cleanly one after another, so other corrections in the chapter still apply.
* ``locate`` finds a passage a model quoted back (quotes, dashes, emphasis marks and spacing ignored) and returns
  where the exact original is.
* ``match_quotes`` and ``uk_spelling`` make new text follow the book's quote marks and UK spelling.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from rapidfuzz import fuzz

from kdp_autopilot.factory.chapter_checks import word_count
from kdp_autopilot.factory.guards import BOILERPLATE_PATTERNS, STYLE_IMITATION, find_placeholders

# --- paragraphs -------------------------------------------------------------------------------------------------

_BLANK = re.compile(r"\n[ \t]*\n\s*")
_FENCE_LINE = re.compile(r"^\s*(?:```|~~~)")


@dataclass(frozen=True)
class Block:
    start: int
    end: int
    text: str


def blocks(text: str) -> list[Block]:
    """The paragraphs of ``text`` (split at blank lines) with their place in it; a fenced code block stays whole."""
    raw: list[Block] = []
    pos = 0
    for m in [*_BLANK.finditer(text), None]:
        chunk_end = m.start() if m else len(text)
        chunk = text[pos:chunk_end]
        if chunk.strip():
            lead = len(chunk) - len(chunk.lstrip())
            raw.append(Block(pos + lead, pos + len(chunk.rstrip()), chunk.strip()))
        if m:
            pos = m.end()
    out: list[Block] = []
    open_fence = False
    for block in raw:
        fences = sum(1 for line in block.text.splitlines() if _FENCE_LINE.match(line))
        if open_fence and out:
            last = out.pop()
            block = Block(last.start, block.end, text[last.start:block.end])
        out.append(block)
        if fences % 2:
            open_fence = not open_fence
    return out


# --- comparing text the way a reader would -----------------------------------------------------------------------

_TYPO = str.maketrans({"“": '"', "”": '"', "„": '"', "‟": '"', "″": '"', "‘": "'", "’": "'", "‚": "'", "‛": "'",
                       "′": "'", "–": "-", "—": "-", "‒": "-", "−": "-", "\u00a0": " ", "\u2009": " ",
                       "\u202f": " "})
_LABEL = re.compile(r"\[\s*P\s*\d{1,4}\s*\]\s*:?\s*", re.I)
_LINE_MARKS = re.compile(r"(?m)^\s*(?:>+\s*)?(?:#{1,6}\s+)?(?:[-*+•]\s+|\d{1,3}[.)]\s+)?")


def key(text: str) -> str:
    """Text reduced for comparison: quote marks, dashes, list and heading marks, emphasis, writing lines, labels
    such as [P3], spacing and case are ignored."""
    t = unicodedata.normalize("NFKC", text or "").translate(_TYPO)
    t = _LABEL.sub("", t)
    t = _LINE_MARKS.sub("", t)
    t = re.sub(r"[*_`~]+", " ", t)
    return " ".join(t.lower().split())


def _in_order(small: list[str], big: list[str]) -> bool:
    """Every word of ``small`` appears in ``big`` in the same order."""
    words = iter(big)
    return all(any(w == other for other in words) for w in small)


def _same(a: str, b: str) -> bool:
    """Two paragraph keys say the same thing: equal, one inside the other, a few words added to or taken from the
    other (in the same order), or (for longer ones) a near copy. Pages that differ by a word ("cat"/"dog") are not
    the same."""
    if not a or not b:
        return False
    if a == b:
        return True
    shorter = min(len(a), len(b))
    if shorter >= 24 and (a in b or b in a):
        return True
    small, big = sorted((a.split(), b.split()), key=len)
    if len(small) >= 5 and len(big) <= len(small) * 1.6 and _in_order(small, big):
        return True
    return shorter >= 40 and fuzz.ratio(a, b) >= 88


def _echo(k: str, originals: list[str]) -> bool:
    """An answer paragraph that only repeats existing text (all of a paragraph, or a part of one)."""
    return bool(k) and any(k == o or (len(k) >= 12 and k in o) for o in originals)


# --- cleaning an answer -------------------------------------------------------------------------------------------

_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_CHATTER = [re.compile(p) for p in (
    r"^(?:sure|certainly|of course|absolutely|got it)\b",
    r"^here(?: is|'s| are)\b.{0,80}\b(?:new|extra|additional|expanded|extended|longer|lengthened|revised|updated|"
    r"rewritten|requested)\b",
    r"^here(?: is|'s| are)\b.{0,60}\b(?:pages?|paragraphs?|chapter|version|content|material|additions?)\b.{0,40}:$",
    r"^below (?:is|are)\b",
    r"^i(?:'ve| have)? (?:added|expanded|lengthened|extended|kept|included|inserted|preserved|left|appended|wrote|"
    r"written|made|created)\b.{0,200}\b(?:chapter|pages?|paragraphs?|text|content|material|words|version|"
    r"existing|activities)\b",
    r"^(?:this|the) (?:expanded|extended|longer|lengthened|revised|updated|new|final|complete) (?:version|chapter|"
    r"text|draft)\b",
    r"^these (?:new |extra |additional )?(?:pages|paragraphs|additions|activities|sections) (?:add|bring|keep|"
    r"follow|extend|expand|match|fit|take|make|give|provide)\b",
    r"^(?:i hope|hope (?:this|these|it|you)|let me know|feel free|happy to help|would you like|good luck)\b",
    r"^\(?(?:word count|total words|new words|total:? \d|approximately \d+|about \d+ (?:new )?words|\d+ words)\b",
    r"^note:? (?:i |i've|i have|this (?:version|expansion|chapter)|the (?:new|added|expanded|existing) "
    r"(?:pages|paragraphs|text|content)|all (?:the )?existing|existing (?:text|paragraphs)|these (?:new|additions))",
    r"^(?:new|added|additional|extra) (?:pages?|paragraphs?|content|material|text)\s*:?$",
)]
_SEPARATOR = re.compile(r"[-*_=]{3,}")


def is_chatter(text: str) -> bool:
    """A remark to the person asking ("Here are the new pages:", "I hope this helps!"), not book content.
    Only used on the first and last paragraphs of an answer."""
    k = key(text)
    return bool(k) and len(k) <= 400 and any(p.search(k) for p in _CHATTER)


def clean_answer(answer: str) -> str:
    """Thinking blocks and code-fence lines removed."""
    text = _THINK.sub("", (answer or "").replace("\r\n", "\n"))
    return "\n".join(line for line in text.split("\n") if not _FENCE_LINE.match(line)).strip()


def _trim(found: list[str]) -> tuple[list[str], int]:
    """Remarks and separators dropped from both ends of a list of paragraphs."""
    dropped = 0
    while found and (is_chatter(found[0]) or _SEPARATOR.fullmatch(found[0].strip())):
        found, dropped = found[1:], dropped + 1
    while found and (is_chatter(found[-1]) or _SEPARATOR.fullmatch(found[-1].strip())):
        found, dropped = found[:-1], dropped + 1
    return found, dropped


# --- placing additions ----------------------------------------------------------------------------------------------

_MARK_AFTER = re.compile(r"^\W{0,6}(?:after|below)\s*(?:\[\s*)?(?:p|para(?:graph)?)\s*\.?\s*(\d{1,4})\s*\]?\W{0,6}$",
                         re.I)
_MARK_BEFORE = re.compile(r"^\W{0,6}before\s*(?:\[\s*)?(?:p|para(?:graph)?)\s*\.?\s*(\d{1,4})\s*\]?\W{0,6}$", re.I)
_MARK_END = re.compile(r"^\W{0,6}(?:at the end|at end|end of (?:the )?chapter|after the last paragraph)\W{0,6}$", re.I)
_MARK_INLINE = re.compile(r"^\s*>{2,}\s*(?:after|below)\s*\[?\s*(?:p|para(?:graph)?)\s*\.?\s*(\d{1,4})\s*\]?\s*"
                          r"[:\-–—]\s*(\S.*)$", re.I)
_FILL_IN = re.compile(r"\[\s*(?:your|child'?s?|the child'?s?|name|write)[^\]\n]{0,40}\]", re.I)
_H1 = re.compile(r"^#(?!#)\s")
_END = -1  # "at the end", resolved once the chapter's paragraph count is known


@dataclass(frozen=True)
class Part:
    after: int  # index of the chapter paragraph the new text goes after (0 = the first paragraph, the heading)
    text: str  # the new paragraphs, Markdown, separated by blank lines


@dataclass
class Plan:
    parts: list[Part]
    notes: list[str] = field(default_factory=list)
    mode: str = "additions"  # "markers" (placed by the model), "chapter" (whole chapter sent back), "additions"

    @property
    def words(self) -> int:
        return sum(word_count(p.text) for p in self.parts)


def _segments(text: str) -> list[tuple[int | None, str]]:
    """(paragraph index the text goes after, or None before any marker; text) for an answer with >>> markers."""
    segments: list[tuple[int | None, list[str]]] = [(None, [])]
    for line in text.split("\n"):
        stripped = line.strip()
        inline = _MARK_INLINE.match(stripped)
        if inline:
            segments.append((max(int(inline.group(1)) - 1, 0), [inline.group(2)]))
        elif m := _MARK_AFTER.match(stripped):
            segments.append((max(int(m.group(1)) - 1, 0), []))
        elif m := _MARK_BEFORE.match(stripped):
            segments.append((max(int(m.group(1)) - 2, 0), []))
        elif _MARK_END.match(stripped):
            segments.append((_END, []))
        else:
            segments[-1][1].append(line)
    return [(slot, "\n".join(lines).strip()) for slot, lines in segments]


def _paragraphs(text: str) -> list[str]:
    return [b.text for b in blocks(text)]


def _align(answer: list[str], originals: list[str]) -> list[int | None]:
    """For each answer paragraph, the index of the chapter paragraph it repeats (None for new ones). Exact matches
    are found first (in order); between them, near copies are paired in order."""
    akeys = [key(a) for a in answer]
    matched: list[int | None] = [None] * len(answer)
    pairs = SequenceMatcher(None, akeys, originals, autojunk=False).get_matching_blocks()
    prev_a = prev_o = 0
    for m in pairs:
        cursor = prev_o
        for i in range(prev_a, m.a):  # the gap before this run of exact matches
            for j in range(cursor, m.b):
                if _same(akeys[i], originals[j]):
                    matched[i], cursor = j, j + 1
                    break
        for k in range(m.size):
            if akeys[m.a + k]:
                matched[m.a + k] = m.b + k
        prev_a, prev_o = m.a + m.size, m.b + m.size
    return matched


def _new_text(paragraph: str, notes: list[str]) -> str | None:
    """A new paragraph made safe to add, or None to leave it out (with a note why)."""
    text = _LABEL.sub("", paragraph).strip()
    if not key(text) or _MARK_AFTER.match(text) or _MARK_END.match(text):
        return None
    if _H1.match(text):
        notes.append("A second chapter heading in the answer was left out.")
        return None
    if any(re.search(p, text, re.I) for p in BOILERPLATE_PATTERNS) or STYLE_IMITATION.search(text):
        notes.append("A paragraph with an AI remark was left out.")
        return None
    text = _FILL_IN.sub("____________", text)
    if find_placeholders(text):
        notes.append("A paragraph with placeholder text was left out.")
        return None
    return text


def plan_additions(original: str, answer: str, *, uk: bool = False) -> Plan:
    """The new parts in an answer that adds to the chapter ``original``. The chapter's text is never taken from
    the answer: only paragraphs that are not already in the chapter are kept."""
    chapter = blocks(original)
    if not chapter:
        raise ValueError("The chapter has no text.")
    last = len(chapter) - 1
    originals = [key(b.text) for b in chapter]
    text = clean_answer(answer)
    notes: list[str] = []
    placed: list[tuple[int, str]] = []
    segments = _segments(text)
    if len(segments) > 1:
        mode = "markers"
        dropped_total = 0
        for slot, body in segments:
            found, dropped = _trim(_paragraphs(body))
            dropped_total += dropped
            where = last if slot in (None, _END) or slot > last else slot
            placed += [(where, p) for p in found if not _echo(key(p), originals)]
    else:
        found, dropped_total = _trim(_paragraphs(text))
        heading = next((i for i, p in enumerate(found) if _H1.match(p) and _same(key(p), originals[0])), None)
        if heading:  # anything before the chapter's own heading is a remark
            dropped_total += heading
            found = found[heading:]
        matched = _align(found, originals)
        if not any(m is not None for m in matched):
            mode = "additions"
            placed = [(last, p) for p in found]
        else:
            mode = "chapter"
            first = next(m for m in matched if m is not None)
            anchor = None
            for paragraph, m in zip(found, matched, strict=True):
                if m is not None:
                    anchor = m if anchor is None else max(anchor, m)
                elif not _echo(key(paragraph), originals):
                    placed.append((anchor if anchor is not None else max(first - 1, 0), paragraph))
    if dropped_total:
        notes.append(("1 remark to you" if dropped_total == 1 else f"{dropped_total} remarks to you")
                     + " (such as 'Here are the new pages') " + ("was" if dropped_total == 1 else "were") + " left out.")
    parts: list[Part] = []
    changes: dict[tuple[str, str], int] = {}
    for where, paragraph in placed:
        clean = _new_text(paragraph, notes)
        if clean is None:
            continue
        clean = match_quotes(clean, original)
        if uk:
            clean, made = uk_spelling(clean)
            for change, n in made.items():
                changes[change] = changes.get(change, 0) + n
        if parts and parts[-1].after == where:
            parts[-1] = Part(where, parts[-1].text + "\n\n" + clean)
        else:
            parts.append(Part(where, clean))
    parts.sort(key=lambda p: p.after)  # stable: the answer's order is kept within a place
    merged: list[Part] = []
    for part in parts:
        if merged and merged[-1].after == part.after:
            merged[-1] = Part(part.after, merged[-1].text + "\n\n" + part.text)
        else:
            merged.append(part)
    if note := spelling_note(changes):
        notes.append(note)
    return Plan(merged, list(dict.fromkeys(notes)), mode)


def insert_parts(original: str, parts: list[Part]) -> str:
    """The original with each part put after its paragraph; every character of the original is kept."""
    chapter = blocks(original)
    by_slot: dict[int, list[str]] = {}
    for part in parts:
        by_slot.setdefault(min(max(part.after, 0), len(chapter) - 1), []).append(part.text.strip())
    out, pos = [], 0
    for index, block in enumerate(chapter):
        if index in by_slot:
            out.append(original[pos:block.end])
            out.extend("\n\n" + t for t in by_slot[index] if t)
            pos = block.end
    out.append(original[pos:])
    return "".join(out)


def simulate(text: str, pairs: list[tuple[str, str]]) -> str | None:
    """The text after replacing each (original, proposed) pair in turn, as applying corrections does; None if a
    passage is not found exactly once when its turn comes."""
    for old, new in pairs:
        if text.count(old) != 1:
            return None
        text = text.replace(old, new, 1)
    return text


def correction_groups(original: str, parts: list[Part]) -> list[tuple[str, str]]:
    """(original passage, passage with the new parts) pairs that together make ``insert_parts``. Each passage is
    the paragraph a part goes after, widened backwards until it is found only once; parts whose passages would
    overlap share one pair. Falls back to one pair for the whole chapter if the small ones would not apply."""
    chapter = blocks(original)
    target = insert_parts(original, parts)
    slots = sorted({min(max(p.after, 0), len(chapter) - 1) for p in parts if p.text.strip()})
    groups: list[list] = []  # [first paragraph, last paragraph, slots]
    for slot in slots:
        start = slot
        while start > 0 and original.count(original[chapter[start].start:chapter[slot].end]) != 1:
            start -= 1
        if groups and start <= groups[-1][1]:
            groups[-1][1] = slot
            groups[-1][2].append(slot)
        else:
            groups.append([start, slot, [slot]])
    pairs = []
    for first, last, group_slots in groups:
        pieces, pos = [], chapter[first].start
        for slot in group_slots:
            pieces.append(original[pos:chapter[slot].end])
            pieces.extend("\n\n" + p.text.strip() for p in parts
                          if min(max(p.after, 0), len(chapter) - 1) == slot and p.text.strip())
            pos = chapter[slot].end
        pairs.append((original[chapter[first].start:chapter[last].end], "".join(pieces)))
    if pairs and simulate(original, pairs) == target:
        return pairs
    return [(original.strip(), target.strip())]


# --- following the book's style -----------------------------------------------------------------------------------

def match_quotes(text: str, reference: str) -> str:
    """``text`` with the quote marks the reference uses most: curly (“ ” ‘ ’) or straight (" ')."""
    curly = sum(reference.count(c) for c in "“”‘’")
    straight = reference.count('"') + len(re.findall(r"(?<=\w)'(?=\w)", reference))
    if curly > straight:
        text = re.sub(r"(?<=\w)'(?=\w)", "’", text)
        text = re.sub(r'(^|[\s(\[{—–-])"', r"\1“", text, flags=re.M).replace('"', "”")
        text = re.sub(r"(^|[\s(\[{—–-])'", r"\1‘", text, flags=re.M).replace("'", "’")
    elif straight > curly:
        text = text.translate(str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'"}))
    return text


# (US form, UK form) for common words; ``\\1`` keeps the ending (colors → colours). Only used on NEW text, and only
# when the book itself uses UK spelling.
_UK_WORDS = (
    (r"color(s|ed|ing|ings|ful|fully|less)?", r"colour\1"), (r"favorite(s)?", r"favourite\1"),
    (r"centered", "centred"), (r"center(s)?", r"centre\1"), (r"behavior(s|al)?", r"behaviour\1"),
    (r"neighbor(s|hood|hoods|ly|ing)?", r"neighbour\1"), (r"honor(s|ed|ing|able)?", r"honour\1"),
    (r"humor(s)?", r"humour\1"), (r"flavor(s|ed|ing|ful)?", r"flavour\1"), (r"harbor(s)?", r"harbour\1"),
    (r"rumor(s|ed)?", r"rumour\1"), (r"gray(s|ish|er|est)?", r"grey\1"), (r"theater(s)?", r"theatre\1"),
    (r"liter(s)?", r"litre\1"), (r"fiber(s)?", r"fibre\1"), (r"mold(s|ed|ing|y)?", r"mould\1"),
    (r"organiz(e|es|ed|ing|ation|ations|er|ers)", r"organis\1"), (r"recogniz(e|es|ed|ing|able)", r"recognis\1"),
    (r"realiz(e|es|ed|ing)", r"realis\1"), (r"apologiz(e|es|ed|ing)", r"apologis\1"),
    (r"memoriz(e|es|ed|ing)", r"memoris\1"), (r"categoriz(e|es|ed|ing)", r"categoris\1"),
    (r"practic(ing|ed)", r"practis\1"), (r"travel(ed|ing|er|ers)", r"travell\1"), (r"label(ed|ing)", r"labell\1"),
    (r"cancel(ed|ing)", r"cancell\1"), (r"model(ed|ing)", r"modell\1"), (r"catalog(s)?", r"catalogue\1"),
    (r"dialog(s)?", r"dialogue\1"), (r"pajamas", "pyjamas"), (r"airplane(s)?", r"aeroplane\1"),
    (r"mom(s)?", r"mum\1"), (r"mommy", "mummy"), (r"mommies", "mummies"), (r"math", "maths"), (r"cozy", "cosy"),
    (r"defense", "defence"), (r"jewelry", "jewellery"), (r"donut(s)?", r"doughnut\1"),
    (r"plow(s|ed|ing)?", r"plough\1"), (r"aluminum", "aluminium"),
)
_UK_RE = re.compile(r"\b(?:" + "|".join(p for p, _ in _UK_WORDS) + r")\b", re.I)


def _uk_form(word: str) -> str | None:
    lower = word.lower()
    for pattern, template in _UK_WORDS:
        m = re.fullmatch(pattern, lower)
        if m:
            return m.expand(template)
    return None


def uk_spelling(text: str) -> tuple[str, dict[tuple[str, str], int]]:
    """``text`` with common US spellings in UK form (color → colour, favorite → favourite, recognize →
    recognise, mom → mum), keeping capitals; and how often each (US, UK) change was made."""
    changed: dict[tuple[str, str], int] = {}

    def repl(m: re.Match) -> str:
        word = m.group(0)
        uk = _uk_form(word)
        if not uk or uk == word.lower():
            return word
        if word.isupper() and len(word) > 1:
            out = uk.upper()
        elif word[0].isupper():
            out = uk[0].upper() + uk[1:]
        else:
            out = uk
        changed[(word.lower(), uk)] = changed.get((word.lower(), uk), 0) + 1
        return out

    return _UK_RE.sub(repl, text), changed


def spelling_note(changes: dict[tuple[str, str], int]) -> str | None:
    if not changes:
        return None
    listed = ", ".join(f"{us} → {uk}" + (f" ({n}x)" if n > 1 else "") for (us, uk), n in changes.items())
    return f"UK spelling used in the new text, like the rest of the book: {listed}."


# --- finding a quoted passage -------------------------------------------------------------------------------------

_LOCATE = {"“": '"', "”": '"', "„": '"', "‟": '"', "‘": "'", "’": "'", "‚": "'", "‛": "'", "–": "-", "—": "-",
           "‒": "-", "−": "-", "…": "...", "\u00a0": " ", "\u2009": " ", "\u202f": " "}


def _fold_map(text: str) -> tuple[str, list[int]]:
    """``text`` with quotes, dashes and spacing normalised and emphasis marks dropped, and for each character of
    the result the index of the character of ``text`` it came from."""
    chars: list[str] = []
    index: list[int] = []
    space = False
    for i, ch in enumerate(text):
        if ch in "*_`":
            continue
        rep = _LOCATE.get(ch, ch)
        if rep.isspace():
            if space or not chars:
                continue
            chars.append(" ")
            index.append(i)
            space = True
            continue
        space = False
        for r in rep:
            chars.append(r)
            index.append(i)
    while chars and chars[-1] == " ":
        chars.pop()
        index.pop()
    return "".join(chars), index


def locate(text: str, passage: str) -> tuple[int, int] | None:
    """Where ``passage`` is in ``text``: exactly, or ignoring quote marks, dashes, emphasis marks and spacing.
    None if it is not there or is there more than once."""
    passage = (passage or "").strip()
    if not passage:
        return None
    count = text.count(passage)
    if count == 1:
        start = text.find(passage)
        return start, start + len(passage)
    if count > 1:
        return None
    folded, index = _fold_map(text)
    needle, _ = _fold_map(passage)
    if not needle:
        return None
    first = folded.find(needle)
    if first == -1 or folded.find(needle, first + 1) != -1:
        return None
    return index[first], index[first + len(needle) - 1] + 1


def occurrences(text: str, passage: str) -> int:
    """How many times ``passage`` is in ``text``, ignoring quote marks, dashes, emphasis marks and spacing."""
    folded, _ = _fold_map(text)
    needle, _ = _fold_map((passage or "").strip())
    if not needle:
        return 0
    count, start = 0, folded.find(needle)
    while start != -1:
        count += 1
        start = folded.find(needle, start + 1)
    return count
