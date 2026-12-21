"""Factual claims in a manuscript: extraction, contradictions between chapters and reference matching.

Rule-based screens only (pure functions, no database, no network). They find sentences a careful editor
would check, never decide whether a claim is true: the owner records a verdict and a source for each claim
(``services/claims.py``), and unverified medical or scientific claims block publishing approval.

* **Claims** are sentences with a figure, an absolute promise ("guaranteed", "cures"), a research claim
  ("studies show") or a health or medical statement. Each has a key made from its normalised text, so a
  verdict stays with the sentence while it is unchanged and is asked for again when it is reworded.
* **Contradictions** are the same thing given different figures ("lilies need 6 hours of sun" and "lilies
  need 4 hours of sun"). Only exact subject matches are compared, so few false alarms, and many misses.
* **References**: every author-year citation should have an entry in the References section, and every
  entry should be cited.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass

from kdp_autopilot.quality.text import normalize, sentences

MEDICAL, SCIENTIFIC, STATISTIC, ABSOLUTE = "MEDICAL", "SCIENTIFIC", "STATISTIC", "ABSOLUTE"
MARKED = "MARKED"  # the text marks the statement [SOURCE NEEDED], or it replaced such a marker (v0.16.1)
KIND_LABELS = {MEDICAL: "Health or medical", SCIENTIFIC: "Research or science", STATISTIC: "Figure or statistic",
               ABSOLUTE: "Absolute promise", MARKED: "Marked as needing a source"}
# The kinds the owner chooses from when adding a claim by hand (MARKED comes from the text itself).
MANUAL_KINDS = (MEDICAL, SCIENTIFIC, STATISTIC, ABSOLUTE)
# Claims that must be verified with a source before publishing approval (never covered by a general review).
STRICT_KINDS = frozenset({MEDICAL, SCIENTIFIC, MARKED})
MAX_CLAIMS = 400

_MEDICAL_WORDS = re.compile(
    r"\b(?:dos(?:e|es|age|ing)|mg|mcg|milligrams?|medications?|medicines?|drugs?|prescri\w+|diagnos\w+|"
    r"symptoms?|disease|disorders?|infections?|antibiotics?|vaccines?|insulin|blood pressure|blood sugar|"
    r"cholesterol|heart rate|pulse|patients?|clinical|contraindicat\w+|side effects?|overdose|toxic|"
    r"pregnan\w+|cancer|diabet\w+|asthma|depression|anxiety disorder|therapy|treatments?|cures?|heal\w*|"
    r"immune|wound|sterile|aseptic|iv\b|intravenous|injection|vital signs|oxygen saturation|sepsis|"
    # v0.16: nursing, first-aid and clinical-skills vocabulary
    r"mmhg|bpm|mmol|mg/dl|glucose|catheter\w*|pressure (?:ulcers?|injur\w+|sores?)|dehydrat\w+|"
    r"hand hygiene|ppe|triage|cpr|chest compressions?|defibrillat\w+|aed|anaphyla\w+|allerg\w+|"
    r"epinephrine|adrenaline|epipen|fever|body temperature|respiratory rate|breaths? per minute|saline|"
    r"inhaler|nebuli[sz]\w+|stroke|seizures?|concussion|fractures?|bleeding|haemorrhage|hemorrhage|"
    r"tourniquet|dementia|delirium|fall risk|nurs(?:e|es|ing)|midwi\w+|analgesi\w+|paracetamol|"
    r"acetaminophen|ibuprofen|aspirin|opioids?|morphine|sedat\w+|supplements?|vitamins?|hypertension|"
    r"hypoglyc\w+|hyperglyc\w+|cardiac|resuscitat\w+|airway|infection control|"
    # v0.16.1, from the rehearsal on a real nursing manuscript
    r"urine output|(?:body|oral|tympanic|axillary|core|adult|normal|skin) temperature|capillary refill|"
    r"heart failure|malnutrition|malnourish\w*|microorganisms?|bacteria|spores|c\.? ?difficile|clostridioides|"
    r"saturations?|spo2|spo₂|news2|early warning scores?|delirium|pneumonia|blood clots?|thrombo\w+|"
    r"incontinen\w+|constipation|diarrho?ea|hydration|oedema|edema)\b", re.I)


# "stroke" is also a pen, pencil or brush stroke. In a sentence about letters, tracing or handwriting ("Every stroke
# has a start dot", "letter styles and stroke orders") it is not the illness, unless the sentence also speaks of
# the illness (brain, clot, symptoms, emergency ...). Masked with the same number of characters, so the positions of
# the other words do not move.
_WRITING_CONTEXT = re.compile(
    r"\b(?:letters?|pencils?|pens?|crayons?|markers?|brush(?:es)?|handwriting|alphabet|upper ?case|lower ?case|"
    r"trac(?:e|es|ed|ing)|start dots?|stop squares?|stroke orders?|arrows?|calligraphy|paint\w*|draw\w*|"
    r"(?:down|up|first|second|third|next|each|every|one|single|curved|straight|slanting) strokes?)\b", re.I)
_STROKE_ILLNESS = re.compile(
    r"\b(?:brain|clot\w*|paralys\w+|droop\w*|slurred|symptoms?|emergency|hospital|ambulance|999|911|112|"
    r"patients?|survivors?|aphasia|tia|transient ischaemic|transient ischemic|haemorrhagic|hemorrhagic|"
    r"ischaemic|ischemic|f\.?a\.?s\.?t\.?|blood|risk|rehabilitation|recovery)\b", re.I)
_STROKE = re.compile(r"\bstrokes?\b", re.I)


def _medical_sense(text: str) -> str:
    """The text with words used in a non-medical sense blanked out (same length)."""
    if _STROKE.search(text) and _WRITING_CONTEXT.search(text) and not _STROKE_ILLNESS.search(text):
        text = _STROKE.sub(lambda m: "_" * len(m.group(0)), text)
    return text


class _MedicalTerms:
    """_MEDICAL_WORDS, matched only where the word is used in its medical sense."""

    def search(self, text: str):
        return _MEDICAL_WORDS.search(_medical_sense(text))

    def finditer(self, text: str):
        return _MEDICAL_WORDS.finditer(_medical_sense(text))


_MEDICAL_TERMS = _MedicalTerms()

# Words for people that every care text uses: alone, they do not make a sentence a health claim the owner can't
# dismiss (see may_dismiss).
_ROLE_TERMS = frozenset({"nurse", "nurses", "nursing", "patient", "patients"})
# Hedged statements of fact ("usually", "often") count with a clinical term, but not with a role word alone.
_HEDGED = re.compile(r"\b(?:usually|often|commonly|typically|is common|are common|is a cause for concern)\b", re.I)
_MARKER = re.compile(r"\[SOURCE NEEDED[^\]]*\]", re.I)
_CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b")
_ASSERTIVE = re.compile(
    r"\b(?:should|must|never|always|is safe|are safe|is effective|are effective|reduces?|prevents?|causes?|"
    r"treats?|cures?|lowers?|raises?|increases?|decreases?|protects?|recommended|normal|maximum|minimum|"
    r"at least|no more than|every \d+|within \d+|per (?:day|hour|minute|kg)|times a day|daily|"
    # figures in words after a time or limit word: "within two hours", "every four hours", "up to three days"
    r"(?:within|every|after|for|up to|at least|no more than) (?:one|two|three|four|five|six|seven|eight|nine|ten|"
    r"twelve|fifteen|twenty|thirty|forty|sixty) (?:hours?|minutes?|days?|seconds?|weeks?)|"
    r"\d+\s?(?:to|-|–)\s?\d+|\d+\s?(?:puffs?|tablets?|drops?|breaths?)|"
    r"\d+(?:\.\d+)?\s?(?:mg|mcg|ml|units?|%|percent|hours?|minutes?|mmhg|bpm|mmol|seconds?|kg|ml/kg\S*))\b|"
    r"\d+(?:\.\d+)?\s?°\s?[cf]\b|\d+(?:\.\d+)?\s?%", re.I)  # "%" ends no word, so it takes no \b
_SCIENCE = re.compile(
    r"\b(?:stud(?:y|ies) (?:shows?|found|prove[sd]?|suggests?)|research (?:shows?|proves?|found|suggests?)|"
    r"science (?:shows?|says|proves?)|scientists? (?:say|found|agree)|(?:scientifically|clinically) proven|"
    r"evidence (?:shows?|suggests?)|according to (?:research|studies|experts|scientists)|experts agree|"
    r"proven to)\b", re.I)
_ABSOLUTE = re.compile(
    r"\b(?:guarantee[sd]?|100\s?%|always works|never fails|miracle|risk[- ]free|no side effects|get rich|"
    r"instantly|permanently|completely safe)\b", re.I)
_STAT = re.compile(r"\b\d+(?:\.\d+)?\s?(?:%|percent\b)|\b\d+ (?:out of|in) (?:every )?\d+\b", re.I)
_CITED = re.compile(r"\[\^[^\]]+\]|\(\s*[A-Z][^)]*\d{4}[a-z]?\)|https?://|\[SOURCE NEEDED", re.I)


@dataclass(frozen=True)
class Claim:
    key: str  # SHA-256 of the normalised sentence (first 32 hex characters)
    chapter: str
    text: str
    kinds: tuple[str, ...]
    cited: bool  # the sentence carries a footnote, author-year citation or link
    manual: bool = False  # added by the owner from an exact passage (v0.16, schema v18)

    @property
    def strict(self) -> bool:
        return bool(STRICT_KINDS & set(self.kinds))


def claim_key(sentence: str) -> str:
    return hashlib.sha256(" ".join(normalize(sentence).split()).encode("utf-8")).hexdigest()[:32]


_HEDGE_BEFORE = re.compile(r"(?:n't|\bnot)\s+$", re.I)


def _assertive(sentence: str) -> str | None:
    """The first directive or figure, skipping a hedged "always" ("don't always", "not always") and clock times
    (07:30 to 19:30 is a time of day, not a clinical range)."""
    sentence = _CLOCK.sub(lambda m: "#" * len(m.group(0)), sentence)
    for m in _ASSERTIVE.finditer(sentence):
        if m.group(0).lower() == "always" and _HEDGE_BEFORE.search(sentence[:m.start()]):
            continue
        return m.group(0)
    return None


def _clinical_terms(sentence: str) -> list[str]:
    return [m.group(0) for m in _MEDICAL_TERMS.finditer(sentence) if m.group(0).lower() not in _ROLE_TERMS]


def is_question(sentence: str) -> bool:
    """A question asks rather than states: exercise and revision questions are not claims."""
    return sentence.rstrip(" *_\"'”’)").endswith("?")


def _kinds(sentence: str) -> tuple[str, ...]:
    kinds = []
    term = _MEDICAL_TERMS.search(sentence)
    if term and (_assertive(sentence) or (_clinical_terms(sentence) and _HEDGED.search(sentence))):
        kinds.append(MEDICAL)
    if _SCIENCE.search(sentence):
        kinds.append(SCIENTIFIC)
    if _STAT.search(sentence):
        kinds.append(STATISTIC)
    if _ABSOLUTE.search(sentence):
        kinds.append(ABSOLUTE)
    return tuple(kinds)


def _hit(pattern: re.Pattern, sentence: str) -> str | None:
    m = pattern.search(sentence)
    return m.group(0) if m else None


def detection_reasons(sentence: str) -> tuple[str, ...]:
    """Why the screen picked this sentence, in words the owner can check against the text."""
    reasons = []
    if (term := _hit(_MEDICAL_TERMS, sentence)) and (word := _assertive(sentence)):
        reasons.append(f"Health or medical term '{term}' with a directive or figure '{word}'")
    elif (terms := _clinical_terms(sentence)) and (word := _hit(_HEDGED, sentence)):
        reasons.append(f"Health or medical term '{terms[0]}' in a statement of fact '{word}'")
    if term := _hit(_MARKER, sentence):
        reasons.append(f"Marked in the text: {term[:80]}")
    if term := _hit(_SCIENCE, sentence):
        reasons.append(f"Research wording '{term}'")
    if term := _hit(_STAT, sentence):
        reasons.append(f"Figure '{term}'")
    if term := _hit(_ABSOLUTE, sentence):
        reasons.append(f"Absolute wording '{term}'")
    return tuple(reasons)


BLOCKING, HIGH, MEDIUM = "BLOCKING", "HIGH", "MEDIUM"
SEVERITY_LABELS = {BLOCKING: "Must verify before approval", HIGH: "High: absolute promise",
                   MEDIUM: "Medium: figure to check"}


# A worked calculation ("0.5 × 1000 = 500 mg", "1 g = 1000 mg; 1000 ÷ 500 = 2 tablets") or a calculation exercise
# ("Calculate: ...", "Convert 75 mg to g."): arithmetic practice, which no source can verify.
_CALC_START = re.compile(r"^[\s>*_\-–•]*(?:\d+[.)]\s+)?(?:\*\*)?(?:calculate|convert|work out)\b", re.I)
_CALC_LINE = re.compile(r"^[\s>*_\-–•]*(?:\d+[.)]\s+)?\d[\d.,]*\s?(?:[a-zμ]+\s?)?(?:[×x÷*/+−-]\s?\d[\d.,]*\s?"
                        r"(?:[a-zμ]+\s?)?)*=", re.I)
_OPERATOR = re.compile(r"\d[\d.,]*\s?(?:[a-zμ]+\s?)?[×÷*/]\s?\d|=")
# dosing guidance in the same sentence keeps it a claim ("give 2 × 500 mg = 1 g every 4 hours")
_GUIDANCE = re.compile(r"\b(?:every|daily|times a day|per (?:day|hour)|a day|maximum|minimum|no more than|at least|"
                       r"should|must|never|always|recommended|safe)\b", re.I)


def dismiss_reason(claim: Claim) -> str | None:
    """Why a must-verify claim may still be recorded as "not a factual claim", with the owner's note; None if it
    can't. Two cases: it was picked up only by a word for a person (nurse, patient), with no figure; or it is a
    worked calculation or calculation exercise, with no dosing guidance. Never one with research wording, a SOURCE
    NEEDED marker or any other kind. The owner decides; nothing is dismissed for them."""
    kinds = set(claim.kinds)
    text = _CLOCK.sub(" ", claim.text)
    if kinds == {MEDICAL}:
        terms = [m.group(0).lower() for m in _MEDICAL_TERMS.finditer(text)]
        if terms and all(t in _ROLE_TERMS for t in terms) and not re.search(r"\d", text):
            return "It was picked up only by a word for a person (nurse, patient) and has no clinical figure."
    if kinds and kinds <= {MEDICAL, STATISTIC} and not _GUIDANCE.search(text) and (
            _CALC_START.search(text) or (_CALC_LINE.search(text) and _OPERATOR.search(text))):
        return "It is a worked calculation or a calculation exercise, with no dosing guidance."
    return None


def may_dismiss(claim: Claim) -> bool:
    return dismiss_reason(claim) is not None


TEACHING = "TEACHING"  # verdict: the owner's case-study, exercise, table or answer-guide material (v0.16.3)


def teaching_allowed(claim: Claim) -> bool:
    """Whether the owner may record a claim as teaching material (a case-study reading, practice prescription,
    exercise, table or answer guide), with a note. Never for a statement marked SOURCE NEEDED (or tracked after one
    was replaced) or one with research wording: those are presented to the reader as established fact."""
    return MARKED not in claim.kinds and SCIENTIFIC not in claim.kinds and not _MARKER.search(claim.text)


def tracked_after_correction(claim: Claim) -> bool:
    """A claim the app tracked itself, when an applied correction replaced a SOURCE NEEDED marker: it carries the
    MARKED kind but the marker is no longer in its text (the owner can't pick that kind when adding a claim)."""
    return claim.manual and MARKED in claim.kinds and not _MARKER.search(claim.text)


def settled_by(verdict: str | None, claim: Claim, clinical: bool) -> bool:
    """Whether the owner's verdict settles the claim: VERIFIED always; a typed source (VERIFIED_TEXT) or "not a
    factual claim" only for claims that need not be verified with a checked source, and "not a factual claim" also
    for claims that matched only on a word for a person (may_dismiss)."""
    if verdict == "VERIFIED":
        return True
    if verdict == TEACHING:
        return teaching_allowed(claim)
    if not must_verify(claim, clinical):
        return verdict in ("VERIFIED_TEXT", "NOT_A_CLAIM")
    return verdict == "NOT_A_CLAIM" and may_dismiss(claim)


def must_verify(claim: Claim, clinical: bool) -> bool:
    """Health, medical, research and science claims always; every figure too in clinical or health material.
    Only a verdict of VERIFIED settles these: they can't be marked as not a claim."""
    return claim.strict or (clinical and STATISTIC in claim.kinds)


def severity(claim: Claim, clinical: bool) -> str:
    if must_verify(claim, clinical):
        return BLOCKING
    return HIGH if ABSOLUTE in claim.kinds else MEDIUM


_QUESTION = re.compile(r"\?\s*[\"”’']?\s*$")
_HYPOTHETICAL = re.compile(r"\b(?:for example|for instance|e\.g\.|imagine|suppose|pretend|let's say|as if|"
                           r"in this story|once upon)\b", re.I)
_NON_FIGURE = re.compile(r"\b(?:chapter|page|step|part|section|table|figure|lesson|day|week|level|"
                         r"verse|grade|year)\s+\d+\b|\b(?:1[5-9]|20)\d{2}\b", re.I)
_LOOSE_HEALTH = re.compile(r"\b(?:healthy|health|healing|heal|nursery|nursing home)\b", re.I)


def false_positive_hints(claim: Claim) -> tuple[str, ...]:
    """Signs the sentence may not be a factual claim. Hints only: they never settle or hide a claim."""
    text = claim.text
    hints = []
    if _QUESTION.search(text):
        hints.append("It is a question.")
    if text.lstrip()[:1] in "\"“":
        hints.append("It may be dialogue or a quotation.")
    if _HYPOTHETICAL.search(text):
        hints.append("It may be an example or a hypothetical.")
    if claim.kinds == (STATISTIC,) and _NON_FIGURE.search(text) and not re.search(r"%|percent| in \d+", text, re.I):
        hints.append("The figure may be a chapter, page, step or year rather than a statistic.")
    if MEDICAL in claim.kinds:
        terms = {m.group(0).lower() for m in _MEDICAL_TERMS.finditer(text)}
        if terms and all(_LOOSE_HEALTH.fullmatch(t) for t in terms):
            hints.append("The only health word is a general one ('health', 'healthy', 'heal'); it may not be a "
                         "medical statement.")
    return tuple(hints)


_CLINICAL_FIGURE = re.compile(r"\b\d+(?:\.\d+)?\s?(?:mg|mcg|ml|mmhg|bpm|mmol|units?|°\s?[cf]|degrees)\b"
                              r"|\b\d+\s?(?:to|-|–)\s?\d+\s?(?:mg|ml|mmhg|bpm|mmol)\b", re.I)
# No spans of time here ("5–10 minutes"): next to a medical word such a sentence is already counted as a claim, and
# without one it is a practice time or a recipe ("Keep sessions short: 5–10 minutes is plenty"), not a clinical one.
_PLAIN_FACT = re.compile(r"\b(?:is|are) (?:safe|unsafe|dangerous|harmless|effective|proven|recommended)\b"
                         r"|\b(?:safe|effective) (?:for|in|during)\b", re.I)
# A first-aid or care instruction worded as a plain imperative ("Lie the person on their side ...", "Keep the arm
# raised above the heart ..."): the screen does not count these as claims (a care book is full of instructions), so
# they are offered as possible misses, one click from being tracked as claims.
_CARE_IMPERATIVE = re.compile(
    r"^(?:lie|lay|keep|place|put|raise|press|apply|give|turn|roll|tilt|loosen|cool|cover|clean|hold|sit|move|"
    r"remove|call|check|support|elevate|do not|don't|never)\b", re.I)
_CARE_TERMS = re.compile(
    r"\b(?:chok\w*|vomit\w*|unconscious|breathing|recovery position|wound|burns?|bleed\w*|injur\w+|swelling|"
    r"bandage|fracture\w*|sling|splint|casualty|faint\w*)\b", re.I)
MAX_CANDIDATES = 200


def possible_missed_claims(chapters: Sequence, found: Sequence[Claim] = ()) -> list[tuple[str, str, str]]:
    """(chapter, sentence, reason) for sentences the claim screen did not count but a careful editor might check.

    They are not claims and never block approval; the owner reads them and rewords, cites or ignores them.
    """
    known = {c.key for c in found}
    out = []
    for chapter in chapters:
        for sentence in sentences(_prose(chapter.content)):
            text = " ".join(sentence.split())
            if len(text.split()) < 4 or claim_key(text) in known:
                continue
            if _kinds(text):
                if not is_question(text):
                    continue
                # A question is not counted as a claim, but one can still state a fact ("Did you know 40% ...?")
                reasons = detection_reasons(text)
                reason = "Question, not counted as a claim" + (f" ({reasons[0]})" if reasons else "") + \
                    ": check it if it states a fact"
            elif m := _CLINICAL_FIGURE.search(text):
                reason = f"Clinical figure '{m.group(0)}'"
            elif m := _PLAIN_FACT.search(text):
                reason = f"Plain statement of fact '{m.group(0)}'"
            elif _CARE_IMPERATIVE.search(text) and (m := _CARE_TERMS.search(text)):
                reason = f"Care or first-aid instruction ('{m.group(0)}')"
            elif (m := _MEDICAL_TERMS.search(text)) and not _LOOSE_HEALTH.fullmatch(m.group(0)):
                reason = f"Health or medical term '{m.group(0)}' without a directive or figure"
            else:
                continue
            out.append((chapter.title, text[:600], reason))
            if len(out) >= MAX_CANDIDATES:
                return out
    return out


def _prose(content: str) -> str:
    """Chapter text without headings, code and the reference list (whose entries are not claims)."""
    out, skip = [], False
    in_code = False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if stripped.startswith("#"):
            skip = bool(_REF_HEADING.match(stripped))
            continue
        if not skip and not re.match(r"^\[\^[^\]]+\]:", stripped):
            out.append(line)
    return "\n".join(out)


def marked_statements(content: str) -> list[str]:
    """Sentences the text marks [SOURCE NEEDED]: the sentence holding the marker, or, when the marker opens a
    sentence (written after the full stop), the sentence before it."""
    items = [" ".join(s.split()) for s in sentences(content)]
    out = []
    for i, text in enumerate(items):
        m = _MARKER.search(text)
        if not m:
            continue
        before = text[:m.start()].strip(" -*'\"“”‘’>")
        if not before and i > 0:
            out.append(items[i - 1])
        elif before:
            out.append(text)
    return out


def extract_claims(chapters: Sequence) -> list[Claim]:
    """Claims in reading order; a sentence repeated word for word is listed once (its first place). Questions are
    not claims; a statement the text marks [SOURCE NEEDED] always is."""
    seen: set[str] = set()
    claims: list[Claim] = []
    for chapter in chapters:
        prose = _prose(chapter.content)
        marked = set(marked_statements(prose))
        for sentence in sentences(prose):
            text = " ".join(sentence.split())
            if len(text.split()) < 4 or (is_question(text) and text not in marked):
                continue
            kinds = _kinds(text)
            if text in marked:
                kinds = tuple(dict.fromkeys((*kinds, MARKED)))
            if not kinds:
                continue
            key = claim_key(text)
            if key in seen:
                continue
            seen.add(key)
            claims.append(Claim(key, chapter.title, text[:600], kinds, bool(_CITED.search(text))))
            if len(claims) >= MAX_CLAIMS:
                return claims
    return claims


def manual_claim(chapter_title: str, passage: str, kinds: Sequence[str]) -> Claim:
    text = " ".join(passage.split())
    return Claim(claim_key(text), chapter_title, text[:600], tuple(kinds), bool(_CITED.search(text)), True)


def merge_manual(found: Sequence[Claim], chapters: Sequence,
                 manual: Sequence[tuple[str, str, Sequence[str]]]) -> list[Claim]:
    """Detected claims plus the owner's manual claims ``(chapter title, passage, kinds)`` whose exact passage is in
    this text. A manual claim that the screen also found keeps one entry, with the kinds of both. A manual claim
    whose passage is no longer in the text (reworded or removed) is left out, like a reworded detected claim."""
    out = list(found)
    index = {c.key: i for i, c in enumerate(out)}
    flat = {ch.title: " ".join(ch.content.split()) for ch in chapters}
    for chapter_title, passage, kinds in manual:
        text = " ".join(passage.split())
        where = chapter_title if text in flat.get(chapter_title, "") else next(
            (title for title, body in flat.items() if text in body), None)
        if where is None:
            continue
        claim = manual_claim(where, text, kinds)
        if claim.key in index:
            old = out[index[claim.key]]
            out[index[claim.key]] = Claim(old.key, old.chapter, old.text, tuple(dict.fromkeys(old.kinds + claim.kinds)),
                                          old.cited, True)
        else:
            index[claim.key] = len(out)
            out.append(claim)
    return out


# --- contradictions -------------------------------------------------------------------------------------------

_UNITS = {"%": "%", "percent": "%", "hour": "hour", "hours": "hour", "day": "day", "days": "day",
          "week": "week", "weeks": "week", "month": "month", "months": "month", "year": "year", "years": "year",
          "minute": "minute", "minutes": "minute", "mg": "mg", "mcg": "mcg", "ml": "ml", "g": "g", "kg": "kg",
          "cm": "cm", "mm": "mm", "inch": "inch", "inches": "inch", "feet": "foot", "foot": "foot",
          "degrees": "degree", "degree": "degree", "calories": "calorie", "liters": "liter", "litres": "liter",
          "times": "time"}
_FACT = re.compile(
    r"(?P<subject>\b[a-z][a-z' -]{2,60}?)\s+(?P<verb>is|are|was|were|needs?|takes?|lasts?|requires?|contains?|"
    r"has|have|grows?|weighs?|holds?)\s+(?:about |around |roughly |approximately |nearly |at least |up to |"
    r"only |over |under |less than |more than )?(?P<number>\d+(?:\.\d+)?)\s*(?P<unit>%|percent|hours?|days?|"
    r"weeks?|months?|years?|minutes?|mg|mcg|ml|g|kg|cm|mm|inch(?:es)?|feet|foot|degrees?|calories|liters|"
    r"litres|times)\b", re.I)
_STOP = {"the", "a", "an", "this", "that", "these", "those", "your", "our", "their", "its", "his", "her", "my",
         "each", "every", "most", "many", "some", "it", "they", "which", "who", "and", "of", "in", "for", "to"}


@dataclass(frozen=True)
class Contradiction:
    subject: str
    first: tuple[str, str]  # (chapter, sentence)
    second: tuple[str, str]
    values: tuple[str, str]

    def describe(self) -> str:
        return (f"'{self.subject}': {self.values[0]} in {self.first[0]} but {self.values[1]} in {self.second[0]} "
                f"('{self.first[1][:70]}' / '{self.second[1][:70]}')")


def _subject(raw: str) -> str:
    words = [w for w in re.findall(r"[a-z']+", raw.lower()) if w not in _STOP]
    return " ".join(words[-3:])


def contradictions(chapters: Sequence, limit: int = 20) -> list[Contradiction]:
    """The same subject, verb and unit given different figures in two sentences."""
    facts: dict[tuple[str, str, str], tuple[float, str, str, str]] = {}
    found: list[Contradiction] = []
    reported: set[tuple[str, str, str]] = set()
    for chapter in chapters:
        for sentence in sentences(_prose(chapter.content)):
            text = " ".join(sentence.split())
            for match in _FACT.finditer(text):
                subject = _subject(match.group("subject"))
                if len(subject.split()) < 2:
                    continue  # "it is 5 days" says nothing comparable
                verb = re.sub(r"s$", "", match.group("verb").lower())
                verb = {"i": "be", "are": "be", "wa": "be", "were": "be", "ha": "have"}.get(verb, verb)
                key = (subject, verb, _UNITS[match.group("unit").lower()])
                value = float(match.group("number"))
                shown = f"{match.group('number')} {match.group('unit')}"
                if key not in facts:
                    facts[key] = (value, shown, chapter.title, text)
                    continue
                first_value, first_shown, first_chapter, first_text = facts[key]
                if first_value != value and key not in reported:
                    reported.add(key)
                    found.append(Contradiction(subject, (first_chapter, first_text), (chapter.title, text),
                                               (first_shown, shown)))
                    if len(found) >= limit:
                        return found
    return found


# --- references -------------------------------------------------------------------------------------------

_REF_HEADING = re.compile(r"^#{1,6}\s*(?:references|bibliography|sources|works cited|further reading)\s*$", re.I)
_PAREN_CITE = re.compile(r"\(([^()]{2,200}?\b(?:1[5-9]|20)\d{2}[a-z]?)\)")
_NARRATIVE_CITE = re.compile(
    r"\b([A-Z][A-Za-z'\-]+)(?:\s+(?:and|&)\s+[A-Z][A-Za-z'\-]+|\s+et al\.)?\s+\(((?:1[5-9]|20)\d{2})[a-z]?\)")
_ONE_CITE = re.compile(r"([A-Z][A-Za-z'\-]+)(?:[^;()]*?)[, ]\s*((?:1[5-9]|20)\d{2})[a-z]?")
_ENTRY = re.compile(r"^\s*(?:[-*]\s+|\d+[.)]\s+)?([A-Z][A-Za-z'\-]+)\b.*?\(?((?:1[5-9]|20)\d{2})[a-z]?\)?")


def citations(chapters: Sequence) -> list[tuple[str, str, str]]:
    """(surname, year, chapter) for every author-year citation in the prose, e.g. (Smith, 2020), Lee (2019)."""
    out = []
    for chapter in chapters:
        text = _prose(chapter.content)
        for group in _PAREN_CITE.findall(text):
            for part in group.split(";"):
                if m := _ONE_CITE.search(part.strip()):
                    out.append((m.group(1).lower(), m.group(2), chapter.title))
        for surname, year in _NARRATIVE_CITE.findall(text):
            out.append((surname.lower(), year, chapter.title))
    return out


def reference_entries(chapters: Sequence) -> list[tuple[str, str, str]]:
    """(surname, year, entry text) for each entry under a References / Bibliography / Sources heading."""
    out = []
    for chapter in chapters:
        inside = False
        for line in chapter.content.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                inside = bool(_REF_HEADING.match(stripped))
                continue
            if inside and stripped and (m := _ENTRY.match(stripped)):
                out.append((m.group(1).lower(), m.group(2), stripped[:160]))
    return out


def _entry_names(surname: str, text: str) -> set[str]:
    """The names an entry can be cited by: its first word, an acronym in brackets ("(WHO)") and, for an
    organisation, its initials ("World Health Organization" -> "who")."""
    names = {surname}
    body = re.sub(r"^\s*(?:[-*]\s+|\d+[.)]\s+)", "", text)
    if m := re.search(r"\(([A-Z]{2,10})\)", body[:200]):
        names.add(m.group(1).lower())
    if m := re.match(r"((?:[A-Z][A-Za-z&'\-]*\s+){1,8}[A-Z][A-Za-z&'\-]*)\s*(?:\(|[.,])", body):
        words_ = [w for w in m.group(1).split() if w.lower() not in ("of", "for", "and", "the", "on", "in", "&")]
        if len(words_) >= 2 and not re.match(r"^[A-Z][a-z]+,", body):
            names.add("".join(w[0] for w in words_).lower())
    return names


def reference_problems(chapters: Sequence) -> list[str]:
    """Citations with no reference entry, and entries never cited. Empty when the book uses no author-year style.
    Institutional authors match by name, bracketed acronym or initials: (WHO, 2023) cites "World Health
    Organization (WHO). (2023)"."""
    cited = citations(chapters)
    entries = reference_entries(chapters)
    if not entries:
        return []  # no reference list: the citation check already reports author-year citations without one
    names = [(_entry_names(s, text), y, text) for s, y, text in entries]
    listed = {(n, y) for ns, y, _ in names for n in ns}
    problems = []
    seen = set()
    for surname, year, chapter in cited:
        if (surname, year) not in listed and (surname, year) not in seen:
            seen.add((surname, year))
            problems.append(f"{chapter}: ({surname.title()}, {year}) has no entry in the reference list")
    used = {(s, y) for s, y, _ in cited}
    for ns, year, text in names:
        if not any((n, year) in used for n in ns):
            problems.append(f"Reference never cited in the text: {text[:100]}")
    return problems
