"""A designed journal for any readers and any topic the owner types in.

The five ready-made journals (``plans.PRESETS``) come with their own words. Here the words are made for the readers
the owner names: written by Claude from ``prompt`` (copied and pasted, or through OpenRouter) and read by ``parse``,
or the app's own general words (``general``), which fit any topic. ``preset`` turns them into the same ``Preset`` the
ready-made journals use, so the pages, files, listing and approval work the same way.

What Claude writes is checked before it reaches a page: lengths, quotations, brand names, health promises, letters
the fonts don't have. A line that fails is left out and the owner is told; a missing part gets the app's general
words. The safety note on the welcome page is never written by Claude: ``note_for`` picks one of the app's own.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, fields, replace

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.factory import prompts
from kdp_autopilot.factory.parsing import ParseError, extract_json
from kdp_autopilot.makers.designed import plans
from kdp_autopilot.makers.designed.plans import ABOUT_DEFAULT, COMMON_LINES, PRESETS, REVIEW_DEFAULT, Plan, Preset
from kdp_autopilot.quality.reference_lists import ADULT_THEMES, BUILTIN_CHARACTERS, BUILTIN_TRADEMARKS

KEY = "own"  # stands where a ready-made journal's key stands
LABEL = "Any readers: type who and what it is about"
LOG, GUIDED, PLANNER = "log", "guided", "planner"
SHAPES = {
    LOG: "Log book: one page for each time, like a trip, a workout or a book",
    GUIDED: "Guided journal: new questions every week and a short page a day",
    PLANNER: "Planner: month, week and log pages, with room for goals",
}
SHAPE_NOUN = {LOG: "log book", GUIDED: "guided journal", PLANNER: "planner"}
APP, CLAUDE = "app", "claude"

PLANS = {
    LOG: Plan(months=3, weeks=4, front=("welcome", "about_me"), month_start=("month_overview",),
              week=("weekly_reflection",), daily="own_day", days=5, month_end=("own_table", "month_review", "photo_page"),
              back=("letter",), notes=6),
    GUIDED: Plan(months=3, weeks=4, front=("welcome", "about_me"),
                 month_start=("month_overview", "habit_tracker", "mood_tracker"),
                 week=("weekly_reflection", "weekly_checkin"), daily="daily_page", days=5,
                 month_end=("month_review", "photo_page"), back=("own_table", "letter"), notes=6),
    PLANNER: Plan(months=3, weeks=4, front=("welcome", "about_me"), month_start=("month_overview", "habit_tracker"),
                  week=("week_plan", "weekly_reflection"), daily="own_day", days=3, month_end=("month_review",),
                  back=("own_table", "letter"), notes=8),
}

# How long each printed piece may be, so it fits the smallest page with the widest lines (tested).
READERS, TOPIC, QUESTION, LINE, PARAGRAPH, PROMPT, NAME, SHORT = 60, 40, 95, 46, 230, 44, 26, 12
MIN_QUESTIONS, WANTED_QUESTIONS, MAX_QUESTIONS = 12, 36, 60
MIN_LINES, MAX_LINES = 4, 20
TITLE, SUBTITLE = 60, 120


@dataclass(frozen=True)
class Words:
    """Every word of a journal made for the owner's own readers. Saved with the journal."""

    readers: str
    topic: str
    shape: str = LOG
    source: str = APP  # who wrote them: "claude", or "app" for the general ones
    title: str = ""
    subtitle: str = ""
    welcome: tuple[str, ...] = ()
    about_title: str = ""
    about: tuple[str, ...] = ()
    review: tuple[str, ...] = ()
    questions: tuple[str, ...] = ()
    lines: tuple[str, ...] = ()
    day_title: str = ""  # the log page
    day_one: str = ""  # what one is called in the listing: "trip log"
    day_many: str = ""
    day_fields: tuple[str, ...] = ()  # beside the date
    day_choice: str = ""  # what the circles are for: "Weather"
    day_options: tuple[str, ...] = ()
    day_prompts: tuple[str, ...] = ()
    day_scale: tuple[str, ...] = ()  # what is rated, the low word, the high word
    table_title: str = ""
    table_columns: tuple[str, ...] = ()
    hook: str = ""  # the first sentence of the description
    what: str = ""  # the next one or two
    back: str = ""  # the first sentence on the back cover
    keywords: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    note: str = ""  # the app's safety note, picked when the words were saved

    def to_dict(self) -> dict:
        return {k: list(v) if isinstance(v, tuple) else v for k, v in asdict(self).items()}

    def printed(self) -> list[str]:
        """Everything a reader can see inside the book (the title is checked on its own)."""
        return [t for t in (*self.welcome, self.about_title, *self.about, *self.review, *self.questions, *self.lines,
                            self.day_title, *self.day_fields, self.day_choice, *self.day_options, *self.day_prompts,
                            *self.day_scale, self.table_title, *self.table_columns, self.back) if t]


def from_dict(data: dict) -> Words:
    known = {f.name: f for f in fields(Words)}
    return Words(**{k: tuple(v) if isinstance(v, list) else v for k, v in data.items() if k in known})


# ------------------------------------------------------------------------------------------ the app's safety notes

_KIDS = r"kids?|child|children|boys?|girls?|toddlers?|preschool\w*|kindergarten\w*|tweens?"
_NOTES: tuple[tuple[str, str], ...] = (
    (r"anxi\w+|depress\w+|grie[fv]\w*|bereave\w*|widow\w*|trauma\w*|ptsd|panic|addict\w*|sober\w*|sobriety|recovery|"
     r"mental health|bipolar|ocd|loss of|burnout|divorc\w+",
     "This journal is a place to write, not treatment. If things feel too heavy, please talk to someone you trust, your "
     "doctor or a local helpline."),
    (r"pregnan\w*|postpartum|newborn\w*|breastfeed\w*|fertility|ivf|trying to conceive",
     "This journal is a place to write, not medical advice. If you are worried about yourself or your baby, call your "
     "midwife, nurse or doctor."),
    (r"health|medical|medicines?|medications?|pills?|symptoms?|disease|illness|chronic|cancer|chemo\w*|diabet\w*|"
     r"blood (?:pressure|sugar)|insulin|heart (?:disease|failure|attack|health)|asthma|allerg\w+|pain|migraines?|headaches?|epilep\w+|seizures?|arthritis|"
     r"adhd|autis\w+|menopaus\w*|menstrua\w*|sleep|insomnia|diet\w*|weight|calori\w+|keto|fasting|nutrition|macros|surgery|"
     r"rehab\w*|therapy",
     "This journal is for your own notes. It does not give medical advice. Talk to your doctor before you change a "
     "treatment, a medicine or the way you eat, and call for help when something feels wrong."),
    (r"nurs\w+|doctors?|midwi\w+|paramedics?|therapists?|counsell?ors?|social workers?|teachers?|tutors?|carers?|"
     r"caregivers?|childminders?|coach(?:es)?",
     "Keep it private and safe: never write a name or a detail that could show who a patient, client or student is."),
    (r"fitness|gym|workouts?|exercis\w*|running|runners?|marathon\w*|cycl\w+|yoga|pilates|weightlift\w*|lifting|strength|"
     r"crossfit|boxing|martial arts|swim\w*|div(?:ing|ers?)|climb\w*|hik\w+",
     "Go at your own pace. This journal is for your notes and gives no training or medical advice: ask a doctor first if "
     "you are unsure what is safe for you."),
    (r"budget\w*|money|debts?|financ\w*|invest\w*|trad(?:ing|ers?)(?! cards?)|stock market|crypto\w*|forex|savings?|expens\w+|tax(?:es)?",
     "This journal is for your own notes. It gives no financial advice. Keep account numbers and passwords out of it."),
    (_KIDS, "This journal is yours. If something you write about worries you, tell a grown-up you trust."),
)
# A journal on one of these needs someone trained to write it; the app does not make one.
_NOT_HERE = re.compile(r"\b(?:suicid\w*|self[- ]?harm\w*|anorexi\w*|bulimi\w*|eating disorders?|binge[- ]eating|purging|"
                       r"thinspo\w*)\b", re.I)


def is_for_children(*texts: str | None) -> bool:
    """The readers are children. "Mothers of kids" and "teachers" are grown-ups."""
    text = " ".join(t for t in texts if t).lower()
    grown = re.search(r"\b(?:mothers?|moms?|mums?|dads?|fathers?|parents?|grandparents?|grand(?:ma|pa)s?|teachers?|carers?|"
                      r"nurses?|adults?|women|men|families)\b", text)
    return bool(re.search(rf"\b(?:{_KIDS})\b", text)) and not grown


def note_for(readers: str, topic: str, *more: str) -> str:
    """The safety note for these readers, or "". Written by the app, never by Claude."""
    text = " ".join((readers, topic, *more))
    for pattern, note in _NOTES:
        if pattern == _KIDS:
            if is_for_children(readers):
                return note
        elif re.search(rf"\b(?:{pattern})\b", text, re.I):
            return note
    return ""


# ------------------------------------------------------------------------------------------ the app's general words

def _first(text: str, up: bool = True) -> str:
    """The first letter big, or small unless the word is a name in capitals ("BBQ", "I")."""
    if not text:
        return text
    if up:
        return text[0].upper() + text[1:]
    word = text.split()[0]
    return text if word.isupper() or any(c.isupper() for c in word[1:]) else text[0].lower() + text[1:]


def headline(text: str) -> str:
    """A typed topic as it stands in a title: "bass fishing" -> "Bass Fishing"."""
    small = {"a", "an", "and", "the", "of", "for", "in", "on", "to", "with", "or", "at", "by"}
    return " ".join(w if any(c.isupper() for c in w) or (i and w in small) else w[:1].upper() + w[1:]
                    for i, w in enumerate(text.split()))


GENERAL_QUESTIONS = (
    "What went well this week, and what made the difference?", "What did I try for the first time?",
    "Which moment do I want to remember?", "What was harder than I expected?",
    "What did I do better than last time?", "What would I do differently?",
    "Who helped me, or who did I enjoy this with?", "What surprised me?",
    "What do I want to find out more about?", "When did time go fast?",
    "What slowed me down, and can I change it?", "What small habit is starting to work?",
    "What am I getting better at?", "What did I nearly skip and was glad I did?",
    "What made it fun this week?", "What do I need before next time?",
    "Which mistake taught me something?", "What would I tell someone who is just starting?",
    "What did I put off, and what is the first small step?", "What do I want to do more often?",
    "When did I feel proud of myself?", "What can I leave out or make simpler?",
    "What did I learn from someone else?", "What am I looking forward to next?")
GENERAL_LINES = ("one page at a time", "small steps still count", "begin again as often as you need",
                 "write it down while it is fresh", "look how far you have come", "good things take practice",
                 "done is better than perfect", "notice one good thing", "every page counts", "keep going, gently")
_DAY = {
    LOG: ("What I did", "What went well", "What was hard", "Something to remember", "What I want to try next time"),
    PLANNER: ("What I want to get done", "What got done", "What got in the way", "Something to remember",
              "The first thing for next time"),
}


def general(readers: str, topic: str, shape: str = LOG) -> Words:
    """Words that fit any readers and topic, written for the app. Checked and cut like everything else."""
    readers, topic, shape = _typed(readers, topic, shape)
    head, who = headline(topic), _first(readers, up=False)
    noun = SHAPE_NOUN[shape]
    title = f"{head} {'Log Book' if shape == LOG else 'Planner' if shape == PLANNER else 'Journal'}"
    calm = PRESETS["self_care"]
    page = {LOG: "Each time gets one page: what you did, what went well and what you want to try next.",
            GUIDED: "Every week has new questions, and every day has one short page.",
            PLANNER: "Every month starts with an overview, every week has a plan, and the log pages keep what you did."}
    words = Words(
        readers, topic, shape, APP, title[:1].upper() + title[1:], f"An undated {noun} for {who}",
        welcome=(f"This {noun} is for {who}, and it is about one thing: {_first(topic, up=False)}.",
                 page[shape] + " Fill a page or write half a line, both are fine.",
                 "There are no dates, so you can begin today and skip as many days as you need to."),
        about_title="Where I am starting from",
        about=("Why I started", "What I enjoy most about it", "What I want to get better at",
               "What I want to be able to say on the last page"),
        review=REVIEW_DEFAULT,
        questions=calm.questions if shape == GUIDED else GENERAL_QUESTIONS,
        lines=COMMON_LINES if shape == GUIDED else GENERAL_LINES,
        day_title=head if len(head) <= NAME else "My log", day_one="log page", day_many="log pages",
        day_fields=("Where", "With"), day_prompts=_DAY[PLANNER if shape == PLANNER else LOG],
        day_scale=("All in all", "poor", "great"),
        table_title="My records", table_columns=("Date", "What", "Where", "Notes"),
        hook=f"An undated {noun} for {who}.",
        what=page[shape] + " There are no dates, so any day is a good day to start.",
        back=f"A {noun} for {who}. " + page[shape],
        keywords=_keywords(readers, topic, shape), categories=("Self-Help > Journal Writing",))
    return replace(words, note=note_for(readers, topic))


def _keywords(readers: str, topic: str, shape: str) -> tuple[str, ...]:
    t, r = topic.lower(), readers.lower()
    wanted = {LOG: (f"{t} log book", f"{t} journal"), GUIDED: (f"{t} journal", f"guided {t} journal"),
              PLANNER: (f"{t} planner", f"undated {t} planner")}[shape]
    wanted += (f"{t} notebook", f"{t} gift", f"journal for {r}", f"gift for {r}", f"{t} notebook to write in",
               f"undated journal for {r}")
    return tuple(k for k in dict.fromkeys(wanted) if len(k) <= 50)[:7]


# ------------------------------------------------------------------------------------------ checks

HEALTH_PROMISES = re.compile(r"\b(cures?|heals? (?:your|the|pain|anxiety|trauma|depression)|"
                             r"treats? (?:pain|anxiety|depression|symptoms|disease|illness)|treatment for|"
                             r"reduces? (?:pain|anxiety|stress|symptoms)|clinically|medically (?:proven|approved)|"
                             r"doctor[- ]approved|lose \w+ (?:pounds|kilos|kg|lbs)|burn fat|guarantee[ds]?|"
                             r"(?:goal|target|ideal) weight|calorie (?:goal|target|limit))\b", re.I)
_DOSE = re.compile(r"\b\d+(?:\.\d+)?\s?(?:mg|mcg|ml|calories|kcal|units? of)\b", re.I)
_QUOTED = re.compile("[\"\u201c\u201d\u00ab\u00bb]")
_SAID_BY = re.compile(r"(?:^|\s)[-\u2013\u2014~]\s?[A-Z][\w.]+(?:\s[A-Z][\w.]+){0,3}\s*$")  # "... - Jane Doe"
_VERSE = re.compile(r"\b(?:[1-3]\s)?[A-Z][a-z]+\s\d{1,3}:\d{1,3}\b")
_CONTACT = re.compile(r"https?://|www\.|\S+@\S+\.\w+|\b\w+\.(?:com|org|net)\b", re.I)
_YEAR = re.compile(r"\b20\d\d\b")


def trouble(text: str, brands: tuple[str, ...] = (), *, children: bool = False) -> str | None:
    """Why a piece of text can't be printed, in a few words for the owner, or None."""
    if _QUOTED.search(text):
        return "it looks like a quotation"
    if m := _VERSE.search(text):
        return f"it names a verse ({m.group(0)}), and most modern translations are protected"
    if m := HEALTH_PROMISES.search(text):
        return f"it says '{m.group(0)}', and a journal can't promise or ask for that"
    if m := _DOSE.search(text):
        return f"it gives a dose or a target ('{m.group(0)}')"
    if _NOT_HERE.search(text):
        return "it is about something a trained person should write about"
    if _CONTACT.search(text):
        return "it has a web or mail address"
    if m := _YEAR.search(text):
        return f"it names a year ({m.group(0)}), and the pages have no dates"
    for brand in brands:
        if re.search(rf"(?<!\w){re.escape(brand)}(?!\w)", text):
            return f"it uses the name '{brand}', which may be a trademark"
    if children:
        for word in ADULT_THEMES:
            if re.search(rf"\b{re.escape(word)}\b", text, re.I):
                return f"it says '{word}' in a book for children"
    return None


def unprintable(words: Words) -> list[str]:
    """Letters the book's fonts don't have (another alphabet, an emoji)."""
    from kdp_autopilot.makers.designed.sheet import font_file
    from kdp_autopilot.quality.page_check import missing_characters

    script = " ".join(words.lines)
    rest = " ".join(t for t in (words.title, words.subtitle, words.readers, words.topic, *words.printed()) if t)
    return list(dict.fromkeys([*missing_characters(rest, font_file("regular")),
                               *missing_characters(script, font_file("script"))]))


def problems(words: Words, brands: tuple[str, ...] = ()) -> list[str]:
    """What is wrong with the words as they stand (for the file checks and after the owner's own changes)."""
    children = is_for_children(words.readers)
    out = [f"\u201c{text}\u201d: {why}" for text in words.printed()
           if (why := trouble(text, brands, children=children))]
    if missing := unprintable(words):
        out.append("The book's fonts don't have these letters: " + " ".join(missing[:8]))
    return out


# The parts of the words that share a page: what the owner sees them called, and their fields.
_PARTS = {
    "welcome": ("The welcome text", ("welcome",)),
    "about_me": ("The about me page", ("about_title", "about")),
    "month_review": ("The month review", ("review",)),
    "own_day": ("The log page", ("day_title", "day_fields", "day_choice", "day_options", "day_prompts", "day_scale")),
    "own_table": ("The table", ("table_title", "table_columns")),
    "weekly_reflection": ("The weekly questions", ("questions",)),
}


def crowded(words: Words) -> list[str]:
    """The pages whose words don't fit at every book size and line spacing (keys of ``_PARTS``). Measured by laying
    the pages out, because letters differ in width."""
    from kdp_autopilot.makers.designed import pages, sheet
    from kdp_autopilot.makers.designed.themes import get_theme
    from kdp_autopilot.makers.journal_book import SPACING_IN
    from kdp_autopilot.makers.kinds import JOURNAL, get_kind

    ready = preset(words)
    texts = {**ready.texts, "note": ready.note}
    colors, out = sheet.colors_of(get_theme(None), False), []
    for style in _PARTS:
        weeks = range(1, plans.weeks_before_repeat(ready) + 1) if style == "weekly_reflection" else (1,)
        for trim in get_kind(JOURNAL).trims:
            w, h = (float(v) for v in trim.split("x"))
            w, h = (w - 1.125) * 72, (h - 1) * 72
            for spacing in SPACING_IN.values():
                for week in weeks:
                    at = sheet.Moment(1, week, 1, plans.week_questions(ready, week), ready.lines[0], texts)
                    page = pages.draw(style, w, h, colors, spacing * 72, at)
                    x0, y0, x1, y1 = sheet.bounds(page.ops)
                    if page.problems or x0 < -0.5 or y0 < -0.5 or x1 > w + 0.5 or y1 > h + 0.5:
                        out.append(style)
    return list(dict.fromkeys(out))


# ------------------------------------------------------------------------------------------ cleaning

def _tidy(value: object) -> str:
    text = " ".join(str(value if value is not None else "").split())
    text = re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s+", "", text)
    text = re.sub(r"\s*[\u2014\u2013]\s*|\s+-\s+", ", ", text)
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u2026", "...")
    return text.replace("**", "").strip(" ,")


def _typed(readers: str, topic: str, shape: str) -> tuple[str, str, str]:
    """What the owner typed, checked. Raises ParseError with a plain reason."""
    readers, topic = _tidy(readers).rstrip("."), _tidy(topic).rstrip(".")
    if not readers:
        raise ParseError("Type who will write in the journal, for example: weekend anglers.")
    if not topic:
        raise ParseError("Type what the journal is about, for example: bass fishing.")
    for what, text, limit in (("who it is for", readers, READERS), ("what it is about", topic, TOPIC)):
        if len(text) > limit:
            raise ParseError(f"Keep {what} under {limit} characters. The title and subtitle can say more.")
    if _NOT_HERE.search(f"{readers} {topic}"):
        raise ParseError("The app doesn't make a journal on this topic. It needs someone trained in that care to write it, "
                         "because the wrong question can hurt a reader.")
    for brand in dict.fromkeys(b.lower() for b in (*BUILTIN_TRADEMARKS, *BUILTIN_CHARACTERS)):
        if re.search(rf"(?<!\w){re.escape(brand)}(?!\w)", f"{readers} {topic}".lower()):
            raise ParseError(f"'{headline(brand)}' may be a trademark, so a book can't be made around that name. Name the "
                             "activity instead, for example block-building games.")
    if shape not in SHAPES:
        raise ParseError("Pick what kind of journal it is.")
    return readers, topic, shape


@dataclass(frozen=True)
class Result:
    words: Words
    left_out: tuple[str, ...]  # what the app didn't use, for the owner


class _Reader:
    """Takes pieces out of an answer, keeps the ones that can be printed, and remembers the rest."""

    def __init__(self, data: dict, base: Words, brands: tuple[str, ...]):
        self.data, self.base, self.brands = data, base, brands
        self.children = is_for_children(base.readers)
        self.left_out: list[str] = []

    def _fine(self, value: object, text: str, limit: int, what: str) -> bool:
        why = (f"it is longer than {limit} characters" if len(text) > limit else
               "it looks like a quotation" if _SAID_BY.search(str(value)) else
               trouble(text, self.brands, children=self.children))
        if why:
            self.left_out.append(f"{what} \u201c{text[:70]}{'...' if len(text) > 70 else ''}\u201d: {why}")
        return not why

    def raw(self, *path: str) -> object:
        value: object = self.data
        for key in path:
            value = value.get(key) if isinstance(value, dict) else None
        return value

    def one(self, field: str, limit: int, what: str, *path: str) -> str:
        value = self.raw(*(path or (field,)))
        text = _tidy(value) if isinstance(value, (str, int, float)) else ""
        return text if text and self._fine(value, text, limit, what) else getattr(self.base, field)

    def some(self, field: str, limit: int, what: str, *path: str, low: int, high: int, question: bool = False,
             optional: bool = False) -> tuple[str, ...]:
        """A list, or the app's own when fewer than ``low`` are left. ``optional``: none at all is fine too."""
        value = self.raw(*(path or (field,)))
        items = value.splitlines() if isinstance(value, str) else value if isinstance(value, (list, tuple)) else []
        kept: dict[str, str] = {}
        for item in items:
            text = _tidy(item) if isinstance(item, (str, int, float)) else ""
            if question and text and text[-1] not in "?.!":
                text += "?"
            if text and self._fine(item, text, limit, what):
                kept.setdefault(text.lower(), text)
        out = tuple(kept.values())[:high]
        if len(out) >= low:
            return out
        return () if optional else getattr(self.base, field)


def _category(text: str) -> bool:
    return " > " in text and 8 <= len(text) <= 120 and not re.search(r"best|kindle", text, re.I)


def parse(answer: str, readers: str, topic: str, shape: str = LOG, *, brands: tuple[str, ...] = ()) -> Result:
    """Claude's answer as the words of a journal. Raises ParseError when it can't be used at all."""
    readers, topic, shape = _typed(readers, topic, shape)
    data = extract_json(answer)
    if not isinstance(data, dict):
        raise ParseError("The answer's JSON must be an object.")
    base = general(readers, topic, shape)
    r = _Reader(data, base, brands)
    questions = r.some("questions", QUESTION, "Question", low=MIN_QUESTIONS, high=MAX_QUESTIONS, question=True)
    if questions is base.questions:
        raise ParseError(f"The answer has fewer than {MIN_QUESTIONS} questions that can be used. Copy the prompt again, ask "
                         "Claude in a new chat, and paste the whole answer.")
    choice = r.one("day_choice", NAME, "Choice", "log_page", "choice")
    options = r.some("day_options", SHORT, "Choice", "log_page", "options", low=2, high=4, optional=True)
    one, many = (r.one(f, NAME, "Page name", "log_page", key) for f, key in (("day_one", "one"), ("day_many", "many")))
    scale = r.some("day_scale", NAME, "Rating", "log_page", "rating", low=3, high=3)
    if len(scale[1]) > SHORT or len(scale[2]) > SHORT:
        scale = base.day_scale
    categories = tuple(c for c in r.some("categories", 120, "Category", low=1, high=3) if _category(c))
    words = Words(
        readers, topic, shape, CLAUDE,
        title=r.one("title", TITLE, "Title"), subtitle=r.one("subtitle", SUBTITLE, "Subtitle"),
        welcome=r.some("welcome", PARAGRAPH, "Welcome text", low=2, high=3),
        about_title=r.one("about_title", 34, "Heading"),
        about=r.some("about", 60, "About question", low=4, high=4),
        review=r.some("review", 50, "Month question", low=4, high=4),
        questions=questions, lines=r.some("lines", LINE, "Short line", low=MIN_LINES, high=MAX_LINES),
        day_title=r.one("day_title", NAME, "Log page title", "log_page", "title"),
        day_one=one.lower() if one != many else base.day_one, day_many=many.lower() if one != many else base.day_many,
        day_fields=r.some("day_fields", 18, "Log page box", "log_page", "boxes", low=1, high=2),
        day_choice=choice if options else "", day_options=options if choice else (),
        day_prompts=r.some("day_prompts", PROMPT, "Log page prompt", "log_page", "prompts", low=5, high=5),
        day_scale=scale,
        table_title=r.one("table_title", NAME, "Table title", "table", "title"),
        table_columns=r.some("table_columns", 14, "Table column", "table", "columns", low=3, high=5),
        hook=r.one("hook", 160, "Description"), what=r.one("what", 400, "Description"),
        back=r.one("back", 220, "Back cover text"),
        keywords=r.some("keywords", 50, "Keyword", low=3, high=7),
        categories=categories or base.categories)
    words = replace(words, lines=tuple(_first(t, up=False).rstrip(".") for t in words.lines),
                    keywords=tuple(k.lower() for k in words.keywords))
    if missing := unprintable(words):
        raise ParseError("The book's fonts don't have these letters: " + " ".join(missing[:8])
                         + ". This works for languages in the Latin alphabet, such as English, French or Spanish.")
    words = replace(words, note=note_for(readers, topic, words.title, words.subtitle))
    for style in crowded(words):  # rare: every piece is short enough, but its letters are wide
        name, parts = _PARTS[style]
        r.left_out.append(f"{name}: too long for the smallest book size, so the app's own words are there")
        words = replace(words, **{part: getattr(base, part) for part in parts})
    return Result(words, tuple(r.left_out))


def edited(words: Words, values: dict, *, brands: tuple[str, ...] = ()) -> Words:
    """The words with the owner's own changes. Unlike Claude's answer nothing is dropped: a problem is said."""
    limits = {"welcome": (PARAGRAPH, 1, 3), "about_title": (34, 1, 1), "about": (60, 2, 4), "review": (50, 2, 4),
              "questions": (QUESTION, 3, MAX_QUESTIONS), "lines": (LINE, 1, MAX_LINES), "day_title": (NAME, 1, 1),
              "day_fields": (18, 1, 2), "day_choice": (NAME, 0, 1), "day_options": (SHORT, 0, 4),
              "day_prompts": (PROMPT, 5, 5), "table_title": (NAME, 1, 1), "table_columns": (14, 3, 5)}
    new = {}
    for name, value in values.items():
        limit, low, high = limits[name]
        single = isinstance(getattr(words, name), str)
        items = [value] if single else str(value).splitlines()
        items = [t for t in (_tidy(i) for i in items) if t]
        what = FIELD_LABELS[name]
        if not low <= len(items) <= high:
            count = f"{low}" if low == high else f"{low} to {high}"
            raise ParseError(f"{what}: write {count} line{'s' if high > 1 else ''}, not {len(items)}.")
        if long := [t for t in items if len(t) > limit]:
            raise ParseError(f"{what}: keep each line under {limit} characters. Too long: {long[0]}")
        new[name] = (items[0] if items else "") if single else tuple(items)
    out = replace(words, **new)
    if bool(out.day_choice) != bool(out.day_options):
        raise ParseError(f"{FIELD_LABELS['day_choice']} and {FIELD_LABELS['day_options'].lower()} go together: fill in both "
                         "or leave both empty.")
    if found := problems(out, brands):
        raise ParseError("Please change this first. " + "; ".join(found[:3]) + ".")
    out = replace(out, note=note_for(out.readers, out.topic, out.title, out.subtitle))
    if tight := crowded(out):
        raise ParseError("; ".join(_PARTS[style][0] for style in tight) + ": too long to fit the smallest book size. Use fewer "
                         "or shorter words.")
    return out


FIELD_LABELS = {
    "questions": "Weekly questions", "lines": "Handwritten lines at the foot of the pages", "welcome": "Welcome page",
    "about_title": "Heading of the about me page", "about": "Questions on the about me page",
    "review": "Questions on the month review", "day_title": "Title of the log page",
    "day_fields": "Boxes beside the date", "day_choice": "Name of the circles to tick (optional)",
    "day_options": "The circles", "day_prompts": "Prompts on the log page", "table_title": "Title of the table",
    "table_columns": "Columns of the table"}


# ------------------------------------------------------------------------------------------ the prompt

def prompt(readers: str, topic: str, shape: str = LOG, *, title_idea: str = "", avoid_titles: tuple[str, ...] = ()
           ) -> GenerationRequest:
    """What the owner copies into Claude."""
    readers, topic, shape = _typed(readers, topic, shape)
    avoid = ("\nBooks to stay clearly different from (do not reuse or lightly change their titles):\n"
             + "\n".join(f"- {t}" for t in avoid_titles[:30]) + "\n") if avoid_titles else ""
    idea = f"\nThe author's title idea (improve it if you can): {_tidy(title_idea)}\n" if title_idea.strip() else ""
    tone = ("The readers are children: use short, kind sentences a child can read alone.\n" if is_for_children(readers) else "")
    when = "every day" if shape == GUIDED else "each time"
    text = f"""Write the words for a printed, undated {SHAPE_NOUN[shape]} that people fill in by hand.

Who writes in it: {readers}
What it is about: {topic}
What kind of book: {SHAPES[shape]}
{idea}{avoid}
Think first about what these readers really do, where they are when they write, and what they will want to look up
later. Every question and prompt should be one that only fits these readers. Leave out anything that would fit any
journal. Write in plain English, in the first person ("What did I..."), warm but not sweet.
{tone}
Rules:
- Your own words only. No quotations, sayings, song lyrics or verses, and no names of real people.
- No brand names, no team or series names, no names of apps or shops.
- Ask, never advise: no instructions, facts, doses, targets, scores to reach or promises about results.
- Health, weight, food, money or grief: ask what the reader noticed, never what they should do.
- No dates or years. No dashes in the sentences. Do not start every question with the same word.
- Keep to the lengths. A longer piece can't be printed and is left out.

Reply with one JSON object only, in this shape:
{{"title": "an original title, at most {TITLE} characters",
 "subtitle": "what it is and who it is for, at most {SUBTITLE} characters",
 "welcome": ["3 short paragraphs for the first page, at most {PARAGRAPH} characters each"],
 "about_title": "heading of a page about the reader, at most 34 characters",
 "about": ["4 things to write on that page, at most 60 characters each"],
 "questions": ["{WANTED_QUESTIONS} different questions for the weekly pages, at most {QUESTION} characters each"],
 "review": ["4 short headings to look back on a month, at most 50 characters each"],
 "lines": ["12 short, encouraging lines for the foot of a page, small letters, at most {LINE} characters each"],
 "log_page": {{
   "title": "heading of the page they fill in {when}, at most {NAME} characters",
   "one": "what one such page is called, for example trip log", "many": "the same for several, for example trip logs",
   "boxes": ["2 short things to note beside the date, at most 18 characters each"],
   "choice": "something to tick, for example Weather", "options": ["3 or 4 words to tick, at most {SHORT} characters each"],
   "prompts": ["exactly 5 prompts with room to write, at most {PROMPT} characters each"],
   "rating": ["what they rate, at most {NAME} characters", "word for low", "word for high"]}},
 "table": {{"title": "a record they add one line to at a time, at most {NAME} characters",
   "columns": ["3 to 5 column names, at most 14 characters each"]}},
 "hook": "one sentence that says who the book is for, at most 160 characters",
 "what": "two sentences on what they can do with it, no promises, at most 400 characters",
 "back": "one or two sentences for the back cover, at most 220 characters",
 "keywords": ["7 phrases these buyers would type to find it, at most 50 characters each"],
 "categories": ["2 Amazon book categories, written like Sports & Outdoors > Hunting & Fishing"]}}"""
    return GenerationRequest("JOURNAL_WORDS", prompts.SYSTEM_RULES, text, max_output_tokens=6000)


# ------------------------------------------------------------------------------------------ the journal

_LOOKS = (
    ("harbor", r"fish\w*|angl\w+|sail\w*|boat\w*|surf\w*|div(?:ing|ers?)|swim\w*|kayak\w*|travel\w*|flying|pilots?|"
               r"business (?:owners?|travel\w*)|sales|trad(?:ing|ers?)|invest\w*|money|budget\w*|prayer|bible|faith|sermons?"),
    ("ridge", r"hik\w+|camp\w*|hunt\w*|climb\w*|mountain\w*|trail\w*|forest\w*|bird\w*|golf\w*|farm\w*|horses?|dogs?|pupp(?:y|ies)|"
              r"woodwork\w*|outdoors?|survival|rv|cycl\w+|soldiers?|veterans?"),
    ("graphite", r"gym|fitness|workouts?|lift\w*|strength|box(?:ing|ers?)|martial|motor\w*|cars?|trucks?|truckers?|"
                 r"mechanics?|gam(?:es|ing|ers?)|music\w*|guitar\w*|cod(?:e|ing|ers?)|chess|whisk\w+|coffee|bbq|"
                 r"men|dads?|fathers?|running|runners?"),
    ("meadow", r"cook\w*|recipes?|bak(?:ing|ers?)|teachers?|school|kids|children|reading|readers|books?|autumn"),
    ("wildrose", r"wedding\w*|brides?|craft\w*|handmade|mothers?|moms?|mums?|love|couples?|knit\w*|sew\w*|quilt\w*"),
    ("lavender", r"sleep|dreams?|meditat\w*|spiritual\w*|poet\w*|women|teen girls"),
    ("bluebell", r"nurs\w+|health\w*|care\w*"),
)


def look_for(readers: str, topic: str) -> str:
    """A look to start with; the owner can pick any other."""
    for text in (topic, readers):
        for look, pattern in _LOOKS:
            if re.search(rf"\b(?:{pattern})\b", text, re.I):
                return look
    return "eucalyptus"


def preset(words: Words) -> Preset:
    """The journal these words make, in the form of a ready-made one."""
    who, plan = _first(words.readers), PLANS[words.shape]
    if words.shape == GUIDED and words.source == CLAUDE:  # its daily page has prompts for these readers too
        plan = replace(plan, daily="own_day")
    return Preset(
        KEY, f"{who}: {_first(words.topic, up=False)}", who, "", look_for(words.readers, words.topic), words.title,
        words.subtitle, plan, words.questions, words.lines,
        {"welcome_title": "Welcome", "welcome": words.welcome, "about_title": words.about_title,
         "about": words.about or ABOUT_DEFAULT, "review": words.review or REVIEW_DEFAULT, "day": words, "own": True},
        words.keywords, words.categories,
        " ".join((words.readers, words.topic, words.title, words.subtitle, words.day_one, words.day_many,
                  *words.printed())),
        (), words.note)
