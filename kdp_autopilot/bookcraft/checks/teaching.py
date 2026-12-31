"""Books that teach: objectives, practice, and answers that match their questions."""

from __future__ import annotations

import re

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, MINOR, BookText, Finding, Outcome, check, outcome

ANSWERS = re.compile(r"^(?:answers?|answer key|solutions?)\b|\banswer key\b", re.I)
QUESTIONS = re.compile(r"\b(?:practice|practise|exercises?|check yourself|check your (?:understanding|self)|review questions|quiz|"
                       r"questions|test yourself|try it)\b", re.I)
_OPTION = re.compile(r"(?:^|\s)\(?([a-e])[).]\s+(?=\S)", re.I | re.M)


def answer_chapter(book: BookText):
    return next((c for c in reversed(book.chapters) if ANSWERS.search(c.title.strip())), None)


def units(book: BookText):
    return [c for c in book.chapters if not ANSWERS.search(c.title.strip())]


def _match(name: str, title: str) -> bool:
    def norm(t: str) -> str:
        t = re.sub(r"^(?:unit|chapter|section|part)\s*\d+\s*[:.\-–—]?\s*|^\d+\s*[:.\-–—)]\s*", "", t.lower())
        return " ".join(re.findall(r"[a-z0-9]+", t))
    a, b = norm(name), norm(title)
    return bool(a and b) and (a == b or (len(b) > 6 and b in a) or (len(a) > 6 and a in b))


def answers_for(book: BookText, title: str) -> str | None:
    """The part of the answer section that belongs to one unit (or the unit's own answer part)."""
    chapter = answer_chapter(book)
    if chapter is not None:
        ps = w.parts(chapter.content)
        for i, p in enumerate(ps):
            if p.level >= 2 and _match(p.heading, title):
                body = [p.body]
                for q in ps[i + 1:]:
                    if q.level <= p.level:
                        break
                    body.append(f"{'#' * q.level} {q.heading}\n{q.body}")
                return "\n\n".join(body)
    own = next((c for c in book.chapters if c.title == title), None)
    return w.section(own.content, r"^answers?\b") if own else None


def question_parts(content: str) -> list[tuple[str, list[tuple[int, str]]]]:
    """(heading, its numbered questions) for each practice part of a unit."""
    out, inside, level = [], "", 0
    for p in w.parts(content):
        if p.heading and p.level >= 2:
            if inside and p.level <= level:
                inside = ""
            if QUESTIONS.search(p.heading) and not re.search(r"\banswers?\b|worked example", p.heading, re.I):
                inside, level = inside or p.heading, level if inside else p.level
        if inside and (items := w.numbered_items(p.body)):
            if out and out[-1][0] == inside:
                out[-1][1].extend(items)
            else:
                out.append((inside, items))
    return out


def options(question: str) -> list[str]:
    return [x.lower() for x in _OPTION.findall(question)]


def _answer_items(answers: str, heading: str, only: bool) -> list[tuple[int, str]] | None:
    """The numbered answers for one practice part. A single part may be answered without its own heading."""
    ps = w.parts(answers)
    for p in ps:
        if p.heading and _match(p.heading, heading):
            return w.numbered_items(p.body)
    if only:
        return [x for p in ps for x in w.numbered_items(p.body)]
    return None


@check("answers_match", "Every question has its answer", k.ACCURACY, CRITICAL, kinds=("textbook", "activity"))
def answers_match(book: BookText) -> Outcome | None:
    found, asked = [], 0
    for c in units(book):
        groups = question_parts(c.content)
        if book.kind.key == "activity" and not groups:
            items = w.numbered_items(c.content)
            groups = [(c.title, items)] if items else []
        if not groups:
            continue
        answers = answers_for(book, c.title)
        if answers is None:
            n = sum(len(i) for _, i in groups)
            asked += n
            found.append(Finding(f"{n} question(s), but the answer section has no part for this {book.kind.chapter_word}.", c.title,
                                 fix="Add its answers."))
            continue
        for heading, items in groups:
            given = _answer_items(answers, heading, len(groups) == 1)
            if given is None:
                asked += len(items)
                found.append(Finding(f"No answers are given for '{heading}'.", c.title))
                continue
            have = {n: t for n, t in given}
            numbers = [n for n, _ in items]
            asked += len(items)
            missing = [n for n in numbers if n not in have]
            extra = [n for n in have if n not in numbers]
            if missing:
                found.append(Finding(f"'{heading}': no answer to question {', '.join(map(str, missing[:8]))}.", c.title))
            if extra:
                found.append(Finding(f"'{heading}': an answer to question {', '.join(map(str, extra[:8]))}, which does not exist.", c.title))
            for n, q in items:
                letters = options(q)
                if len(letters) < 3 or n not in have:
                    continue
                if len(set(letters)) != len(letters):
                    found.append(Finding(f"'{heading}' question {n} has the same option letter twice.", c.title, q[:200]))
                m = re.match(r"^\W*(?:option |answer:? )?\(?([a-e])\b(?=[).:,;\s*]|$)", have[n], re.I)
                if not m or m.group(1).lower() not in letters:
                    found.append(Finding(f"'{heading}' question {n}: the answer does not name one of its options.", c.title, have[n][:160]))
    if not asked:
        return Outcome(0, "The book has no numbered questions to check.", (Finding("No practice was found.",
                       fix="Number the questions 1, 2, 3 under a heading such as Practice."),))
    return outcome(found, f"All {asked} questions have an answer with the same number.", each=45)


@check("answers_apart", "Answers are not beside the questions", k.STRUCTURE, MAJOR, kinds=("textbook", "activity"))
def answers_apart(book: BookText) -> Outcome | None:
    found = []
    for c in units(book):
        for _, items in question_parts(c.content):
            leaks = [t for _, t in items if re.search(r"(?:^|\n|\s)\**answer:?\**\s*[:=]?\s*\S", t, re.I)
                     and not re.search(r"\byour answer|write (?:the|your) answer|answer:\s*(?:_|\[lines)", t, re.I)]
            found += [Finding("The answer is printed with the question.", c.title, t[:200]) for t in leaks[:3]]
    return outcome(found, "Answers are kept apart.", each=40)


@check("objectives", "Each unit says what it teaches", k.STRUCTURE, MAJOR, kinds=("textbook",))
def objectives(book: BookText) -> Outcome | None:
    us = units(book)
    if not us:
        return None
    found = []
    for i, c in enumerate(book.chapters):
        if c not in us:
            continue
        text = w.section(c.content, r"\bobjectives?\b|what you will learn|by the end")
        planned = book.plan_of(i).objectives
        if not text and not planned:
            found.append(Finding("No objectives are given.", c.title))
            continue
        if text:
            vague = [x for x in re.findall(r"^\s*[-*]\s+(.*)$", text, re.M) if re.search(r"^(?:to )?(?:understand|know|learn about|appreciate|"
                                                                                           r"be aware)\b", x, re.I)]
            found += [Finding("An objective that can't be tested.", c.title, x[:160], "Use a verb such as explain or calculate.")
                      for x in vague[:2]]
    return outcome(found, "Every unit starts with objectives that can be tested.", each=60, per=max(1, len(us) / 2))


@check("teaching_parts", "Each unit explains, shows and lets practise", k.CONTENT, MAJOR, kinds=("textbook",))
def teaching_parts(book: BookText) -> Outcome | None:
    us = units(book)
    if not us:
        return None
    found = []
    for c in us:
        heads = [p.heading for p in w.parts(c.content) if p.level >= 2]
        if not any(re.search(r"\bworked example|\bexample\b", h, re.I) for h in heads):
            found.append(Finding("No worked example.", c.title))
        n = sum(len(items) for _, items in question_parts(c.content))
        if n < 4:
            found.append(Finding(f"Only {n} practice question(s).", c.title, fix="Give at least four, from easy to hard."))
        if not any(re.search(r"\bkey (?:terms|words|ideas)|glossary|summary\b", h, re.I) for h in heads):
            found.append(Finding("No list of key terms.", c.title))
    return outcome(found, "Every unit has teaching, a worked example, practice and key terms.", each=45, per=max(1, len(us)))


@check("terms_before_use", "Terms are explained first", k.AUDIENCE, MINOR, kinds=("textbook", "nonfiction", "guide", "business"))
def terms_before_use(book: BookText) -> Outcome | None:
    planned = [t for t in (book.craft.terms if book.craft else []) if len(t.term) > 2]
    if not planned:
        return None
    found = []
    for t in planned:
        for c in book.chapters:
            text = w.straight(w.plain_text(c.content))
            m = re.search(rf"\b{re.escape(t.term)}\b", text, re.I)
            if not m:
                continue
            near = text[max(0, m.start() - 220):m.end() + 320]
            need = {x for x in re.findall(r"[a-z]{4,}", t.meaning.lower())}
            told = need & set(re.findall(r"[a-z]{4,}", near.lower()))
            marked = re.search(rf"\*\*{re.escape(t.term)}", c.content, re.I)
            if not marked and need and len(told) / len(need) < 0.25 and not re.search(
                    r"\b(?:means|is (?:the|a|an|how|what)|called|refers to|known as|that is)\b", near, re.I):
                found.append(Finding(f"'{t.term}' is used before it is explained.", c.title, w.around(text, *m.span())))
            break
    return outcome(found, "Each fixed term is explained where it first appears.", each=50, per=max(1, len(planned) / 2))
