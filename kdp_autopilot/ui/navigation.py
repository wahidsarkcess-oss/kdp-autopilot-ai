"""Navigation structure (pure data, testable without Streamlit).

Sections that are not built yet are marked with the phase that builds them.
Their pages say so plainly and contain no controls, so nothing pretends to work.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Section:
    key: str  # used as the URL path
    title: str
    icon: str
    phase: int  # phase that delivers this section
    summary: str
    built: bool = False
    group: str = ""  # the menu entry this page sits under ("" = straight in the menu)
    hint: str = ""  # one short line in everyday words, shown beside the page on its group's list


@dataclass(frozen=True)
class Hub:
    """An entry of the short menu that opens a list of the pages in its group."""

    key: str  # used as the URL path
    title: str  # also the group name of its pages
    icon: str
    summary: str


# The short menu (v0.32): Home and My books, then one entry for each group below. An entry opens a page that lists
# its pages, so all pages are two taps away and the menu fits on a phone screen. Streamlit's own foldable headings
# can't do this: they always start unfolded on a new device, and links the app draws itself don't close the menu on
# a phone.
MAKE, SELL, RESEARCH, CHECK, MORE = ("Make a book", "Publish and sell", "Research", "Edit and check",
                                     "Settings, backups, help")
HUBS: tuple[Hub, ...] = (
    Hub("make-a-book", MAKE, ":material/add_circle:", "Pick the kind of book you want to make."),
    Hub("publish-and-sell", SELL, ":material/sell:", "Get a finished book ready for KDP, then follow what it earns."),
    Hub("research", RESEARCH, ":material/travel_explore:", "Find out what sells before you make a book."),
    Hub("edit-and-check", CHECK, ":material/fact_check:", "Work on the text, cover and files of a book, and check them."),
    Hub("settings-and-help", MORE, ":material/settings:", "Your backups, the app's settings, and how it works."),
)
GROUPS: tuple[str, ...] = ("", *(h.title for h in HUBS))  # menu order; "" holds the pages straight in the menu


SECTIONS: tuple[Section, ...] = (
    Section("dashboard", "Home", ":material/space_dashboard:", 1,
            "Your books at a glance, what to do next on each, and quick ways to start a new one.", built=True),
    Section("my-books", "My books", ":material/folder_open:", 1,
            "Every book you worked on, to open, download as one ZIP, or delete.", built=True),
    Section("create-book", "Create a book", ":material/auto_stories:", 3,
            "A guided path from a topic to finished book files, one step at a time.", built=True,
            group=MAKE,
            hint="A written book, step by step, with Claude's help."),
    Section("coloring-book", "Coloring book", ":material/brush:", 5,
            "The app draws mandala, geometric, doodle and quilt pages and makes the print PDF and cover.",
            built=True, group=MAKE,
            hint="Mandalas, patterns, doodles and quilts, drawn for you."),
    Section("puzzle-book", "Puzzle book", ":material/extension:", 5,
            "The app makes word search, sudoku and maze puzzles with answers at the back, plus the print PDF "
            "and cover.", built=True, group=MAKE,
            hint="Word searches, sudoku and mazes, also in large print."),
    Section("journal-maker", "Journal and planner", ":material/menu_book:", 5,
            "The app makes guided journals, log books and planners for any readers you type in, or simple lined, "
            "dotted and planner pages, plus the print PDF and cover.", built=True, group=MAKE,
            hint="Guided journals, planners and lined notebooks."),
    Section("tracing-book", "Tracing book", ":material/gesture:", 5,
            "Ready-made tracing workbooks for young children: lines, shapes, letters, numbers and first words, with every "
            "page and picture drawn by the app, plus the print PDF and cover.", built=True, group=MAKE,
            hint="Lines, letters, numbers and words for ages 2 to 6."),
    Section("why-book", "Why book", ":material/lightbulb:", 5,
            "Books with one idea on every page for children and teens: Why questions, life lessons, fun facts and "
            "Would you rather. The app sets the words, you add pictures, and it makes the print PDF and cover.", built=True, group=MAKE,
            hint="One idea a page: Why questions, fun facts and more."),
    Section("research-a-niche", "Research a niche", ":material/route:", 2,
            "A guided path in 8 steps: why you are researching, store and category, import a best-seller list, "
            "review, sort competitors, add ranks and prices, analysis, and the report.", built=True,
            group=RESEARCH,
            hint="Start here: a guided path in 8 steps."),
    Section("market-scanner", "Market Scanner", ":material/travel_explore:", 2,
            "Record competitor details from a pasted best-seller list, book links you provide, manual entry or CSV import.", built=True,
            group=RESEARCH,
            hint="Paste a best-seller list and get a verdict."),
    Section("research-dashboard", "Research Dashboard", ":material/dashboard:", 2,
            "Charts of one niche: classes, ranks, stars and ratings, prices, progress, and what changed between "
            "research sessions.", built=True, group=RESEARCH,
            hint="Charts of one niche: ranks, prices and ratings."),
    Section("opportunities", "Opportunities", ":material/insights:", 2,
            "Score niches with configurable weights, evidence and confidence.", built=True, group=RESEARCH,
            hint="Compare your niches and their scores."),
    Section("keyword-intelligence", "Keyword Intelligence", ":material/key:", 2,
            "Sort keyword ideas from a file you upload by searches and by how many competitor titles already use them.", built=True,
            group=RESEARCH,
            hint="Sort keyword ideas from a file you upload."),
    Section("research-library", "Research Library", ":material/library_books:", 2,
            "Browse research sources, add public sources and download research reports.", built=True,
            group=RESEARCH,
            hint="Your sources and research reports."),
    Section("book-factory", "Book Factory", ":material/factory:", 3,
            "Concepts, outlines and chapters with prompts you copy into Claude, step by step.", built=True,
            group=CHECK,
            hint="Ideas, outlines and chapters with prompts for Claude."),
    Section("manuscript-editor", "Manuscript Editor", ":material/edit_note:", 3,
            "Edit chapters with full version history.", built=True, group=CHECK,
            hint="Change a chapter, or go back to an older version."),
    Section("edit-and-score", "Edit and score a book", ":material/grading:", 4,
            "Ten scores for a written book, eight editing stages, an editing round with Claude, and writing one part again.",
            built=True, group=CHECK,
            hint="Ten scores, and an editor's round with Claude."),
    Section("cover-studio", "Cover Studio", ":material/palette:", 5,
            "Production files: interior PDF, DOCX, Kindle EPUB, front and paperback covers, with formatting checks.",
            built=True, group=CHECK,
            hint="Covers, the print PDF and the Kindle file."),
    Section("originality-guard", "Originality Guard", ":material/policy:", 4,
            "Similarity, repetition, title, trademark and copyright-risk checks.", built=True, group=CHECK,
            hint="Looks for copied, repeated or trademarked wording."),
    Section("quality-control", "Quality Control", ":material/fact_check:", 4,
            "Content, formatting and compliance checks (PASS / WARNING / FAIL / NOT_EVALUABLE).", built=True,
            group=CHECK,
            hint="Checks the text, the files and KDP's rules."),
    Section("kdp-listing-builder", "KDP Listing Builder", ":material/sell:", 6,
            "Description, keywords, categories, prices, specifications and the rights and AI checklists, "
            "checked and saved as versions.", built=True, group=SELL,
            hint="Description, keywords, categories and price."),
    Section("publishing-manager", "Publishing Manager", ":material/publish:", 6,
            "Owner sign-in, approval tied to exact file versions, publishing checklist, guided KDP steps, "
            "status tracking and ASINs.", built=True, group=SELL,
            hint="Approve a book, then put it on KDP."),
    Section("sales-analytics", "Sales Analytics", ":material/monitoring:", 7,
            "Import KDP reports, royalties, KENP, expenses and profit dashboards, with export.", built=True,
            group=SELL,
            hint="Royalties and profit from the KDP reports you import."),
    Section("pricing-tools", "Pricing and Promotions", ":material/price_check:", 6,
            "What you earn per copy, the price for the margin you want, and what a Kindle promotion could do.", built=True,
            group=SELL,
            hint="What you earn per copy at each price."),
    Section("ad-automation", "Ads and True Profit", ":material/ads_click:", 7,
            "What each book earns after ad spend, which ad search terms waste money, and ideas for ad targets, from the "
            "reports you upload.",
            built=True, group=SELL,
            hint="What each book earns after ads."),
    Section("settings", "Settings", ":material/settings:", 1,
            "Effective configuration and cost-control limits.", built=True, group=MORE,
            hint="Menu, light or dark, AI models and sign-in."),
    Section("help", "Help", ":material/help:", 1,
            "How each part of the app works, where to start, and what the app never does for you.", built=True,
            group=MORE,
            hint="Where to start and what each page does."),
)

HEALTH_SECTION = Section(
    "system-health", "System Health", ":material/health_and_safety:", 1,
    "Live status checks for configuration, database and cost control.", built=True, group=MORE,
            hint="Checks that the app is working as it should.",
)

PHASES: tuple[tuple[int, str], ...] = (
    (1, "Foundation"),
    (2, "Market intelligence"),
    (3, "AI book factory"),
    (4, "Originality and quality"),
    (5, "Production studio"),
    (6, "KDP management"),
    (7, "Business analytics"),
    (8, "Hardening"),
)


def all_sections() -> tuple[Section, ...]:
    return SECTIONS + (HEALTH_SECTION,)


def page_keys() -> tuple[str, ...]:
    """The address of every page of the app, the group lists included."""
    return tuple(s.key for s in all_sections()) + tuple(h.key for h in HUBS)


def menu() -> dict[str, list[Section]]:
    """Every page once, under its group, groups in ``GROUPS`` order."""
    grouped: dict[str, list[Section]] = {g: [] for g in GROUPS}
    for section in all_sections():
        grouped[section.group].append(section)
    return {g: items for g, items in grouped.items() if items}


def short_menu() -> list[Section | Hub]:
    """What the short menu shows, in order: the pages straight in the menu, then one entry for each group."""
    return [*menu()[""], *HUBS]


def hub_of(page_key: str) -> Hub | None:
    """The menu entry whose list holds this page (None for a page straight in the menu, or a list itself)."""
    group = next((s.group for s in all_sections() if s.key == page_key), "")
    return next((h for h in HUBS if h.title == group), None)
