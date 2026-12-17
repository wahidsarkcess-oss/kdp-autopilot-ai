"""Sort competitors by how close they are to the owner's planned book.

Offline and rule based: the owner describes the book (kind of book, subject, audience, extra
keywords), and each competitor's title and category are checked for those words and their common
synonyms. RapidFuzz catches small spelling differences ("colouring", "mandalas"). Nothing is guessed
from sales, ratings or anything the owner did not type or paste.

Classes:
- DIRECT: same kind of book on the same subject (and not plainly for another audience)
- RELATED: same kind of book, other subject, or same kind and subject for another audience
- INDIRECT: same subject, other kind of book
- UNRELATED: neither. Kept and shown, but not counted as competition.

Every result carries a short reason the owner can check, and the owner can always change it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from kdp_autopilot.domain.enums import Relevance

# Kinds of book, each with the words that show it. The owner's own words are used when the kind
# is not in this list.
PRODUCT_TYPES: dict[str, tuple[str, ...]] = {
    "coloring book": ("coloring book", "coloring", "color by number", "coloring page", "colour by number"),
    "activity book": ("activity book", "activity", "dot to dot", "connect the dot", "tracing", "cut and paste",
                      "sticker book", "scissor skill"),
    "puzzle book": ("puzzle", "word search", "wordsearch", "word find", "sudoku", "crossword", "maze",
                    "brain teaser", "cryptogram", "logic puzzle", "kakuro", "nonogram"),
    "journal": ("journal", "diary", "notebook", "logbook", "log book", "tracker", "composition book"),
    "planner": ("planner", "organizer", "organiser", "agenda", "calendar"),
    "workbook": ("workbook", "practice question", "practice test", "study guide", "exam prep", "test prep",
                 "question bank", "review book", "flashcard", "practice book", "comprehensive review",
                 "review guide", "q a"),
    "cookbook": ("cookbook", "recipe", "cook book"),
    "picture book": ("picture book", "storybook", "story book", "bedtime story", "board book"),
    "sketchbook": ("sketchbook", "sketch book", "drawing book", "how to draw", "drawing pad"),
}

# Common subjects and words that show them. A subject not listed here is matched on its own words.
SUBJECT_SYNONYMS: dict[str, tuple[str, ...]] = {
    "animal": ("animal", "wildlife", "zoo", "farm animal", "pet", "cat", "kitten", "dog", "puppy", "horse",
               "pony", "bird", "owl", "lion", "tiger", "elephant", "bear", "fox", "wolf", "rabbit", "bunny",
               "safari", "jungle", "woodland", "creature", "butterfly", "insect", "bug", "dinosaur", "shark",
               "whale", "dolphin", "turtle", "frog", "penguin", "panda", "llama", "sloth", "deer", "monkey"),
    "flower": ("flower", "floral", "botanical", "garden", "bloom", "rose", "succulent"),
    "mandala": ("mandala", "geometric", "pattern", "kaleidoscope", "zentangle"),
    "dinosaur": ("dinosaur", "dino", "t rex", "jurassic", "prehistoric"),
    "ocean": ("ocean", "sea", "underwater", "marine", "beach", "coral", "mermaid", "fish"),
    "christmas": ("christmas", "xmas", "santa", "holiday", "winter wonderland"),
    "halloween": ("halloween", "spooky", "pumpkin", "witch"),
    "space": ("space", "planet", "astronaut", "galaxy", "rocket", "solar system"),
    "vehicle": ("vehicle", "car", "truck", "train", "tractor", "construction", "airplane"),
    "fantasy": ("fantasy", "dragon", "unicorn", "fairy", "fairies", "mermaid", "magic"),
    "food": ("food", "dessert", "sweet", "cupcake", "cake", "candy", "snack"),
    "nursing": ("nursing", "nurse", "nclex", "rn", "lpn", "lvn", "nursing school"),
    "medical": ("medical", "medicine", "anatomy", "physiology", "pharmacology", "clinical"),
    "sport": ("sport", "football", "soccer", "basketball", "baseball", "hockey", "golf"),
    "bible": ("bible", "scripture", "christian", "faith", "prayer", "devotional"),
}

# Audiences. A book that names only another group than the owner's is moved down from Direct.
AUDIENCES: dict[str, tuple[str, ...]] = {
    "kids": ("kid", "children", "child", "toddler", "preschool", "preschooler", "boy", "girl", "baby",
             "kindergarten", "age 2", "age 3", "age 4", "age 5", "age 6", "age 8", "year old"),
    "teens": ("teen", "teenager", "tween", "young adult"),
    "adults": ("adult", "grown up", "grownup", "women", "men", "senior", "elderly", "retiree", "older adult"),
}

_STOP_WORDS = {
    "a", "an", "and", "the", "for", "of", "with", "to", "in", "on", "by", "my", "your", "book", "books",
    "edition", "volume", "vol", "kdp", "amazon", "best", "seller", "sellers", "new", "large", "print",
}
_SPELLING = {"colouring": "coloring", "colour": "color", "organiser": "organizer", "grey": "gray"}
_MAX_REASON = 300


@dataclass(frozen=True)
class NicheProfile:
    """What the owner plans to publish, in their own words."""

    product_type: str | None = None
    subject: str | None = None
    audience: str | None = None
    keywords: str | None = None
    niche_name: str | None = None  # the category a list was pasted into can be the niche name: not evidence

    @property
    def is_empty(self) -> bool:
        return not any(_clean(v) for v in (self.product_type, self.subject, self.keywords))


@dataclass(frozen=True)
class Classification:
    relevance: Relevance
    reason: str


def _clean(value: str | None) -> str:
    return (value or "").strip()


def _stem(word: str) -> str:
    word = _SPELLING.get(word, word)
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _words(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", text.lower().replace("'", ""))]


def _phrase_in(phrase: str, words: list[str], joined: str) -> bool:
    """True when a word or phrase appears in the text, allowing small spelling differences in long words."""
    target = _words(phrase)
    if not target:
        return False
    if len(target) == 1:
        word = target[0]
        if word in words:
            return True
        if len(word) >= 6:
            return any(len(w) >= 5 and fuzz.ratio(word, w) >= 90 for w in words)
        return False
    return f" {' '.join(target)} " in joined


def _group_for(text: str, groups: dict[str, tuple[str, ...]]) -> str | None:
    """The built-in group the owner's words name (for example 'colouring books' -> 'coloring book')."""
    words = _words(text)
    joined = f" {' '.join(words)} "
    best, best_key = None, (0, False)
    for name, phrases in groups.items():
        for phrase in (name,) + phrases:
            key = (len(phrase), phrase == name)  # "dinosaur" names the dinosaur group, not the animal group
            if key > best_key and _phrase_in(phrase, words, joined):
                best, best_key = name, key
    return best


_CONTAINER_WORDS = frozenset({"book", "books", "pattern", "patterns", "guide", "edition", "volume", "collection"})


def _significant(text: str) -> list[str]:
    return [w for w in _words(text) if w not in _STOP_WORDS and len(w) > 1]


def _terms_for_type(product_type: str) -> tuple[str, tuple[str, ...], bool]:
    """(display name, phrases, all_required). Unknown kinds need all of the owner's own words."""
    group = _group_for(product_type, PRODUCT_TYPES)
    if group:
        return group, (group,) + PRODUCT_TYPES[group], False
    words = _significant(product_type)
    # "book", "pattern" and the like say little on their own: "cross stitch pattern book" needs "cross stitch"
    core = tuple(w for w in words if w not in _CONTAINER_WORDS) or tuple(words)
    return product_type.strip().lower(), core, True


def _terms_for_subject(subject: str, keywords: str) -> tuple[str, tuple[str, ...]]:
    phrases: list[str] = []
    for part in re.split(r"[,;/]| and | or ", subject.lower()):
        part = part.strip()
        if not part:
            continue
        group = _group_for(part, SUBJECT_SYNONYMS)
        if group:
            phrases += [group, *SUBJECT_SYNONYMS[group]]
        phrases += _significant(part)
    for keyword in re.split(r"[,;\n]", keywords or ""):
        keyword = keyword.strip().lower()
        if keyword:
            phrases.append(keyword)
    display = subject.strip().lower() or (keywords or "").strip().lower()
    return display, tuple(dict.fromkeys(p for p in phrases if p))


def _find(phrases: tuple[str, ...], words: list[str], joined: str, *, all_required: bool = False) -> str | None:
    """The first phrase found (longest first), or None."""
    if all_required:
        return " ".join(phrases) if phrases and all(_phrase_in(p, words, joined) for p in phrases) else None
    for phrase in sorted(phrases, key=len, reverse=True):
        if _phrase_in(phrase, words, joined):
            return phrase
    return None


def _audience_conflict(owner_audience: str | None, words: list[str], joined: str) -> str | None:
    """The other audience a book is plainly written for, or None."""
    if not _clean(owner_audience):
        return None
    mine = _group_for(owner_audience, AUDIENCES)
    if mine is None:
        return None
    if _find(AUDIENCES[mine], words, joined):
        return None
    for name, phrases in AUDIENCES.items():
        if name != mine and _find(phrases, words, joined):
            return name
    return None


def _cut(text: str) -> str:
    return text if len(text) <= _MAX_REASON else text[: _MAX_REASON - 3].rstrip() + "..."


def classify(profile: NicheProfile, title: str, category: str | None = None) -> Classification | None:
    """Class and reason for one book. None when the niche has no description to compare with."""
    if profile.is_empty:
        return None
    title_words = _words(title or "")
    title_joined = f" {' '.join(title_words)} "
    use_category = _clean(category) and _clean(category).lower() != _clean(profile.niche_name).lower()
    cat_words = _words(category or "") if use_category else []
    cat_joined = f" {' '.join(cat_words)} "
    all_words = title_words + cat_words
    all_joined = f" {' '.join(all_words)} "

    def where(phrases, *, all_required=False):
        hit = _find(phrases, title_words, title_joined, all_required=all_required)
        if hit:
            return hit, "title"
        hit = _find(phrases, cat_words, cat_joined, all_required=all_required) if cat_words else None
        return (hit, "category") if hit else (None, None)

    type_name = subject_name = None
    type_hit = subject_hit = None
    type_where = subject_where = None
    if _clean(profile.product_type):
        type_name, type_phrases, all_required = _terms_for_type(profile.product_type)
        type_hit, type_where = where(type_phrases, all_required=all_required)
    if _clean(profile.subject) or _clean(profile.keywords):
        subject_name, subject_phrases = _terms_for_subject(_clean(profile.subject), _clean(profile.keywords))
        subject_hit, subject_where = where(subject_phrases)

    type_ok = type_hit is not None if type_name else None  # None: the owner gave no kind of book
    subject_ok = subject_hit is not None if subject_name else None

    def seen(hit, place):
        return f"'{hit}' in its {place}"

    if type_ok and subject_ok is not False:
        reason = f"Same kind of book ({seen(type_hit, type_where)})"
        if subject_ok:
            reason += f" and subject ({seen(subject_hit, subject_where)})"
        else:
            reason += "; no subject given to compare"
        other = _audience_conflict(profile.audience, all_words, all_joined)
        if other:
            return Classification(Relevance.RELATED, _cut(
                f"{reason}, but it is written for {other} and your book is for {profile.audience.strip()}"))
        return Classification(Relevance.DIRECT, _cut(reason))
    if subject_ok and type_ok is None:
        return Classification(Relevance.DIRECT, _cut(
            f"Same subject ({seen(subject_hit, subject_where)}); no kind of book given to compare"))
    if type_ok:
        return Classification(Relevance.RELATED, _cut(
            f"Same kind of book ({seen(type_hit, type_where)}), but no word for {subject_name} found"))
    if subject_ok:
        return Classification(Relevance.INDIRECT, _cut(
            f"Same subject ({seen(subject_hit, subject_where)}), but no word showing a {type_name}"))
    missing = " or ".join(x for x in (type_name, subject_name) if x)
    return Classification(Relevance.UNRELATED, _cut(f"No word for {missing} in its title or category"))


__all__ = ["AUDIENCES", "Classification", "NicheProfile", "PRODUCT_TYPES", "SUBJECT_SYNONYMS", "classify"]


def product_group(product_type: str | None) -> str | None:
    """The built-in kind of book the owner's words name, or None."""
    return _group_for(product_type, PRODUCT_TYPES) if _clean(product_type) else None


def mentions(text: str | None, phrases: tuple[str, ...]) -> bool:
    """True when any phrase appears in the text (same word rules as the classifier)."""
    words = _words(text or "")
    joined = f" {' '.join(words)} "
    return any(_phrase_in(p, words, joined) for p in phrases)
