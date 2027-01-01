"""What a statement is about, and what happens to a reader if it is wrong.

A wrong date embarrasses the author; a wrong dose, canning time or wire color can hurt somebody. So every statement gets a
subject and a risk, by words and patterns that anybody can read here. The rules can miss one or be too careful: the owner
sees the reason and may raise the risk. They never say that a statement is true or safe.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

HIGH, MEDIUM, LOW = "HIGH", "MEDIUM", "LOW"
RISK_LABELS = {HIGH: "High: somebody could be harmed", MEDIUM: "Medium", LOW: "Low"}
RISK_SHORT = {HIGH: "high risk", MEDIUM: "medium risk", LOW: "low risk"}
RISK_ORDER = {HIGH: 0, MEDIUM: 1, LOW: 2}

(MEDICINE, HEALTH, NUTRITION, FOOD_SAFETY, CHEMICALS, CHILD_SAFETY, FINANCE, LEGAL, TECHNICAL, SAFETY, GENERAL) = (
    "MEDICINE", "HEALTH", "NUTRITION", "FOOD_SAFETY", "CHEMICALS", "CHILD_SAFETY", "FINANCE", "LEGAL", "TECHNICAL", "SAFETY", "GENERAL")
SUBJECT_LABELS = {MEDICINE: "Medicine and treatment", HEALTH: "Health", NUTRITION: "Nutrition", FOOD_SAFETY: "Food safety and preserving",
                  CHEMICALS: "Chemicals", CHILD_SAFETY: "Child safety", FINANCE: "Money", LEGAL: "Law", TECHNICAL: "Electrical or mechanical safety",
                  SAFETY: "Safety", GENERAL: "General fact"}
# Who should read a book that rests on such statements before it is sold.
PROFESSIONAL = {MEDICINE: "a doctor, nurse or pharmacist", HEALTH: "a health professional", NUTRITION: "a dietitian", FOOD_SAFETY: "a food safety specialist",
                CHEMICALS: "somebody trained in handling these chemicals", CHILD_SAFETY: "somebody trained in child safety", FINANCE: "an accountant or financial adviser",
                LEGAL: "a lawyer", TECHNICAL: "a qualified electrician or technician", SAFETY: "somebody trained in this kind of work"}

_SUBJECTS: tuple[tuple[str, re.Pattern], ...] = tuple((name, re.compile(pattern, re.I)) for name, pattern in (
    (MEDICINE, r"\b(?:dos(?:e|es|age|ing)|\d+\s?(?:mg|mcg)|milligrams?|tablets?|prescri(?:be|bed|ption)\w*|medications?|medicines?|antibiotics?|vaccin\w+|insulin|paracetamol|"
               r"acetaminophen|ibuprofen|aspirin|antidepressants?|chemotherapy|overdose|side effects?|contraindicat\w+|cpr|chest compressions?|tourniquet|epipen|inhaler)\b|"
               r"\b(?:treats?|cures?|heals?|relieves?) (?:\w+ ){0,3}(?:disease|cancer|diabetes|depression|anxiety|infections?|asthma|pain|insomnia|arthritis|migraines?|eczema|colds?|flu|fever|burns?|wounds?|coughs?|headaches?|nausea|stress|acne)\b"),
    (FOOD_SAFETY, r"\b(?:botulism|botulin\w*|listeria|salmonella|e\. ?coli|food poisoning|canning|canned at home|pressure cann\w+|pasteuri[sz]\w+|(?:garlic|herbs?)[- ](?:in|infused) (?:\w+ )?oil|"
                  r"infused oil|herb(?:ed)? oil|raw (?:chicken|meat|eggs?|milk|pork)|refrigerat\w+|in the fridge|"
                  r"safe to eat|safe internal temperature|mou?ld(?:y|s)?\b.{0,40}\b(?:eat|food|jar)|(?:keeps?|lasts?|stored?) (?:\w+ ){0,3}(?:in|out of) the (?:fridge|refrigerator|freezer))\b"),
    (CHILD_SAFETY, r"\b(?:bab(?:y|ies)|infants?|toddlers?|newborns?|(?:young |small )?child(?:ren)?|kids?)\b(?=.{0,140}\b(?:chok\w+|sleep(?:s|ing)? on|car seat|drown\w*|bath|swallow\w*|poison\w*|safe|unsafe|"
                   r"honey|under (?:one|two|three|\d)|burns?|scald\w*|falls?|reach|supervis\w+|allerg\w+)\b)|\bchoking hazards?\b"),
    (CHEMICALS, r"\b(?:bleach|ammonia|caustic|lye|sodium hydroxide|acids?\b(?! (?:rain|soils?|mix|compost))|acetone|solvents?|pesticides?|herbicides?|insecticides?|fungicides?|toxic|poison(?:ous|s)?|fumes?|"
                r"carbon monoxide|flammable|corrosive|methanol|formaldehyde|asbestos)\b"),
    (TECHNICAL, r"\b(?:live wires?|mains|circuit breakers?|fuse box|volts?|voltage|amps?|amperes?|wiring|earth(?:ed|ing) wire|ground(?:ed|ing) wire|electrocut\w+|electric shock|gas (?:leak|line|pipe|boiler)|"
                r"ladders?|chainsaws?|table saws?|angle grinder|brakes?|jack stands?|load[- ]bearing|scaffold\w*|torque|blade guard)\b"),
    (NUTRITION, r"\b(?:calories?|kcal|protein|carbohydrates?|carbs|vitamins?|minerals?|supplements?|iron\b.{0,30}\bthan|antioxidants?|cholesterol|fib(?:er|re)|omega[- ]3|keto\w*|"
                r"fasting|weight loss|lose weight|diet(?:s|ary)?\b|sugar intake|sodium intake)\b"),
    (HEALTH, r"\b(?:health\b|health(?:y|ier)\b(?! (?:\w+ )?(?:plants?|lea(?:f|ves)|tips?|stems?|shoots?|roots?|cuttings?|growth|soil|seedlings?|branch(?:es)?|trees?|lawn|garden|basil|herbs?|ones?))|disease|symptoms?|infections?|blood (?:pressure|sugar)|heart (?:rate|disease|attack)|stroke\b(?=.{0,60}\b(?:risk|brain|symptom))|cancer|diabet\w+|asthma|pregnan\w+|"
             r"depression|anxiety|insomnia|immune|allerg\w+|injur(?:y|ies|ed)|bacteria|toxins?|virus(?:es)?|spores|lungs?|breathe? (?:it |them )?in|inhal\w+|legionella|therapy)\b"),
    (FINANCE, r"\b(?:tax(?:es|able)?|deductib\w+|interest rates?|mortgages?|pensions?|retirement (?:account|fund|savings)|invest(?:ing|ments?|ors?)|(?:buy|sell|own|hold|company) shares|shares (?:in|of) (?:a|the|your)|stock market|dividends?|crypto\w*|"
              r"credit scores?|loans?|insur(?:ed|ance)|annual return|compound interest|bankrupt\w+)\b"),
    (LEGAL, r"\b(?:legal(?:ly)?|illegal|laws?\b(?! of)|lawsuits?|courts?\b(?!yard)|copyright|licen[cs]es? (?:is|are|required)|permits? (?:is|are|required)|contracts?|liab(?:le|ility)|"
            r"statut\w+|regulations?|custody|landlords?|tenants?|visas?)\b"),
    (SAFETY, r"\b(?:unsafe|dangerous|hazard\w*|protective (?:gloves|glasses|gear)|dust mask|fire risk|catch(?:es)? fire|burns? (?:the |your )?skin|explod\w+)\b")))

# Something a reader would do or rely on.
_ACTS = re.compile(r"\b(?:should|must|never|always|don't|do not|can(?:not|'t)?|is safe|are safe|harmless|is (?:un)?safe|are (?:un)?safe|treats?|cures?|heals?|relieves?|prevents?|kills?|causes?|protects?|"
                   r"at least|no more than|up to|within|every|per day|a day|maximum|minimum|reduces?|lowers?|raises?|take|give|apply|keep|store|mix|wear|open|use|add|avoid|keeps?|lasts?|turn off|switch off|for (?:a|one|two|three|four|five|six|ten) (?:days?|weeks?|hours?|minutes?)|grows?)\b|\d", re.I)
_TREATS = re.compile(r"\b(?:treats?|cures?|heals?|relieves?|dos(?:e|es|age)|\d+\s?(?:mg|mcg|ml|drops|tablets)|take (?:\w+ ){0,4}(?:daily|a day|twice)|instead of (?:your )?(?:medication|medicine|doctor))\b", re.I)
# What a reader may, must or can't do by law, or with money, or a figure for it.
_RULE = re.compile(r"\b(?:must|illegal|legal(?:ly)?|required|allowed|entitled|forbidden|deduct\w*|exempt|owe[sd]?|guaranteed|liab(?:le|ility)|you can|you may|never)\b|\d", re.I)
_ALWAYS_HIGH = {MEDICINE, FOOD_SAFETY, CHILD_SAFETY, CHEMICALS, TECHNICAL}
_WHEN_ACTED = {HEALTH, SAFETY}

_SEASON = re.compile(r"\b(?:in|by|until|from|after|before|during|late|early|mid) (?:the )?(?:spring|summer|autumn|fall|winter|january|february|march|april|may|june|july|august|september|october|november|december)\b|"
                     r"\b(?:first|last) frost\b", re.I)
_GROWS = re.compile(r"\b(?:sow\w*|plant(?:s|ed|ing)?|harvest\w*|prun\w+|grow\w*|flower\w*|seed\w*|bloom\w*|water(?:s|ed|ing)?|frost|garden\w*|crops?|leaves|bulbs?|pots?)\b", re.I)


@dataclass(frozen=True)
class Risk:
    subject: str
    level: str
    why: str  # one plain sentence for the owner

    @property
    def subject_label(self) -> str:
        return SUBJECT_LABELS[self.subject]


def subject_of(text: str) -> tuple[str, str]:
    """(subject, the word that shows it)."""
    for name, pattern in _SUBJECTS:
        if m := pattern.search(text):
            return name, " ".join(m.group(0).split())[:40]
    return GENERAL, ""


def assess(text: str, category: str = "", around: str = "") -> Risk:
    """The subject and the risk of one statement. ``category`` is the kind of statement (``facts.KIND_LABELS``); ``around`` is
    the heading or sentence before it, for a statement that only says "it"."""
    text = " ".join(text.split())
    subject, word = subject_of(text)
    if subject == GENERAL and around and re.match(r"\W*(?:it|this|that|they|these)\b", text, re.I):
        subject, word = subject_of(around)
    acts = bool(_ACTS.search(text))
    if acts and subject in _ALWAYS_HIGH | _WHEN_ACTED or subject == NUTRITION and _TREATS.search(text) or subject in (FINANCE, LEGAL) and _RULE.search(text):
        return Risk(subject, HIGH, f"It is about {SUBJECT_LABELS[subject].lower()} ('{word}'), and a reader may act on it.")
    if subject != GENERAL:
        return Risk(subject, MEDIUM, f"It is about {SUBJECT_LABELS[subject].lower()} ('{word}').")
    if category == "HEALTH":
        return Risk(SAFETY, HIGH if acts else MEDIUM, "It speaks of something that can hurt a reader.")
    why = {"MEASURE": "It gives a figure that a reader can look up.", "HISTORY": "It gives a date or says who did something.", "CLAIM": "It compares, ranks or claims something about the world.",
           "PLAN": "The book was planned on it."}.get(category, "It says how something in the world is.")
    return Risk(GENERAL, MEDIUM if category in ("CLAIM", "PLAN") else LOW, why)


def treats(text: str) -> bool:
    """Whether a statement tells the reader how to treat an illness, or how much of something to take."""
    return subject_of(text)[0] in (MEDICINE, HEALTH, NUTRITION) and bool(_TREATS.search(text))


def depends_on_place(text: str) -> bool:
    """Gardening by the calendar: right in one climate and wrong in another."""
    return bool(_SEASON.search(text) and _GROWS.search(text))


_NOTICE = {
    "health": re.compile(r"\b(?:not (?:a substitute for|intended as|meant as|to replace) (?:\w+ ){0,4}(?:medical|professional)|(?:talk|speak) to (?:your|a) (?:doctor|gp|pharmacist|health)|(?:ask|see|call|consult) "
                         r"(?:your|a|the) (?:doctor|gp|physician|pharmacist|midwife|dentist|dietitian|health)|medical advice)\b", re.I),
    "money": re.compile(r"\b(?:not (?:\w+ ){0,3}(?:financial|legal|tax|investment) advice|(?:ask|see|consult|speak to|talk to) (?:a|an|your) (?:\w+ )?(?:lawyer|solicitor|attorney|accountant|adviser|advisor))\b", re.I),
    "work": re.compile(r"\*\*(?:Warning|Safety|Caution|Danger)|\b(?:switch off|turn off|wear|unplug|follow the (?:label|maker|manufacturer)|qualified (?:electrician|technician)|keep (?:it |them )?(?:away from|out of reach))\b", re.I)}
_GROUP = {MEDICINE: "health", HEALTH: "health", NUTRITION: "health", FINANCE: "money", LEGAL: "money", CHEMICALS: "work", TECHNICAL: "work", SAFETY: "work", FOOD_SAFETY: "work", CHILD_SAFETY: "work"}


def missing_notices(subjects: Iterable[str], text: str) -> list[str]:
    """The groups of high-risk subjects for which the book never tells its reader to be careful or whom to ask."""
    groups = dict.fromkeys(_GROUP[s] for s in subjects if s in _GROUP)
    return [g for g in groups if not _NOTICE[g].search(text)]
