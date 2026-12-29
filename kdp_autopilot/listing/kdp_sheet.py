"""What to enter on KDP for an approved book, box by box, in the order of KDP's own pages (v0.25).

One builder for every kind of book: written books (Kindle eBook and paperback) and the books made on the maker
pages (paperback only). The order follows KDP's three pages, Details, Content and Pricing, compared with KDP's
help pages in December 2026. Pure data, no Streamlit.

A line is one of four kinds:

* COPY    the value is pasted into a box on KDP;
* CHOOSE  KDP has a list or a tick box, and the approved book settles the answer;
* FILE    an approved file to upload;
* YOURS   a question only the owner can answer. The line says what KDP asks and what the app has on record. It
          never says which answer to give.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from kdp_autopilot.domain.enums import (
    RIGHTS_BASIS_LABELS,
    AIDisclosure,
    PaperType,
    PublicationFormat,
    RightsBasis,
)
from kdp_autopilot.makers import large_print as lp

COPY, CHOOSE, FILE, YOURS = "copy", "choose", "file", "yours"
KINDLE, PAPERBACK = PublicationFormat.KINDLE, PublicationFormat.PAPERBACK
DETAILS, CONTENT, PRICING = "Details", "Content", "Pricing"

# File keys, used by services.kdp_files for the save buttons and here for the lines that name them.
INSIDE, COVER, EPUB, KINDLE_COVER = "inside", "cover", "kindle", "kindle-cover"
FILE_ENDINGS = {INSIDE: "inside.pdf", COVER: "cover.pdf", EPUB: "kindle.epub", KINDLE_COVER: "kindle-cover.jpg"}

INK_AND_PAPER = {
    PaperType.BW_CREAM.value: "Black & white interior with cream paper",
    PaperType.BW_WHITE.value: "Black & white interior with white paper",
    PaperType.STANDARD_COLOR_WHITE.value: "Standard color interior with white paper",
    PaperType.PREMIUM_COLOR_WHITE.value: "Premium color interior with white paper",
}

# What KDP's help says about each kind of book and the low-content box (read December 2026).
LOW_CONTENT = {
    "journal": "KDP's help counts journals, planners and log books as low-content. It says a book is rejected when "
               "this box is missed.",
    "coloring": "KDP's help says coloring books are generally not low-content.",
    "puzzle": "KDP's help says puzzle books are generally not low-content.",
    "tracing": "KDP's help doesn't name tracing workbooks. It says activity books and children's books are generally not "
               "low-content, and that low-content books repeat the same page.",
    "written": "KDP's help counts books of text, children's books included, as not low-content.",
}

AI_RECORDED = {
    AIDisclosure.NONE: "no AI tool was used",
    AIDisclosure.AI_ASSISTED: "AI-assisted, so you made it and AI only helped",
    AIDisclosure.AI_GENERATED: "AI-generated, so an AI tool made it",
}


@dataclass(frozen=True)
class Line:
    """One box, choice, upload or question on KDP."""

    key: str
    label: str
    value: str
    kind: str = COPY
    hint: str = ""
    rich: str = ""  # the same text with its simple formatting, for KDP's description editor


@dataclass(frozen=True)
class Page:
    """One of KDP's three pages for a format."""

    title: str
    lines: tuple[Line, ...]


@dataclass(frozen=True)
class Sheet:
    book_format: PublicationFormat
    pages: tuple[Page, ...]

    def line(self, key: str) -> Line | None:
        return next((n for page in self.pages for n in page.lines if n.key == key), None)


@dataclass(frozen=True)
class BookFacts:
    """What the sheet needs beside the approved listing, all taken from what was approved."""

    file_slug: str
    trim: str = ""  # "6x9"
    paper: str = PaperType.BW_WHITE.value
    bleed: bool = False
    pages: int = 0
    kind: str = "written"  # written / coloring / puzzle / journal / a page book
    ai_text: AIDisclosure | None = None
    ai_images: AIDisclosure | None = None
    ai_translation: AIDisclosure | None = None  # None for a book that is not a translation
    ai_note: str = ""
    rights_basis: RightsBasis | None = None
    pictures: int = 0  # pictures from an AI picture tool that the app counted in the book
    large_print: float = 0.0  # smallest text in points of a book whose pages are large print, else 0

    @property
    def low_content(self) -> bool:
        return self.kind == "journal"

    def file_name(self, key: str) -> str:
        return f"{self.file_slug}-{FILE_ENDINGS[key]}"


def slug(title: str) -> str:
    """A short file name part from the title, so several books' files can be told apart on a phone."""
    return re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:40].strip("-") or "book"


# --- text helpers --------------------------------------------------------------------------------

def plain_description(description: str) -> str:
    """The description without its simple HTML: paragraphs on their own lines and "• " list items."""
    text = re.sub(r"(?i)<li[^>]*>", "\n• ", description or "")
    text = re.sub(r"(?i)</p\s*>|<br\s*/?>|</h[1-6]\s*>|</ul\s*>|</ol\s*>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line.startswith("• ") and out and not out[-1]:
            out.pop()  # a list follows its heading directly
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def has_formatting(description: str) -> bool:
    return bool(re.search(r"</?[a-zA-Z][^>]*>", description or ""))


def split_author(author: str) -> tuple[str, str]:
    """KDP asks for first and last name separately: the last word is the last name, the rest the first name."""
    words = (author or "").split()
    if len(words) < 2:
        return (words[0] if words else "", "")
    return " ".join(words[:-1]), words[-1]


def _trim(trim: str) -> str:
    return f"{trim.replace('x', ' x ')} in" if trim else ""


def _store(marketplace: str) -> str:
    """"amazon.com" as KDP writes it."""
    return marketplace[:1].upper() + marketplace[1:]


# --- the three pages -----------------------------------------------------------------------------

def _details(listing, facts: BookFacts, paperback: bool) -> Page:
    first, last = split_author(listing.author)
    lines = [Line("language", "Language", listing.language, CHOOSE), Line("title", "Book title", listing.title)]
    if listing.subtitle:
        lines.append(Line("subtitle", "Subtitle", listing.subtitle))
    lines.append(Line("empty", "Series, edition and contributors", "Leave empty", CHOOSE,
                      "Fill these only if they are true of this book."))
    if last:
        lines += [Line("first", "Author: first name", first, hint="KDP has separate boxes for the first and last "
                                                                  "name. Check that the split is right."),
                  Line("last", "Author: last name", last)]
    else:
        lines.append(Line("last", "Author: last name", first, hint="KDP needs a last name. A one-word pen name goes "
                                                                   "in this box."))
    plain = plain_description(listing.description)
    if has_formatting(listing.description):
        lines += [Line("description", "Description", plain, hint="Tap inside KDP's description box and paste. If the "
                       "bold words or the list get lost, only the look changes.", rich=listing.description),
                  Line("description-code", "Description as code", listing.description,
                       hint="Only if you open the 'Source' view of KDP's description box. Otherwise skip it.")]
    else:
        lines.append(Line("description", "Description", plain, hint="Tap inside KDP's description box and paste."))
    lines.append(Line("rights", "Publishing rights", _rights(listing, facts), YOURS,
                      "KDP asks whether you own the copyright and hold the publishing rights, or whether this is a "
                      "public domain work."))
    lines.append(Line("explicit", "Sexually explicit images or title", "The app has nothing on record about this.",
                      YOURS, "KDP asks this about the cover, the pages and the title. It must be answered before you "
                             "can pick categories."))
    low, high = listing.reading_age_min, listing.reading_age_max
    if low is not None or high is not None:
        lines.append(Line("age", "Reading age", f"{low if low is not None else ''} to "
                                                f"{high if high is not None else ''}".strip(), CHOOSE))
    else:
        lines.append(Line("age", "Reading age", "Leave empty", CHOOSE, "You set no reading age for this book."))
    lines.append(Line("store", "Primary marketplace", _store(listing.marketplace), CHOOSE))
    for i, category in enumerate([c for c in listing.categories if c.strip()], 1):
        lines.append(Line(f"category-{i}", f"Category {i}", category, CHOOSE,
                          "KDP's category list has no box to paste in. Pick each level in turn, or the closest match."
                          if i == 1 else ""))
    if paperback:
        lines.append(Line("low-content", "Low-content box", LOW_CONTENT.get(facts.kind, LOW_CONTENT["written"]), YOURS, "The box is under the categories, and it can't be changed after you "
                                                "publish."))
        lines.append(Line("large-print", "Large-print box", "Tick it", CHOOSE,
                          f"KDP asks for {lp.KDP_POINTS} point text or bigger. The smallest text in this book is "
                          f"{facts.large_print:g} point.") if facts.large_print else
                     Line("large-print", "Large-print box", "Leave unticked", CHOOSE,
                          "This book isn't set in large print."))
    for i, keyword in enumerate([k for k in listing.keywords if k.strip()], 1):
        lines.append(Line(f"keyword-{i}", f"Keyword {i}", keyword,
                          hint="Each keyword goes in its own box." if i == 1 else ""))
    if paperback:
        lines += [Line("publication", "Publication date", "Publication date and release date are the same", CHOOSE,
                       "This is for a book that was never on sale before."),
                  Line("release", "Release date", "Release my book for sale now", CHOOSE,
                       "KDP may not show this for a low-content book." if facts.low_content else "")]
    else:
        lines.append(Line("release", "Pre-order", "Release it now", CHOOSE,
                          "A pre-order is possible too, but then KDP holds you to the date."))
    return Page(DETAILS, tuple(lines))


def _rights(listing, facts: BookFacts) -> str:
    if facts.rights_basis is not None:
        return f"You recorded: {_lower_first(RIGHTS_BASIS_LABELS[facts.rights_basis])}."
    if listing.rights_checklist.get("hold_rights"):
        return "You ticked in the app that you hold the publishing rights to this book."
    return "You have not ticked in the app that you hold the publishing rights."


def _lower_first(text: str) -> str:
    return text if text.startswith("I ") else text[:1].lower() + text[1:]


def _ai_line(facts: BookFacts) -> Line:
    """KDP's AI question, with what the app has on record for each part. The answers are the owner's."""
    rows = [("text", "Text", facts.ai_text), ("images", "Images", facts.ai_images),
            ("translation", "Translation", facts.ai_translation)]
    known = [f"{name}: {AI_RECORDED[answer]}." for _, name, answer in rows if answer is not None]
    if facts.ai_translation is None:
        known.append("Translation: this book is not translated.")
    if facts.pictures:
        known.append(f"The app counts {facts.pictures} pictures you added.")
    recorded = "You recorded in the app:\n" + "\n".join(f"• {k}" for k in known)
    if made := _how_made(facts.ai_note):
        recorded += f"\n\n{made}"
    return Line("ai", "AI-generated content", recorded, YOURS,
                 "KDP asks whether you used AI tools to create the text, the images or a translation. If you answer "
                 "yes, it asks how much of each, and how far you edited it. To KDP, content that an AI tool made is "
                 "AI-generated even after you edit it. You don't have to report AI that only helped you improve or "
                 "check your own work.")


def _how_made(note: str) -> str:
    """The part of the app's AI note that says how the book was made, without the lines around it."""
    sentences = re.split(r"(?<=\.) ", note or "")
    return " ".join(n for n in sentences if not n.startswith(("KDP ", "You choose the answers")))


def _paperback_content(listing, facts: BookFacts) -> Page:
    if listing.paperback_isbn:
        isbn = Line("isbn", "ISBN: your own", listing.paperback_isbn,
                    hint="Choose 'Use my own ISBN' first. The title, author and imprint must match its registration.")
    elif facts.low_content:
        isbn = Line("isbn", "ISBN", "Publish without an ISBN", CHOOSE,
                    "KDP gives no free ISBN to low-content books. This can't be changed after you publish.")
    else:
        isbn = Line("isbn", "ISBN", "Get a free KDP ISBN", CHOOSE, "This can't be changed after you publish.")
    lines = [
        isbn,
        Line("paper", "Ink and paper", INK_AND_PAPER.get(facts.paper, INK_AND_PAPER[PaperType.BW_WHITE.value]), CHOOSE),
        Line("trim", "Trim size", _trim(facts.trim), CHOOSE,
             "It can't be changed after you publish. KDP starts at 6 x 9 in." if facts.trim != "6x9" else
             "It can't be changed after you publish."),
        Line("bleed", "Bleed", "Bleed (PDF only)" if facts.bleed else "No bleed", CHOOSE,
             "The pictures in this book run to the edge of the page." if facts.bleed else ""),
        Line("finish", "Cover finish", "Matte or glossy, as you like.", YOURS),
        Line("inside", "Manuscript", facts.file_name(INSIDE), FILE,
             f"Upload this file. It has {facts.pages} pages." if facts.pages else "Upload this file."),
        Line("cover", "Book cover", facts.file_name(COVER), FILE,
             "Choose 'Upload a cover you already have', then this file."),
        Line("barcode", "Barcode", "Leave the box unticked", CHOOSE,
             "The cover has no barcode of its own. It leaves the corner free for KDP to print one."),
        _ai_line(facts),
        Line("preview", "Previewer", "Look at every page and the cover, then approve them on KDP.", YOURS,
             "KDP shows its own errors here. It can take a few minutes to open."),
    ]
    return Page(CONTENT, tuple(n for n in lines if n.value))


def _kindle_content(listing, facts: BookFacts) -> Page:
    return Page(CONTENT, (
        Line("inside", "Manuscript", facts.file_name(EPUB), FILE, "Upload this file."),
        Line("drm", "Digital Rights Management (DRM)", "The app doesn't choose this for you.", YOURS,
             "With DRM, buyers can read the book only in Kindle apps and devices. Without it, buyers can download it "
             "as a PDF or EPUB file. You can change it later."),
        Line("cover", "Kindle eBook cover", facts.file_name(KINDLE_COVER), FILE,
             "Choose 'Upload a cover you already have', then this file."),
        _ai_line(facts),
        Line("preview", "Previewer", "Look through the book in the online previewer.", YOURS,
             "KDP takes a few minutes to prepare it."),
        Line("isbn", "ISBN and publisher", "Leave empty", CHOOSE, "An eBook doesn't need an ISBN."),
    ))


def _territories(facts: BookFacts) -> Line:
    return Line("territories", "Territories", "This follows from your publishing rights.", YOURS,
                "KDP asks where you hold the rights: all territories, or only the ones you pick.")


def _publish() -> Line:
    return Line("publish", "Publish", "This is the step that sends the book to Amazon.", YOURS,
                "By pressing it you accept KDP's terms, so read them on KDP first.")


def _paperback_pricing(listing, facts: BookFacts) -> Page:
    lines = [_territories(facts)]
    if listing.paperback_price:
        lines.append(Line("price", f"List price on {_store(listing.marketplace)} (USD)",
                          f"{listing.paperback_price:.2f}",
                          hint="KDP shows the real printing cost, the lowest price and your royalty beside it, and "
                               "works out the other countries' prices."))
    if facts.low_content:
        lines.append(Line("expanded", "Expanded Distribution", "Leave unticked", CHOOSE,
                          "KDP doesn't offer it for low-content books."))
    else:
        lines.append(Line("expanded", "Expanded Distribution", "The app doesn't choose this for you.", YOURS,
                          "It offers the book to other shops and libraries, at a lower royalty."))
    lines.append(_publish())
    return Page(PRICING, tuple(lines))


def _kindle_pricing(listing, facts: BookFacts) -> Page:
    lines = [
        Line("select", "KDP Select", "The app doesn't choose this for you.", YOURS,
             "It is free and optional. For 90 days at a time the eBook may be sold only on Amazon, and it renews by "
             "itself unless you turn that off."),
        _territories(facts),
        Line("royalty", "Royalty plan", f"{listing.kindle_royalty_plan.value}%", CHOOSE),
    ]
    if listing.kindle_price:
        lines.append(Line("price", f"List price on {_store(listing.marketplace)} (USD)", f"{listing.kindle_price:.2f}",
                          hint="KDP shows your royalty beside it and works out the other countries' prices."))
    lines.append(_publish())
    return Page(PRICING, tuple(lines))


def sheets(listing, facts: BookFacts) -> list[Sheet]:
    """The sheet of every format the approved listing sells: the Kindle eBook first, as KDP copies its details to
    the paperback."""
    if listing is None:
        return []
    out = []
    if listing.sell_kindle:
        out.append(Sheet(KINDLE, (_details(listing, facts, False), _kindle_content(listing, facts),
                                  _kindle_pricing(listing, facts))))
    if listing.sell_paperback:
        out.append(Sheet(PAPERBACK, (_details(listing, facts, True), _paperback_content(listing, facts),
                                     _paperback_pricing(listing, facts))))
    return out


def file_keys(listing) -> list[str]:
    """The approved files the listing's formats need, in upload order."""
    keys = [EPUB, KINDLE_COVER] if listing.sell_kindle else []
    return keys + ([INSIDE, COVER] if listing.sell_paperback else [])


# --- facts from what was approved ----------------------------------------------------------------

def _enum(kind, value):
    try:
        return kind(value) if value else None
    except ValueError:
        return None


def facts_from_written(listing, snapshot: dict) -> BookFacts:
    """From a written book's approved listing snapshot (services.listing.snapshot_for)."""
    build, decl = snapshot.get("production_build") or {}, snapshot.get("declaration") or {}
    translation = _enum(AIDisclosure, decl.get("ai_translation"))
    return BookFacts(
        file_slug=slug(listing.title), trim=str(build.get("trim") or ""),
        paper=build.get("paper") or PaperType.BW_WHITE.value, bleed=bool(build.get("bleed")),
        pages=int(build.get("pages") or 0), ai_text=_enum(AIDisclosure, decl.get("ai_text")),
        ai_images=_enum(AIDisclosure, decl.get("ai_images")), ai_translation=translation,
        rights_basis=_enum(RightsBasis, decl.get("rights_basis")))


def facts_from_made(listing, snapshot: dict, *, kind: str, ai_note: str, pictures: int = 0) -> BookFacts:
    """From the approved listing snapshot of a coloring book, puzzle book, journal or page book."""
    paperback = snapshot.get("paperback") or {}
    return BookFacts(
        file_slug=slug(listing.title), trim=str(paperback.get("trim") or ""),
        paper=paperback.get("paper") or PaperType.BW_WHITE.value, bleed=bool(paperback.get("bleed")),
        pages=int(paperback.get("pages") or 0), kind=kind,
        ai_text=listing.ai_text, ai_images=listing.ai_images, ai_note=ai_note, pictures=pictures,
        large_print=float(paperback.get("large_print_pt") or 0))
