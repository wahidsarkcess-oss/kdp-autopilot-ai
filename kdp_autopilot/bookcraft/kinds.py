"""What each kind of written book is, and how it is planned, written, edited, checked and laid out.

The database stores six broad book types (``BookType``) and refuses any other. A kind is finer than that ("Novel",
"Self-help"...), so it is kept beside the book in the settings table and names the broad type it is stored as. An
older version of the app then still opens the book, and no database change is needed.

Each kind has its own planning rules, writing rules and editing questions: there is no shared "write a book" prompt.
What is shared (never invent facts, never copy, the reply format) is in ``factory.prompts.SYSTEM_RULES``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from kdp_autopilot.domain.enums import BookType

# Families: which rules of thumb apply. A check says which families it is for.
FICTION, PROSE, TEACHING, PRACTICE, CHILDREN, REFERENCE = (
    "fiction", "prose", "teaching", "practice", "children", "reference")
FAMILIES = (FICTION, PROSE, TEACHING, PRACTICE, CHILDREN, REFERENCE)

# The ten things a book is scored on (bookcraft.score).
CONTENT, ACCURACY, ORIGINALITY, STRUCTURE, READABILITY, AUDIENCE, COMPLETENESS, EDITORIAL, VISUAL, PUBLISHING = (
    "content", "accuracy", "originality", "structure", "readability", "audience", "completeness", "editorial",
    "visual", "publishing")

# Parts of a plan beyond the chapters (bookcraft.plan). A kind asks only for what it needs.
CHARACTERS, SETTING, THREADS, TERMS, FACTS, EXAMPLES, OBJECTIVES, PICTURES, FIGURES = (
    "characters", "setting", "threads", "terms", "facts", "examples", "objectives", "pictures", "figures")


@dataclass(frozen=True)
class Length:
    key: str
    label: str  # "Short: 8 chapters of about 1,200 words"
    chapters: int
    words: int  # per chapter


@dataclass(frozen=True)
class WrittenKind:
    key: str
    label: str
    hint: str  # one short line in the list of kinds
    base: BookType  # what the database stores
    family: str
    lengths: tuple[Length, ...]
    default_length: str
    chapter_word: str  # "chapter", "page", "unit", "section"
    plan_parts: tuple[str, ...]
    plan_rules: str
    chapter_rules: str
    editing: tuple[str, ...]  # what an editor of this kind of book looks for
    styles: tuple[str, ...]  # ways of writing offered to the owner, first = usual
    layout: str  # production.layouts
    min_words: int  # below this the whole book is too thin for its kind
    grade: tuple[float, float]  # comfortable US reading grades for a general reader of this kind
    needs_sources: bool = False  # facts are the product: they need checking
    blocks: str = ""  # which special blocks the writer may use (boxes, writing lines, figures)
    weights: dict[str, float] = field(default_factory=dict)  # changes to the usual weight of a score

    @property
    def fiction(self) -> bool:
        return self.family == FICTION or self.key == "childrens"

    @property
    def chapters_word(self) -> str:
        return self.chapter_word + "s"

    def length(self, key: str) -> Length:
        return next((x for x in self.lengths if x.key == key), next(x for x in self.lengths
                                                                    if x.key == self.default_length))


def _length(key: str, name: str, chapters: int, words: int, pages: int, word: str = "chapters") -> Length:
    return Length(key, f"{name}: {chapters} {word} of about {words:,} words (about {pages} pages)", chapters, words)


# --- special blocks a writer may use --------------------------------------------------------------------------

BOXES = ("For a tip, warning, example or key point worth a box, write a quote block that starts with its label in "
         "bold, for example:\n> **Tip:** one or two sentences.\nAllowed labels: Tip, Warning, Example, Key point, "
         "Try this, Remember. At most two boxes in a chapter, and only when they earn their place.")
LINES = ("Where the reader writes in the book, put a line on its own that says [lines: 3], with the number of "
         "writing lines needed. For a check box, start a list item with [ ]. Never print rows of underscores.")
FIGURE = """Where a drawing explains something better than words, add one figure, drawn by the app from this block:
```figure
type: steps
title: a short title
caption: one sentence that says what to notice
- first item
- second item
```
Types: steps (a process in order), cycle (a process that repeats), timeline (items as "1998: what happened"), \
bars (items as "Label: 12", with a line "unit: ..."), line (the same, over time), numberline (lines "from: 0", \
"to: 10", "step: 1", and items as marked points), dots (a dot plot: items as "7: 3", a value and \
how often it appears), scatter (two measures of the same things: items as "2, 14", with lines "x: ..." and "y: ..." that name the axes), fraction (items as "3/4"), tree (items indented under a parent), \
compare (a table of two columns as "left | right", with a line "heads: A | B"). Never draw numbers you made up: a \
chart needs real figures from the author's sources, or the word "example" in its title. Refer to each figure in the \
text just before it. No figure is better than one that only decorates."""

_NO_TICS = """Write like a person who knows the subject and respects the reader's time:
- Start each chapter in a different way (a scene, a problem, a question, a surprising detail, a plain statement). Never start with "In this chapter" or a definition.
- Stop when the last useful thing is said. No summary of what was just said, no "In conclusion", no pep talk.
- Prefer the exact detail to the general word: a measure, a tool, a name for the step, what it looks or sounds like when it goes wrong.
- Vary sentence length. Use active verbs. Cut "very", "really", "simply", "just", "in order to".
- Do not use these worn phrases: delve, tapestry, testament to, in today's fast-paced world, it's important to note, game-changer, unlock, unleash, elevate, embark on a journey, navigate the complexities, whether you're a ... or a ..., not only ... but also, "It's not X, it's Y".
- No groups of three adjectives or three short phrases in a row as a habit, and no dash in every paragraph."""

_STORY_TICS = """Write scenes, not summaries:
- Show what people do, say and notice. Give each scene a want, an obstacle and a change, and leave it early.
- Keep to the point of view and tense in the plan. Only that person's thoughts can be on the page.
- Dialogue sounds like speech: people interrupt, dodge and answer a different question. Use "said" or an action, not "exclaimed" or "opined". A new speaker starts a new paragraph.
- Use one exact sensory detail instead of three vague ones. No weather openings, no waking up, no looking in a mirror to describe a face.
- Do not name a feeling the scene already shows. Do not explain a joke, a clue or a theme.
- Do not use these worn phrases: a shiver ran down, let out a breath they didn't know they were holding, eyes widened, heart hammered, time stood still, little did they know, a mix of X and Y, something shifted.
- End a chapter on a change, a decision or a question, not on a moral."""


def _kinds() -> tuple[WrittenKind, ...]:
    return (
        WrittenKind(
            "nonfiction", "Non-fiction book", "Explains a subject, with a point of view.", BookType.NONFICTION_GUIDE,
            PROSE, (_length("short", "Short", 8, 1200, 60), _length("standard", "Standard", 10, 1800, 100),
                    _length("long", "Long", 14, 2500, 190)), "standard", "chapter",
            (FACTS, TERMS, EXAMPLES, FIGURES),
            """Plan an argument, not a list of topics. State in one sentence what the reader will believe or understand at the end that they do not now ("promise"). Each chapter answers one question that the chapter before it raised, and its "new_value" says what only that chapter gives. Put the most useful idea in the first third of the book. Leave out any chapter that could be a paragraph.""",
            """Make one clear point in each section and support it with a worked example, a comparison or a short true-to-life case marked as an example. Say how something works, not only that it does. Separate what is known from what you think, and say which is which. Meet the obvious objection. Define a term where it is first used, in the same sentence.""",
            ("Does every chapter make a point that a reader could repeat to a friend?",
             "Is anything stated as fact that needs a source, or that is an opinion?",
             "Where would a careful reader say 'how?' or 'says who?' and get no answer?",
             "Which passage repeats an earlier one, and which could be cut without loss?"),
            ("Clear and friendly", "Warm and personal", "Precise and professional", "Lively, with some humor"),
            "nonfiction", 8000, (6, 12), needs_sources=True, blocks=f"{BOXES}\n{FIGURE}",
            weights={ACCURACY: 1.4}),
        WrittenKind(
            "guide", "Practical guide", "Shows how to do something, step by step.", BookType.NONFICTION_GUIDE,
            PRACTICE, (_length("short", "Short", 8, 1000, 50), _length("standard", "Standard", 10, 1600, 95),
                       _length("long", "Long", 14, 2200, 170)), "standard", "chapter",
            (FACTS, TERMS, EXAMPLES, FIGURES),
            """Plan the book around what the reader does, in the order they do it, from the first decision to upkeep and putting mistakes right. Name what they need, what it costs in effort, and the usual point where people give up. Give one chapter to things that go wrong. Every chapter ends with something finished in the real world.""",
            """Give each task as numbered steps that start with a verb. Before the steps, say what is needed and roughly how long it takes; after them, say what a good result looks like and what the common mistake looks like. Give a reason for any step that people skip. Give amounts and sizes as ranges when they depend on the case, and say what they depend on. Put any safety point before the step it belongs to, in a Warning box.""",
            ("Could a beginner follow each set of steps without asking anyone?",
             "Is anything needed in a step that was not listed before it?",
             "Is every safety point placed before the step where it matters?",
             "Where does the text talk about doing instead of showing how?"),
            ("Clear and friendly", "Short and to the point", "Patient, for complete beginners",
             "Precise and professional"),
            "nonfiction", 6000, (4, 10), needs_sources=True, blocks=f"{BOXES}\n{LINES}\n{FIGURE}",
            weights={ACCURACY: 1.3, VISUAL: 1.2}),
        WrittenKind(
            "self_help", "Self-help book", "Helps the reader change a habit or a situation.",
            BookType.NONFICTION_GUIDE, PRACTICE,
            (_length("short", "Short", 8, 1200, 60), _length("standard", "Standard", 10, 1800, 100),
             _length("long", "Long", 12, 2500, 165)), "standard", "chapter",
            (FACTS, EXAMPLES, TERMS),
            """Start from one honest problem in the reader's own words. Give the book a single method with a plain name you made up, and let each chapter add one working part of it. Say early who the book is not for and when to see a doctor, therapist or adviser. Include one chapter on what to do after a bad week. Promise effort and practice, never a result.""",
            """Speak to one reader as an equal. Show a problem through a short made-up situation, say that it is made up, and give the person a real obstacle. After each idea give one small thing to try today, with what to do, when, and how to tell whether it helped. Allow for bad days. Do not diagnose, do not promise cures or results, do not claim that science proves something without a listed source, and do not invent clients or your own credentials.""",
            ("Is there one clear method, and does each chapter add a part to it?",
             "Is each exercise small, exact and possible on a bad day?",
             "Is there any promise of a result, a diagnosis or an invented success story?",
             "Does the tone blame the reader, or talk down to them?"),
            ("Warm and encouraging", "Calm and practical", "Direct, no fuss", "Gentle, with some humor"),
            "nonfiction", 8000, (5, 10), needs_sources=True, blocks=f"{BOXES}\n{LINES}",
            weights={AUDIENCE: 1.3}),
        WrittenKind(
            "business", "Business or professional book", "For work: running, selling, managing, a trade.",
            BookType.NONFICTION_GUIDE, PROSE,
            (_length("short", "Short", 8, 1400, 70), _length("standard", "Standard", 10, 2000, 110),
             _length("long", "Long", 12, 2800, 185)), "standard", "chapter",
            (FACTS, TERMS, EXAMPLES, FIGURES),
            """Name the decision or job the reader has on their desk, the size of business it is for, and what they will have at the end (a price list, a process, a plan). Order the chapters by the order of the work. Give each chapter one tool: a table to fill in, a checklist, a script or a calculation with an example. Say what the advice costs and when it does not apply.""",
            """Lead with the decision, then the reasoning. Work through one example business, marked as an example, with small round numbers that add up; show the sum. Give the exact words for a hard email or talk. Name the trade-off of every recommendation. No buzzwords (synergy, leverage as a verb, low-hanging fruit, move the needle). Do not name real companies as proof unless a listed source supports it. Point to a local adviser for tax and law.""",
            ("Does each chapter leave the reader with a tool they can use this week?",
             "Do all the example numbers add up, and are they marked as an example?",
             "Is every recommendation given with its cost and its limits?",
             "Which sentences are buzzwords and could be cut?"),
            ("Precise and professional", "Clear and friendly", "Direct, no fuss"),
            "nonfiction", 9000, (7, 13), needs_sources=True, blocks=f"{BOXES}\n{LINES}\n{FIGURE}",
            weights={ACCURACY: 1.4}),
        WrittenKind(
            "textbook", "Textbook or course book", "Teaches a subject in order, with practice and answers.",
            BookType.EDUCATIONAL, TEACHING,
            (_length("short", "Short", 6, 1500, 60), _length("standard", "Standard", 10, 2200, 130),
             _length("long", "Long", 14, 3000, 240)), "standard", "unit",
            (OBJECTIVES, TERMS, FACTS, EXAMPLES, FIGURES),
            """Say what the learner must already know. Give every unit two to four objectives with verbs that can be tested (explain, calculate, compare, identify), never "understand" or "know". Order the units so that nothing is used before it is taught. Plan for each unit: explanation, a worked example, practice from easy to hard, a short check. The last unit is "Answers", with a worked answer to every question of every unit.""",
            """Give every unit these ## sections in this order: Objectives; the teaching sections (two to four, each with a heading that says what is taught); Worked example; Practice; Check yourself; Key terms. Teach one idea at a time: say it plainly, show it in an example, then point out the usual mistake. In the worked example show every step and say why. Number the questions in Practice and Check yourself from 1 within the unit. A multiple choice question has options a) to d) with exactly one right answer. Do not print answers in the unit: they belong in the last unit. In the Answers unit give a ## heading for each unit with its title, then ### Practice and ### Check yourself, and number each answer like its question, with the working. Check every calculation twice.""",
            ("Does each objective have teaching, practice and a question that tests it?",
             "Is every answer right, and does each question have exactly one answer entry?",
             "Is any term or method used before it is explained?",
             "Is the jump between two examples or exercises too big?"),
            ("Clear and patient", "Precise and academic", "Friendly, for self-study"),
            "textbook", 7000, (5, 12), needs_sources=True, blocks=f"{BOXES}\n{LINES}\n{FIGURE}",
            weights={ACCURACY: 1.6, VISUAL: 1.2}),
        WrittenKind(
            "workbook", "Workbook", "Exercises the reader fills in, with room to write.", BookType.WORKBOOK,
            PRACTICE, (_length("short", "Short", 8, 600, 60), _length("standard", "Standard", 12, 800, 110),
                       _length("long", "Long", 16, 1000, 170)), "standard", "unit",
            (OBJECTIVES, EXAMPLES, FACTS),
            """Plan a path from a first easy win to something the reader could not do before. Each unit works on one skill or question and has one main exercise, a filled-in example and a way for the reader to check their own progress. Vary the exercises: tables to fill in, sorting, rating, short answers, a plan for the week. If the exercises have right answers, make the last unit "Answers"; if they are personal, say so in the first unit.""",
            """Keep the explanation under a third of the unit. Say what the exercise is for, how long it takes and what to do, in steps that start with a verb. Show one filled-in example marked as an example, then leave room for the reader: [lines: 4], check boxes, or a table with empty cells (write "| | |" rows). End with two or three questions that help the reader see what changed. Number exercises 1, 2, 3 within the unit.""",
            ("Does each exercise say exactly what to do and give enough room to do it?",
             "Is there a filled-in example wherever the task is new?",
             "Do the exercises build on each other, or do they repeat the same task?",
             "If there are right answers, is each one given and correct?"),
            ("Warm and encouraging", "Clear and friendly", "Short and to the point"),
            "workbook", 3500, (4, 9), blocks=f"{BOXES}\n{LINES}\n{FIGURE}", weights={VISUAL: 1.2}),
        WrittenKind(
            "novel", "Novel or novella", "One long story.", BookType.NONFICTION_GUIDE, FICTION,
            (_length("short", "Novella", 12, 1800, 95), _length("standard", "Short novel", 20, 2500, 215),
             _length("long", "Novel", 30, 2800, 360)), "short", "chapter",
            (CHARACTERS, SETTING, THREADS),
            """Build the story on what the main character wants, what stands in the way and what it costs. Give the main character a want, a fear and a wrong belief that the story tests. Plan a disturbance in chapter 1, a point of no return near a quarter, a reversal near the middle, a lowest point near three quarters, and an ending that follows from a choice, not luck. Each chapter's "objective" says what changes in it. Make every clue or promise pay off, and list these in "threads" with the chapters. Use fresh names that do not start with the same letter; avoid the usual AI names (Elara, Thorne, Lily, Sarah Chen, Whispering Woods, Eldoria).""",
            _STORY_TICS + "\n- Separate scenes with a line that holds only ***.\n- Keep every fact in the plan and the notes: ages, looks, places, dates, who knows what.",
            ("Does each chapter change something for the main character?",
             "Does anyone know, own or look like something that contradicts an earlier page?",
             "Where does the story explain what the scene already shows?",
             "Do the characters sound different from each other with the names covered?",
             "Which scene could go without the reader missing it?"),
            ("Close and natural", "Light and funny", "Tense and quick", "Quiet and literary"),
            "novel", 15000, (2, 9), weights={ACCURACY: 0.5, VISUAL: 0.6}),
        WrittenKind(
            "stories", "Short stories", "A collection of separate stories.", BookType.NONFICTION_GUIDE, FICTION,
            (_length("short", "Short", 6, 1800, 55), _length("standard", "Standard", 10, 2200, 105),
             _length("long", "Long", 14, 2800, 180)), "short", "story",
            (CHARACTERS, SETTING, THREADS),
            """Plan separate stories that share one thread (a place, a question, an object, a season). Each has its own main character, problem and turn, and no two end the same way. Put a strong one first and the strongest last. Each story's "objective" says what changes in it. Use fresh names; avoid the usual AI names (Elara, Thorne, Lily, Sarah Chen, Whispering Woods).""",
            _STORY_TICS + "\n- Start as close to the turn as you can. One main event, few people.\n- Separate scenes with a line that holds only ***.",
            ("Does each story turn on a choice or a discovery?",
             "Do two stories have the same shape or the same ending?",
             "Where does a story explain itself?",
             "Is every detail either used or cut?"),
            ("Close and natural", "Light and funny", "Dark and strange", "Quiet and literary"),
            "stories", 8000, (2, 9), weights={ACCURACY: 0.5, VISUAL: 0.6}),
        WrittenKind(
            "childrens", "Children's picture story", "A story to read aloud, with a picture on every spread.",
            BookType.CHILDRENS_STORY, CHILDREN,
            (_length("short", "Ages 2 to 5", 12, 25, 28, "pages"), _length("standard", "Ages 4 to 7", 14, 45, 32, "pages"),
             _length("long", "Ages 6 to 8", 16, 90, 36, "pages")), "standard", "page",
            (CHARACTERS, SETTING, PICTURES),
            """One child-sized problem, solved by the child or animal itself, not by a grown-up. The wish is clear by page 2, it goes wrong at least twice, and the last page answers the first. Use a phrase that comes back and that a child can join in with. Each "chapter" is one page of the printed book: its title is a short label for you (it is not printed), and "picture" says what the picture shows: who, where, doing what, and the mood. Give each character two or three simple marks that never change (a red scarf, one bent ear) so the pictures match. Set "age_range". Nothing scary, no danger a child could copy.""",
            """Write only the words printed on the page, for reading aloud: short sentences, sounds and rhythm, a verb a child can act out, and at least one line that makes the listener want to turn the page. Let the picture show what the words need not say. No lesson stated at the end. Do not describe the picture and do not write notes to an illustrator.""",
            ("Can it be read aloud without stumbling?",
             "Does the child solve the problem?",
             "Is each word right for the age, and is a new word clear from the story?",
             "Does each page add something new for the picture to show?"),
            ("Playful, with a phrase that repeats", "Gentle and calm, for bedtime", "Funny and silly", "Rhyming"),
            "childrens", 250, (0, 3), weights={VISUAL: 2.0, ACCURACY: 0.4, AUDIENCE: 1.5}),
        WrittenKind(
            "activity", "Activity book (words)", "Riddles, quizzes, word games and small tasks.",
            BookType.ACTIVITY_BOOK, PRACTICE,
            (_length("short", "Short", 6, 500, 40), _length("standard", "Standard", 10, 600, 70),
             _length("long", "Long", 14, 700, 105)), "standard", "section",
            (EXAMPLES, PICTURES),
            """Plan sections that each hold one kind of activity (riddles, true or false, word scrambles, odd one out, codes, what am I, number puzzles) on the book's theme, from easy to hard, with a change of pace between them. Use only activities that work with printed words and room to write: coloring, mazes and word searches are made on the app's own pages. Set "age_range". The last section is "Answers", in the same order.""",
            """Say how each activity works in one or two short sentences and show one solved example. Number the items from 1 in each section. Leave room to write with [lines: 1] where needed. Write a word scramble as "TAC = ____" using exactly the letters of the answer. Do not print answers beside the questions. In the Answers section give a ## heading with each section's title, then the numbered answers. Solve every item yourself before you write its answer.""",
            ("Does every item have exactly one right answer, and is it the one in the answers?",
             "Would a child know what to do without help?",
             "Are any two items the same trick?",
             "Is it on the theme, or could it be in any book?"),
            ("Playful", "Clear and simple", "Funny and silly"),
            "workbook", 1800, (1, 6), blocks=LINES, weights={ACCURACY: 1.6, AUDIENCE: 1.4}),
        WrittenKind(
            "reference", "Reference book", "Entries to look things up in: a glossary, a field guide, a handbook.",
            BookType.NONFICTION_GUIDE, REFERENCE,
            (_length("short", "Short", 6, 1200, 45), _length("standard", "Standard", 10, 1800, 100),
             _length("long", "Long", 14, 2500, 190)), "standard", "section",
            (TERMS, FACTS, FIGURES),
            """Plan how the reader looks something up: by letter, by place, by problem or by type. Each section holds entries of the same kind. Decide the fixed parts of an entry (what it is, how to recognise it, use, common confusion, see also) and list them in "entry_parts". Say what is left out. The first section is a short guide to using the book.""",
            """Write each entry as a ### heading with the name, then the same parts in the same order and with the same labels in bold, as in the plan. First line: what it is, in one plain sentence that makes sense alone. Keep entries within a section in alphabetical order unless the plan says otherwise. End with "See also:" and the exact names of other entries in this book. No introductions between entries.""",
            ("Does every entry have the same parts in the same order?",
             "Does each 'See also' name an entry that exists?",
             "Would the first line alone answer a quick question?",
             "What would a reader look up and not find?"),
            ("Precise and plain", "Friendly and brief"),
            "reference", 6000, (6, 13), needs_sources=True, blocks=FIGURE, weights={ACCURACY: 1.6, STRUCTURE: 1.3}),
        WrittenKind(
            "journal", "Guided journal (words)", "Questions and prompts with room to write.",
            BookType.JOURNAL_PLANNER, PRACTICE,
            (_length("short", "Short", 8, 300, 50), _length("standard", "Standard", 12, 350, 90),
             _length("long", "Long", 16, 400, 130)), "standard", "section",
            (EXAMPLES,),
            """Plan a path through the subject, from easy and concrete questions to deeper ones, then to a plan. Give each section one idea and a different way to respond (a list, a letter, a rating, a memory, a small dare). No question may appear twice, even in other words.""",
            """Open the section with at most 80 words. Then give the prompts, each with room to write: [lines: 6] or more after a question that needs thought. Ask for one exact thing (a day, a person, a sentence somebody said) instead of "How do you feel about". Do not answer for the reader. No diagnoses and no promises.""",
            ("Could any two prompts get the same answer?",
             "Is each prompt exact enough to start writing at once?",
             "Is there enough room after each prompt?"),
            ("Warm and calm", "Playful", "Direct, no fuss"),
            "workbook", 1500, (3, 8), blocks=LINES, weights={ACCURACY: 0.5}),
    )


KINDS: dict[str, WrittenKind] = {k.key: k for k in _kinds()}

# What a book made before v0.37 is read as. Its files and approvals do not change.
FOR_TYPE: dict[BookType, str] = {
    BookType.NONFICTION_GUIDE: "nonfiction", BookType.EDUCATIONAL: "textbook", BookType.WORKBOOK: "workbook",
    BookType.CHILDRENS_STORY: "childrens", BookType.ACTIVITY_BOOK: "activity", BookType.JOURNAL_PLANNER: "journal"}


@dataclass(frozen=True)
class MadeKind:
    """A kind of book the app draws itself, on its own page (makers.kinds): shown in the same list."""

    key: str
    label: str
    hint: str
    page_key: str


MADE_KINDS: tuple[MadeKind, ...] = (
    MadeKind("made:word_search", "Word search book", "The app hides the words and prints the answers.", "puzzle-book"),
    MadeKind("made:puzzle", "Sudoku or maze book", "Every puzzle is solved by the app before it is printed.",
             "puzzle-book"),
    MadeKind("made:coloring", "Coloring book", "Patterns drawn by the app.", "coloring-book"),
    MadeKind("made:journal", "Journal, log book or planner", "Designed pages for any readers.", "journal-maker"),
    MadeKind("made:tracing", "Tracing book", "Lines, letters and numbers for small children.", "tracing-book"),
    MadeKind("made:why", "Fun facts, Why or Would you rather", "One idea on every page, with pictures.", "why-book"),
)
MADE: dict[str, MadeKind] = {k.key: k for k in MADE_KINDS}


def get(key: str) -> WrittenKind:
    try:
        return KINDS[key]
    except KeyError:
        raise ValueError(f"Unknown kind of book '{key}'") from None


def for_type(book_type: BookType | None) -> WrittenKind:
    return KINDS[FOR_TYPE.get(book_type, "nonfiction")] if book_type else KINDS["nonfiction"]


def parse(value: object) -> str | None:
    """The kind an answer names ("Self-help book", "SELF_HELP", "novel"), or None."""
    text = " ".join(str(value or "").lower().replace("_", " ").replace("-", " ").replace("'", "").split())
    if not text:
        return None
    for kind in KINDS.values():
        names = {kind.key.replace("_", " "), kind.label.lower().replace("-", " ").replace("'", "")}
        if text in names:
            return kind.key
    for old, key in FOR_TYPE.items():
        if text == old.value.lower().replace("_", " "):
            return key
    return None
