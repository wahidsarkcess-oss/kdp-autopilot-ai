"""KDP listings for pattern coloring books: the first draft and the checks.

A coloring book has no chapters or text, so the text-originality and
"matches the manuscript" checks of a written book do not apply. What stays:
KDP's rules for the title, author, keywords, categories, description and
prices, the claim, trademark and competitor-name screens, and the owner's own
rights and AI checklists. The specifications come from the book's last
made files (trim, paper, page count), and the description is checked against
the book's real design count, page count and detail level.

Coloring books are sold here as paperbacks only: the pages are meant to be
colored on paper, and the app makes no Kindle file for them.

Nothing here contacts Amazon or KDP. Like every check in this app, these are
rule-based screens; they do not replace KDP's own review or predict sales.
"""

from __future__ import annotations

import html
import math
import re
from dataclasses import dataclass, field, replace

from kdp_autopilot.domain.enums import AIDisclosure, CheckStatus, ListingCheckGroup, PaperType, RightsBasis
from kdp_autopilot.listing.draft import Draft
from kdp_autopilot.listing.model import AI_LABELS, BuildInfo, CompetitorInfo, ListingContext, ListingData
from kdp_autopilot.listing.rules import ListingRules, median_price, minimum_paperback_price
from kdp_autopilot.listing.validate import (
    ListingCheck,
    _d,
    _m,
    _result,
    check_author,
    check_categories,
    check_description_rules,
    check_keywords,
    check_market,
    check_prices,
    check_reading_age,
    description_text,
)
from kdp_autopilot.quality.text import normalize

# The rights checklist for a coloring book drawn by the app's own pattern engine.
COLORING_RIGHTS_CHECKLIST: tuple[tuple[str, str], ...] = (
    ("hold_rights", "I hold the publishing rights to this book. Its designs were drawn by this app's own pattern "
                    "engine on my computer, and I added no one else's pictures."),
    ("cover_rights", "The cover uses only the app's pattern art, its built-in font and words I wrote."),
    ("no_trademarks", "The title, cover and description use no brand names, characters or trademarks I have no "
                      "permission to use."),
    ("not_misleading", "The title, author name, description and keywords do not mislead buyers about what is "
                       "inside."),
)

# Shown next to the AI questions. A statement about how this app works, not advice on KDP's wording.
AI_NOTE = ("KDP asks whether the text, images or translations were made with AI tools. This app draws the "
           "designs and the cover art with its own pattern code (shapes, lines and random numbers), not with an "
           "AI image tool. The draft description comes from a fixed template, not from AI. You choose the answers; "
           "read KDP's own explanation on its website before you answer there.")
LOW_CONTENT_NOTE = ("KDP's help pages say activity books such as coloring books are generally not "
                    "'low-content' books, so leave KDP's low-content box unticked. That also keeps KDP's free ISBN "
                    "available. Check KDP's current help page if you are unsure.")

DESIGN_CLAIM = re.compile(r"\b(\d{1,4})\s+(?:\w+\s+){0,3}?(designs?|patterns?|pictures?|illustrations?|"
                          r"coloring pages?|pages?)\b", re.I)
SIZE_PHRASE = re.compile(r"\b\d+(?:\.\d+)?\s*[x\u00d7]\s*\d+(?:\.\d+)?(?:\s*(?:inch(?:es)?|in\b\.?|\"))?", re.I)
KINDLE_WORDS = re.compile(r"\b(kindle|e-?book|digital download|printable|pdf download)\b", re.I)
LEVEL_WORDS = {
    "easy": re.compile(r"\b(intricate|highly detailed|advanced|expert)\b", re.I),
    "medium": re.compile(r"\b(expert level)\b", re.I),
    "detailed": re.compile(r"\b(toddlers?|preschool(?:ers)?|big simple shapes|beginners?|ages? [1-4]\b)", re.I),
}
LEVEL_PHRASES = {
    "easy": "Big shapes and bold lines, a good choice for beginners and younger colorists.",
    "medium": "A relaxing amount of detail for teens and adults.",
    "detailed": "Fine lines and small shapes for patient, relaxing coloring.",
}


def ai_items(ai_text: AIDisclosure, ai_images: AIDisclosure) -> tuple[tuple[str, str], ...]:
    """The AI answers the owner will give on KDP. A coloring book has no translation."""
    return (
        ("ai_text", f"On KDP I will answer that the text is: {AI_LABELS.get(ai_text, ai_text.value)}."),
        ("ai_images", f"On KDP I will answer that the images are: {AI_LABELS.get(ai_images, ai_images.value)}."),
        ("ai_translation", "On KDP I will answer that there is no translation (this book is not translated)."),
    )


class ColoringListingData(ListingData):
    """A coloring book listing: the written-book fields plus the AI answers, which live here, not in Quality
    Control, because a coloring book has no manuscript."""

    sell_kindle: bool = False
    ai_text: AIDisclosure = AIDisclosure.NONE
    ai_images: AIDisclosure = AIDisclosure.NONE


@dataclass(frozen=True)
class ColoringFacts:
    """What a coloring book listing is checked against, from the book and its last made files."""

    title: str
    subtitle: str | None
    author: str
    style_labels: tuple[str, ...]  # e.g. ("Mandalas", "Geometric tiles")
    level: str  # easy / medium / detailed
    level_label: str
    designs: int
    trim_key: str
    paper: PaperType
    built: bool  # files made for the current details and designs
    build_passed: bool  # the file checks after making had no FAIL
    files_ok: bool  # every made file present and unchanged
    page_count: int = 0
    spine_width_in: float = 0.0
    competitors: tuple[CompetitorInfo, ...] = ()
    trademarks: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def style_words(self) -> list[str]:
        return [s.split(" - ")[0].strip().lower() for s in self.style_labels]


def _vocabulary(facts: ColoringFacts) -> str:
    """Words that describe this book honestly. Keywords and the description are compared with them."""
    words = ["coloring book", "coloring pages", "color", "colouring", "designs", "patterns", "relaxing",
             "relaxation", "calm", "mindful", "creative", "art", "activity", "hobby", "gift", "single sided",
             "one sided", "blank back", "paperback", "large", "pages", "adult", "adults", "grown ups", "teens",
             facts.level, facts.level_label]
    words += facts.style_labels
    styles = " ".join(facts.style_words)
    if "mandala" in styles:
        words += ["mandala", "mandalas", "flower", "floral", "circle", "symmetry", "meditation"]
    if "geometric" in styles:
        words += ["geometric", "geometry", "shapes", "tiles", "abstract", "mosaic", "kaleidoscope"]
    if "doodle" in styles:
        words += ["doodle", "doodles", "zen", "swirls", "abstract", "fun", "whimsical"]
    if "quilt" in styles:
        words += ["quilt", "quilts", "quilting", "blocks", "squares", "patchwork", "geometric"]
    if facts.level == "easy":
        words += ["easy", "simple", "bold", "big", "beginner", "beginners", "kids", "children", "seniors"]
    if facts.level == "detailed":
        words += ["detailed", "intricate", "advanced", "fine"]
    return " ".join(words)


def context_for(facts: ColoringFacts, data: ColoringListingData | None = None) -> ListingContext:
    """A listing context the shared checks understand. There are no chapters and no manuscript text."""
    build = BuildInfo(build_id=0, trim_key=facts.trim_key, paper=facts.paper, bleed=False,
                      page_count=facts.page_count, spine_width_in=facts.spine_width_in,
                      has_interior=facts.built, has_cover_pdf=facts.built, has_epub=False, has_kindle_cover=False,
                      epub_size_bytes=0, files_ok=facts.files_ok, matches_version=facts.built) \
        if facts.page_count else None
    return ListingContext(
        version_title=facts.title, version_subtitle=facts.subtitle, book_type=None, chapter_titles=(),
        book_text=_vocabulary(facts), cover_author=facts.author, build=build,
        rights_basis=RightsBasis.OWN_ORIGINAL, ai_text=data.ai_text if data else AIDisclosure.NONE,
        ai_images=data.ai_images if data else AIDisclosure.NONE, ai_translation=AIDisclosure.NONE,
        competitors=facts.competitors, trademarks=facts.trademarks,
    )


# --- checks ---------------------------------------------------------------------------------------

def check_title(data: ColoringListingData, facts: ColoringFacts, rules: ListingRules) -> ListingCheck:
    name = "Title and subtitle match the coloring book"
    fails = []
    if data.title != " ".join(facts.title.split()):
        fails.append(f"Listing title '{data.title}' differs from the book's title '{facts.title}'")
    if (data.subtitle or None) != (" ".join((facts.subtitle or "").split()) or None):
        fails.append(f"Listing subtitle '{data.subtitle or ''}' differs from the book's subtitle "
                     f"'{facts.subtitle or ''}'")
    length = len(data.title) + len(data.subtitle or "")
    if length > rules.title_subtitle_max_chars:
        fails.append(f"Title and subtitle are {length} characters (limit in your rules: "
                     f"{rules.title_subtitle_max_chars})")
    for mark in [t for t in facts.trademarks if normalize(t) and re.search(
            r"(?<![\w])" + re.escape(normalize(t)) + r"(?![\w])", normalize(f"{data.title} {data.subtitle or ''}"))
            and (len(t) >= 5 or len(t.split()) > 1)]:
        fails.append(f"The title contains the trademark '{mark}'")
    return _result(_m, "title_match", name, fails, [], "Same title and subtitle as on the cover and the title page.",
                   "The title on KDP must match the book and its cover.")


def check_formats(data: ColoringListingData, facts: ColoringFacts, rules: ListingRules) -> ListingCheck:
    name = "Paperback specifications"
    if data.sell_kindle:
        return _m("formats", name, CheckStatus.FAIL,
                  "Coloring books are sold as paperbacks only here: the pages are meant to be colored on paper, and "
                  "this app makes no Kindle file for them. Untick the Kindle eBook.")
    if not data.sell_paperback:
        return _m("formats", name, CheckStatus.FAIL, "Tick 'Sell a paperback'.")
    if not facts.built or not facts.page_count:
        return _m("formats", name, CheckStatus.NOT_EVALUABLE,
                  "The book files are not made for the current designs. Press 'Make the book files' on the "
                  "Coloring book page first.")
    fails = []
    if not facts.files_ok:
        fails.append("The made files are missing or changed since they were made; make them again")
    if not facts.build_passed:
        fails.append("The file checks after making found a problem; see the Coloring book page")
    return _result(_m, "formats", name, fails, [],
                   f"Paperback: {facts.trim_key} in, {facts.paper.value.replace('_', ' ').lower()}, no bleed "
                   f"inside, {facts.page_count} pages, spine {facts.spine_width_in:.3f} in. Each of the "
                   f"{facts.designs} designs is on its own page with a blank back.")


def check_rights(data: ColoringListingData, facts: ColoringFacts, rules: ListingRules) -> ListingCheck:
    name = "Rights declaration checklist"
    missing = [label for key, label in COLORING_RIGHTS_CHECKLIST if not data.rights_checklist.get(key)]
    if missing:
        return _m("rights_checklist", name, CheckStatus.NOT_EVALUABLE,
                  f"Tick every item yourself ({len(missing)} left).", missing)
    return _m("rights_checklist", name, CheckStatus.PASS, "You ticked every rights item.")


def check_ai(data: ColoringListingData, facts: ColoringFacts, rules: ListingRules) -> ListingCheck:
    name = "AI disclosure checklist"
    items = ai_items(data.ai_text, data.ai_images)
    missing = [label for key, label in items if not data.ai_checklist.get(key)]
    if missing:
        return _m("ai_checklist", name, CheckStatus.NOT_EVALUABLE,
                  f"Tick every item yourself ({len(missing)} left).", missing)
    return _m("ai_checklist", name, CheckStatus.PASS,
              "You confirmed the AI answers you will give on KDP: " + " ".join(label for _, label in items))


def check_description_accuracy(data: ColoringListingData, facts: ColoringFacts,
                               rules: ListingRules) -> ListingCheck:
    name = "Description: matches the book"
    text = description_text(data.description)
    if not text:
        return _d("description_accuracy", name, CheckStatus.FAIL, "Write a book description.")
    fails, warns = [], []
    for number, unit in DESIGN_CLAIM.findall(SIZE_PHRASE.sub(" ", text)):
        n, unit = int(number), unit.lower()
        if unit.startswith("page"):
            if not facts.page_count:
                warns.append(f"Says {n} pages; the files are not made yet, so the page count is unknown")
            elif n > facts.page_count:
                fails.append(f"Says {n} pages; the paperback has {facts.page_count}")
            elif n not in (facts.page_count, facts.designs):
                warns.append(f"Says {n} pages; the book has {facts.designs} designs on {facts.page_count} pages")
        elif n != facts.designs:
            fails.append(f"Says {n} {unit}; the book has {facts.designs} designs")
    if m := KINDLE_WORDS.search(text):
        fails.append(f"Mentions '{m.group(0)}', but this is a printed paperback")
    level_words = LEVEL_WORDS.get(facts.level)
    if level_words and (m := level_words.search(text)):
        warns.append(f"Says '{m.group(0)}', but the designs are at the {facts.level_label} level")
    styles = " ".join(facts.style_words)
    for style in ("mandala", "geometric", "doodle", "quilt"):
        if re.search(rf"\b{style}s?\b", text, re.I) and style not in styles:
            warns.append(f"Mentions {style} designs, but this book has none")
    if fails:
        return _d("description_accuracy", name, CheckStatus.FAIL, "The description says something the book does "
                                                                  "not match.", fails + warns)
    if not data.description_confirmed:
        return _d("description_accuracy", name, CheckStatus.NOT_EVALUABLE,
                  "Confirm that you read the description and it describes this book accurately.", warns)
    if warns:
        return _d("description_accuracy", name, CheckStatus.WARNING, "You confirmed it; one point to look at.",
                  warns)
    return _d("description_accuracy", name, CheckStatus.PASS,
              "You confirmed it is accurate, and its numbers match the book.")


def _shared(check, data: ColoringListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    result = check(data, ctx, rules)
    # The shared checks speak of a manuscript; say "book" for a coloring book.
    return replace(result, detail=result.detail.replace("manuscript", "book"),
                   evidence=tuple(e.replace("manuscript", "book") for e in result.evidence))


def validate_coloring_listing(data: ColoringListingData, facts: ColoringFacts,
                              rules: ListingRules) -> list[ListingCheck]:
    ctx = context_for(facts, data)
    return [
        check_title(data, facts, rules),
        _shared(check_author, data, ctx, rules),
        _shared(check_keywords, data, ctx, rules),
        _shared(check_categories, data, ctx, rules),
        _shared(check_reading_age, data, ctx, rules),
        _shared(check_market, data, ctx, rules),
        check_formats(data, facts, rules),
        _shared(check_prices, data, ctx, rules),
        check_rights(data, facts, rules),
        check_ai(data, facts, rules),
        _shared(check_description_rules, data, ctx, rules),
        check_description_accuracy(data, facts, rules),
    ]


# --- first draft ------------------------------------------------------------------------------------

def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def draft_description(facts: ColoringFacts) -> str:
    kinds = _join(facts.style_words)
    trim = facts.trim_key.replace("x", " x ")
    paper = "white" if facts.paper == PaperType.BW_WHITE else "cream"
    items = [f"{facts.designs} original designs: {kinds}",
             "Each design is printed on its own page with a blank back",
             f"Detail level: {facts.level_label.lower()}",
             f"Large {trim} inch pages on {paper} paper"]
    lis = "".join(f"<li>{html.escape(i)}</li>" for i in items)
    return (f"<p>{html.escape(f'{facts.designs} designs to color, with {kinds}, from {facts.author}.')}</p>"
            f"<p>{html.escape(LEVEL_PHRASES.get(facts.level, ''))}</p>"
            f"<p><b>Inside this coloring book:</b></p><ul>{lis}</ul>")


def draft_keywords(facts: ColoringFacts, rules: ListingRules) -> list[str]:
    out = []
    for style in facts.style_words:
        base = {"mandalas": "mandala", "geometric tiles": "geometric", "doodle patterns": "doodle",
                "quilt blocks": "quilt"}.get(style, style.split()[0].rstrip("s"))
        out.append(f"{base} coloring book")
    if facts.level == "easy":
        out += ["easy coloring book", "simple coloring pages", "bold coloring book for beginners"]
    elif facts.level == "detailed":
        out += ["detailed coloring book for adults", "intricate patterns coloring"]
    else:
        out += ["coloring book for adults", "relaxing coloring pages"]
    out += ["pattern coloring book", "relaxing coloring book", "coloring book gift"]
    seen, kept = set(), []
    for kw in out:
        if normalize(kw) not in seen and len(kw) <= rules.keyword_max_chars:
            seen.add(normalize(kw))
            kept.append(kw)
    return kept[: rules.keyword_slots]


def _coloring_competitors(facts: ColoringFacts) -> list[CompetitorInfo]:
    def is_coloring(c: CompetitorInfo) -> bool:
        return bool(re.search(r"colou?ring", f"{c.title} {c.category or ''}", re.I))
    return [c for c in facts.competitors if is_coloring(c)]


SUGGESTED_CATEGORIES = {
    "adult": ["Crafts, Hobbies & Home > Coloring Books for Grown-Ups > Patterns",
              "Crafts, Hobbies & Home > Coloring Books for Grown-Ups > Mandalas"],
    "kids": ["Children's Books > Activities, Crafts & Games > Activity Books > Coloring Books"],
}


def draft(facts: ColoringFacts, rules: ListingRules) -> Draft:
    notes = []
    data = ColoringListingData(title=facts.title, subtitle=facts.subtitle, author=facts.author,
                               marketplace=rules.marketplace, language=rules.language, sell_kindle=False,
                               sell_paperback=True)
    description = draft_description(facts)[: rules.description_max_chars]
    notes.append("The description comes from the book itself: its design count, pattern styles, detail level, "
                 "trim size and paper. Read it and change anything you like.")
    keywords = draft_keywords(facts, rules)
    notes.append("Keywords are coloring-book phrases built from the book's pattern styles and detail level. KDP "
                 "allows up to 7; change them to the words your buyers would type.")
    competitors = _coloring_competitors(facts)
    research_cats = sorted({c.category for c in competitors if c.category})
    if research_cats:
        categories = research_cats[: rules.max_categories]
        notes.append("Categories come from coloring books in your research. Check each one on KDP's category "
                     "picker.")
    else:
        key = "kids" if facts.level == "easy" else "adult"
        categories = SUGGESTED_CATEGORIES[key][: rules.max_categories]
        notes.append("No coloring books in your research, so the categories are common Amazon coloring "
                     "categories. This app cannot see KDP's category list: pick the closest ones on KDP's "
                     "category picker and write your choices here.")
    price = None
    if facts.page_count:
        minimum = minimum_paperback_price(rules, facts.paper, facts.page_count)
        prices = [c.price_cents for c in competitors if c.price_cents and c.is_paperback is not False]
        mid = median_price(prices, rules.min_competitor_prices)
        if mid is not None:
            price = max(mid, minimum)
            notes.append(f"Paperback price: the middle price of {len(prices)} coloring books in your research "
                         f"(${mid:.2f}), not below the minimum for {facts.page_count} pages.")
        else:
            price = max(math.ceil(minimum + 2) - 0.01, 6.99)
            notes.append(f"Paperback price: a starting point a little above the minimum price (about "
                         f"${minimum:.2f} for {facts.page_count} pages, from your listing rules). Record a few "
                         "coloring books in the Market Scanner for a price based on real books.")
        price = round(price, 2)
    else:
        notes.append("Make the book files first, so the page count and the minimum price are known.")
    notes.append(LOW_CONTENT_NOTE)
    data = data.model_copy(update={"description": description, "keywords": keywords, "categories": categories,
                                   "paperback_price": price})
    return Draft(listing=data, notes=notes + list(facts.notes))
