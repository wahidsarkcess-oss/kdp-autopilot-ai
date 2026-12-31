"""Books the reader works with: guides, workbooks, journals, activity books, business and reference books."""

from __future__ import annotations

import re
from collections import defaultdict

from rapidfuzz import fuzz

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, MINOR, BookText, Finding, Outcome, check, outcome
from kdp_autopilot.bookcraft.checks.teaching import answers_for, units
from kdp_autopilot.quality.text import word_tokens

_LINES = re.compile(r"\[lines?:\s*(\d+)\]", re.I)
_VERBS = frozenset("""add answer ask bake blend book bring brush build buy call carry change check choose circle clean clear close
collect color colour compare complete connect cook copy count cover create cross cut decide describe dig divide do draw drill dry
empty explain feel fill find finish fix fold follow gather get give go grip hang heat help hold imagine join keep label lay
leave let lift lift line list listen look loosen lower make mark match measure mix move name note number open order pack paint pick place
plan plant play plug pour practise practice press pull push put rate read record remove repeat replace rest rewrite rinse roll
rub run sand save say score screw see select send set share shake show sit sketch slide solve sort spend split spread sprinkle stand start
stir stop store straighten switch take tap tell test think tick tie tighten time touch trace trim try turn type underline
unscramble unplug use wait walk warm wash watch water weigh wipe work wrap write if when before after once with for in on at from
now then first next slowly gently carefully every each""".split())


@check("steps", "Steps a beginner can follow", k.CONTENT, MAJOR, kinds=("guide",))
def steps(book: BookText) -> Outcome | None:
    found, lists, weak = [], 0, 0
    for c in book.chapters:
        items = w.numbered_items(c.content)
        if len(items) >= 3:
            lists += 1
        bad = [t for _, t in items if (first := re.sub(r"^\W*(?:step \d+[:.]?)?\W*", "", t, flags=re.I).split(" ")[0].lower().strip("*,:"))
               and first not in _VERBS]
        weak += len(bad)
        if len(items) >= 3 and len(bad) > len(items) / 2:
            found.append(Finding("Most steps do not start with what to do.", c.title, bad[0][:200], "Start each step with a verb."))
    if not book.chapters:
        return None
    share = lists / len(book.chapters)
    if share < 0.5:
        found.insert(0, Finding(f"Only {lists} of {len(book.chapters)} chapters give numbered steps.",
                                fix="Turn the main task of each chapter into steps."))
    return Outcome(min(100, 40 + 100 * share) - 20 * sum("Most steps" in f.message for f in found),
                   f"{lists} of {len(book.chapters)} chapters have numbered steps.", tuple(found))


@check("safety_first", "Warnings come before the step", k.ACCURACY, MAJOR, kinds=("guide",))
def safety_first(book: BookText) -> Outcome | None:
    """A dangerous job must have a warning, and it must stand before the numbered steps."""
    risky = re.compile(r"\b(?:mains|electric(?:al|ity)?|wiring|drill|(?:a|the|hand|circular) ?saw|sawing|chainsaw|ladder|bleach|ammonia|solvent|gas (?:line|pipe|valve)|"
                       r"boiling|hot oil|blade|chisel|asbestos|lye|acid)\b", re.I)
    found, seen = [], 0
    for c in book.chapters:
        text = c.content
        start = re.search(r"^\s{0,3}1[.)]\s", text, re.M)
        if not start or len(risky.findall(text)) < 2:
            continue
        seen += 1
        warn = re.search(r"\*\*(?:warning|safety|caution|danger)|\b(?:switch|turn) (?:it |the \w+ )?off\b|\bunplug\b|\bwear (?:gloves|goggles|eye|a mask|"
                         r"safety)|\bnever mix\b|\bkeep .{0,30}away\b", text, re.I)
        if not warn:
            found.append(Finding("The job can hurt someone, but no warning is given.", c.title, fix="Add a Warning box before step 1."))
        elif warn.start() > text.find("\n2", start.start()) > 0 and not re.search(r"\*\*(?:warning|safety)", text[:start.start()], re.I):
            found.append(Finding("The warning comes after the steps have started.", c.title, w.around(text, *warn.span())))
    return None if not seen else outcome(found, "Risky jobs start with a warning.", each=45)


@check("room_to_write", "Room to write", k.VISUAL, MAJOR, kinds=("workbook", "journal"))
def room_to_write(book: BookText) -> Outcome | None:
    us = units(book)
    if not us:
        return None
    found = []
    for c in us:
        room = sum(int(n) for n in _LINES.findall(c.content)) + 2 * len(re.findall(r"^\s*[-*]\s*\[ ?\]", c.content, re.M))
        room += 2 * len(re.findall(r"^\s*\|(?:\s*\|){2,}\s*$|^\s*\|[^|\n]+\|\s*\|", c.content, re.M))
        if room < 4:
            found.append(Finding("Nowhere to write.", c.title, fix="Add writing lines, tick boxes or a table to fill in."))
        if re.search(r"_{6,}", c.content):
            found.append(Finding("Rows of underscores print badly.", c.title, fix="Use [lines: 3]."))
    return outcome(found, "Every part gives room to write.", each=100, per=len(us))


@check("exercises", "Every part asks for something", k.CONTENT, MAJOR, kinds=("workbook",))
def exercises(book: BookText) -> Outcome | None:
    us = units(book)
    if not us:
        return None
    found, examples = [], 0
    for c in us:
        tasks = len(re.findall(r"^#{2,4}.*\b(?:exercise|activity|try|practice|your turn|plan|worksheet|check)\b", c.content, re.I | re.M)) + \
            len(w.numbered_items(c.content)) // 3
        if not tasks:
            found.append(Finding("No exercise in this unit.", c.title))
        examples += bool(re.search(r"\bexample\b", c.content, re.I))
        text = w.count(w.prose(c.content))
        if text > 700 and tasks < 2:
            found.append(Finding(f"{text} words of reading for {tasks} exercise(s).", c.title, fix="Cut the reading, add practice."))
    if examples < len(us) / 2:
        found.append(Finding("Fewer than half of the units show a filled-in example."))
    return outcome(found, "Every unit has exercises, and most show an example.", each=60, per=max(1, len(us) / 1.5))


@check("same_prompts", "No question is asked twice", k.ORIGINALITY, MAJOR, kinds=("workbook", "journal", "activity"))
def same_prompts(book: BookText) -> Outcome | None:
    items = []
    for c in units(book):
        for line in c.content.split("\n"):
            text = re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", line).strip("*_ ")
            if text.endswith("?") and 4 <= w.count(text) <= 45:
                items.append((c.title, text))
    if len(items) < 4:
        return None
    found = []
    for i, (title, a) in enumerate(items):
        for other, b in items[:i]:
            ta, tb = " ".join(word_tokens(a)), " ".join(word_tokens(b))
            if ta == tb or (len(ta) > 24 and fuzz.token_sort_ratio(ta, tb) >= 90):
                found.append(Finding(f"Nearly the same as a question in '{other}'.", title, a[:200], "Ask something new."))
                break
    return Outcome(100 - 260 * len(found) / len(items), f"{len(found)} of {len(items)} questions are repeats." if found
                   else f"All {len(items)} questions are different.", tuple(found))


# --- activity books: the app solves what it can -----------------------------------------------------------------------

_SCRAMBLE = re.compile(r"^\W*(?:[A-Z][a-z][^\n:]{0,40}:\W*)?([A-Z]{3,14})\W*\s*(?:=|:|→|->|—|–|-)?\s*(?:_{2,}|\[lines|$)", re.M)
_CODE = re.compile(r"\b((?:\d{1,2}[-, ]\s?){2,}\d{1,2})\b")


def _answer_word(text: str) -> str:
    m = re.search(r"\b([A-Z]{3,14})\b", text) or re.match(r"\W*([A-Za-z]{3,14})\b", text)
    return m.group(1).upper() if m else ""


@check("puzzles_right", "Word puzzles really work", k.ACCURACY, CRITICAL, kinds=("activity",))
def puzzles_right(book: BookText) -> Outcome | None:
    """Scrambles must use exactly the letters of the answer; number codes (1 = A) must spell it."""
    found, solved = [], 0
    for c in units(book):
        answers = dict(w.numbered_items(answers_for(book, c.title) or ""))
        scramble = bool(re.search(r"scrambl|jumbl|mixed[- ]up|anagram", c.title + c.content[:900], re.I))
        code = bool(re.search(r"\bcode\b|\bcipher\b|A\s*=\s*1", c.title + c.content[:900], re.I))
        for n, item in w.numbered_items(c.content):
            answer = _answer_word(answers.get(n, ""))
            if not answer:
                continue
            if scramble and (m := _SCRAMBLE.search(item)):
                solved += 1
                if sorted(m.group(1)) != sorted(answer):
                    found.append(Finding(f"{n}: the letters {m.group(1)} do not make {answer}.", c.title, item[:120], "Scramble the word again."))
                elif m.group(1) == answer:
                    found.append(Finding(f"{n}: {answer} is not scrambled at all.", c.title, item[:120]))
            elif code and (m := _CODE.search(item)):
                numbers = [int(x) for x in re.findall(r"\d+", m.group(1))]
                if all(1 <= x <= 26 for x in numbers):
                    solved += 1
                    spelled = "".join(chr(64 + x) for x in numbers)
                    if spelled != re.sub(r"[^A-Z]", "", answers.get(n, "").upper())[:len(spelled)]:
                        found.append(Finding(f"{n}: the code spells {spelled}, not {answer}.", c.title, item[:120]))
    if not solved:
        return None
    return outcome(found, f"The app solved {solved} word puzzles; all of them work.", each=50)


@check("instructions", "Says how each activity works", k.AUDIENCE, MAJOR, kinds=("activity",))
def instructions(book: BookText) -> Outcome | None:
    us = units(book)
    if not us:
        return None
    found = []
    for c in us:
        start = re.search(r"^\s{0,3}1[.)]\s", c.content, re.M)
        lead = w.plain_text(c.content[:start.start()] if start else c.content)
        lead = lead.split("\n", 1)[1] if "\n" in lead else ""
        if w.count(lead) < 8:
            found.append(Finding("No instructions before the first item.", c.title, fix="Say in one or two sentences what to do."))
        elif not re.search(r"\bexample\b|\bfor instance\b|\bdone for you\b|\blike this\b", c.content[:1500], re.I):
            found.append(Finding("No solved example.", c.title, fix="Show the first one done."))
        if len(w.numbered_items(c.content)) < 5:
            found.append(Finding("Fewer than five items.", c.title))
    return outcome(found, "Every activity says how it works and shows one.", each=50, per=len(us))


# --- business, self-help, reference ------------------------------------------------------------------------------------

@check("tools", "Something to use in every chapter", k.CONTENT, MAJOR, kinds=("business", "self_help"))
def tools(book: BookText) -> Outcome | None:
    n, found = len(book.chapters), []
    if not n:
        return None
    for c in book.chapters:
        has = re.search(r"^\s*\|.*\|\s*$|^\s*[-*]\s*\[ ?\]|\[lines?:|^\s{0,3}3[.)]\s|\*\*(?:try this|example|key point)|```figure", c.content, re.I | re.M)
        if not has:
            found.append(Finding("Nothing to use: no table, checklist, steps, script or exercise.", c.title))
    return Outcome(100 - 90 * len(found) / n, f"{n - len(found)} of {n} chapters give something to use.", tuple(found))


@check("buzzwords", "Plain words, no buzzwords", k.CONTENT, MINOR, kinds=("business",))
def buzzwords(book: BookText) -> Outcome | None:
    text = book.text.lower()
    hits = {b: len(re.findall(rf"\b{re.escape(b)}\b", text)) for b in w.BUZZ}
    found = [Finding(f"'{b}' is used {n} time(s).", fix="Say it in plain words.") for b, n in sorted(hits.items(), key=lambda x: -x[1]) if n]
    return outcome(found, "No buzzwords.", each=16)


@check("entries", "Entries are built alike", k.STRUCTURE, MAJOR, kinds=("reference",))
def entries(book: BookText) -> Outcome | None:
    """Every entry has the same labels, and every 'See also' names an entry of this book."""
    items = [(c.title, p) for c in book.chapters[1 if len(book.chapters) > 2 else 0:] for p in w.parts(c.content) if p.level == 3]
    if len(items) < 4:
        return Outcome(20, "Hardly any entries were found.", (Finding("Write each entry under a ### heading."),))
    labels = [set(x.lower().strip(": ") for x in re.findall(r"\*\*([^*\n]{2,40}?):?\*\*", p.body)) for _, p in items]
    counts = defaultdict(int)
    for ls in labels:
        for x in ls:
            counts[x] += 1
    usual = {x for x, n in counts.items() if n > len(items) * 0.6}
    found = [Finding(f"'{p.heading}' lacks: {', '.join(sorted(usual - ls))}.", t) for (t, p), ls in zip(items, labels) if usual - ls]
    if not usual:
        found.append(Finding("The entries have no parts in common.", fix="Give each entry the same bold labels."))
    names = {p.heading.lower().strip() for _, p in items}
    for t, p in items:
        if m := re.search(r"see also:?\**:?\s*(.+)", p.body, re.I):
            for ref in re.split(r"[;,]", m.group(1)):
                ref = ref.strip(" .*_").lower()
                if ref and ref not in names and ref not in ("none", "nothing"):
                    found.append(Finding(f"'{p.heading}' points to '{ref}', which is not in the book.", t))
    seen = defaultdict(list)
    for t, p in items:
        seen[p.heading.lower()].append(t)
    found += [Finding(f"'{n}' has two entries.", ts[1]) for n, ts in seen.items() if len(ts) > 1]
    for c in book.chapters[1:]:
        heads = [p.heading.lower() for p in w.parts(c.content) if p.level == 3]
        if len(heads) > 4 and heads != sorted(heads) and sum(a <= b for a, b in zip(heads, heads[1:])) > 0.7 * len(heads):
            found.append(Finding("Entries are almost, but not quite, in alphabetical order.", c.title))
    return Outcome(100 - 160 * len(found) / len(items), f"{len(items)} entries; {len(found)} problem(s)." if found
                   else f"All {len(items)} entries have the same parts, and their references exist.", tuple(found))


