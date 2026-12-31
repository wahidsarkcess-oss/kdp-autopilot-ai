"""The parts of a plan beyond the table of contents, kept beside the book as its "craft" record.

They come in the same single answer as the plan (one copy and paste): where the book stands against the others, what
is assumed and what must be checked, its people, places and terms, and for every chapter what it adds, how it opens
and what it shows. Everything here is optional for the app: a plan without some of it is accepted with a note, so an
answer is never lost over a missing extra.
"""

from __future__ import annotations

import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, MINOR, Finding, Result, Status

MAX_ITEMS = 60


def _text(value: object, limit: int = 600) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _texts(value: object, limit: int = 600) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if isinstance(value, dict):
        value = [f"{a}: {b}" for a, b in value.items()]
    if not isinstance(value, list):
        return []
    return [t for v in value[:MAX_ITEMS] if (t := _text(v, limit))]


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Person(_Model):
    name: str
    role: str = ""
    looks: str = ""  # marks that never change (pictures and prose both use them)
    wants: str = ""
    voice: str = ""
    age: str = ""

    @field_validator("*", mode="before")
    @classmethod
    def _short(cls, value: object) -> str:
        return _text(value, 400)


class Term(_Model):
    term: str
    meaning: str = ""

    @field_validator("*", mode="before")
    @classmethod
    def _short(cls, value: object) -> str:
        return _text(value, 400)


class Thread(_Model):
    """A question, clue or promise of a story, and the chapters where it opens and pays off."""

    what: str
    opens: int | None = None
    closes: int | None = None

    @field_validator("what", mode="before")
    @classmethod
    def _short(cls, value: object) -> str:
        return _text(value, 400)

    @field_validator("opens", "closes", mode="before")
    @classmethod
    def _number(cls, value: object) -> int | None:
        found = re.search(r"\d+", str(value)) if value is not None else None
        return int(found.group(0)) if found else None


class ChapterPlan(_Model):
    objectives: list[str] = Field(default_factory=list)
    new_value: str = ""  # what only this chapter gives
    opening: str = ""  # how it starts
    picture: str = ""  # what its picture shows
    visual: str = ""  # a figure, table or worked example that would help

    @field_validator("objectives", mode="before")
    @classmethod
    def _list(cls, value: object) -> list[str]:
        return _texts(value, 300)

    @field_validator("new_value", "opening", "picture", "visual", mode="before")
    @classmethod
    def _short(cls, value: object) -> str:
        return _text(value, 700)


class Fact(_Model):
    """A fact the book will rest on. The owner ticks it when they have checked it."""

    text: str
    checked: bool = False
    note: str = ""


class Craft(_Model):
    kind: str
    style: str = ""
    pictures: bool = False  # a picture for each page or chapter
    promise: str = ""
    positioning: str = ""
    competitors: str = ""  # what the reader can already buy, in words (never copied)
    assumptions: list[str] = Field(default_factory=list)
    facts: list[Fact] = Field(default_factory=list)
    terms: list[Term] = Field(default_factory=list)
    characters: list[Person] = Field(default_factory=list)
    setting: str = ""
    pov: str = ""  # "first person, past tense, Mara"
    threads: list[Thread] = Field(default_factory=list)
    entry_parts: list[str] = Field(default_factory=list)
    chapters: dict[str, ChapterPlan] = Field(default_factory=dict)  # chapter id -> its plan
    approved_outline: str = ""  # the fingerprint of the outline the owner approved
    approved_at: str = ""

    @property
    def spec(self) -> k.WrittenKind:
        return k.KINDS.get(self.kind) or k.KINDS["nonfiction"]

    def chapter(self, chapter_id: int | str | None) -> ChapterPlan:
        return self.chapters.get(str(chapter_id)) or ChapterPlan()

    def dump(self) -> str:
        return json.dumps(self.model_dump(exclude_defaults=True) | {"kind": self.kind}, ensure_ascii=False)


def load(text: str | None) -> Craft | None:
    if not text:
        return None
    try:
        craft = Craft.model_validate_json(text)
    except ValidationError:
        return None
    return craft if craft.kind in k.KINDS else None


# --- asking for it, and reading it -----------------------------------------------------------------------------

def extras_example(kind: k.WrittenKind | None) -> dict:
    """The extra keys of the plan's JSON, with what belongs in each (only what this kind uses)."""
    parts = kind.plan_parts if kind else (k.FACTS, k.TERMS, k.CHARACTERS, k.SETTING, k.THREADS)
    out: dict = {
        "promise": "one sentence: what is different for the reader after this book",
        "positioning": "what readers can already buy on this subject, in general terms, and the gap this book fills",
        "assumptions": ["something you assumed about the reader or the market that the author should confirm"],
    }
    if k.FACTS in parts:
        out["facts_to_check"] = ["a fact, figure or rule the book will rest on and the author must look up"]
    if k.TERMS in parts:
        out["terms"] = [{"term": "a word used in one fixed sense", "meaning": "in plain words"}]
    if k.CHARACTERS in parts:
        out["characters"] = [{"name": "", "role": "", "age": "", "looks": "two or three marks that never change",
                              "wants": "what they want, fear and get wrong", "voice": "how they talk"}]
    if k.SETTING in parts:
        out["setting"] = "place, time and the rules of this world"
        out["point_of_view"] = "whose eyes, first or third person, past or present tense"
    if k.THREADS in parts:
        out["threads"] = [{"what": "a question, clue or promise", "opens": 1, "closes": 5}]
    if kind is not None and kind.key == "reference":
        out["entry_parts"] = ["the fixed labels of every entry, in order"]
    return out


def chapter_example(kind: k.WrittenKind | None) -> dict:
    parts = kind.plan_parts if kind else ()
    out = {"new_value": "what only this chapter gives", "opening": "how it starts, different from the others"}
    if k.OBJECTIVES in parts:
        out["objectives"] = ["the reader can ... (a verb that can be tested)"]
    if k.PICTURES in parts:
        out["picture"] = "what the picture shows: who, where, doing what, mood"
    if k.FIGURES in parts:
        out["visual"] = "a figure or table that would explain something better than words, or empty"
    return out


def read_extras(kind: k.WrittenKind, data: dict, chapters: list[tuple[int, dict]], *, style: str = "",
                pictures: bool = False) -> Craft:
    """The craft record from a plan's JSON. ``chapters`` pairs each stored chapter id with its item in the JSON."""
    def items(name: str, model: type[_Model], first: str) -> list:
        value = data.get(name)
        if isinstance(value, dict):
            value = [{first: a, "meaning": b} if not isinstance(b, dict) else {first: a} | b for a, b in value.items()]
        out = []
        for item in value[:MAX_ITEMS] if isinstance(value, list) else []:
            if isinstance(item, str):
                item = {first: item}
            try:
                made = model.model_validate(item)
            except ValidationError:
                continue
            if getattr(made, first):
                out.append(made)
        return out

    per_chapter = {}
    for cid, item in chapters:
        try:
            made = ChapterPlan.model_validate(item)
        except ValidationError:
            continue
        if made != ChapterPlan():
            per_chapter[str(cid)] = made
    return Craft(
        kind=kind.key, style=_text(style, 200), pictures=pictures, promise=_text(data.get("promise")),
        positioning=_text(data.get("positioning"), 1500), assumptions=_texts(data.get("assumptions")),
        facts=[Fact(text=t) for t in _texts(data.get("facts_to_check"))], terms=items("terms", Term, "term"),
        characters=items("characters", Person, "name"), setting=_text(data.get("setting"), 1200),
        pov=_text(data.get("point_of_view") or data.get("pov"), 300), threads=items("threads", Thread, "what"),
        entry_parts=_texts(data.get("entry_parts"), 60)[:12], chapters=per_chapter)


# --- is the outline any good? ------------------------------------------------------------------------------------

_VAGUE = re.compile(r"\b(?:introduction to|overview of|understanding|basics of|conclusion|final thoughts|wrapping up|"
                    r"the importance of|benefits of|everything you need)\b", re.I)
_UNTESTABLE = re.compile(r"\b(?:understand|know|learn about|appreciate|be aware|be familiar|gain insight)\b", re.I)
_STOP = frozenset("the a an and or of for to in on with your you how what why when is are be it its this that from by "
                  "as at into about chapter book reader".split())
AI_NAMES = frozenset("elara elowen lyra kael thorne seraphina isolde orion aria eldoria zara jax finn luna sage willow "
                     "ravenwood blackwood whispering".split())


def _keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in _STOP}


def outline_checks(craft: Craft, chapters: list[tuple[int, str, str, list[str]]]) -> list[Result]:
    """Checks on the plan itself, before a word is written. ``chapters`` = (id, title, summary, points)."""
    kind = craft.spec
    out: list[Result] = []

    def add(key: str, label: str, severity: str, findings: list[Finding], ok: str, category: str = k.STRUCTURE) -> None:
        status = Status.PASS if not findings else Status.FAIL if severity != MINOR else Status.WARN
        out.append(Result(key, label, category, severity, status, 100.0 if not findings else 40.0,
                          ok if not findings else findings[0].message, tuple(findings)))

    alike = []
    sets = [(t, _keywords(f"{t} {s} {' '.join(p)}")) for _, t, s, p in chapters]
    for i, (title, words) in enumerate(sets):
        for other, more in sets[:i]:
            if len(words) >= 6 and len(more) >= 6 and len(words & more) / min(len(words), len(more)) > 0.62:
                alike.append(Finding(f"'{title}' and '{other}' cover nearly the same ground.", title,
                                     fix="Merge them, or give each its own question to answer."))
    add("plan_overlap", "Every chapter adds something", MAJOR, alike if not kind.fiction else [],
        "No two chapters cover the same ground.")
    thin = [Finding(f"'{t}' has only {len(p)} point(s) to cover.", t, fix="Name at least three specific points.")
            for _, t, _, p in chapters if len(p) < 3] if not kind.fiction and kind.key != "journal" else []
    add("plan_depth", "Chapters are planned in enough detail", MINOR, thin, "Every chapter has specific points.")
    vague = [Finding(f"The title '{t}' says little about what the reader gets.", t,
                     fix="Name the result or the question instead.")
             for _, t, _, _ in chapters if _VAGUE.search(t)] if not kind.fiction else []
    add("plan_titles", "Chapter titles say something", MINOR, vague, "The titles are specific.")
    if k.CHARACTERS in kind.plan_parts:
        add("plan_people", "The people are known before writing", MAJOR,
            [] if craft.characters else [Finding("The plan names no characters.", fix="Plan the book again, or add "
                                                 "them in the note to Claude.")], f"{len(craft.characters)} planned.")
        names = [n for p in craft.characters if (n := re.sub(r"^(?:the|a|an|mr|mrs|ms|dr)\.?\s+", "", p.name.strip(), flags=re.I).split()[:1])]
        names = [n[0] for n in names if n[0][:1].isupper()]  # "the bat twins" is not a name
        same = sorted({n for n in names if sum(o[:1].lower() == n[:1].lower() for o in names) > 1})
        stock = [n for n in names if n.lower() in AI_NAMES]
        found = []
        if len(same) >= 2:
            found.append(Finding(f"Names that start alike are easy to mix up: {', '.join(same)}."))
        if stock:
            found.append(Finding(f"Names that very many AI stories use: {', '.join(stock)}."))
        add("plan_names", "Names are easy to tell apart", MINOR, found, "The names are distinct.")
    if k.THREADS in kind.plan_parts and kind.key == "novel":
        last = len(chapters)
        loose = [Finding(f"'{t.what}' is opened in chapter {t.opens or '?'} but no chapter is planned to close it.")
                 for t in craft.threads if not t.closes or t.closes > last]
        if not craft.threads:
            loose = [Finding("The plan lists no clues or promises to pay off.")]
        add("plan_threads", "Every promise of the story pays off", MAJOR, loose, "Every thread has an ending.")
    if k.OBJECTIVES in kind.plan_parts:
        missing = [Finding(f"'{t}' has no objectives.", t) for cid, t, _, _ in chapters
                   if not craft.chapter(cid).objectives and not t.lower().startswith("answer")]
        weak = [Finding(f"'{o}' can't be tested.", t, fix="Use a verb such as explain, calculate, compare or list.")
                for cid, t, _, _ in chapters for o in craft.chapter(cid).objectives if _UNTESTABLE.search(o)]
        add("plan_objectives", "Objectives can be tested", MAJOR, missing + weak, "Every unit has clear objectives.")
    if kind.key in ("textbook", "activity") and chapters and not re.search(r"answer", chapters[-1][1], re.I):
        add("plan_answers", "The book ends with its answers", CRITICAL if kind.key == "activity" else MAJOR,
            [Finding("The last part of the plan is not an answer section.", chapters[-1][1],
                     fix="Plan again and ask for a last chapter called 'Answers'.")], "")
    if k.PICTURES in kind.plan_parts and kind.key == "childrens":
        none = [Finding(f"No picture is described for '{t}'.", t) for cid, t, _, _ in chapters
                if not craft.chapter(cid).picture]
        add("plan_pictures", "Every page has its picture described", MAJOR, none, "Every page has one.", k.VISUAL)
    return out
