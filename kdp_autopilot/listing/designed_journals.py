"""KDP listing words for designed journals: the first description, keywords, categories and the checks that differ.

``listing/coloring.py`` runs the same draft and checks for every book the app makes itself. Pure functions of the
book's facts; nothing here contacts Amazon or KDP, and nothing here is based on sales figures.
"""

from __future__ import annotations

import html
import re

from kdp_autopilot.domain.enums import PaperType
from kdp_autopilot.makers.designed.plans import PAGES, get_preset
from kdp_autopilot.makers.designed.themes import THEMES

COLOR_PAPERS = (PaperType.STANDARD_COLOR_WHITE, PaperType.PREMIUM_COLOR_WHITE)
AI_NOTE = ("KDP asks whether the text, images or translations were made with AI tools. The questions, short texts and "
           "handwritten lines in a designed journal were written with an AI assistant (Claude), when this app was made or "
           "in the answer you pasted, and KDP calls text made by an AI tool AI-generated even after you edit it. The "
           "drawings, pages and cover "
           "are drawn by the app's own drawing code (shapes, colors and random numbers), not by an AI picture tool. "
           "You choose the answers; read KDP's own explanation on its website before you answer there.")
AI_START = ("The AI answers start at 'AI-generated' for the text, because the journal's questions were written with an "
            "AI assistant, and 'none' for the images, because the app draws them with its own "
            "code. Read the note next to the question and change them if you see it differently.")
HOOKS = {
    "new_nurse": ("A reflection journal for student nurses and nurses in their first year.",
                  "Each shift gets one page: what you saw, what you practiced and what you want to look up. Once a week "
                  "there are new questions to help you look back, and a skills log shows how far you have come."),
    "new_mother": ("A gentle journal for the first months with a new baby, made for the mother.",
                   "A short log keeps the baby's day in one place. The rest is for you: a few new questions every week, "
                   "a simple check-in, and room for the moments you want to remember. There is nothing about weight "
                   "in it."),
    "caregiver": ("A daily log and journal for people who care for someone at home.",
                  "Keep medicines, visits and what to tell the doctor in one place, one page a day. Every page also "
                  "has a small space for the person doing the caring."),
    "health_log": ("A calm daily log for people living with a long-term condition.",
                   "One page a day to note sleep, energy, discomfort and mood in your own words, with appointment pages "
                   "to take along. No targets and no advice, just your own notes."),
    "self_care": ("An undated journal for calmer weeks.",
                  "Plan the week, answer a few new questions, check in with yourself and write one short page a day. "
                  "Each month starts with an overview, a habit tracker and a branch of leaves to color."),
}
# One of each page in the plural, for a count: "60 shift reflections".
COUNTED = {
    "shift_log": ("shift reflection", "shift reflections"), "baby_day": ("daily baby log", "daily baby logs"),
    "care_day": ("care day log", "care day logs"), "health_day": ("daily log", "daily logs"),
    "daily_page": ("daily entry", "daily entries"),
    "weekly_reflection": ("weekly reflection with new questions", "weekly reflections with new questions"),
    "weekly_checkin": ("weekly check-in for sleep, energy and mood",
                       "weekly check-ins for sleep, energy and mood"),
    "week_plan": ("undated week plan", "undated week plans"),
    "month_overview": ("undated month overview", "undated month overviews"),
    "habit_tracker": ("habit tracker", "habit trackers"),
    "mood_tracker": ("mood branch with a leaf to color each day", "mood branches with a leaf to color each day"),
    "month_review": ("month review", "month reviews"), "skills_log": ("skills log", "skills logs"),
    "visit_notes": ("set of appointment notes", "sets of appointment notes"),
    "photo_page": ("place for a photo or drawing", "places for a photo or drawing"),
}


def _preset(facts):
    """The ready-made journal it started from, or the words made for the owner's own readers."""
    return facts.own or get_preset(facts.preset)


def _plain(facts) -> bool:
    return facts.look in THEMES and THEMES[facts.look].plain


def _pages(styles) -> list[str]:
    return [s for s in styles if s in PAGES]


def description(facts) -> str:
    own = facts.own.texts["day"] if facts.own else None
    hook, what = (own.hook, own.what) if own else HOOKS[facts.preset]
    counts = facts.counts
    items = [f"{counts['own_day']} {own.day_one if counts['own_day'] == 1 else own.day_many}"] \
        if own and counts.get("own_day") else []
    items += [f"{counts[s]} {words[0 if counts[s] == 1 else 1]}" for s, words in COUNTED.items() if counts.get(s)]
    if own and (tables := counts.get("own_table")):
        items.append(f"{own.table_title}: {'a record page' if tables == 1 else f'{tables} record pages'} to fill line by line")
    once = [PAGES[s][1] for s in ("placement", "milestones", "contacts", "self_care", "letter", "measurements")
            if counts.get(s)]
    if once:
        items.append((once[0] if len(once) == 1 else ", ".join(once[:-1]) + " and " + once[-1]).capitalize())
    color = facts.paper in COLOR_PAPERS
    if _plain(facts):
        items.append("Painted map lines and ridges in full color" if color else
                     "Fine map lines and ridges in black and white")
    else:
        items.append("Painted flowers and leaves in full color" if color else
                     "Fine ink drawings of flowers and leaves in black and white")
    paper = "cream" if facts.paper == PaperType.BW_CREAM else "white"
    items.append(f"{facts.trim_key.replace('x', ' x ')} inch, {paper} paper, undated: start on any day")
    lis = "".join(f"<li>{html.escape(i)}</li>" for i in items)
    return (f"<p>{html.escape(hook)}</p><p>{html.escape(what)}</p><p><b>Inside:</b></p><ul>{lis}</ul>"
            f"<p>{html.escape(f'Designed by {facts.author}. It makes a thoughtful gift.')}</p>")


def keywords(facts) -> list[str]:
    return list(_preset(facts).keywords)


def categories(facts) -> list[str]:
    return list(_preset(facts).categories)


def vocabulary(facts) -> str:
    preset = _preset(facts)
    words = ["journal", "guided journal", "notebook", "diary", "planner", "log", "log book", "prompts", "questions",
             "writing", "write", "notes", "pages", "paperback", "gift", "daily", "weekly", "monthly", "undated",
             "women", "men", "adults", "self care", "reflection", "mindfulness", "wellbeing", "illustrated",
             *(("map", "minimalist") if _plain(facts) else ("floral", "flowers", "botanical", "leaves")), facts.level, facts.level_label, preset.vocabulary, preset.buyers,
             preset.label, THEMES[facts.look].about if facts.look in THEMES else ""]
    words += [PAGES[s][0] + " " + PAGES[s][1] for s in _pages(facts.counts)]
    if facts.paper in COLOR_PAPERS:
        words += ["full color", "color", "colour", "watercolor"]
    return " ".join(words)


HEALTH_PROMISES = re.compile(r"\b(cures?|heals?|treats?|treatment for|relieves?|reduces? (?:pain|anxiety|stress|symptoms)|"
                             r"clinically|medically (?:proven|approved)|doctor[- ]approved|diagnos\w+|"
                             r"lose weight|weight[- ]loss|burn fat|guaranteed)\b", re.I)
COLOR_WORDS = re.compile(r"\b(full[- ]colou?r|colou?r (?:interior|pages|printing)|colou?red pages|in colou?r)\b", re.I)
MENTIONS = (
    (r"shift reflections?", ("shift_log",), "shift reflection pages"),
    (r"skills? logs?", ("skills_log",), "a skills log"),
    (r"baby(?:'s)? (?:day|log)|feeding log", ("baby_day",), "a baby log"),
    (r"habit trackers?", ("habit_tracker",), "habit trackers"),
    (r"mood (?:trackers?|branch(?:es)?)", ("mood_tracker", "weekly_checkin"), "mood trackers"),
    (r"appointment (?:notes|pages)", ("visit_notes",), "appointment notes"),
    (r"month(?:ly)? (?:overviews?|calendars?)", ("month_overview",), "month overviews"),
    (r"dot grid|dotted", ("notes_dots",), "dot grid pages"),
    (r"letters? to (?:myself|yourself|my future self)", ("letter",), "a letter to myself"),
)


def claims(text: str, facts, page_claim) -> tuple[list[str], list[str]]:
    """(what is wrong, what to look at) in a description, compared with the book."""
    fails: list[str] = []
    warns: list[str] = []
    for number, words in re.findall(r"\b(\d{1,4})\s+((?:[a-z-]+\s+){0,3}?)(?:pages?|sheets?)\b", text, re.I):
        if words and int(number) in facts.counts.values():  # "13 appointment pages": one kind of page, not them all
            continue
        page_claim(int(number), facts, "pages to write in", fails, warns)
    if facts.paper not in COLOR_PAPERS and (m := COLOR_WORDS.search(text)):
        fails.append(f"Says '{m.group(0)}', but this book is printed in black and white")
    named = f"{facts.own.buyers} {facts.own.label}".lower() if facts.own else ""  # "weight loss" as the topic is no promise
    if m := next((m for m in HEALTH_PROMISES.finditer(text) if m.group(0).lower() not in named), None):
        fails.append(f"Says '{m.group(0)}': a journal is for writing things down, so it must not promise a health "
                     "result")
    for pattern, styles, what in MENTIONS:
        if re.search(rf"\b(?:{pattern})\b", text, re.I) and not any(facts.counts.get(s) for s in styles):
            warns.append(f"Mentions {what}, but this book has none")
    if re.search(r"\b20\d\d\b", text):
        warns.append("Mentions a year, but the pages have no printed dates")
    return fails, warns
