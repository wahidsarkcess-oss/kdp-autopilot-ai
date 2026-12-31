"""Small corrections the app makes by itself: only ones that can't change what a sentence says.

Offered as one button ("Tidy the text"). Every change is listed, and the result is a new saved version of the chapter,
so nothing is lost. Code blocks, figures, tables and links are left alone.
"""

from __future__ import annotations

import re

_FENCE = re.compile(r"(^[ \t]*```.*?^[ \t]*```[ \t]*$)", re.S | re.M)
# (what is changed, pattern, new words). Only phrases that can be cut or shortened in every sentence.
_WORDY = (
    (r"\bin order to\b", "to"), (r"\bdue to the fact that\b", "because"), (r"\bat this point in time\b", "now"),
    (r"\bin the event that\b", "if"), (r"\bfor the purpose of\b", "for"), (r"\ba large number of\b", "many"),
    (r"\bthe majority of\b(?! (?:the|these|those|my|your|his|her|its|our|their)\b)", "most"), (r"\bhas the ability to\b", "can"), (r"\bhave the ability to\b", "can"),
    (r"\bon a daily basis\b", "daily"), (r"\bon a regular basis\b", "regularly"), (r"\beach and every\b", "every"),
    (r"\bfirst and foremost\b", "first"), (r"\bprior to\b", "before"), (r"\bin close proximity to\b", "near"),
)
# Openers that add nothing: the sentence starts at its first real word.
_EMPTY = re.compile(r"(?:(?<=^)|(?<=[.!?] )|(?<=\n))(?:It(?:'|’)?s? (?:is )?(?:important|worth|essential|crucial) "
                    r"(?:to (?:note|remember|mention|understand)|noting|mentioning|remembering) that |"
                    r"Needless to say, |It goes without saying that |As (?:previously|already) mentioned, |"
                    r"At the end of the day, |When all is said and done, )([A-Za-z\"'“])")


def tidy(content: str, *, fiction: bool = False) -> tuple[str, dict[str, int]]:
    """(the text, {what was changed: how many times}). In a story the way people talk is left alone."""
    done: dict[str, int] = {}

    def count(name: str, times: int) -> None:
        if times:
            done[name] = done.get(name, 0) + times

    parts = _FENCE.split(content)
    for i in range(0, len(parts), 2):
        text = parts[i]
        lines = []
        for line in text.split("\n"):
            if line.lstrip().startswith("|"):
                lines.append(line)
                continue
            new = line.rstrip(" \t")
            indent = len(new) - len(new.lstrip())
            body, n = re.subn(r"(?<=\S)[ \t]{2,}(?=\S)", " ", new[indent:])
            count("extra spaces", n)
            body, n = re.subn(r"(?<=[A-Za-z0-9]) +(?=[,;:!?](?:\s|$))", "", body)
            count("a space before a comma or mark", n)
            body, n = re.subn(r"([!?])\1{1,}", r"\1", body)
            count("doubled ! or ?", n)
            body, n = re.subn(r"(?<!\.)\.{2}(?!\.)", ".", body)
            count("doubled full stops", n)
            body, n = re.subn(r"\b(the|a|an|of|to|and|in|for|with|on|at|by)( +)\1\b(?!-)", r"\1", body)
            count("a word written twice", n)
            lines.append(new[:indent] + body)
        text = "\n".join(lines)
        for pattern, new in () if fiction else _WORDY:
            def swap(m: re.Match, new: str = new) -> str:
                return new[0].upper() + new[1:] if m.group(0)[0].isupper() else new
            text, n = re.subn(pattern, swap, text, flags=re.I)
            count("wordy phrases", n)
        if not fiction:
            text, n = _EMPTY.subn(lambda m: m.group(1).upper(), text)
            count("empty sentence openers", n)
        parts[i] = re.sub(r"\n{3,}", "\n\n", text)
    return "".join(parts).strip(), done
