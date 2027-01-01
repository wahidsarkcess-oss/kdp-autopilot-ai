"""Figures and tables held against the numbers in the text beside them.

The app draws a figure from the lines in the chapter, so the drawing is always true to those lines. Whether the lines are
true to the text is another question, and this module answers the part that can be counted:

* a dot plot shows the same values as the list in the text beside it;
* "median", "mean", "Q1" and the like stand on a number line where the text says they are;
* the parts of a chart add up to the number in its own title;
* the "Total" row of a table is the sum of its rows.

It says nothing where the text gives no number to compare with.
"""

from __future__ import annotations

import re
from collections import Counter

from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import BookText
from kdp_autopilot.production import figures as fig
from kdp_autopilot.verify.model import BLOCKER, SUMS, WARNING, Problem

_LIST = re.compile(r"(?<![\d.,])-?\d+(?:\.\d+)?(?:(?:, and |, | and )-?\d+(?:\.\d+)?){3,}(?![\d]|\.\d)")
_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
_MARKS = {"median": "median", "mean": "mean", "average": "mean", "mode": "mode", "q1": "Q1", "q3": "Q3", "lower quartile": "Q1", "upper quartile": "Q3", "range": "range"}
_COUNTED = dict(zip("four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty hundred".split(), (4, 5, 6, 7, 8, 9, 10, 11, 12, 15, 20, 30, 40, 50, 100), strict=True))
_WHY = "A reader who compares the two sees that one of them is wrong."


def _sections(content: str) -> list[tuple[str, str]]:
    """(heading, everything under it)."""
    return [(p.heading, p.body) for p in w.parts(content)]


def _plain(body: str) -> str:
    return w.straight(re.sub(r"^[ \t]*```.*?^[ \t]*```[ \t]*$", " ", body, flags=re.S | re.M)).replace("*", "")


def _problem(check: str, title: str, chapter: str, quote: str, detail: str, mark: str, severity: str = BLOCKER) -> Problem:
    return Problem(check, SUMS, severity, title, _WHY, "Work it out again, and correct the figure or the text.", chapter, quote=quote[:300], detail=detail, keeps="why both are right", mark=mark, old_books=False)


def _dots(f: fig.Figure, text: str, chapter: str) -> Problem | None:
    drawn = Counter({value: times for value, times in fig._stacks(f)})
    total = sum(drawn.values())
    lists = [(m.group(0), [float(x) for x in _NUMBER.findall(m.group(0))]) for m in _LIST.finditer(text)]
    mine = [(s, v) for s, v in lists if len(v) == total]
    if not mine or any(Counter(v) == drawn for _, v in mine):
        return None
    shown = ", ".join(f"{v:g}" for v in sorted(drawn.elements()))
    return _problem("chart_values", f"The dots of '{f.title}' are not the values in the text", chapter, mine[0][0], f"The figure shows {shown}.", f"dots {f.title}")


def _marks(f: fig.Figure, text: str, chapter: str) -> list[Problem]:
    out = []
    for item in f.items:
        label, raw = fig._split_value(item)
        number, name = (label, raw) if _NUMBER.fullmatch(label.strip()) else (raw, label)
        key = _MARKS.get(name.strip().lower())
        if key is None or not _NUMBER.fullmatch(number.strip()):
            continue
        said = [m for m in re.finditer(rf"\b(?:the )?{re.escape(name.strip())}(?: [a-z]+){{0,3}}? (?:is|was|=|comes to|lies at|of)\s*(?:\([^)]*\)\s*(?:÷|/)\s*\d+ = )?(-?\d+(?:\.\d+)?)(?!\s*[+×x÷/*])", text, re.I)]
        if said and not any(abs(float(m.group(1)) - float(number)) < 0.051 for m in said):
            out.append(_problem("chart_label", f"'{f.title}' puts the {key} at {number.strip()}, the text at {said[0].group(1)}", chapter, w.around(text, said[0].start(), said[0].end()), f"In the figure: {item}.", f"label {f.title} {key}"))
    return out


def _title_total(f: fig.Figure, chapter: str) -> Problem | None:
    """"How 20 people get home" whose bars add up to 19."""
    unit = f.option("unit").strip().lower().split(" ")[0]
    total = sum(v for _, v, _ in fig.values(f)) if f.type == "bars" else sum(n for _, n in fig._stacks(f))
    m = re.search(r"\b(\d{1,3}|" + "|".join(_COUNTED) + r") ([a-z]+s|people|children)\b", f.title, re.I)
    if not m or (f.type == "bars" and (not unit or m.group(2).lower() != unit)):
        return None
    want = int(m.group(1)) if m.group(1).isdigit() else _COUNTED[m.group(1).lower()]
    if total == want:
        return None
    more = total > want
    return _problem("chart_total", f"'{f.title}' shows {total:g}, not {want}", chapter, f.title, "The parts of the figure add up to " + f"{total:g}." + ("" if more else " If it leaves some out on purpose, say so in its caption."),
                    f"total {f.title}", BLOCKER if more else WARNING)


def _tables(chapter: str, content: str) -> list[Problem]:
    out = []
    for block in re.finditer(r"(?:^[ \t]*\|.*\|[ \t]*$\n?){4,}", content, re.M):
        rows = [[c.strip().strip("*") for c in line.strip().strip("|").split("|")] for line in block.group(0).strip().split("\n")]
        rows = [r for r in rows if not all(re.fullmatch(r":?-+:?", c or "-") for c in r)]
        last = rows[-1]
        if not re.fullmatch(r"(?:grand )?totals?", last[0], re.I) or any(re.search(r"\bsub-?total\b", r[0], re.I) for r in rows[1:-1]):
            continue
        for col in range(1, len(last)):
            cells = [r[col] for r in rows[1:-1] if col < len(r)]
            numbers = [re.fullmatch(r"[$£€]?\s?(-?\d[\d,]*(?:\.\d+)?)\s?(%?)(?: [a-z]+)?", c) for c in (*cells, last[col])]
            if not all(numbers):
                continue
            values = [float(m.group(1).replace(",", "")) for m in numbers]
            slack = 0.051 * len(values) if any("." in m.group(1) for m in numbers) else 1.01 if last[col].endswith("%") else 0.001
            if abs(sum(values[:-1]) - values[-1]) > slack:
                head = rows[0][col] if col < len(rows[0]) else ""
                out.append(_problem("table_total", f"The total of '{head}' is {last[col]}, but its rows add up to {sum(values[:-1]):g}", chapter, " | ".join(last), f"The rows: {', '.join(cells)}.", f"table {head} {cells}"))
    return out


def problems(book: BookText) -> list[Problem]:
    out: list[Problem] = []
    for c in book.chapters:
        for _, body in _sections(c.content):
            text = _plain(body)
            for raw in fig.blocks(body):
                try:
                    f = fig.read(raw)
                except fig.FigureError:
                    continue  # named by another check
                if f.type == "dots" and (p := _dots(f, text, c.title)):
                    out.append(p)
                if f.type == "numberline":
                    out += _marks(f, text, c.title)
                if f.type in ("dots", "bars") and (p := _title_total(f, c.title)):
                    out.append(p)
        out += _tables(c.title, c.content)
    return out


def compared(book: BookText) -> int:
    """How many figures there are to look at."""
    return sum(len(fig.blocks(c.content)) for c in book.chapters)
