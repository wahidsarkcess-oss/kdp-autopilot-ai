"""What a reader may rely on: sources, made-up authority, promises, sums, and facts that contradict each other.

None of this proves that a statement is true. It finds the places where a book claims more than it can show.
"""

from __future__ import annotations

import ast
import re

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks import words as w
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, MINOR, BookText, Finding, Outcome, Status, check, outcome
from kdp_autopilot.quality import claims as qclaims

_CITED = re.compile(r"\[\^[^\]]+\]|\([^()]{2,120}\b(?:1[89]|20)\d{2}[a-z]?\)|https?://")
_AUTHORITY = re.compile(
    r"\b(?:(?:recent |many |several |numerous |new )?(?:studies|surveys) (?:show|have shown|suggest|prove|confirm|reveal|find|found)|"
    r"(?:recent )?research (?:shows?|has shown|proves?|suggests?|confirms?|reveals?|indicates?)|"
    r"(?:scientists|researchers|experts|psychologists|doctors|economists|neuroscientists) (?:agree|say|have found|found|"
    r"recommend|believe|have shown|tell us)|science (?:shows|proves|tells us)|(?:scientifically|clinically) proven|"
    r"according to (?:a |an |one |recent )?(?:\d{4} )?(?:study|studies|survey|report|research|experts?|harvard|stanford|"
    r"oxford|mit|yale)|a (?:\d{4} )?(?:study|survey) (?:by|from|of|in|at|found|showed|published)|"
    r"it (?:has been|is) (?:scientifically )?proven that)", re.I)
_STATISTIC = re.compile(
    r"\b\d+(?:\.\d+)?\s?(?:%|percent|per cent) of (?:all |the |most )?(?:people|adults|children|americans|women|men|"
    r"businesses|companies|students|users|customers|workers|employees|households|patients|buyers|startups|projects|"
    r"resolutions|readers|parents|families)|\b(?:one|two|three|four|nine|\d+) (?:out of|in) (?:every )?(?:three|four|"
    r"five|ten|\d+) (?:people|adults|children|americans|women|men|businesses|companies|students|users|customers|workers|"
    r"households|patients)\b", re.I)
_PROMISE = re.compile(
    r"\b(?:guarantee[sd]? (?:to|that|you|results|success)|(?:is|are) guaranteed|100% (?:effective|safe|success)|never fails?|"
    r"always works|miracle (?:cure|diet|method)|cures? (?:anxiety|depression|cancer|diabetes|autism|adhd|insomnia)|"
    r"lose \d+ (?:pounds|lbs|kg|kilos)|get rich|risk[- ]free|no side effects|double your (?:income|money|sales)|"
    r"you will (?:never (?:be|feel) (?:anxious|sad|afraid|alone)|be cured|become rich))", re.I)
_CREDENTIAL = re.compile(
    r"\b(?:in my (?:\d+|many|twenty|thirty|ten|fifteen) years (?:as|of|in)|my (?:clients|patients|students|coaching practice|"
    r"clinical practice)\b|as a (?:licensed|certified|qualified|registered|professional|practi[sc]ing) |"
    r"(?:when|while) i (?:worked|trained|taught|practised|practiced) (?:as|at|with)|"
    r"(?:one of my|a former|a) (?:client|patient)s?,? (?:named|called|whom)|i(?:'ve| have) (?:helped|coached|treated|taught|"
    r"trained) (?:hundreds|thousands|dozens|many))", re.I)
_QUOTE_BY = re.compile(
    r"[\"“]([^\"”\n]{15,300})[\"”]\s*(?:[,.]?\s*(?:said|wrote|says|writes|as)\s+|[—–-]+\s*)([A-Z][a-z]+(?: [A-Z][a-z.]+){1,3})")


@check("source_markers", "No fact is still marked for a source", k.ACCURACY, CRITICAL)
def source_markers(book: BookText) -> Outcome | None:
    found = [Finding("Still marked as needing a source.", c.title, w.around(c.content, m.start(), m.end()),
                     "Look it up and cite it, or reword the sentence.")
             for c in book.chapters for m in re.finditer(r"\[SOURCE NEEDED[^\]]*\]", c.content, re.I)]
    return outcome(found, "No marker is left.", each=45) if book.chapters else None


def _discussed(sentence: str, start: int, end: int) -> bool:
    """Whether the words stand inside quotation marks with more sentence around them: a claim that is being talked about."""
    return any(m.start() < start and end <= m.end() and len(sentence) - len(m.group(0)) > 25 for m in re.finditer(r'"[^"]+"', sentence))


@check("made_up_authority", "No 'studies show' without a study", k.ACCURACY, CRITICAL, families=(
    k.PROSE, k.PRACTICE, k.TEACHING, k.REFERENCE))
def made_up_authority(book: BookText) -> Outcome | None:
    """Research, experts and statistics that no source backs. Very common in machine-written books."""
    found = []
    for c in book.chapters:
        text = w.straight(w.plain_text(c.content) if "[^" not in c.content else c.content)
        for s in w.sentence_list(text):
            hit = _AUTHORITY.search(s) or _STATISTIC.search(s)
            if hit and not _CITED.search(s) and not _discussed(s, hit.start(), hit.end()):
                found.append(Finding(f"'{hit.group(0)}' without a source.", c.title, s[:260],
                                     "Name a source you have read, or say it as your own advice."))
    return outcome(found, "Research and statistics are only used with a source, or not at all.", each=45)


@check("credentials", "No invented experience or clients", k.ACCURACY, CRITICAL, families=(
    k.PROSE, k.PRACTICE, k.TEACHING, k.REFERENCE), not_kinds=("activity", "journal"))
def credentials(book: BookText) -> Outcome | None:
    found = []
    for c in book.chapters:
        text = w.narration(w.straight(w.prose(c.content)))  # words in quotation marks belong to an example
        found += [Finding("Speaks of the author's own clients or years of work.", c.title, w.around(text, *m.span()),
                          "Keep it only if it is true of you.") for m in _CREDENTIAL.finditer(text)]
    status = None if not found else Status.FAIL if len(found) > 1 else Status.WARN
    made = outcome(found, "The text claims no clients, patients or career for you.", each=32)
    return Outcome(made.score, made.detail, made.findings, status)


@check("promises", "No promise it can't keep", k.ACCURACY, CRITICAL, families=(
    k.PROSE, k.PRACTICE, k.TEACHING, k.REFERENCE))
def promises(book: BookText) -> Outcome | None:
    found = []
    texts = [("the title", f"{book.title}. {book.subtitle or ''}")] + [(c.title, w.plain_text(c.content)) for c in book.chapters]
    for where, text in texts:
        for m in _PROMISE.finditer(w.straight(text)):
            near = w.around(w.straight(text), *m.span())
            if re.search(r"\b(?:no|not|never|nobody|cannot|can't|isn't|aren't|don't|doesn't|won't|without)\b[^.]{0,40}$",
                         near[:near.lower().find(m.group(0).lower())], re.I):
                continue  # "nobody can guarantee that ..."
            found.append(Finding(f"A promise: '{m.group(0)}'.", where, near, "Promise what the reader will do or learn, "
                                                                            "not a result."))
    return outcome(found, "No guaranteed results or cures are promised.", each=45)


@check("quotes_by_name", "Quotations can be traced", k.ACCURACY, MAJOR, families=(
    k.PROSE, k.PRACTICE, k.TEACHING, k.REFERENCE))
def quotes_by_name(book: BookText) -> Outcome | None:
    found = []
    planned = {p.name for p in (book.craft.characters if book.craft else [])}
    for c in book.chapters:
        for m in _QUOTE_BY.finditer(c.content):
            tail = c.content[m.end():m.end() + 80]
            if m.group(2) not in planned and not _CITED.search(tail):
                found.append(Finding(f"Words given to {m.group(2)} with no source.", c.title, m.group(0)[:240],
                                     "Check who said it and where, or take it out."))
    return outcome(found, "No quotation is given to a named person without a source.", each=40)


# --- sums ------------------------------------------------------------------------------------------------------------

_NUM = r"-?[$£€]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?[$£€]?\d+(?:\.\d+)?"
_SUM = re.compile(rf"(?<![\w.,/^])((?:\(?(?:{_NUM})%?\)?\s*[+\-−–×x*÷/]\s*)+\(?(?:{_NUM})%?\)?)\s*=\s*({_NUM})(?![\d/]|\s*[+\-−×x*÷/]\s*\d|:\d)(\s*%)?")
_PERCENT_OF = re.compile(rf"\b(\d+(?:\.\d+)?)\s?(?:%|percent) of ({_NUM}) (?:is|=|equals|comes to) ({_NUM})(?![\d/])", re.I)


def _value(text: str) -> float | None:
    """The value of a plain sum such as '12 x (4 + 3)'; None when it is anything else."""
    text = re.sub(r"[$£€,\s]", "", text).replace("×", "*").replace("x", "*").replace("÷", "/")
    text = re.sub(r"[−–]", "-", text)
    text = re.sub(r"(\d+(?:\.\d+)?)%", r"(\1/100)", text)
    if not re.fullmatch(r"[\d.+\-*/()]+", text) or len(text) > 120:
        return None

    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -walk(node.operand)
        if isinstance(node, ast.BinOp):
            a, b = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div):
                return a / b
        raise ValueError("not a plain sum")

    try:
        return walk(ast.parse(text, mode="eval"))
    except (ValueError, SyntaxError, ZeroDivisionError, RecursionError):
        return None


def sums(text: str) -> list[tuple[str, float, float]]:
    """(the sum as written, what it says, what it is) for every plain sum with a result in the text."""
    text = w.straight(text).replace("\\*", "*").replace("**", "")
    out = []
    for m in _SUM.finditer(text):
        # "10/12/2025 = ..." or a year range is not a sum; "3 x 4 = 12" and "$40 + $15 = $55" are.
        real, said = _value(m.group(1)), _value(m.group(2))
        if m.group(3) and real is not None:
            real *= 100
        if real is not None and said is not None:
            out.append((" ".join(m.group(0).split()), said, real))
    for m in _PERCENT_OF.finditer(text):
        base, said = _value(m.group(2)), _value(m.group(3))
        if base is not None and said is not None:
            out.append((m.group(0), said, float(m.group(1)) * base / 100))
    return out


def _near(said: float, real: float, written: str) -> bool:
    decimals = len(m.group(1)) if (m := re.search(r"\.(\d+)\s*%?$", written.strip())) else 0
    return abs(said - real) <= 0.5 * 10 ** -decimals + 1e-9 if decimals or "/" in written or "÷" in written \
        or "%" in written or "." in written else abs(said - real) < 1e-9


@check("arithmetic", "Every sum is right", k.ACCURACY, CRITICAL)
def arithmetic(book: BookText) -> Outcome | None:
    found, total = [], 0
    for c in book.chapters:
        for written, said, real in sums(c.content):
            total += 1
            if not _near(said, real, written):
                found.append(Finding(f"{written}: the right answer is {real:g}.", c.title, written,
                                     "Correct the sum and anything built on it."))
    if not total:
        return None
    return outcome(found, f"All {total} sums printed in the book were worked out again and are right.", each=60)


@check("contradictions", "Figures agree with each other", k.ACCURACY, MAJOR, not_kinds=("childrens",))
def contradictions(book: BookText) -> Outcome | None:
    found = [Finding(x.describe(), x.second[0], x.second[1][:240], "Make them agree, or say why they differ.", x.first[1][:240], x.first[0])
             for x in qclaims.contradictions(book.chapters)]
    return outcome(found, "No subject is given two different figures.", each=35)


@check("facts_checked", "The facts it rests on are checked", k.ACCURACY, MAJOR, families=(
    k.PROSE, k.PRACTICE, k.TEACHING, k.REFERENCE), not_kinds=("activity", "journal", "workbook"))
def facts_checked(book: BookText) -> Outcome | None:
    facts = book.craft.facts if book.craft else []
    if not facts:
        return None
    left = [f for f in facts if not f.checked]
    return Outcome(100 - 70 * len(left) / len(facts), f"{len(facts) - len(left)} of {len(facts)} facts from the plan are "
                                                      "ticked as checked.",
                   tuple(Finding(f"Not checked yet: {f.text}", fix="Look it up, then tick it.") for f in left))


@check("health_care", "Says where to get help", k.ACCURACY, MINOR, kinds=("self_help", "guide", "nonfiction", "reference"))
def health_care(book: BookText) -> Outcome | None:
    """Health, law and money advice must send the reader to someone qualified."""
    text = w.straight(book.text)
    health = len(re.findall(r"\b(?:anxiety|depress\w+|panic attacks?|symptoms?|medication|blood pressure|diabet\w+|insomnia|"
                            r"injur\w+|therapy|diagnos\w+)\b", text, re.I))
    legal = len(re.findall(r"\b(?:tax(?:es)?|lawsuit|contracts?|legal(?:ly)?|liabilit\w+|invest(?:ing|ments?)|pension)\b", text, re.I))
    if w.per_thousand(health + legal, w.count(text)) < 1.5:
        return None
    sent = re.search(r"\b(?:doctor|physician|gp|therapist|pharmacist|midwife|health (?:professional|care provider)|lawyer|"
                     r"solicitor|attorney|accountant|tax advis[eo]r|financial advis[eo]r|crisis line|qualified (?:professional|"
                     r"advis[eo]r))\b", text, re.I)
    if sent:
        return Outcome(100, "The reader is told whom to ask.")
    return Outcome(35, "It deals with health, law or money but never says whom to ask.", (
        Finding("No doctor, therapist, lawyer or adviser is mentioned.", fix="Say early on when to see one."),))
