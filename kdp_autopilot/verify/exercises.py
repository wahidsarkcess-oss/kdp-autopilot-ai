"""Works out the exercises of a course book again, from the question alone, and compares the answer key.

It reads the question, does the calculation itself and only then looks at the answer, so a wrong answer is found even
when every sum printed beside it is right. What it can do: mean, median, mode, range, quartiles and total of a list of
numbers; plain sums, percentages and fractions of a number; a missing number for a given mean; and an equation with one
unknown. An answer with figures that it can't work out is never called right: it is listed for the owner to work out.
"""

from __future__ import annotations

import hashlib
import math
import re
import statistics
from collections import Counter
from dataclasses import dataclass

from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.accuracy import _value
from kdp_autopilot.bookcraft.checks.base import BookText
from kdp_autopilot.bookcraft.checks.teaching import _answer_items, answers_for, options, question_parts, units

RIGHT, WRONG, BY_HAND, WORDS = "RIGHT", "WRONG", "BY_HAND", "WORDS"  # WORDS: nothing to calculate
_N = r"[-−]?[$£€]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-−]?[$£€]?\d+(?:\.\d+)?"
_LIST = re.compile(rf"(?<![\w.])(?:{_N})(?:\s*(?:,\s*and|,|;|and|&)\s*(?:{_N})){{2,}}(?![\w%])")
_NUMBERS = {x: i for i, x in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
_NAMES = {"mean": r"mean|(?<!on )average", "median": r"median", "mode": r"mode", "range": r"(?<!interquartile )range",
          "q1": r"q1|(?:first|lower) quartile", "q3": r"q3|(?:third|upper) quartile", "iqr": r"iqr|interquartile range",
          "total": r"(?:sum|total) of"}


@dataclass(frozen=True)
class Exercise:
    unit: str
    part: str  # the heading its question stands under
    number: int
    question: str
    answer: str
    state: str
    how: str  # what the app did, or what it found

    @property
    def key(self) -> str:
        """The owner's word that an answer is right holds for this question with this answer, not for a changed one."""
        text = " ".join(f"{self.unit}|{self.part}|{self.number}|{self.question}|{self.answer}".split())
        return hashlib.sha256(text.encode()).hexdigest()[:24]

    @property
    def name(self) -> str:
        return f"{self.part}, question {self.number}"


def _number(text: str) -> float:
    return float(re.sub(r"[$£€,\s]", "", text).replace("−", "-"))


def _numbers_in(text: str) -> list[float]:
    return [_number(m.group(0)) for m in re.finditer(rf"(?<![\w.])(?:{_N})", text)]


def _clean(text: str) -> str:
    return w.straight(text).replace("**", "").replace("\\*", "*").replace("*", " * " if re.search(r"\d\s?\*\s?\d", text) else "")


def _same(a: float, b: float, thousands: bool = False) -> bool:
    """Equal, or equal after ordinary rounding to the decimals that were written."""
    if math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9):
        return True
    if thousands and (math.isclose(a, b * 1000, rel_tol=1e-9) or math.isclose(a * 1000, b, rel_tol=1e-9)):
        return True
    decimals = len(str(a).split(".")[1]) if a != int(a) else 0
    return abs(a - b) <= 0.5 * 10 ** -decimals + 1e-9 and (decimals > 0 or abs(b) >= 20 and b != int(b))


# --- working it out ---------------------------------------------------------------------------------------------------

def _quartiles(values: list[float]) -> tuple[set[float], set[float]]:
    """Q1 and Q3 by the ways schools teach (halves without the median, halves with it, and by interpolation)."""
    v = sorted(values)
    n, half = len(v), len(v) // 2
    ways = [(v[:half], v[half + n % 2:]), (v[:half + n % 2], v[half:])]
    first = {statistics.median(a) for a, _ in ways if a}
    third = {statistics.median(b) for _, b in ways if b}
    if n >= 3:
        for method in ("inclusive", "exclusive"):
            q = statistics.quantiles(v, n=4, method=method)
            first.add(q[0])
            third.add(q[2])
    return first, third


def _statistic(name: str, values: list[float]) -> set[float]:
    """The right answer or answers (a list can have two modes; quartiles have more than one accepted way)."""
    if name == "mean":
        return {statistics.fmean(values)}
    if name == "median":
        return {statistics.median(values)}
    if name == "mode":
        most = Counter(values).most_common()
        return {v for v, n in most if n == most[0][1]} if most[0][1] > 1 else set()
    if name == "range":
        return {max(values) - min(values)}
    if name == "total":
        return {math.fsum(values)}
    first, third = _quartiles(values)
    return first if name == "q1" else third if name == "q3" else {b - a for a in first for b in third}


def _asked(question: str) -> list[str]:
    low = question.lower()
    names = [n for n, pattern in _NAMES.items() if re.search(rf"\b(?:{pattern})\b", low)]
    if re.search(r"\bquartiles\b", low):
        names += [n for n in ("q1", "q3") if n not in names]
    if "iqr" in names and "range" in names and not re.search(r"(?<!interquartile )\brange\b", low):
        names.remove("range")
    return names


_CHANGED = re.compile(r"\b(?:replac\w+|instead|remov\w+|add(?:ed|ing)? (?:a|an|one|the)|chang\w+|without|leave out the (?!median)|what happens)\b", re.I)
_TASK = re.compile(r"\b(?:what is|what's|work out|calculate|find|solve|compute|evaluate|how much is|simplify)\b", re.I)


def _expression(question: str) -> tuple[float, str] | None:
    """A plain sum, percentage or fraction that is the whole question."""
    q = " ".join(question.split())
    m = re.search(rf"({_N})\s?(?:%|percent|per cent) of ({_N})", q, re.I)
    if m and _TASK.search(q) and len(_numbers_in(q)) == 2:
        return _number(m.group(1)) * _number(m.group(2)) / 100, m.group(0)
    m = re.search(rf"(\d+)\s*/\s*(\d+) of ({_N})", q, re.I)
    if m and _TASK.search(q) and len(_numbers_in(q)) <= 3 and int(m.group(2)):
        return int(m.group(1)) / int(m.group(2)) * _number(m.group(3)), m.group(0)
    m = re.search(rf"\b(increase|decrease|reduce) ({_N}) by ({_N})\s?(?:%|percent)", q, re.I)
    if m:
        change = _number(m.group(2)) * _number(m.group(3)) / 100
        return _number(m.group(2)) + (change if m.group(1).lower() == "increase" else -change), m.group(0)
    if m := re.search(rf"square root of ({_N})", q, re.I):
        return math.sqrt(_number(m.group(1))), m.group(0)
    spoken = re.sub(r"\bplus\b", "+", re.sub(r"\bminus\b", "-", re.sub(r"\btimes\b|\bmultiplied by\b", "*", re.sub(r"\bdivided by\b", "/", q))))
    m = re.search(rf"(?:{_TASK.pattern})?[:\s]*((?:\(*\s*(?:{_N})\s*\)*\s*[-+−–×x*÷/]\s*)+\(*\s*(?:{_N})\s*\)*)\s*(?:=\s*(?:\?|_+|\[)?.*)?[?.]?\s*$", spoken, re.I)
    if m and (value := _value(m.group(1))) is not None and spoken[:m.start(1)].count(" ") <= 6:
        return value, " ".join(m.group(1).split())
    return None


def _equation(question: str) -> tuple[float, str] | None:
    """One equation with one unknown, of the first degree."""
    q = question.replace("−", "-").replace("–", "-").replace("×", "*").replace("÷", "/")
    m = re.search(r"([-+*/().\d\s]*\b\d*\s*([a-z])\b[-+*/().\d\sa-z]*)=([-+*/().\d\sa-z]+?)(?:[?.,;]|$| for | to )", q, re.I)
    if not m or not re.search(r"\b(?:solve|find|what is|value of)\b", q, re.I):
        return None
    name = m.group(2)
    left, right = (re.sub(rf"(\d|\))\s*{name}\b", rf"\1*{name}", side.strip()) for side in (m.group(1), m.group(3)))
    left, right = (re.sub(r"(\d)\s*\(", r"\1*(", side) for side in (left, right))
    if set(re.findall(r"[a-z]+", left + right, re.I)) != {name}:
        return None

    def gap(value: float) -> float | None:
        sides = [_value(re.sub(rf"\b{name}\b", f"({value:g})", s)) for s in (left, right)]
        return None if None in sides else sides[0] - sides[1]
    a, b, c = gap(0), gap(1), gap(2)
    if None in (a, b, c) or b == a or not math.isclose(c - b, b - a, abs_tol=1e-9):
        return None
    return -a / (b - a), f"{m.group(1).strip()} = {m.group(3).strip()}"


def _missing(question: str) -> tuple[float, str] | None:
    """"The mean of four numbers is 10. Three of them are 8, 9 and 11. What is the fourth?" """
    m = re.search(rf"\b(?:mean|average) of (\w+) (?:numbers|values|marks|scores)[^.]*? is ({_N})", question, re.I)
    values = _LIST.search(question[m.end():]) if m else None
    if not m or not values or not re.search(r"\b(?:missing|other|fourth|fifth|sixth|last|third|remaining)\b", question[m.end():], re.I):
        return None
    count = _NUMBERS.get(m.group(1).lower()) or (int(m.group(1)) if m.group(1).isdigit() else None)
    known = _numbers_in(values.group(0))
    if count is None or len(known) != count - 1:
        return None
    return count * _number(m.group(2)) - math.fsum(known), "the missing number"


# --- comparing the answer ---------------------------------------------------------------------------------------------

def _said(name: str, answer: str) -> list[float]:
    """What the answer says this statistic is ("the median, which is 8"; "Q1 is (3 + 4) ÷ 2 = 3.5"; "18 is the median")."""
    out = []
    text = " ".join(answer.split())
    for m in re.finditer(rf"\b(?:{_NAMES[name]})\b", text, re.I):
        end = next((x.start() for x in re.finditer(r"(?<!\d)[.;](?!\d)|\.\s|, (?:so|and|but)\b| and (?:the|Q)", text[m.end():])), len(text) - m.end())
        after = text[m.end():m.end() + end]
        tail = re.match(r"(?:[^\d]{0,40}?)\b(?:is|are|was|equals|comes to|of)\b\s*:?\s*(.*)|\s*[:=]\s*(.*)", after, re.S)
        if tail:
            rest = tail.group(1) or tail.group(2) or ""
            if "=" in rest:
                rest = rest.rsplit("=", 1)[1]
            if found := re.match(rf"[^\d$£€-]{{0,12}}({_N})", rest):
                out.append(_number(found.group(1)))
                continue
        if before := re.search(rf"({_N})\s*(?:is|was) (?:the|its) $", text[:m.start()]):
            out.append(_number(before.group(1)))
    return out


def _final(answer: str) -> list[float]:
    """The figure a short answer gives: after the last "=", or the first number of the answer."""
    text = " ".join(answer.split())
    if "=" in text:
        after = _numbers_in(text.rsplit("=", 1)[1])
        return after[:1]
    return _numbers_in(text)[:1]


def _frequencies(values: list[float], answer: str) -> tuple[str, str] | None:
    """How often each number appears, against "38 appears 2 times, 41 once"."""
    counts, told = Counter(values), {}
    words = {"once": 1, "twice": 2} | {f"{x} times": i for x, i in _NUMBERS.items()}
    for m in re.finditer(rf"({_N})\s*(?:appears?|occurs?|comes?|is there|:)?\s*(once|twice|(?:\d+|{'|'.join(_NUMBERS)}) times)", answer, re.I):
        often = m.group(2).lower()
        told[_number(m.group(1))] = words.get(often) or int(re.match(r"\d+", often).group(0) if often[0].isdigit() else 0)
    if len(told) < 2:
        return None
    for value, n in told.items():
        if counts.get(value, 0) != n:
            return WRONG, f"The answer counts {value:g} {n} time(s). It is there {counts.get(value, 0)} time(s)."
    if left := [v for v in counts if v not in told]:
        return WRONG, f"The answer leaves out {left[0]:g}."
    return RIGHT, f"All {len(counts)} counts were made again."


def _show(values: set[float]) -> str:
    return " or ".join(f"{v:g}" for v in sorted(values)[:3])


def work_out(question: str, answer: str) -> tuple[str, str]:
    """(state, what was done) for one question and its answer."""
    q, a = _clean(question), _clean(answer)
    thousands = "thousand" in q.lower()
    if len(options(question)) >= 3:
        return WORDS, "A question with choices."
    for solve in (_missing, _equation, _expression):
        if (made := solve(q)) is not None:
            value, what = made
            given = _final(a)
            if any(_same(g, value, thousands) for g in given) or any(_same(x, value, thousands) for x in _numbers_in(a)) and len(_numbers_in(a)) <= 2:
                return RIGHT, f"{what}: {value:g}."
            if not given:
                return BY_HAND, f"The app gets {value:g} for {what}, but the answer gives no figure."
            return WRONG, f"The answer says {given[0]:g}. The app gets {value:g} for {what}."
    names, found = _asked(q), _LIST.search(q)
    if names and found and not _CHANGED.search(q):
        values = _numbers_in(found.group(0))
        done = []
        for name in names:
            right = _statistic(name, values)
            label = {"q1": "Q1", "q3": "Q3", "iqr": "interquartile range"}.get(name, name)
            given = _said(name, a) or (_final(a) if len(names) == 1 else [])
            if name == "mode" and not right:
                if re.search(r"\bno (?:mode|value)|\bnone\b", a, re.I):
                    done.append("no mode")
                    continue
                return WRONG, "No number appears more than once, so the list has no mode."
            if not given:
                return BY_HAND, f"The app gets {_show(right)} for the {label}, but could not find it in the answer."
            if not any(_same(g, r, thousands) for g in given for r in right):
                return WRONG, f"The answer says the {label} is {given[0]:g}. The app gets {_show(right)}."
            done.append(f"{label} {_show({g for g in given if any(_same(g, r, thousands) for r in right)} or right)}")
        return RIGHT, f"Worked out from the {len(values)} numbers: {', '.join(done)}."
    if found and re.search(r"\bfrequenc", q, re.I) and (checked := _frequencies(_numbers_in(found.group(0)), a)):
        return checked
    stated = set(_numbers_in(re.sub(r"^\W*[a-e]\)", "", a)))
    if stated <= set(_numbers_in(q)) and "=" not in a:
        return WORDS, "The answer gives no new figure."
    if stated and re.search(r"\b(?:how (?:many|much|long|large|far|big|old|fast)|find|calculat\w+|work out|what is the|what are the|"
                                                                r"what happens to|table|total)\b", q, re.I):
        return BY_HAND, "The app can't tell which sum this question needs."
    return WORDS, "Nothing to calculate."


def _with_list(question: str, others: dict[int, str]) -> str:
    """A question about "the list in question 2" gets that list."""
    m = re.search(r"\bthe (?:list|numbers|data|values|set) (?:in|of|from) question (\d+)", question, re.I)
    found = _LIST.search(_clean(others.get(int(m.group(1)), ""))) if m else None
    return question.replace(m.group(0), found.group(0)) if m and found else question


def solve_book(book: BookText) -> list[Exercise]:
    """Every numbered question of a course or activity book with its answer, worked out where the app can."""
    out = []
    for c in units(book):
        groups = question_parts(c.content)
        answers = answers_for(book, c.title) if groups else None
        if answers is None:
            continue
        for heading, items in groups:
            given = dict(_answer_items(answers, heading, len(groups) == 1) or [])
            for n, question in items:
                if n in given:
                    state, how = work_out(_with_list(question, dict(items)), given[n])
                    out.append(Exercise(c.title, heading, n, question, given[n], state, how))
    return out
