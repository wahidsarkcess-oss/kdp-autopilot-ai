"""The guided pages of a designed journal: check-ins, reflections, trackers, logs and letters.

Every function draws one page on a ``Sheet``. ``PLANTS`` says which arrangement of flowers goes behind it.
"""

from __future__ import annotations

import math

from kdp_autopilot.makers.designed.plans import ABOUT_DEFAULT, CARE_DEFAULT, REVIEW_DEFAULT
from kdp_autopilot.makers.designed.sheet import (
    Circle,
    Colors,
    Moment,
    Outline,
    Panel,
    Rule,
    Sheet,
    Words,
    heart_outline,
    leaf_outline,
    text_width,
)

DAY_LETTERS = ("M", "T", "W", "T", "F", "S", "S")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

# Page type -> the plants behind it (themes.arrange), and points kept free at the foot.
PLANTS: dict[str, tuple[str, float]] = {
    "welcome": ("letter", 58), "about_me": ("opposite", 40), "placement": ("quiet", 30), "skills_log": ("quiet", 28),
    "contacts": ("quiet", 28), "milestones": ("vine", 30), "month_overview": ("corner", 36),
    "habit_tracker": ("quiet", 30), "mood_tracker": ("quiet", 28), "week_plan": ("quiet", 28),
    "weekly_checkin": ("corner", 36), "weekly_reflection": ("opposite", 46), "daily_page": ("vine", 30),
    "shift_log": ("vine", 30), "baby_day": ("vine", 30), "care_day": ("vine", 30), "health_day": ("vine", 30),
    "visit_notes": ("quiet", 28), "month_review": ("meadow", 56), "photo_page": ("letter", 58),
    "self_care": ("opposite", 42), "letter": ("letter", 62), "measurements": ("quiet", 28),
    "own_day": ("vine", 30), "own_table": ("quiet", 28),
    "notes_lined": ("corner", 34), "notes_dots": ("corner", 34),
}


def welcome(s: Sheet) -> None:
    t, k = s.at.texts, s.k
    y = s.header(t.get("welcome_title", "Welcome"), y=s.h * 0.14)
    paragraphs = t.get("welcome", ())
    width = min(s.w * 0.86, 330 * k)
    x = (s.w - width) / 2
    y += 14 * k
    size = 11.4 if s.h / k > 540 else 10.2
    for text in paragraphs:
        y = s.block(x, y, text, size, width, "regular", align="left", leading=1.55) + 7 * k
    note = t.get("note")
    if note:
        lines = len(_wrap(s, note, 8.8, width - 24 * k, "italic"))
        height = (lines * 8.8 * 1.45 + 17) * k
        top = min(y + 8 * k, s.bottom - height)
        s.ops.append(Panel(x, top, width, height, s.c.soft, None, 0, 7))
        s.block(x + 12 * k, top + 17 * k, note, 8.8, width - 24 * k, "italic", leading=1.45)
        if y > top + 7 * k:
            s.problems.append("Welcome text")


def _wrap(s: Sheet, text: str, size: float, width: float, style: str) -> list[str]:
    from kdp_autopilot.makers.designed.sheet import wrap

    return wrap(text, size * s.k, width, style)


def _questions(s: Sheet, top: float, bottom: float, questions, *, panels: tuple[int, ...] = (), gap: float = 10,
               weights: tuple[float, ...] | None = None) -> None:
    weights = weights or tuple(1.0 for _ in questions)
    for k, ((y, h), text) in enumerate(zip(s.share(top, bottom, weights, gap * s.k), questions)):
        s.ask(0, y, s.w, h, text, panel=k in panels)


def about_me(s: Sheet) -> None:
    top = s.header(s.at.texts.get("about_title", "A little about me"))
    top = s.fields(top - 2 * s.k, ("Name", 3), ("Started on", 2))
    _questions(s, top + 6 * s.k, s.bottom, s.at.texts.get("about", ABOUT_DEFAULT), panels=(1, 3))
    s.footer()


def placement(s: Sheet) -> None:
    k = s.k
    y = s.header("Placement notes", "Where I am working")
    y = s.fields(y, ("Ward or place", 3), ("From", 1.2), ("To", 1.2))
    y = s.fields(y, ("Who I report to", 2), ("Phone", 1.4))
    y = s.fields(y, ("Usual shift times", 2), ("Break times", 1.4)) + 4 * k
    parts = s.share(y, s.bottom, (1.25, 1.35, 1.1), 11 * k)
    half = (s.w - 12 * k) / 2
    top, h = parts[0]
    start = s.label(0, top, "To find on day one", half)
    s.boxes(0, start + 1, half, top + h, ("Emergency equipment and alarm", "Where to chart", "Gloves and hand gel",
                                          "Staff room"))
    start = s.label(half + 12 * k, top, "Words and short forms to learn", half)
    s.lines(half + 12 * k, start + 1, half, top + h)
    s.ask(0, parts[1][0], s.w, parts[1][1], "What I want to learn here", panel=True)
    s.ask(0, parts[2][0], s.w, parts[2][1], "Questions for my first day")
    s.footer()


def skills_log(s: Sheet) -> None:
    k = s.k
    y = s.header("Skills log", "Write the date in each box")
    bottom = s.bottom
    s.table(y, bottom, (("Skill", 3.3), ("Watched", 1.15), ("With help", 1.15), ("On my own", 1.25),
                        ("Notes", 1.7)), row_h=max(s.spacing * 1.15, 24 * k))
    s.footer()


def contacts(s: Sheet) -> None:
    y = s.header("People and numbers", "Who to call")
    s.table(y, s.bottom, (("Name", 2.4), ("Who they are", 2), ("Phone", 1.9), ("When to call", 2)),
            row_h=max(s.spacing * 1.2, 25 * s.k))
    s.footer()


FIRSTS = ("First smile", "First laugh", "First bath", "First walk outside", "First visit to family",
          "First full night", "Held their head up", "Found their hands", "Rolled over", "First favorite song",
          "First trip", "First tooth")


def milestones(s: Sheet) -> None:
    k = s.k
    y = s.header("Firsts", "In your own time")
    bottom = s.bottom
    n = min(max(int((bottom - y) / (32 * k)), 6), len(FIRSTS))
    step = (bottom - y) / n
    for i in range(n):
        ly = y + step * (i + 1) - 6 * k
        s.ops.append(Outline(heart_outline(7 * k, ly - 6 * k, 13 * k), s.c.soft, s.c.accent, 0.7))
        used = 20 * k + s.words(20 * k, ly - 2, FIRSTS[i], 10, "regular", width=s.w * 0.36)
        s.ops.append(Rule(max(used + 8, s.w * 0.42), ly, s.w * 0.73, ly, 0.6, s.c.rule))
        s.field(s.w * 0.76, ly - 2, "Date", s.w * 0.24)
    s.footer()


def month_overview(s: Sheet) -> None:
    k = s.k
    y = s.header("Month overview", f"Month {s.at.month}")
    y = s.fields(y - 2 * k, ("Month", 2), ("What this month is about", 3.4)) + 3 * k
    room = s.bottom - y
    cell_h = min(room * 0.6 / 6, s.w / 7)
    cell = s.w / 7
    for i, letter in enumerate(DAY_LETTERS):
        s.words(cell * (i + 0.5), y + 9 * k, letter, 8.6, "bold", s.c.accent2, "center")
    y += 14 * k
    gap = 3 * k
    for r in range(6):
        for c in range(7):
            s.ops.append(Panel(c * cell + gap / 2, y + r * cell_h + gap / 2, cell - gap, cell_h - gap,
                               s.c.soft if c > 4 else "#ffffff", s.c.rule, 0.6, 3.5))
    y += 6 * cell_h + 9 * k
    half = (s.w - 16 * k) / 2
    top = s.label(0, y, "Three things I want", half)
    step = min((s.bottom - top) / 3, s.spacing * 1.6)
    for i in range(3):
        ly = top + step * (i + 1)
        s.words(0, ly - 2, f"{i + 1}", 10, "italic", s.c.accent)
        s.ops.append(Rule(13 * k, ly, half, ly, 0.6, s.c.rule))
    x = half + 16 * k
    top = s.label(x, y, "Dates to remember", half)
    s.lines(x, top, half, top + step * 3)
    s.footer()


def habit_tracker(s: Sheet) -> None:
    k = s.k
    y = s.header("Habit tracker", f"Month {s.at.month}")
    y = s.block(0, y + 6 * k, "Name a few small habits. Fill in a circle on the days they happen. Empty circles are "
                "fine: they are information, not a mark.", 8.8, s.w, "italic", align="center", inset=0.07) + 2 * k
    bottom = s.bottom - 60 * k
    # Two rows of days for each habit, so the circles are big enough to fill in with a pen.
    n = 6 if (bottom - y) / 6 > 48 * k else 5
    step = (bottom - y) / n
    gap = s.w / 16
    r = min(gap * 0.4, step * 0.17, 8.5 * k)
    for i in range(n):
        top = y + i * step
        s.field(0, top + 10 * k, "Habit", s.w * 0.62)
        s.field(s.w * 0.67, top + 10 * k, "Because", s.w * 0.33)
        for day in range(31):
            row, col = divmod(day, 16)
            cx = gap * (col + 0.5)
            cy = top + 16 * k + r + row * (2 * r + 3.4 * k)
            s.ops.append(Circle(cx, cy, r, "#ffffff", s.c.accent2, 0.7))
            s.ops.append(Words(cx, cy + r * 0.34, str(day + 1), r * 0.95, "regular", s.c.ink, "center"))
    s.ask(0, bottom + 2 * k, s.w, s.bottom - bottom - 2 * k, "What helped, and what got in the way?", panel=False)
    s.footer()


def mood_tracker(s: Sheet) -> None:
    """A branch with 31 leaves, one to color for each day."""
    k = s.k
    y = s.header("A leaf for every day", f"Month {s.at.month}")
    y = s.block(0, y + 5 * k, "Pick a color for each feeling. Color one leaf a day and see what the branch looks "
                "like at the end of the month.", 8.8, s.w, "italic", align="center", inset=0.07)
    legend = s.bottom - 26 * k
    top, bottom = y + 16 * k, legend - 12 * k
    cx = s.w / 2
    height = bottom - top
    sway = s.w * 0.05

    def stem(t: float) -> tuple[float, float]:  # 0 at the bottom, 1 at the top
        return cx + sway * math.sin(t * math.pi * 1.6 + 0.3), bottom - t * (height - 34 * k)

    pts = [stem(i / 40) for i in range(41)]
    for a, b in zip(pts, pts[1:]):
        s.ops.append(Rule(*a, *b, 1.5 * k, s.c.accent2))
    long = min(s.w * 0.36, 128 * k)
    wide = min(height / 15 * 0.82, 27 * k)
    day = 1
    for i in range(15):
        t = 0.045 + 0.93 * i / 14
        x, ly = stem(t)
        size = 1 - 0.36 * t
        for side in (-1, 1):
            angle = -math.pi / 2 + side * (1.2 - 0.3 * t)
            sy = ly + (0 if side < 0 else -height * 0.018)
            _tracker_leaf(s, x, sy, angle, long * size, wide * (0.86 + 0.14 * size), day)
            day += 1
    x, ly = stem(1.0)
    _tracker_leaf(s, x, ly, -math.pi / 2, 34 * k, wide * 0.8, day)
    names = ("calm", "happy", "tired", "worried", "sad")
    step = s.w / 6
    for i, name in enumerate((*names, "")):
        x = step * i + 6 * k
        s.ops.append(Circle(x, legend + 4 * k, 6 * k, "#ffffff", s.c.accent2, 0.8))
        if name:
            s.words(x + 10 * k, legend + 7 * k, name, 8.8, "italic")
        else:
            s.ops.append(Rule(x + 10 * k, legend + 9 * k, x + step - 10 * k, legend + 9 * k, 0.6, s.c.rule))
    s.footer("")


def _tracker_leaf(s: Sheet, x: float, y: float, angle: float, length: float, width: float, day: int) -> None:
    s.ops.append(Outline(leaf_outline(x, y, angle, length, width), "#ffffff", s.c.accent2, 0.8))
    c, si = math.cos(angle), math.sin(angle)
    s.ops.append(Rule(x, y, x + c * length * 0.34, y + si * length * 0.34, 0.5, s.c.accent2))
    s.ops.append(Words(x + c * length * 0.47, y + si * length * 0.47 + 2.9 * s.k, str(day), 8.2 * s.k, "regular",
                       s.c.ink, "center"))


def week_plan(s: Sheet) -> None:
    k = s.k
    y = s.header("My week", f"Week {s.at.week}")
    y = s.fields(y - 2 * k, ("Week of", 1.2), ("If I do one thing, let it be", 2.6)) + 3 * k
    gap = 8 * k
    cols = 2
    bh = (s.bottom - y - 3 * gap) / 4
    bw = (s.w - gap) / cols
    for i, name in enumerate((*DAY_NAMES, "For me")):
        r, c = divmod(i, cols)
        x, top = c * (bw + gap), y + r * (bh + gap)
        mine = i == 7
        s.ops.append(Panel(x, top, bw, bh, s.c.soft if mine else "#ffffff", None if mine else s.c.rule, 0.7, 6))
        s.words(x + 9, top + 14 * k, name, 10, "bold", s.c.accent if mine else s.c.accent2)
        s.lines(x + 9, top + 17 * k, bw - 18, top + bh - 8)
    s.footer()


def weekly_checkin(s: Sheet) -> None:
    k = s.k
    y = s.header("Weekly check-in", f"Week {s.at.week}")
    y = s.block(0, y + 5 * k, "Fill in the circles: one is low, five is high.", 8.8, s.w, "italic",
                align="center", inset=0.07) - 5 * k
    # One row a day: sleep, energy, mood.
    top = y + 6 * k
    label_w = 26 * k
    col = (s.w - label_w) / 3
    for i, name in enumerate(("Sleep", "Energy", "Mood")):
        s.words(label_w + col * (i + 0.5), top + 8 * k, name, 9.6, "bold", s.c.accent2, "center")
    top += 14 * k
    row = min((s.bottom - top) * 0.44 / 7, 25 * k)
    r = min(row * 0.3, col / 15, 7 * k)
    for d, letter in enumerate(DAY_LETTERS):
        cy = top + row * (d + 0.5)
        if d % 2 == 0:
            s.ops.append(Panel(0, cy - row / 2, s.w, row, s.c.soft2, None, 0, 5))
        s.words(label_w / 2, cy + 3.4 * k, letter, 9.6, "bold", s.c.accent, "center")
        for i in range(3):
            x0 = label_w + col * (i + 0.5)
            for j in range(5):
                s.ops.append(Circle(x0 + (j - 2) * 2.75 * r, cy, r, "#ffffff", s.c.accent2, 0.75))
    y = top + 7 * row + 12 * k
    half = (s.w - 14 * k) / 2
    parts = s.share(y, s.bottom, (1.0, 1.0), 10 * k)
    s.ask(0, parts[0][0], half, parts[0][1], "What I notice")
    s.ask(half + 14 * k, parts[0][0], half, parts[0][1], "What I need more of")
    s.ask(0, parts[1][0], s.w, parts[1][1], "One kind thing I will do for myself next week", panel=True)
    s.footer()


def weekly_reflection(s: Sheet) -> None:
    k = s.k
    y = s.header("Weekly reflection", f"Week {s.at.week}")
    questions = list(s.at.questions[:3]) or ["What do I want to remember about this week?"]
    if (s.bottom - y) / (len(questions) + 0.4) < 4.6 * s.spacing + 30 * k:
        questions = questions[:2] if s.spacing > 24 else questions
    end = s.bottom - 27 * k
    _questions(s, y, end, questions, panels=(1,))
    # How the week was, 1 to 10.
    r = min(8.2 * k, s.w / 34)
    label = "This week, all in all"
    s.words(0, end + 20 * k, label, 9.2, "italic", s.c.accent2)
    used = text_width(label, 9.2 * k, "italic") + 12 * k
    gap = min((s.w - used - 20 * r) / 9, 7 * k)
    s.dots(used, end + 17 * k, 10, r, gap, numbers=True)
    s.footer()


def _day_head(s: Sheet, title: str, over: str, *extra: tuple[str, float]) -> float:
    y = s.header(title, over)
    return s.fields(y - 3 * s.k, ("Date", 1.3), *extra)


def _scale(s: Sheet, x: float, y: float, w: float, name: str, low: str, high: str, count: int = 5) -> None:
    """name  low o o o o o high"""
    k = s.k
    s.words(x, y + 3 * k, name, 9.6, "bold", s.c.accent2)
    r = 6.4 * k
    tail = text_width(high, 7.4 * k, "italic") + 5 * k
    head = text_width(low, 7.4 * k, "italic") + 5 * k
    gap = 4.6 * k
    need = head + tail + count * 2 * r + (count - 1) * gap
    s.dots(x + w - need, y, count, r, gap, low=low, high=high)


def daily_page(s: Sheet) -> None:
    k = s.k
    y = s.header("Today", "One page, one day") - 3 * k
    s.field(0, y + 10 * k, "Date", s.w * 0.44)
    _scale(s, s.w * 0.52, y + 6 * k, s.w * 0.48, "Mood", "low", "high")
    y += 26 * k
    parts = s.share(y, s.bottom, (1.35, 1.0, 1.25, 1.0), 10 * k)
    top, h = parts[0]
    start = s.label(0, top, "I am glad about", s.w)
    step = (top + h - start) / 3
    for i in range(3):
        ly = start + step * (i + 1)
        s.ops.append(Circle(6 * k, ly - 4 * k, 1.8 * k, s.c.accent2) if s.c.plain else
                     Outline(leaf_outline(1, ly - 4 * k, 0, 10 * k, 4.6 * k), s.c.accent2))
        s.ops.append(Rule(16 * k, ly, s.w, ly, 0.6, s.c.rule))
    s.ask(0, *_wide(s, parts[1]), "What matters today", panel=True)
    s.ask(0, *_wide(s, parts[2]), "The moment I want to keep")
    s.ask(0, *_wide(s, parts[3]), "What I can put down before I sleep")
    s.footer()


def _wide(s: Sheet, part: tuple[float, float]) -> tuple[float, float, float]:
    return part[0], s.w, part[1]


def shift_log(s: Sheet) -> None:
    k = s.k
    y = _day_head(s, "Shift reflection", "One shift, one page", ("Ward", 2))
    # Which shift, and how it felt.
    x = 0.0
    for name in ("Early", "Late", "Night", "Long day"):
        s.ops.append(Circle(x + 6 * k, y + 5 * k, 5.4 * k, "#ffffff", s.c.accent2, 0.75))
        x += 15 * k + s.words(x + 15 * k, y + 8 * k, name, 9, width=s.w / 5) + 10 * k
    y += 20 * k
    parts = s.share(y, s.bottom - 24 * k, (1.25, 1.0, 1.0, 0.85), 9 * k)
    s.ask(0, *_wide(s, parts[0]), "What I saw and did", panel=True)
    s.ask(0, *_wide(s, parts[1]), "A skill I practiced, and how it went")
    half = (s.w - 14 * k) / 2
    s.ask(0, parts[2][0], half, parts[2][1], "Something that went well")
    s.ask(half + 14 * k, parts[2][0], half, parts[2][1], "Something to look up")
    s.ask(0, *_wide(s, parts[3]), "What I will do differently next time")
    _scale(s, 0, s.bottom - 7 * k, s.w, "I am leaving this shift", "worn out", "steady")
    s.words(s.w / 2, s.h - 5 * k, "No names, room numbers or details that could show who a patient is.", 7.4, "italic",
            s.c.ink, "center", s.w)


def baby_day(s: Sheet) -> None:
    k = s.k
    y = _day_head(s, "Our day", "A small log", ("Days since birth", 1.3))
    parts = s.share(y + 3 * k, s.bottom, (2.5, 1.0, 1.0), 11 * k)
    top, h = parts[0]
    rows = max(int((h - 19 * k) / max(s.spacing * 0.98, 18.5 * k)), 5)
    s.table(top, top + h, (("Time", 1.1), ("Fed", 1.5), ("Slept", 1.5), ("Changed", 1.2), ("Note", 2.5)),
            row_h=(h - 19 * k) / rows)
    s.ask(0, *_wide(s, parts[1]), "Something small I want to remember", panel=True)
    top, h = parts[2]
    half = (s.w - 16 * k) / 2
    start = s.label(0, top, "And me?", half)
    s.boxes(0, start + 1, half, top + h, ("I ate something", "I slept a little", "I went outside", "Someone helped"))
    s.ask(half + 16 * k, top, half, h, "What I need tomorrow")
    s.footer()


def care_day(s: Sheet) -> None:
    k = s.k
    y = _day_head(s, "Today", "Care day", ("Who was here", 2))
    parts = s.share(y + 3 * k, s.bottom, (1.75, 1.25, 0.95, 0.95), 10 * k)
    top, h = parts[0]
    s.table(top, top + h, (("Time", 1), ("Medicine or task", 3), ("Done", 0.8), ("Note", 2.2)),
            row_h=max(s.spacing, 19 * k))
    s.ask(0, *_wide(s, parts[1]), "How the day went", hint="Food, sleep, mood, moving around")
    s.ask(0, *_wide(s, parts[2]), "To tell the nurse, the doctor or the family", panel=True)
    top, h = parts[3]
    half = (s.w - 16 * k) / 2
    s.ask(0, top, half, h, "A good moment")
    start = s.label(half + 16 * k, top, "And me?", half)
    s.boxes(half + 16 * k, start + 1, half, top + h, ("I ate a real meal", "I had a break", "I talked to someone"))
    s.footer()


def health_day(s: Sheet) -> None:
    k = s.k
    y = _day_head(s, "How I felt today", "In my own words", ("Hours of sleep", 1.2)) + 4 * k
    # Morning, afternoon, evening.
    rows = ("Morning", "Afternoon", "Evening")
    row = 24 * k
    left = 70 * k
    col = (s.w - left) / 3
    for i, name in enumerate(("Energy", "Discomfort", "Mood")):
        s.words(left + col * (i + 0.5), y + 8 * k, name, 9.4, "bold", s.c.accent2, "center", col - 4)
    y += 14 * k
    r = min(6 * k, col / 15.5)
    for d, name in enumerate(rows):
        cy = y + row * (d + 0.5)
        s.ops.append(Panel(0, cy - row / 2 + 1.5, s.w, row - 3, s.c.soft2, None, 0, 6))
        s.words(8 * k, cy + 3.2 * k, name, 9.4, "italic", width=left - 10 * k)
        for i in range(3):
            x0 = left + col * (i + 0.5)
            for j in range(5):
                s.ops.append(Circle(x0 + (j - 2) * 2.7 * r, cy, r, "#ffffff", s.c.accent2, 0.75))
    y += 3 * row + 3 * k
    s.words(s.w, y + 6 * k, "one circle: a little   five circles: a lot", 7.6, "italic", s.c.ink, "right")
    parts = s.share(y + 14 * k, s.bottom, (1.3, 1.15, 0.9), 10 * k)
    s.ask(0, *_wide(s, parts[0]), "What I noticed, and when", panel=True)
    top, h = parts[1]
    s.table(top, top + h, (("Medicine or treatment", 3), ("Time", 1), ("Note", 2.4)), row_h=max(s.spacing, 19 * k))
    half = (s.w - 14 * k) / 2
    s.ask(0, parts[2][0], half, parts[2][1], "What helped")
    s.ask(half + 14 * k, parts[2][0], half, parts[2][1], "A good part of today")
    s.footer()


def visit_notes(s: Sheet) -> None:
    k = s.k
    y = s.header("Appointment notes", "Before and after")
    y = s.fields(y - 2 * k, ("Date", 1), ("With", 1.8), ("Where", 1.4)) + 3 * k
    parts = s.share(y, s.bottom - 22 * k, (1.25, 1.0, 1.5, 0.9), 10 * k)
    top, h = parts[0]
    start = s.label(0, top, "What I want to ask", s.w)
    n = 3 if (top + h - start) / 4 < s.spacing else 4
    step = (top + h - start) / n
    for i in range(n):
        ly = start + step * (i + 1)
        s.words(0, ly - 2, str(i + 1), 10, "italic", s.c.accent)
        s.ops.append(Rule(13 * k, ly, s.w, ly, 0.6, s.c.rule))
    s.ask(0, *_wide(s, parts[1]), "What I want them to know")
    s.ask(0, *_wide(s, parts[2]), "What they said", panel=True)
    top, h = parts[3]
    start = s.label(0, top, "What happens next", s.w)
    s.boxes(0, start + 1, s.w, top + h)
    s.fields(s.bottom - 19 * k, ("Next appointment", 2), ("Time", 1))
    s.footer("")


def month_review(s: Sheet) -> None:
    k = s.k
    y = s.header("Looking back", f"The end of month {s.at.month}")
    end = s.bottom - 22 * k
    _questions(s, y, end, s.at.texts.get("review", REVIEW_DEFAULT), panels=(0, 3))
    _scale(s, 0, end + 14 * k, s.w, "Compared with last month", "harder", "lighter")


def photo_page(s: Sheet) -> None:
    k = s.k
    y = s.header("A moment to keep", "Stick in a photo, or draw it", y=36 * k)
    w = min(s.w * 0.8, (s.bottom - y) * 0.62)
    h = min(w * 0.86, (s.bottom - y) * 0.58)
    x = (s.w - w) / 2
    y += 4 * k
    s.ops.append(Panel(x - 7 * k, y - 7 * k, w + 14 * k, h + 14 * k, s.c.soft, None, 0, 3))
    s.ops.append(Panel(x, y, w, h, "#ffffff", s.c.rule, 0.7, 1.5))
    for cx, cy, a in ((x, y, 0), (x + w, y, 1), (x + w, y + h, 2), (x, y + h, 3)):  # photo corners
        d = 17 * k
        sx, sy = (1 if a in (0, 3) else -1), (1 if a in (0, 1) else -1)
        s.ops.append(Outline(((cx, cy), (cx + sx * d, cy), (cx, cy + sy * d)), s.c.accent2))
    y += h + 20 * k
    width = s.w * 0.8
    x = (s.w - width) / 2
    s.field(x, y + 8 * k, "Where and when", width)
    top = s.label(x, y + 18 * k, "Why I want to keep it", width)
    s.lines(x, top + 1, width, s.bottom)


def self_care(s: Sheet) -> None:
    k = s.k
    y = s.header("Good for me", "A list for when I can't think")
    y = s.block(0, y + 5 * k, "Two ideas to start each list. The rest is yours to fill in on a good day, and to use "
                "on a hard one.", 8.8, s.w, "italic", align="center", inset=0.07)
    lists = s.at.texts.get("care", CARE_DEFAULT)
    gap = 12 * k
    bw = (s.w - gap) / 2
    for i, ((title, ideas), (top, h)) in enumerate(zip(lists, [p for p in s.share(y, s.bottom, (1, 1), gap)
                                                                for _ in (0, 1)])):
        x = (i % 2) * (bw + gap)
        tone = s.c.soft if i in (0, 3) else s.c.soft2
        s.ops.append(Panel(x, top, bw, h, tone, None, 0, 8))
        start = s.label(x + 10 * k, top + 8 * k, title, bw - 20 * k)
        yy = start + 2 * k
        for idea in ideas:
            lines = _wrap(s, idea, 9, bw - 36 * k, "regular")
            s.ops.append(Outline(heart_outline(x + 15 * k, yy + 9 * k, 8 * k), s.c.accent))
            for line in lines:
                s.ops.append(Words(x + 25 * k, yy + 12 * k, line, 9 * k, "regular", s.c.ink))
                yy += 12 * k
            yy += 5 * k
        s.lines(x + 10 * k, yy, bw - 20 * k, top + h - 11 * k)
    s.footer()


def letter(s: Sheet) -> None:
    k = s.k
    y = s.header(s.at.texts.get("letter_title", "A letter to myself"), y=36 * k)
    y = s.fields(y, ("Date", 1), ("To open on", 1)) + 8 * k
    s.words(0, y + 13 * k, "Dear me,", 15, "script", s.c.accent)
    end = s.bottom
    s.lines(0, y + 19 * k, s.w, end)
    s.words(s.w / 2, end + 24 * k, "with love,", 13.5, "script", s.c.accent, "center")


def measurements(s: Sheet) -> None:
    k = s.k
    y = s.header("My own numbers", "Only if it helps")
    y = s.block(0, y + 5 * k, "You choose what to write down, or leave this page empty. There is no right number "
                "here.", 8.8, s.w, "italic", align="center", inset=0.07)
    s.table(y, s.bottom, (("Date", 1), ("What", 2.2), ("Number", 1.2), ("How I felt that day", 2.6)),
            row_h=max(s.spacing * 1.15, 23 * k))
    s.footer()


OWN_PROMPTS = ("What I did", "What went well", "What was hard", "Something to remember", "What I want to try next time")
OWN_COLUMNS = ("Date", "What", "Where", "Notes")
WIDE_COLUMNS = {"date": 1.0, "time": 1.0, "day": 1.0, "notes": 2.6, "note": 2.6, "size": 1.1, "weight": 1.1, "cost": 1.1,
                "score": 1.1, "price": 1.1, "amount": 1.1, "miles": 1.1, "km": 1.0, "age": 0.9, "reps": 0.9, "sets": 0.9}


def own_day(s: Sheet) -> None:
    """The log page of a journal made for the owner's own readers: their boxes, circles, prompts and rating."""
    k, own = s.k, s.at.texts.get("day")
    title = getattr(own, "day_title", "") or "My log"
    y = _day_head(s, title, "One page, one day" if getattr(own, "shape", "") == "guided" else "One time, one page", *((name, 2.0) for name in getattr(own, "day_fields", ())))
    if own and own.day_options:
        name = own.day_choice + ":"
        x = s.words(0, y + 8 * k, name, 9.4, "italic", s.c.accent2, width=s.w * 0.3) + 10 * k
        step = (s.w - x) / len(own.day_options)
        for option in own.day_options:
            s.ops.append(Circle(x + 6 * k, y + 5 * k, 5.4 * k, "#ffffff", s.c.accent2, 0.75))
            s.words(x + 15 * k, y + 8 * k, option, 9, width=step - 18 * k)
            x += step
        y += 20 * k
    prompts = getattr(own, "day_prompts", ()) or OWN_PROMPTS
    parts = s.share(y, s.bottom - 24 * k, (1.3, 1.0, 1.05, 0.85), 9 * k)
    s.ask(0, *_wide(s, parts[0]), prompts[0], panel=True)
    s.ask(0, *_wide(s, parts[1]), prompts[1])
    half = (s.w - 14 * k) / 2
    s.ask(0, parts[2][0], half, parts[2][1], prompts[2])
    s.ask(half + 14 * k, parts[2][0], half, parts[2][1], prompts[3])
    s.ask(0, *_wide(s, parts[3]), prompts[4])
    name, low, high = getattr(own, "day_scale", ()) or ("All in all", "poor", "great")
    _scale(s, 0, s.bottom - 7 * k, s.w, name, low, high)
    s.footer()


def own_table(s: Sheet) -> None:
    """A record with one line for each: the owner's readers' own columns."""
    own = s.at.texts.get("day")
    y = s.header(getattr(own, "table_title", "") or "My records", "One line at a time")
    columns = getattr(own, "table_columns", ()) or OWN_COLUMNS
    s.table(y, s.bottom, tuple((name, WIDE_COLUMNS.get(name.lower(), 1.8)) for name in columns),
            row_h=max(s.spacing * 1.15, 23 * s.k))
    s.footer()


def notes_lined(s: Sheet) -> None:
    y = s.header("Notes")
    s.lines(0, y - 4 * s.k, s.w, s.bottom)
    s.footer()


def notes_dots(s: Sheet) -> None:
    y = s.header("Notes")
    step = s.spacing * 0.72
    cols, rows = int((s.w - 2) / step), int((s.bottom - y) / step)
    x0 = (s.w - cols * step) / 2
    for r in range(rows + 1):
        for c in range(cols + 1):
            s.ops.append(Circle(x0 + c * step, y + r * step, 0.75, s.c.rule))
    s.footer()


DRAW = {name: globals()[name] for name in PLANTS}


def draw(style: str, w: float, h: float, colors: Colors, spacing: float, at: Moment) -> Sheet:
    """The words, lines and boxes of one page."""
    sheet = Sheet(w, h, colors, spacing, at, foot=PLANTS[style][1])
    DRAW[style](sheet)
    return sheet
