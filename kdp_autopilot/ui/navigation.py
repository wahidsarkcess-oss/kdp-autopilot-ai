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
    group: str = "Workspace"  # the heading this page sits under in the sidebar menu


# Sidebar headings, in menu order (Creator Studio, v0.18): make a book, then publish and sell it, research,
# production tools, checks, and the owner's settings and help at the bottom. Every heading can be folded.
GROUPS: tuple[str, ...] = ("Workspace", "Publishing", "Research", "Production", "Trust & Quality", "Account & help")
SHORT_MENU = 14  # pages shown before Streamlit's "View more" button when the full menu is off (passed to it)


SECTIONS: tuple[Section, ...] = (
    Section("dashboard", "Home", ":material/space_dashboard:", 1,
            "Your books at a glance, what to do next on each, and quick ways to start a new one.", built=True,
            group="Workspace"),
    Section("my-books", "My books", ":material/folder_open:", 1,
            "Every book you worked on, to open, download as one ZIP, or delete.", built=True, group="Workspace"),
    Section("create-book", "Create a book", ":material/auto_stories:", 3,
            "A guided path from a topic to finished book files, one step at a time.", built=True,
            group="Workspace"),
    Section("coloring-book", "Coloring book", ":material/brush:", 5,
            "The app draws mandala, geometric, doodle and quilt pages and makes the print PDF and cover.",
            built=True, group="Workspace"),
    Section("puzzle-book", "Puzzle book", ":material/extension:", 5,
            "The app makes word search, sudoku and maze puzzles with answers at the back, plus the print PDF "
            "and cover.", built=True, group="Workspace"),
    Section("journal-maker", "Journal and planner", ":material/menu_book:", 5,
            "The app draws guided journals with painted flowers, or simple lined, dotted and planner pages, plus "
            "the print PDF and cover.", built=True, group="Workspace"),
    Section("tracing-book", "Tracing book", ":material/gesture:", 5,
            "Ready-made tracing workbooks for young children: lines, shapes, letters, numbers and first words, with every "
            "page and picture drawn by the app, plus the print PDF and cover.", built=True, group="Workspace"),
    Section("why-book", "Why book", ":material/lightbulb:", 5,
            "Books with one idea on every page for children and teens: Why questions, life lessons, fun facts and "
            "Would you rather. The app sets the words, you add pictures, and it makes the print PDF and cover.", built=True, group="Workspace"),
    Section("research-a-niche", "Research a niche", ":material/route:", 2,
            "A guided path in 8 steps: why you are researching, store and category, import a best-seller list, "
            "review, sort competitors, add ranks and prices, analysis, and the report.", built=True,
            group="Research"),
    Section("market-scanner", "Market Scanner", ":material/travel_explore:", 2,
            "Record competitor details from a pasted best-seller list, book links you provide, manual entry or CSV import.", built=True,
            group="Research"),
    Section("research-dashboard", "Research Dashboard", ":material/dashboard:", 2,
            "Charts of one niche: classes, ranks, stars and ratings, prices, progress, and what changed between "
            "research sessions.", built=True, group="Research"),
    Section("opportunities", "Opportunities", ":material/insights:", 2,
            "Score niches with configurable weights, evidence and confidence.", built=True, group="Research"),
    Section("keyword-intelligence", "Keyword Intelligence", ":material/key:", 2,
            "Sort keyword ideas from a file you upload by searches and by how many competitor titles already use them.", built=True,
            group="Research"),
    Section("research-library", "Research Library", ":material/library_books:", 2,
            "Browse research sources, add public sources and download research reports.", built=True,
            group="Research"),
    Section("book-factory", "Book Factory", ":material/factory:", 3,
            "Concepts, outlines and chapters with prompts you copy into Claude, step by step.", built=True,
            group="Production"),
    Section("manuscript-editor", "Manuscript Editor", ":material/edit_note:", 3,
            "Edit chapters with full version history.", built=True, group="Production"),
    Section("cover-studio", "Cover Studio", ":material/palette:", 5,
            "Production files: interior PDF, DOCX, Kindle EPUB, front and paperback covers, with formatting checks.",
            built=True, group="Production"),
    Section("originality-guard", "Originality Guard", ":material/policy:", 4,
            "Similarity, repetition, title, trademark and copyright-risk checks.", built=True, group="Trust & Quality"),
    Section("quality-control", "Quality Control", ":material/fact_check:", 4,
            "Content, formatting and compliance checks (PASS / WARNING / FAIL / NOT_EVALUABLE).", built=True,
            group="Trust & Quality"),
    Section("kdp-listing-builder", "KDP Listing Builder", ":material/sell:", 6,
            "Description, keywords, categories, prices, specifications and the rights and AI checklists, "
            "checked and saved as versions.", built=True, group="Publishing"),
    Section("publishing-manager", "Publishing Manager", ":material/publish:", 6,
            "Owner sign-in, approval tied to exact file versions, publishing checklist, guided KDP steps, "
            "status tracking and ASINs.", built=True, group="Publishing"),
    Section("sales-analytics", "Sales Analytics", ":material/monitoring:", 7,
            "Import KDP reports, royalties, KENP, expenses and profit dashboards, with export.", built=True,
            group="Publishing"),
    Section("pricing-tools", "Pricing and Promotions", ":material/price_check:", 6,
            "What you earn per copy, the price for the margin you want, and what a Kindle promotion could do.", built=True,
            group="Publishing"),
    Section("ad-automation", "Ads and True Profit", ":material/ads_click:", 7,
            "What each book earns after ad spend, which ad search terms waste money, and ideas for ad targets, from the "
            "reports you upload.",
            built=True, group="Publishing"),
    Section("settings", "Settings", ":material/settings:", 1,
            "Effective configuration and cost-control limits.", built=True, group="Account & help"),
    Section("help", "Help", ":material/help:", 1,
            "How each part of the app works, where to start, and what the app never does for you.", built=True,
            group="Account & help"),
)

HEALTH_SECTION = Section(
    "system-health", "System Health", ":material/health_and_safety:", 1,
    "Live status checks for configuration, database and cost control.", built=True, group="Account & help",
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


def menu() -> dict[str, list[Section]]:
    """The sidebar menu: every section under its heading, headings in ``GROUPS`` order."""
    grouped: dict[str, list[Section]] = {g: [] for g in GROUPS}
    for section in all_sections():
        grouped[section.group].append(section)
    return {g: items for g, items in grouped.items() if items}


def short_menu() -> list[Section]:
    """The pages shown before "View more": the first ``SHORT_MENU`` pages of the menu, in order."""
    return [s for items in menu().values() for s in items][:SHORT_MENU]
