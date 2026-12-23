"""Text helpers shared by the originality and quality checks."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’-]*")
_CODE_FENCE = re.compile(r"```.*?```", re.S)
_MD_LINK = re.compile(r"\[([^\]]*)\]\((?:[^)\s]+)(?:\s+\"[^\"]*\")?\)")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+", re.M)
_LIST = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+", re.M)
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|`)")
_FOOTNOTE_DEF = re.compile(r"^\[\^[^\]]+\]:.*$", re.M)
_FOOTNOTE_REF = re.compile(r"\[\^[^\]]+\]")
# A [SOURCE NEEDED] marker written after the full stop starts a new sentence: it marks the one before.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])[\"'”’)]*\s+(?=[\"'“‘(]?[A-Z0-9]|\[(?i:source needed))")
_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "Dr.", "Mr.", "Mrs.", "Ms.", "St.", "vs.", "No.", "approx.")
_ITEM_START = re.compile(r"\n(?=[ \t]*(?:[-*+•]|\d{1,3}[.)])[ \t]+\S)")  # a line that starts a list item


@dataclass(frozen=True)
class ChapterText:
    """One chapter's text as saved in a manuscript version."""

    position: int
    title: str
    content: str  # Markdown
    target_words: int | None = None


def normalize(text: str) -> str:
    """Lower-case ASCII-ish text with straight quotes, for matching."""
    text = unicodedata.normalize("NFKC", text or "")
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return text.lower()


def plain_text(markdown: str) -> str:
    """Markdown reduced to prose: no code blocks, link targets, heading marks or footnote definitions."""
    text = _CODE_FENCE.sub(" ", markdown or "")
    text = _FOOTNOTE_DEF.sub(" ", text)
    text = _FOOTNOTE_REF.sub("", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _HEADING.sub("", text)
    text = _LIST.sub("", text)
    text = _EMPHASIS.sub("", text)
    return text


def words(text: str) -> list[str]:
    return _WORD.findall(text or "")


def word_tokens(text: str) -> list[str]:
    """Normalized word tokens for matching (lower case, straight apostrophes)."""
    return [w.strip("'-") for w in _WORD.findall(normalize(text)) if w.strip("'-")]


def paragraphs(markdown: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", markdown or "") if p.strip()]


def prose_paragraphs(markdown: str) -> list[str]:
    """Paragraphs that are prose (not headings, list blocks, tables or code)."""
    out = []
    for para in paragraphs(_CODE_FENCE.sub(" ", markdown or "")):
        first = para.lstrip()
        if first.startswith(("#", "|", ">")) or _LIST.match(first) or _FOOTNOTE_DEF.match(first):
            continue
        out.append(para)
    return out


def sentences(text: str, *, items: bool = False) -> list[str]:
    """The sentences of a text, paragraph by paragraph.

    With ``items``, each list item (a line starting with -, *, +, • or 1.) is also a sentence of its own, as a reader
    sees it: the grammar check uses this, so a bulleted list is not one long sentence. The default is unchanged on
    purpose: claims are known by their sentence, and the owner's decisions on them must keep matching.
    """
    protected = text or ""
    for abbr in _ABBREVIATIONS:
        protected = protected.replace(abbr, abbr.replace(".", "․"))
    parts = []
    for para in re.split(r"\n\s*\n", protected):
        for chunk in _ITEM_START.split(para) if items else (para,):
            chunk = " ".join(chunk.split())
            if chunk:
                parts.extend(s.strip() for s in _SENTENCE_SPLIT.split(chunk) if s.strip())
    return [p.replace("․", ".") for p in parts]


def syllables(word: str) -> int:
    """Heuristic English syllable count (good enough for readability formulas)."""
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    count = len(re.findall(r"[aeiouy]{1,2}", w))
    return max(1, count)


def shingles(tokens: list[str], size: int) -> list[tuple[str, ...]]:
    return [tuple(tokens[i:i + size]) for i in range(len(tokens) - size + 1)]


def excerpt(tokens: list[str], start: int, length: int, limit: int = 40) -> str:
    """A short excerpt of a token run, for evidence (never the whole matched text)."""
    run = tokens[start:start + min(length, limit)]
    return " ".join(run) + (" …" if length > limit else "")
