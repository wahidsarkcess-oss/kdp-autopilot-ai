"""Quotation classification (pure functions, no network).

Every quoted passage in the prose is listed with its chapter, word count and the reason for its class:

* **Block quotation**: a ``>`` paragraph.
* **Dialogue**: speech with a speech verb beside it ("…," she said), or a story paragraph that opens with a quote.
* **Terminology**: one to three words in quotes, or a phrase introduced as a term ("known as", "the word").
* **Emphasis or illustrative expression**: a short phrase in quotes with no attribution (scare quotes, sayings).
* **Attributed quotation**: a quotation with an attribution beside it (a name after a dash, "according to",
  "wrote", a citation or a footnote).
* **Direct quotation (external)**: anything else of four or more words: it may be someone else's words.

The class is a hint. The app never decides that a quotation is cleared: the owner records what it is (their own
wording, attributed, public domain, licensed, used with permission, needs rewriting, needs further review), and
recording that never dismisses an originality finding.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from kdp_autopilot.quality.text import normalize, words

BLOCK, DIALOGUE, TERM, EMPHASIS, ATTRIBUTED, DIRECT = ("BLOCK", "DIALOGUE", "TERM", "EMPHASIS", "ATTRIBUTED",
                                                      "DIRECT")
CATEGORY_LABELS = {BLOCK: "Block quotation", DIALOGUE: "Dialogue", TERM: "Terminology in quotes",
                   EMPHASIS: "Emphasis or illustrative expression", ATTRIBUTED: "Attributed quotation",
                   DIRECT: "Direct quotation (possibly external)"}
# Classes the owner should decide on (the others are listed so nothing is hidden, but need no decision).
NEEDS_DECISION = frozenset({BLOCK, ATTRIBUTED, DIRECT})
LONG_WORDS = 40  # matches OriginalitySettings.long_quote_words

_QUOTE = re.compile(r"[\"“]([^\"“”\n]{1,2000})[\"”]")
# Single quotes (v0.16): an opening mark after a space, bracket or dash and before a letter (so elisions such as '80s
# never open a quote), and a closing mark after a letter, digit or punctuation and before a space, punctuation or the
# end. An apostrophe between two letters (don't, it's, O'Brien) is part of a word, and "s'" before a lowercase word
# is a plural possessive (the nurses' notes): neither opens nor closes a quote, and both may sit inside one.
_SINGLE = re.compile(r"(?:^|(?<=[\s(\[—–]))['‘](?=[A-Za-z])"
                     r"((?:[^'‘’\n]|(?<=[A-Za-z])['’](?=[A-Za-z])|(?<=s)['’](?=\s+[a-z])){1,2000}?"
                     r"(?<=[A-Za-z0-9.,!?;:)]))['’](?=[\s.,;:!?)\]—–]|$)(?!(?<=s['’])\s+[a-z])")
# Shorter single-quoted spans are terms, labels or elisions ('n', 'em, 'spot check'), not passages worth a decision.
SINGLE_MIN_WORDS = 4
_SPEECH = r"(?:said|says|asked|asks|replied|whispered|shouted|called|cried|answered|added|laughed|muttered|yelled|" \
          r"exclaimed|told|explained|sighed|giggled|smiled|nodded)"
_DIALOGUE_AFTER = re.compile(r"^\s*[,!?]?\s*(?:(?:he|she|they|i|we|you|[A-Z][a-z]+|the \w+)\s+" + _SPEECH
                             + r"|" + _SPEECH + r"\s+(?:he|she|they|[A-Z][a-z]+|the \w+))\b", re.I)
_DIALOGUE_BEFORE = re.compile(r"\b(?:he|she|they|i|we|[A-Z][a-z]+)\s+" + _SPEECH + r"[^.\"“]{0,20}[,:]\s*$", re.I)
_ATTRIBUTION_AFTER = re.compile(r"^\s*[,.]?\s*(?:[—–-]{1,2}\s*[A-Z]|\(\s*[A-Z][^)]*\d{4}|\[\^|\[\d+\]|"
                                r"(?:wrote|writes|said|says|notes|noted)\s+[A-Z])")
_ATTRIBUTION_BEFORE = re.compile(r"(?:according to [A-Z][^,.;]{1,80}|\b[A-Z][a-zA-Z.]+(?: [A-Z][a-zA-Z.]+){0,3} "
                                 r"(?:wrote|writes|said|says|noted|notes|put it|observed|argued)[^.]{0,20}[,:]?)\s*$")
_TERM_BEFORE = re.compile(r"\b(?:known as|called|so-called|the (?:word|term|phrase|label|name)|termed|"
                          r"referred to as|means|nicknamed|calls? (?:it|this|them)|called (?:it|this|them))\s*$", re.I)


@dataclass(frozen=True)
class Quotation:
    key: str  # SHA-256 of the normalised passage (first 32 hex characters)
    chapter: str
    passage: str
    words: int
    category: str
    reason: str

    @property
    def long(self) -> bool:
        return self.words >= LONG_WORDS

    @property
    def needs_decision(self) -> bool:
        return self.long or self.category in NEEDS_DECISION

    @property
    def label(self) -> str:
        return CATEGORY_LABELS[self.category]


def quote_key(passage: str) -> str:
    return hashlib.sha256(" ".join(normalize(passage).split()).encode("utf-8")).hexdigest()[:32]


def classify(quote: str, before: str, after: str, *, fiction: bool, opens_paragraph: bool) -> tuple[str, str]:
    """(category, reason) for one quoted passage, given the text just before and after it in its paragraph."""
    n = len(words(quote))
    if _DIALOGUE_AFTER.search(after[:60]) or _DIALOGUE_BEFORE.search(before[-60:]):
        return DIALOGUE, "A speech verb beside it ('said', 'asked'…) marks it as dialogue."
    if _ATTRIBUTION_AFTER.search(after[:80]) or _ATTRIBUTION_BEFORE.search(before[-120:]):
        return ATTRIBUTED, "It has an attribution beside it (a name, 'according to', a citation or a footnote)."
    if _TERM_BEFORE.search(before[-30:]):
        return TERM, "It is introduced as a term or name ('known as', 'the word'…)."
    if n <= 3:
        return TERM, f"{n} word(s) in quotes: a term, name or label."
    if fiction and opens_paragraph:
        return DIALOGUE, "A story paragraph that opens with a quote: probably dialogue."
    if n <= 7:
        return EMPHASIS, f"A short phrase ({n} words) with no attribution: emphasis, a saying or an example."
    return DIRECT, f"{n} words in quotes with no attribution or speech verb: it may be someone else's words."


def quotations(chapters: Sequence, *, fiction: bool = False, min_words: int = 1) -> list[Quotation]:
    """Every quotation in reading order; the same passage repeated is listed once (its first place)."""
    out, seen = [], set()
    for chapter in chapters:
        in_code = False
        blocks: list[str] = []
        for para in re.split(r"\n\s*\n", chapter.content or ""):
            stripped = para.strip()
            if stripped.startswith("```"):
                in_code = not in_code if stripped.count("```") % 2 else in_code
                continue
            if in_code or not stripped or stripped.startswith(("#", "|")) or re.match(r"^\[\^[^\]]+\]:", stripped):
                continue
            blocks.append(stripped)
        for para in blocks:
            if para.startswith(">"):
                text = " ".join(line.lstrip("> ").strip() for line in para.splitlines())
                found = [(text, BLOCK, "A block quotation ('>' paragraph).")]
            else:
                flat = " ".join(para.split())
                found = []
                for m in _QUOTE.finditer(flat):
                    category, reason = classify(m.group(1), flat[:m.start()], flat[m.end():], fiction=fiction,
                                                opens_paragraph=m.start() == 0)
                    found.append((m.group(1).strip(), category, reason))
                # Single quotes outside double-quoted spans (a quotation inside a quotation is part of the outer one).
                masked = _QUOTE.sub(lambda m: " " * len(m.group(0)), flat)
                for m in _SINGLE.finditer(masked):
                    passage = m.group(1).strip()
                    if len(words(passage)) < SINGLE_MIN_WORDS:
                        continue
                    category, reason = classify(passage, masked[:m.start()], masked[m.end():], fiction=fiction,
                                                opens_paragraph=m.start() == 0)
                    found.append((passage, category, reason + " (In single quotes.)"))
            for passage, category, reason in found:
                n = len(words(passage))
                if n < min_words:
                    continue
                key = quote_key(passage)
                if key in seen:
                    continue
                seen.add(key)
                if n >= LONG_WORDS:
                    reason += f" Long: {n} words (a quotation this long needs permission unless it is public domain " \
                              "or your own words)."
                out.append(Quotation(key, chapter.title, passage[:3000], n, category, reason))
    return out
