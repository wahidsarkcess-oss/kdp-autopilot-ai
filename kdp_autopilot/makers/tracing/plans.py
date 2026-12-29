"""What goes in a tracing book: its parts, the ready-made books, and the words on the letter, number and word pages.

The order follows how children usually learn to write: straight lines first, then curves, closed shapes, capital
letters, small letters, numbers and first words. It is the plan of the owner's own workbook "Wiggle Lines to First
Words", now with every page drawn.
"""

from __future__ import annotations

from dataclasses import dataclass

LINES, CURVES, SHAPES, CAPITALS = "lines", "curves", "shapes", "capitals"
SMALL, NUMBERS, TEENS, MATCHING, WORDS, WORD_PAGES, WRITING = ("small", "numbers", "teens", "matching", "words",
                                                               "word_pages", "writing")


@dataclass(frozen=True)
class Part:
    key: str
    label: str  # on the app's page
    title: str  # on the progress page of the book
    icon: str  # its picture there, or a letter
    pages: tuple[str, ...]  # page keys, in order


# --- letters: letter, word, picture, strokes, what to say ------------------------------------------------

CAPITAL_WORDS: dict[str, tuple[str, str, tuple[str, ...], str]] = {
    "A": ("Apple", "apple", ("Slide down to the left.", "Slide down to the right.", "Go across."),
          "Slide, slide, across!"),
    "B": ("Ball", "ball", ("Go straight down.", "From the top, round to the middle.",
                           "From the middle, round to the bottom."), "Down, then two big bumps."),
    "C": ("Cat", "cat", ("Curve up, round to the left and down.",), "Round like a big open mouth."),
    "D": ("Dog", "dog", ("Go straight down.", "From the top, one big curve to the bottom."),
          "Down, then a big round tummy."),
    "E": ("Elephant", "elephant", ("Go down.", "Across the top.", "Across the middle.", "Across the bottom."),
          "Down, across, across, across."),
    "F": ("Fish", "fish", ("Go down.", "Across the top.", "Across the middle."), "Like E without its bottom line."),
    "G": ("Goat", "goat", ("Curve round like C and a little way up.", "Go across to the left."),
          "Make a C, then add a little shelf."),
    "H": ("House", "house", ("Go down.", "Go down again.", "Across the middle."), "Down, down, across, like a bridge."),
    "I": ("Ice cream", "ice cream", ("Go down.", "Across the top.", "Across the bottom."), "Down, then a hat and shoes."),
    "J": ("Jellyfish", "jellyfish", ("Go down, then curve round to the left.",), "Down and hook round."),
    "K": ("Kite", "kite", ("Go down.", "Slide in to the middle.", "Slide out to the bottom."), "Down, slide in, slide out."),
    "L": ("Lion", "lion", ("Go down.", "Across the bottom."), "Down and across."),
    "M": ("Moon", "moon", ("Go down.", "From the top, slide down and slide up.", "Go down."),
          "Down, slide down, slide up, down."),
    "N": ("Nest", "nest", ("Go down.", "From the top, slide down to the right.", "Go straight up."), "Down, slide, up."),
    "O": ("Orange", "orange", ("Start at the top. Go round to the left, all the way back.",), "Round and round, back home."),
    "P": ("Penguin", "penguin", ("Go down.", "From the top, curve round to the middle."), "Down and one bump at the top."),
    "Q": ("Queen", "queen", ("Make an O.", "Add a short slanted tail."), "O with a little tail."),
    "R": ("Rabbit", "rabbit", ("Go down.", "From the top, curve round to the middle.", "Slide down to the right."),
          "Down, bump, kick!"),
    "S": ("Sun", "sun", ("Curve to the left, then to the right, then back to the left.",), "Curve one way, then the other, like a snake."),
    "T": ("Turtle", "turtle", ("Across the top.", "From the middle, go straight down."), "Across, then down the middle."),
    "U": ("Umbrella", "umbrella", ("Go down, curve round at the bottom, then go up.",), "Down, round and up, like a cup."),
    "V": ("Van", "van", ("Slide down to the point, then slide back up.",), "Down to the point and up."),
    "W": ("Whale", "whale", ("Slide down, up, down, up.",), "Down, up, down, up, like two Vs."),
    "X": ("Xylophone", "xylophone", ("Slide down to the right.", "Slide down to the left."), "Slide one way, then cross it."),
    "Y": ("Yo-yo", "yo-yo", ("Slide down to the middle.", "Slide down from the other side.", "Go straight down."),
          "Slide, slide, then down."),
    "Z": ("Zebra", "zebra", ("Across, slide down to the left, across.",), "Across, zoom down, across."),
}
SMALL_WORDS: dict[str, tuple[str, str, tuple[str, ...], str]] = {
    "a": ("ant", "ant", ("Curve round like c, go up, then straight down.",), "Round, up and down."),
    "b": ("butterfly", "butterfly", ("Go down tall, back up halfway, then round.",), "Down tall, up and round."),
    "c": ("car", "car", ("Start just under the middle line. Curve round to the left.",), "A little curve."),
    "d": ("duck", "duck", ("Curve round like c, go up tall, then all the way down.",), "Round, up tall, down."),
    "e": ("egg", "egg", ("Go across, then curve up and round.",), "Across, then round."),
    "f": ("frog", "frog", ("Curve over and go down.", "Go across."), "Hook over, down, cross."),
    "g": ("grapes", "grapes", ("Curve round like c, go up, then down and hook to the left.",), "Round, up, down and hook."),
    "h": ("hat", "hat", ("Go down tall, back up halfway, then over and down.",), "Down tall, up, over the hill."),
    "i": ("insect", "beetle", ("Go down.", "Add a dot on top."), "Down, then a dot."),
    "j": ("jam", "jam", ("Go down and hook to the left.", "Add a dot on top."), "Down, hook, dot."),
    "k": ("key", "key", ("Go down tall.", "Slide in, then slide out."), "Down tall, in, out."),
    "l": ("leaf", "leaf", ("Go straight down from the top line.",), "One tall line."),
    "m": ("monkey", "monkey", ("Go down, up, over a hill, up, over a hill.",), "Down, hill, hill."),
    "n": ("net", "net", ("Go down, back up, then over one hill.",), "Down, up, one hill."),
    "o": ("owl", "owl", ("Start at the middle line. Go round to the left and close.",), "Round and close."),
    "p": ("pig", "pig", ("Go down deep, back up, then round to close.",), "Down deep, up and round."),
    "q": ("quilt", "quilt", ("Curve round like c, go up, then straight down deep.",), "Round, up, down deep."),
    "r": ("rainbow", "rainbow", ("Go down, back up, then a small curve over.",), "Down, up and over a little."),
    "s": ("star", "star", ("Curve to the left, then to the right, then left.",), "A tiny snake."),
    "t": ("train", "train", ("Go down.", "Go across."), "Down, then cross."),
    "u": ("up", "up arrow", ("Go down, curve round, go up, then straight down.",), "Down, round, up and down."),
    "v": ("violin", "violin", ("Slide down, then slide up.",), "Down and up."),
    "w": ("watermelon", "watermelon", ("Slide down, up, down, up.",), "Down, up, down, up."),
    "x": ("fox", "fox", ("Slide down to the right.", "Slide down to the left."), "Few words start with x, but fox ends with x!"),
    "y": ("yarn", "yarn", ("Slide down to the line.", "Slide down long, below the line."), "Short slide, long slide."),
    "z": ("zipper", "zipper", ("Go across, slide down to the left, go across.",), "Across, zoom, across."),
}
# number: name, picture to count, strokes, what to say
NUMBER_WORDS: dict[int, tuple[str, str, tuple[str, ...], str]] = {
    0: ("zero", "empty nest", ("Start at the top. Go round to the left and back up.",),
        "Zero means none at all. How many eggs are in the nest? Zero!"),
    1: ("one", "sun", ("Go straight down.",), "One tall line. Count the sun: one!"),
    2: ("two", "shoe", ("Curve round to the right, slide down, then go across.",), "Round, slide, across. One, two shoes!"),
    3: ("three", "balloon", ("Curve round to the middle, then round again to the bottom.",),
        "Two bumps! Count the balloons."),
    4: ("four", "duck", ("Go down, then across.", "Go straight down through the line."), "Down, across, then down again. Count the ducks."),
    5: ("five", "star", ("Go down, then round the tummy.", "Add a hat across the top."), "Down, round tummy, then the hat! Count the stars."),
    6: ("six", "apple", ("Curve down to the left and round into a loop.",), "Curve down and curl up. Count the apples."),
    7: ("seven", "ladybird", ("Go across the top, then slide down.",), "Across and slide. Count the ladybugs."),
    8: ("eight", "fish", ("Make an S, then go back up to close it.",), "Make a snake, then go home. Count the fish."),
    9: ("nine", "button", ("Make a small circle to the left, then go straight down.",), "A balloon on a stick. Count the buttons."),
    10: ("ten", "flower", ("Write a 1.", "Write a 0 next to it."), "Ten has two numbers: one and zero. Count the flowers."),
}
TEEN_NAMES = {11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen", 17: "seventeen",
              18: "eighteen", 19: "nineteen", 20: "twenty"}
# First words, from three letters to five. (word, picture)
WORD_LIST: tuple[tuple[str, str], ...] = (
    ("cat", "cat"), ("dog", "dog"), ("sun", "sun"), ("hat", "hat"), ("pig", "pig"), ("bus", "bus"), ("bed", "bed"),
    ("cup", "cup"), ("fox", "fox"), ("net", "net"), ("van", "van"), ("jam", "jam"), ("bee", "bee"), ("ant", "ant"),
    ("egg", "egg"), ("owl", "owl"), ("key", "key"), ("car", "car"), ("fish", "fish"), ("duck", "duck"),
    ("frog", "frog"), ("ball", "ball"), ("bell", "bell"), ("sock", "sock"), ("shoe", "shoe"), ("boat", "boat"),
    ("moon", "moon"), ("star", "star"), ("tree", "tree"), ("leaf", "leaf"), ("kite", "kite"), ("cake", "cake"),
    ("lion", "lion"), ("apple", "apple"), ("house", "house"), ("train", "train"))

LINE_PAGES = ("across", "raindrops", "slides", "kites", "crosses", "grass", "trees", "stop_go", "fence", "ladders", "garage",
              "line_challenge")
CURVE_PAGES = ("rainbow", "smiles", "waves", "zigzags", "hops", "loops", "bubbles", "spirals", "bounces", "bee_path",
               "garden_path", "patterns")
SHAPE_PAGES = ("circles", "squares", "triangles", "rectangles", "ovals", "stars", "shape_match", "shape_house")
FRONT = ("title", "copyright", "welcome", "how_to", "tap_dots", "progress")
END = ("certificate", "grown_ups")

PARTS: dict[str, Part] = {p.key: p for p in (
    Part(LINES, "Straight lines (12 pages)", "Lines", "pencil", LINE_PAGES),
    Part(CURVES, "Curves, waves and paths (12 pages)", "Curves", "boat", CURVE_PAGES),
    Part(SHAPES, "Shapes (8 pages)", "Shapes", "star", SHAPE_PAGES),
    Part(CAPITALS, "Capital letters A to Z (26 pages)", "A B C", "A", tuple(f"capital:{c}" for c in CAPITAL_WORDS)),
    Part(SMALL, "Small letters a to z (26 pages)", "a b c", "a", tuple(f"small:{c}" for c in SMALL_WORDS)),
    Part(NUMBERS, "Numbers 0 to 10 (11 pages)", "0 to 10", "1", tuple(f"number:{n}" for n in NUMBER_WORDS)),
    Part(TEENS, "Numbers 11 to 20 (10 pages)", "11 to 20", "11", tuple(f"teen:{n}" for n in TEEN_NAMES)),
    Part(MATCHING, "Letter matching (2 pages)", "Match", "key", ("letter_pairs", "missing_letters")),
    Part(WORDS, "First words: cat, dog, sun and hat (2 pages)", "Words", "cat", ("trace_words", "copy_words")),
    Part(WORD_PAGES, "First words, one on each page (36 pages)", "Words", "cat",
         tuple(f"word:{w}" for w, _ in WORD_LIST)),
    Part(WRITING, "My first writing page (1 page)", "Writing", "trophy", ("my_favorite",)),
)}


@dataclass(frozen=True)
class Preset:
    key: str
    label: str
    about: str  # what it is and who it is for, on the app's page
    title: str
    subtitle: str
    ages: tuple[int, int]
    parts: tuple[str, ...]
    look: str  # cover color
    pictures: tuple[str, ...]  # on the cover, the biggest first
    sample: str  # letters or numbers traced on the cover
    keywords: tuple[str, ...]
    categories: tuple[str, ...]


_ACTIVITY = "Children's Books > Activities, Crafts & Games > Activity Books"
_EARLY = "Children's Books > Early Learning > Basic Concepts"

PRESETS: dict[str, Preset] = {p.key: p for p in (
    Preset("workbook", "The full workbook: lines to first words",
           "Everything a beginner needs, in order: lines, curves, shapes, capital and small letters, numbers and first "
           "words. This is your Wiggle Lines plan with every page drawn. For ages 3 to 5.",
           "Wiggle Lines to First Words",
           "A Step-by-Step Pencil Control, Tracing and Early Writing Workbook for Kids Ages 3-5", (3, 5),
           (LINES, CURVES, SHAPES, CAPITALS, SMALL, NUMBERS, MATCHING, WORDS, WRITING), "sky",
           ("pencil cheering", "caterpillar", "cat", "apple", "star", "bee"), "Aa 1",
           ("tracing book for kids ages 3-5", "pencil control workbook preschool", "letter tracing for preschoolers",
            "learn to write alphabet and numbers", "pre k handwriting practice", "line and shape tracing toddlers",
            "kindergarten readiness workbook"),
           (f"{_EARLY} > Alphabet", f"{_EARLY} > Handwriting", _ACTIVITY)),
    Preset("lines", "Lines, curves and shapes",
           "The very first pencil book, before letters: 32 pages of lines, waves, loops and shapes with friendly "
           "pictures. For ages 2 to 4.",
           "Start at the Dot: Lines and Shapes", "A First Pencil Control and Tracing Workbook for Kids Ages 2-4", (2, 4),
           (LINES, CURVES, SHAPES), "sun",
           ("pencil cheering", "bee", "snail", "boat", "frog", "rainbow"), "",
           ("line tracing for toddlers 2-4", "pencil control workbook", "pre writing workbook preschool",
            "shape tracing book for kids", "first tracing book ages 2-4", "fine motor skills activity book",
            "tracing lines and curves"),
           (f"{_EARLY} > Handwriting", f"{_EARLY} > Sizes & Shapes", _ACTIVITY)),
    Preset("letters", "ABC letters, big and small",
           "One page for every capital letter and every small letter, each with a big letter to finger trace, three rows "
           "to write and a picture to color. For ages 3 to 6.",
           "Start at the Dot: Letters A to Z", "A Letter Tracing Workbook with Capital and Small Letters for Kids Ages 3-6", (3, 6),
           (CAPITALS, SMALL, MATCHING), "grape",
           ("lion", "apple", "butterfly", "fish", "elephant", "cat"), "Abc",
           ("letter tracing book for preschoolers", "alphabet handwriting practice ages 3-5", "learn to write letters",
            "abc tracing workbook kids", "uppercase and lowercase tracing", "pre k writing workbook",
            "kindergarten handwriting book"),
           (f"{_EARLY} > Alphabet", f"{_EARLY} > Handwriting", _ACTIVITY)),
    Preset("numbers", "Numbers 0 to 20",
           "One page for every number, with things to count, rows to trace and boxes to color. For ages 3 to 5.",
           "Start at the Dot: Numbers 0 to 20", "A Number Tracing and Counting Workbook for Kids Ages 3-5", (3, 5),
           (NUMBERS, TEENS), "leaf",
           ("ladybird", "balloon", "duck", "star", "flower", "apple"), "123",
           ("number tracing book for preschoolers", "learn to write numbers 0-20", "counting workbook ages 3-5",
            "math workbook preschool", "number practice for kids", "trace numbers and count", "pre k math activity book"),
           (f"{_EARLY} > Counting & Numbers", f"{_EARLY} > Handwriting", _ACTIVITY)),
    Preset("words", "First words",
           "36 short words, each with a picture to color, rows to trace and copy, and a small word hunt. For ages 4 to 6, "
           "after the letters.",
           "Start at the Dot: First Words", "A Tracing Workbook with 36 Easy Words to Write and Color for Kids Ages 4-6", (4, 6),
           (WORD_PAGES,), "berry",
           ("fox", "cat", "sun", "train", "cake", "frog"), "cat",
           ("sight word tracing book", "first words handwriting practice", "trace and write words ages 4-6",
            "kindergarten writing workbook", "learn to write words for kids", "word tracing for preschoolers",
            "beginner handwriting book"),
           (f"{_EARLY} > First Words", f"{_EARLY} > Handwriting", _ACTIVITY)),
)}


def get_preset(key: str) -> Preset:
    try:
        return PRESETS[key]
    except KeyError:
        raise ValueError(f"Unknown tracing book '{key}'") from None


def content_pages(parts: tuple[str, ...]) -> list[tuple[str, str]]:
    """(part, page) of every practice page, in the order they are learned whatever order the parts were picked in."""
    return [(key, page) for key, part in PARTS.items() if key in parts for page in part.pages]


def ordered(parts: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(key for key in PARTS if key in parts)
