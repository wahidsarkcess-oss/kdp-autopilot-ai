"""Word lists and small helpers the checks share."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from kdp_autopilot.quality.text import plain_text, prose_paragraphs, sentences, words

# Phrases readers now take as a sign of machine writing. Each is worn out in any kind of book.
WORN = (
    r"delv(?:e|es|ed|ing) (?:into|deep)", r"(?:rich |vibrant )?tapestry of", r"(?:a |stands as a )?testament to",
    r"in today'?s (?:fast[- ]paced|modern|busy|digital|ever[- ]changing) (?:world|age|society|era)",
    r"it(?:'s| is) (?:important|worth|crucial|essential) (?:to (?:note|remember|mention)|noting|mentioning) that",
    r"game[- ]chang(?:er|ing)", r"unlock (?:the|your|a|new)", r"unleash(?:es|ed|ing)?", r"embark(?:s|ed|ing)? on (?:a|your|this)",
    r"navigat(?:e|es|ing) the (?:complexit(?:y|ies)|challenges|world|landscape)", r"ever[- ]evolving",
    r"at the end of the day", r"when it comes to", r"whether you(?:'re| are) an? [^.,;]{3,40} or an? ",
    r"look no further", r"dive (?:in|deep|into)", r"take (?:your|it|things) to the next level", r"in conclusion",
    r"plays? a (?:crucial|vital|key|pivotal|significant) role", r"a (?:myriad|plethora) of", r"the power of",
    r"seamless(?:ly)?", r"holistic(?:ally)?", r"transformative", r"supercharge", r"foster(?:s|ing)? a (?:sense|culture)",
    r"let(?:'s| us) (?:explore|dive|take a closer look)", r"by the end of this (?:chapter|book|guide)",
    r"remember,? (?:the )?(?:key|journey|progress)", r"the journey of", r"on this journey", r"harness(?:ing)? the",
    r"not just an? [^.;]{3,40}, (?:but|it's)", r"nestled (?:in|between|among)", r"bustling", r"beacon of",
    r"a sense of (?:wonder|calm|purpose|belonging|peace)", r"meticulous(?:ly)?", r"paramount",
)
WORN_FICTION = (
    r"(?:a |the )?shivers? (?:ran|went|crept|raced) (?:down|up)", r"(?:let out|released|exhaled) (?:a|the) breath (?:\w+ )?"
    r"(?:\w+ )?(?:didn'?t|hadn'?t) (?:know|realized?|realised)", r"eyes (?:widened|sparkled|twinkled|gleamed)",
    r"heart (?:hammered|pounded|raced|skipped)(?: a beat)?", r"time (?:seemed to )?st(?:ood|and|ops?|opped) still",
    r"little did (?:\w+ )know", r"a mix(?:ture)? of \w+ and \w+", r"something (?:had )?shifted",
    r"the (?:air|silence) was thick with", r"(?:his|her|their) voice (?:barely )?(?:above )?a whisper",
    r"sent (?:a )?shivers?", r"unshed tears", r"(?:a )?(?:knowing|mischievous|wry) (?:smile|grin)", r"the weight of the world",
)
FILLERS = ("very", "really", "simply", "just", "basically", "actually", "literally", "truly", "quite", "certainly",
           "definitely", "absolutely", "essentially", "ultimately", "importantly", "additionally", "furthermore",
           "moreover")
EMPTY = (
    r"there are (?:many|several|various|numerous|a number of) (?:ways|reasons|factors|things|benefits|types|options)",
    r"(?:is|are) (?:very |extremely |so )?(?:important|essential|crucial|vital)(?: for (?:success|everyone))?[.]",
    r"can (?:make|have) a (?:big|huge|real|significant|positive) (?:difference|impact)",
    r"(?:helps?|allows?|enables?) you (?:to )?(?:achieve|reach) your (?:goals|dreams|potential)",
    r"everyone is (?:different|unique)", r"practice makes perfect", r"with (?:a little|some) (?:patience|practice|effort) "
    r"(?:and|,)", r"the possibilities are endless", r"in many (?:different )?ways", r"as we all know",
    r"is a great way to", r"stay (?:positive|motivated)", r"believe in yourself", r"success (?:takes|requires) time",
)
BUZZ = ("synergy", "synergies", "leverage", "leveraging", "low-hanging fruit", "move the needle", "circle back",
        "paradigm", "best-in-class", "value-add", "actionable insights", "bandwidth", "deep dive", "core competency",
        "thought leader", "mission-critical", "disrupt", "scalable solution", "win-win", "cutting-edge", "robust")
UNSAFE_FOR_CHILDREN = ("kill", "killed", "blood", "gun", "knife", "suicide", "sexy", "drunk", "beer", "wine", "whisky",
                       "cigarette", "drugs", "hell", "damn", "hate you", "stupid", "idiot", "murder", "corpse", "rape",
                       "naked", "torture")


def pattern(phrases: Iterable[str]) -> re.Pattern:
    return re.compile(r"\b(?:" + "|".join(phrases) + r")", re.I)


WORN_RE, WORN_FICTION_RE, EMPTY_RE = pattern(WORN), pattern(WORN_FICTION), pattern(EMPTY)


def straight(text: str) -> str:
    return text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


def prose(markdown: str) -> str:
    """The running text of a chapter, without headings, lists, tables, boxes and code."""
    return plain_text("\n\n".join(prose_paragraphs(markdown)))


_QUOTED = re.compile(r'"[^"\n]{1,900}"|“[^”\n]{1,900}”')


def narration(text: str) -> str:
    """A story's text without what people say."""
    return _QUOTED.sub(" ", text)


def dialogue(text: str) -> list[str]:
    return [m.group(0).strip('"“”') for m in _QUOTED.finditer(text)]


def count(text: str) -> int:
    return len(words(text))


def per_thousand(n: int, total: int) -> float:
    return 1000.0 * n / max(total, 1)


def around(text: str, start: int, end: int) -> str:
    """The sentence a match stands in, for showing to the owner."""
    left = max(text.rfind(c, 0, start) for c in ".!?\n") + 1
    ends = [i for c in ".!?\n" if (i := text.find(c, end)) >= 0]
    right = (min(ends) + 1) if ends else len(text)
    return " ".join(text[left:right].split())[:260]


def sentence_list(text: str) -> list[str]:
    return [s for s in sentences(text) if count(s)]


_NUMBERED = re.compile(r"^\s{0,3}(\d{1,3})[.)]\s+(.*)$")


def numbered_items(block: str) -> list[tuple[int, str]]:
    """(number, text) of each numbered item of a piece of Markdown, with its following lines."""
    out: list[tuple[int, str]] = []
    fence = False
    for line in block.split("\n"):
        if line.strip().startswith("```"):
            fence = not fence
        m = None if fence else _NUMBERED.match(line)
        if m:
            out.append((int(m.group(1)), m.group(2).strip()))
        elif out and line.strip() and not line.lstrip().startswith("#"):
            out[-1] = (out[-1][0], out[-1][1] + "\n" + line.strip())
    return out


@dataclass(frozen=True)
class Part:
    level: int
    heading: str
    body: str


def parts(markdown: str) -> list[Part]:
    """The chapter cut at every heading (level, heading, the text under it)."""
    out: list[Part] = []
    level, heading, lines, fence = 0, "", [], False
    for line in markdown.split("\n"):
        if line.strip().startswith("```"):
            fence = not fence
        m = None if fence else re.match(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if m:
            out.append(Part(level, heading, "\n".join(lines).strip()))
            level, heading, lines = len(m.group(1)), m.group(2).strip(), []
        else:
            lines.append(line)
    out.append(Part(level, heading, "\n".join(lines).strip()))
    return [p for p in out if p.heading or p.body]


def section(markdown: str, wanted: str) -> str | None:
    """The text under the first heading that matches, with its sub-headings; None when there is no such heading."""
    found, level, body = None, 0, []
    for p in parts(markdown):
        if found is None:
            if p.heading and p.level > 1 and re.search(wanted, p.heading, re.I):
                found, level, body = p, p.level, [p.body]
        elif p.level > level:
            body.append(f"{'#' * p.level} {p.heading}\n{p.body}")
        else:
            break
    return None if found is None else "\n\n".join(body)
