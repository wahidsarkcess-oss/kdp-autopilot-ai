"""Ready-made journals: who each one is for, its page plan and every word it prints.

A plan says which pages come at the front, at the start of each month, every week, every day, at the end of each
month and at the back. The owner can change all of it. The questions were written for this app; nothing is quoted
from other books. The health pages are for noting things down only: no advice, no targets, and the page for
measurements is never in a ready-made plan.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace

from kdp_autopilot.makers.designed.sheet import Moment

# Page types: key -> (label for the owner, words for the listing, where it belongs)
PAGES: dict[str, tuple[str, str, str]] = {
    "welcome": ("Welcome page", "a welcome page", "front"),
    "about_me": ("About me and why I'm writing", "an about me page", "front"),
    "placement": ("Placement or new ward page", "placement pages", "front"),
    "skills_log": ("Skills log", "skills log pages", "front"),
    "contacts": ("People and numbers", "a page for people and phone numbers", "front"),
    "milestones": ("Baby's firsts", "a page for baby's firsts", "front"),
    "month_overview": ("Month overview (undated calendar)", "undated month overviews", "month"),
    "habit_tracker": ("Habit tracker", "habit trackers", "month"),
    "mood_tracker": ("Mood branch (color a leaf a day)", "mood trackers", "month"),
    "week_plan": ("Week plan", "undated week plans", "week"),
    "weekly_checkin": ("Weekly check-in (sleep, energy, mood)", "weekly check-ins", "week"),
    "weekly_reflection": ("Weekly reflection (new questions each week)", "weekly reflections", "week"),
    "daily_page": ("Daily page", "daily pages", "day"),
    "shift_log": ("Shift reflection", "shift reflection pages", "day"),
    "baby_day": ("Baby's day (feeds, sleep, changes)", "daily baby logs", "day"),
    "care_day": ("Care day", "care day pages", "day"),
    "health_day": ("How I felt today", "daily how I felt pages", "day"),
    "visit_notes": ("Appointment notes", "appointment notes pages", "month"),
    "month_review": ("Month review", "month reviews", "month"),
    "photo_page": ("Photo or drawing page", "photo or drawing pages", "month"),
    "self_care": ("Self-care list", "a self-care list", "back"),
    "letter": ("Letter to myself", "a letter to myself", "back"),
    "measurements": ("My own numbers (optional)", "a page for your own numbers", "back"),
    "own_day": ("Your own log page", "log pages", "day"),  # v0.35: its words come from the journal (makers.designed.own)
    "own_table": ("Your own table", "record pages", "back"),
    "notes_lined": ("Notes, lined", "lined notes pages", "back"),
    "notes_dots": ("Notes, dot grid", "dot grid notes pages", "back"),
}
PAGE_LABELS = {k: v[0] for k, v in PAGES.items()}
DAILY = tuple(k for k, v in PAGES.items() if v[2] == "day")
NOTES = ("notes_lined", "notes_dots")
SLOTS = (("front", "At the front, once"), ("month_start", "At the start of every month"), ("week", "Every week"),
         ("month_end", "At the end of every month"), ("back", "At the back, once"))
SLOT_KEYS = tuple(k for k, _ in SLOTS)
SLOT_PAGES = {
    "front": ("welcome", "about_me", "placement", "contacts", "milestones", "skills_log", "self_care", "photo_page",
              "own_table"),
    "month_start": ("month_overview", "habit_tracker", "mood_tracker", "placement", "skills_log", "visit_notes"),
    "week": ("week_plan", "weekly_checkin", "weekly_reflection", "visit_notes"),
    "month_end": ("month_review", "photo_page", "visit_notes", "skills_log", "self_care", "letter", "measurements",
                  "own_table"),
    "back": ("letter", "self_care", "contacts", "milestones", "skills_log", "visit_notes", "photo_page",
             "measurements", "own_table"),
}
MAX_MONTHS, MAX_WEEKS, MAX_DAYS, MAX_NOTES = 12, 5, 7, 60


@dataclass(frozen=True)
class Plan:
    months: int = 3
    weeks: int = 4  # in each month
    front: tuple[str, ...] = ("welcome",)
    month_start: tuple[str, ...] = ()
    week: tuple[str, ...] = ()
    daily: str = ""  # one of DAILY, or ""
    days: int = 0  # daily pages in each week
    month_end: tuple[str, ...] = ()
    back: tuple[str, ...] = ()
    notes: int = 0
    notes_style: str = "notes_lined"

    def to_dict(self) -> dict:
        data = asdict(self)
        return {k: list(v) if isinstance(v, tuple) else v for k, v in data.items()}


class PlanError(ValueError):
    """The plan can't be used (shown to the owner as is)."""


def plan_from(data: dict) -> Plan:
    """A checked plan. Unknown pages and numbers out of range are refused."""
    def number(key: str, low: int, high: int, what: str) -> int:
        try:
            value = int(data.get(key, getattr(Plan, key)))
        except (TypeError, ValueError):
            raise PlanError(f"{what} must be a whole number.") from None
        if not low <= value <= high:
            raise PlanError(f"{what} can be {low} to {high}.")
        return value

    values: dict = {"months": number("months", 1, MAX_MONTHS, "The number of months"),
                    "weeks": number("weeks", 1, MAX_WEEKS, "The weeks in each month"),
                    "days": number("days", 0, MAX_DAYS, "The daily pages in each week"),
                    "notes": number("notes", 0, MAX_NOTES, "The number of notes pages")}
    for slot in SLOT_KEYS:
        picked = tuple(dict.fromkeys(data.get(slot) or ()))
        wrong = [p for p in picked if p not in SLOT_PAGES[slot]]
        if wrong:
            raise PlanError("This page can't go there: " + ", ".join(PAGE_LABELS.get(p, str(p)) for p in wrong))
        values[slot] = picked
    daily = data.get("daily") or ""
    if daily and daily not in DAILY:
        raise PlanError("Unknown daily page.")
    if values["days"] and not daily:
        raise PlanError("Pick which daily page to use, or set the daily pages to 0.")
    if not values["days"]:
        daily = ""
    style = data.get("notes_style") or "notes_lined"
    if style not in NOTES:
        raise PlanError("Unknown notes page.")
    return Plan(daily=daily, notes_style=style, **values)


def page_count(plan: Plan) -> int:
    month = len(plan.month_start) + plan.weeks * (len(plan.week) + (plan.days if plan.daily else 0)) \
        + len(plan.month_end)
    return len(plan.front) + plan.months * month + len(plan.back) + plan.notes


def expand(plan: Plan, preset: "Preset", own_questions: tuple[str, ...] = ()) -> list[tuple[str, Moment]]:
    """Every content page in order, with its place in the book and the words it prints."""
    out: list[tuple[str, Moment]] = []
    lines = preset.lines
    texts = preset.texts
    week_no = day_no = 0

    def add(style: str, month: int, questions: tuple[str, ...] = ()) -> None:
        out.append((style, Moment(month, max(week_no, 1), max(day_no, 1), questions, lines[len(out) % len(lines)],
                                  texts)))

    for style in plan.front:
        add(style, 1)
    for month in range(1, plan.months + 1):
        for style in plan.month_start:
            add(style, month)
        for _ in range(plan.weeks):
            week_no += 1
            for style in plan.week:
                add(style, month, week_questions(preset, week_no, own_questions))
            for _ in range(plan.days if plan.daily else 0):
                day_no += 1
                add(plan.daily, month)
        for style in plan.month_end:
            add(style, month)
    for style in plan.back:
        add(style, plan.months)
    for _ in range(plan.notes):
        add(plan.notes_style, plan.months)
    return out


def week_questions(preset: "Preset", week: int, own: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Three questions for a week: two for these readers and one for everyone. The owner's own come first. With 36 or
    more questions for these readers (a journal Claude wrote the words for) all three are theirs."""
    i = week - 1
    readers = preset.questions
    if len(readers) >= ALL_THEIRS:
        picked = [readers[(3 * i + k) % len(readers)] for k in range(3)]
    else:
        picked = [readers[(2 * i) % len(readers)], readers[(2 * i + 1) % len(readers)], EVERYONE[i % len(EVERYONE)]]
    if own:
        picked = [own[i % len(own)], *picked[:2]]
    return tuple(picked)


def weeks_before_repeat(preset: "Preset") -> int:
    return len(preset.questions) // (3 if len(preset.questions) >= ALL_THEIRS else 2)


ALL_THEIRS = 36

EVERYONE = (
    "What gave me energy this week?",
    "What can wait until next week?",
    "Which small thing made me smile?",
    "What did I say no to, and how did it feel?",
    "Where did I feel most like myself?",
    "Who made my week lighter?",
    "What did I learn about myself?",
    "What would I like to do more slowly?",
    "What am I ready to let go of?",
    "Which moment would I keep in a jar?",
    "What helped me rest?",
    "What do I want to thank myself for?",
)

ABOUT_DEFAULT = ("What brought me to this journal", "What matters most to me right now",
                 "What I would like more of", "How I want to feel when I reach the last page")
REVIEW_DEFAULT = ("What I am proud of", "What was hard", "What I learned", "What I want next month")
CARE_DEFAULT = (
    ("When I have 5 minutes", ("Drink something warm, sitting down", "Open a window and breathe slowly")),
    ("When I have half an hour", ("Walk without my phone", "Put on music I love")),
    ("With someone I like", ("Call a friend for no reason", "Share a meal")),
    ("On a hard day", ("Ask one person for help", "Leave one task for tomorrow")),
)


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    buyers: str  # who it is for
    why: str  # why this group, for the owner
    theme: str
    title: str
    subtitle: str
    plan: Plan
    questions: tuple[str, ...]
    lines: tuple[str, ...]  # the handwritten line at the foot of a page
    texts: dict = field(default_factory=dict)
    keywords: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    vocabulary: str = ""
    match: tuple[str, ...] = ()  # words in a niche or audience that point to this journal
    note: str = ""  # printed on the welcome page


COMMON_LINES = ("one gentle day at a time", "small steps still count", "you are allowed to rest",
                "slow is still forward", "today is enough", "be kind to the person in the mirror",
                "begin again as often as you need", "leave room for good things", "breathe out, then begin",
                "done is lovely, perfect can wait", "notice one good thing", "let today be simple")

PRESETS: dict[str, Preset] = {p.key: p for p in (
    Preset(
        "new_nurse", "Student and new nurses", "Student nurses on placement and nurses in their first year",
        "You know this reader from the inside: long shifts, new skills and little time to look back. The pages follow "
        "a real placement, and a nurse can tell when a journal was made by someone who has done the work.",
        "bluebell", "Shift by Shift", "A reflection journal for student nurses and first-year nurses",
        Plan(months=3, weeks=4, front=("welcome", "about_me", "placement", "skills_log"),
             month_start=("month_overview",), week=("weekly_reflection", "weekly_checkin"), daily="shift_log", days=5,
             month_end=("month_review", "skills_log"), back=("self_care", "letter"), notes=6),
        ("Which moment with a patient will I remember, and why?", "What did I do this week that I could not do before?",
         "When did I ask for help, and what happened?", "What did I see another nurse do that I want to copy?",
         "Which question am I still carrying from this week?", "When did I feel out of my depth, and what got me through?",
         "What would I do differently if I had that shift again?", "Who on the team made me feel welcome?",
         "What did a patient teach me without knowing it?", "Which skill do I want to practice next, and who can show me?",
         "When did I speak up, or wish I had?", "What went right that nobody noticed?",
         "How did I look after myself between shifts?", "What felt heavy this week, and who could I talk to about it?",
         "Where did theory and the ward look different?", "What feedback did I get, and what will I keep from it?",
         "When was I calm under pressure?", "What do I understand now that confused me a month ago?",
         "How did I make someone more comfortable?", "What kind of nurse do I want to be on a busy day?",
         "Which handover went well, and what made it clear?", "What did I do to protect someone's dignity?",
         "What am I getting faster at?", "What do I want to tell the next student who comes here?"),
        ("every expert was new once", "ask the question", "small care is still care", "you belong on this ward",
         "learning looks like this", "rest is part of the job", "one shift at a time", "kind hands, steady heart",
         "you did enough today", "look how far you have come"),
        {"welcome_title": "Welcome to your shift journal",
         "welcome": ("The first months of nursing go by fast. You learn something on every shift, and most of it is "
                     "gone by the time you get home.",
                     "This journal gives each shift one page. Write a line or fill it all: what you saw, what you "
                     "practiced, what you want to look up. Once a week, take a slower look back.",
                     "There are no dates, so you can begin today and miss as many days as you need to."),
         "about_title": "Why I chose nursing",
         "about": ("What made me want to be a nurse", "The nurse I would like to work beside",
                   "What I am most nervous about", "What I want to be able to say in a year"),
         "review": ("A patient moment I am proud of", "The hardest shift, and what helped",
                    "Skills I am more confident with", "What I want to learn next month"),
         "letter_title": "To the nurse I am becoming",
         "care": (("Before a shift", ("Pack something I like to eat", "Leave five minutes early")),
                  ("In a short break", ("Drink water, sitting down", "Step outside if I can")),
                  ("After a hard shift", ("Talk to someone who understands", "Shower, eat, sleep, in any order")),
                  ("On a day off", ("Do one thing that is not nursing", "Get some daylight")))},
        ("nursing student journal", "new nurse gift for women and men", "nurse reflection journal",
         "student nurse clinical notebook", "nursing school graduation gift", "first year nurse planner undated",
         "nurse self care journal"),
        ("Medical Books > Nursing > Education & Training", "Self-Help > Journal Writing"),
        "nurse nurses nursing student students new grad graduate clinical placement ward shift shifts reflection "
        "reflective skills log school hospital preceptor mentor practice learning first year self care",
        ("nurse", "nurses", "nursing", "clinical", "midwife", "midwives", "healthcare student", "medical student",
         "ward", "placement"),
        "Keep it private and safe: never write a patient's name, room or anything that could show who they are."),
    Preset(
        "new_mother", "New mothers", "Mothers in the first months after a birth",
        "Most journals for new mothers are about the baby. This one keeps the baby log short and gives the rest of the "
        "page to the mother. It says nothing about weight, on purpose.",
        "wildrose", "The First Hundred Days", "A gentle journal for new mothers, with a simple baby log",
        Plan(months=3, weeks=4, front=("welcome", "about_me", "milestones"), month_start=("mood_tracker",),
             week=("weekly_reflection", "weekly_checkin"), daily="baby_day", days=7,
             month_end=("month_review", "photo_page"), back=("self_care", "contacts", "letter"), notes=4),
        ("What do I want to remember about this week with my baby?", "What do I need that I have not asked for?",
         "When did I feel sure of myself?", "What surprised me about being a mother this week?",
         "Who helped, and what made it helpful?", "What was the softest moment of the week?",
         "What can I stop doing for now?", "What do I miss, and what do I not miss at all?",
         "Which piece of advice am I happy to ignore?", "What did my baby and I work out together?",
         "When did I laugh?", "What made a hard night easier?",
         "What would I say to a friend who had my week?", "How has my idea of a good day changed?",
         "What did my body carry me through this week?", "Which small routine is starting to work?",
         "What do I love looking at right now?", "What am I doing well that nobody sees?",
         "When did I feel lonely, and who could I tell?", "What do I want to do again, just for me?",
         "How are we changing as a family?", "What was easier than last week?",
         "What do I want my baby to know about these days?", "What am I looking forward to?"),
        ("you are doing better than you think", "the dishes can wait", "you are learning each other",
         "rest when you can", "loved is enough", "ask for help early", "this day counts too",
         "soft days are allowed", "you matter here too", "tiny steps, tiny toes"),
        {"welcome_title": "Welcome, both of you",
         "welcome": ("A baby has been born, and so has a mother. This journal is for her.",
                     "There is a small log for your baby's day, because it helps to have it in one place. The rest is "
                     "yours: how you slept, what you need, what you want to remember.",
                     "Nothing here has to be filled in. Skip days, write half a sentence, draw something. It will wait "
                     "for you."),
         "about_title": "Before I forget",
         "about": ("The day you were born", "Your name, and why we chose it", "The first thing I noticed about you",
                   "What I want us to have, you and me"),
         "review": ("What I want to remember", "What was hard", "What we worked out together",
                    "What I need next month"),
         "letter_title": "A letter to me, in a year",
         "care": (("While the baby sleeps", ("Lie down, even without sleeping", "Eat something with both hands")),
                  ("When someone offers help", ("Let them bring a meal", "Hand over the baby and shower")),
                  ("To feel like me again", ("Ten minutes outside, alone", "Message a friend who knows me")),
                  ("On a hard day", ("Tell someone how I really am", "Do only what must be done")))},
        ("new mom journal", "postpartum journal for mothers", "baby daily log and mom journal",
         "newborn feeding and sleep log book", "new mom gift after birth", "first months baby memory journal",
         "fourth trimester self care"),
        ("Parenting & Relationships > Pregnancy & Childbirth", "Self-Help > Journal Writing"),
        "new mom mother mothers mum moms motherhood postpartum after birth newborn baby babies log feeding feeds sleep "
        "diaper changes milestones firsts memory gentle fourth trimester first months parent shower",
        ("mom", "moms", "mum", "mums", "mother", "mothers", "postpartum", "newborn", "maternity", "new parent",
         "new parents", "baby"),
        "This journal is a place to write, not medical advice. If you are worried about yourself or your baby, "
        "call your midwife, nurse or doctor."),
    Preset(
        "caregiver", "Family caregivers", "People looking after a parent, partner or child at home",
        "Caregivers have to remember medicines, visits and names, and they rarely have a page for themselves. This "
        "journal puts both in one book, so it is useful on the first day.",
        "meadow", "Caring Days", "A daily log and journal for family caregivers",
        Plan(months=3, weeks=4, front=("welcome", "about_me", "contacts"), month_start=("month_overview",),
             week=("weekly_reflection",), daily="care_day", days=7, month_end=("visit_notes", "month_review"),
             back=("self_care", "letter"), notes=4),
        ("What went well in our days this week?", "What did I do this week that was only for me?",
         "Which moment together do I want to keep?", "What is getting harder, and who should know?",
         "Who offered help, and what could I hand to them?", "What did we laugh about?",
         "What did I handle better than I expected?", "What do I want to ask at the next appointment?",
         "When was I short of patience, and what was behind it?", "What does the person I care for still enjoy?",
         "What would make next week a little easier?", "What have I learned about the person I care for?",
         "Which task could be done less often, or by someone else?", "When did I feel appreciated?",
         "What did I need to hear this week?", "What do I miss from before, and can I have a small piece of it?",
         "How did I sleep, and what would help?", "What am I proud of that nobody saw?",
         "What did we do the way we used to?", "Who understands what my days are like?",
         "What worry can I write here and leave here?", "What did I say yes to that should have been no?",
         "Which routine is working for both of us?", "What would I tell someone just starting to care for a parent?"),
        ("you matter in this story too", "care for the carer", "one day, one page", "help is not a weakness",
         "love looks like showing up", "it is fine to be tired", "you are more than your tasks",
         "small kindnesses add up", "pause before the next thing", "enough is enough for today"),
        {"welcome_title": "Welcome",
         "welcome": ("Caring for someone you love fills the day. There are things to remember, people to call, and "
                     "very little time that is yours.",
                     "Each day has one page: what was taken and when, how the day went, what to tell the nurse or the "
                     "doctor. At the bottom there is a small space for you. Please use it.",
                     "Bring the journal to appointments. Your own notes are the best answer to 'How have things "
                     "been?'"),
         "about_title": "The two of us",
         "about": ("The person I care for, in a few words", "What they love, and what calms them",
                   "What a good day looks like for us", "What I need to keep going"),
         "review": ("What went well", "What changed this month", "What to ask or arrange",
                    "Something I will do for myself"),
         "letter_title": "A letter to myself",
         "care": (("Five minutes, any time", ("Sit down with a warm drink", "Stand in the sun")),
                  ("When someone can step in", ("Take a walk alone", "Sleep without listening")),
                  ("People who get it", ("Call another caregiver", "Say yes to a visit")),
                  ("On a hard day", ("Lower the bar for today", "Tell someone the truth")))},
        ("caregiver journal", "caregiver daily log book", "caring for elderly parents organizer",
         "medication and appointment log for caregivers", "caregiver gift for women and men",
         "home care notebook undated", "caregiver self care journal"),
        ("Parenting & Relationships > Aging Parents", "Self-Help > Journal Writing"),
        "caregiver caregivers carer carers caring care family elderly parent parents aging dementia partner home daily "
        "log medication medicine medicines appointment appointments visits doctor notes organizer self care",
        ("caregiver", "caregivers", "carer", "carers", "elderly", "dementia", "alzheimer", "aging parent",
         "aging parents", "home care"),
        "This is a place to keep notes, not medical advice. Follow the instructions you were given for medicines, and "
        "call the doctor or nurse when something worries you."),
    Preset(
        "health_log", "People with a long-term condition", "People living with pain, fatigue or a long-term condition",
        "People who track how they feel often use ugly printed forms. This one asks only for what they noticed, in plain "
        "words, and gives them something to show at an appointment.",
        "eucalyptus", "How I Felt Today", "A calm daily log for living with a long-term condition",
        Plan(months=3, weeks=4, front=("welcome", "about_me", "contacts"), month_start=("mood_tracker",),
             week=("weekly_reflection",), daily="health_day", days=7, month_end=("visit_notes", "month_review"),
             back=("self_care", "letter"), notes=4),
        ("Which day felt best, and what was different about it?", "What did I manage that I want to remember?",
         "What do I wish people understood about this week?", "What helped, even a little?",
         "What did I have to cancel, and was that all right?", "Where did I spend my energy, and was it worth it?",
         "What was I able to enjoy?", "Which question do I want to bring to my next appointment?",
         "Who made things easier this week?", "When did I listen to my body?",
         "What did I do at my own speed?", "What can I ask someone else to do next week?",
         "What have I learned about my good hours?", "What felt unfair, and where can I put that feeling?",
         "What made me forget about it for a while?", "How did I explain what I needed?",
         "What small thing do I want to protect in my week?", "What did I do in spite of everything?",
         "Which plan was the right size?", "What does a kind day look like for me now?",
         "What do I notice when I read back over my pages?", "What can I make easier at home?",
         "Who would I like to spend a good hour with?", "What am I hoping for next week?"),
        ("your pace is a good pace", "rest is not giving up", "some days are just for getting through",
         "listen to the quiet signs", "good hours count too", "you know your body best", "half a plan is still a plan",
         "gently does it", "there is more to you than this", "today, as it is"),
        {"welcome_title": "Welcome",
         "welcome": ("Some days are good, some are not, and it is hard to remember which was which by the time someone "
                     "asks.",
                     "Each day has one page to note how you slept, how you felt and what you noticed. Use your own words "
                     "and your own scale. Nothing here tells you what the numbers should be.",
                     "Take it with you to appointments, or keep it to yourself. It is yours."),
         "about_title": "What I want people to know",
         "about": ("How I would describe it in my own words", "What a good day looks like",
                   "What helps on a bad day", "What I still want to do this year"),
         "review": ("What I noticed", "What helped", "What to bring up at my next appointment",
                    "What I want next month"),
         "letter_title": "A letter for a harder day",
         "care": (("Low-energy things I like", ("An audiobook with my eyes closed", "Fresh sheets")),
                  ("Good-hour things I like", ("Something outdoors, close to home", "Cook one thing I love")),
                  ("Ask for help with", ("The heavy shopping", "One phone call")),
                  ("On a hard day", ("Do the smallest version", "Tell one person")))},
        ("symptom journal for chronic illness", "daily pain and fatigue log book", "chronic illness journal for women",
         "symptom tracker for doctor visits", "health log notebook undated", "chronic pain journal gift",
         "mood and energy tracker journal"),
        ("Health, Fitness & Dieting > Diseases & Physical Ailments", "Self-Help > Journal Writing"),
        "symptom symptoms tracker log health chronic illness pain fatigue long term condition conditions energy sleep "
        "mood daily doctor visits appointment appointments medicine medicines medication record calm",
        ("chronic", "symptom", "symptoms", "pain", "fatigue", "fibromyalgia", "migraine", "illness", "condition",
         "autoimmune"),
        "This journal is for your own notes. It does not give medical advice. Talk to your doctor before you change "
        "any treatment, and call for help when something feels wrong."),
    Preset(
        "self_care", "Busy people who want calmer weeks", "Anyone who wants a simple self-care and gratitude habit",
        "This is the broad one: gratitude, mood and habits in one book. It suits a gift buyer who is not shopping for a "
        "special group, but more books compete here, so the design has to carry it.",
        "lavender", "Gentle Weeks", "An undated self-care, mood and gratitude journal",
        Plan(months=3, weeks=4, front=("welcome", "about_me", "self_care"),
             month_start=("month_overview", "habit_tracker", "mood_tracker"),
             week=("week_plan", "weekly_reflection", "weekly_checkin"), daily="daily_page", days=5,
             month_end=("month_review", "photo_page"), back=("letter",), notes=6),
        ("What did I enjoy this week without planning to?", "What took more from me than it gave?",
         "When did I feel calm, and what was around me?", "What would I do with one free afternoon?",
         "What am I putting off, and what is the first small step?", "Which conversation stayed with me?",
         "What did I do only because I thought I should?", "What does my home need from me, and what can it wait for?",
         "What am I looking forward to this month?", "When did I put my phone away, and what did I notice?",
         "What would make tomorrow morning easier?", "Which habit is quietly helping me?",
         "What did I get done that I forgot to count?", "Who do I want to see more often?",
         "What made me feel rushed?", "What have I stopped noticing that I used to love?",
         "What do I want less of in the evenings?", "When was I generous, to someone or to myself?",
         "What was the best meal of the week, and who was there?", "What does enough look like right now?",
         "Which worry turned out smaller than it seemed?", "What did I make, fix or grow?",
         "What would I like to try that I might be bad at?", "How do I want next week to feel?"),
        COMMON_LINES,
        {"welcome_title": "Welcome",
         "welcome": ("This is a journal for ordinary weeks: the full ones, the slow ones, and the ones you just want to "
                     "get through.",
                     "Each month starts with an overview, a habit tracker and a branch of leaves to color, one a day. "
                     "Each week has a plan, a few new questions and a check-in. Then come five short daily pages.",
                     "There are no dates. Start on any day, and start again whenever you like.")},
        ("self care journal for women", "gratitude and mood journal", "undated wellness planner",
         "habit tracker and mood tracker journal", "guided journal with prompts", "mindfulness journal for beginners",
         "self care gift for friend"),
        ("Self-Help > Journal Writing", "Health, Fitness & Dieting > Mental Health"),
        "self care selfcare wellness gratitude mood habit habits tracker trackers mindful mindfulness calm guided prompts "
        "questions planner undated gentle weekly reflection women men friend stress balance",
        ("self care", "self-care", "wellness", "mindful", "mindfulness", "gratitude", "stress", "burnout", "anxiety",
         "habit", "busy women", "wellbeing"),
        "This journal is a place to write and reflect. If you are struggling, please also talk to someone you trust or "
        "to a professional."),
)}
PRESET_LABELS = {k: p.label for k, p in PRESETS.items()}
# The order they are offered in. The one for the most people comes first.
OFFERED = ("self_care", "new_mother", "caregiver", "health_log", "new_nurse")
DEFAULT_PRESET = OFFERED[0]


def get_preset(key: str | None) -> Preset:
    try:
        return PRESETS[key or DEFAULT_PRESET]
    except KeyError:
        raise ValueError(f"Unknown ready-made journal '{key}'") from None


def preset_for(*texts: str | None) -> Preset | None:
    """The ready-made journal whose buyers fit these words (a niche, an audience), or None. No guess is made when
    nothing matches."""
    import re

    haystack = " ".join(t for t in texts if t).lower()
    best, score = None, 0
    for preset in PRESETS.values():
        hits = sum(1 for word in preset.match if re.search(rf"\b{re.escape(word)}\b", haystack))
        if hits > score:
            best, score = preset, hits
    return best


def page_words(page: str, preset: Preset | None = None) -> str:
    """What a page is called in a sentence about the book; a journal with its own words names its own pages."""
    own = preset.texts.get("day") if preset else None
    if own is not None and page == "own_day":
        return own.day_many
    if own is not None and page == "own_table":
        return f"{own.table_title.lower()} pages"
    return PAGES[page][1]


def without(plan: Plan, page: str) -> Plan:
    return replace(plan, **{slot: tuple(p for p in getattr(plan, slot) if p != page) for slot in SLOT_KEYS})
