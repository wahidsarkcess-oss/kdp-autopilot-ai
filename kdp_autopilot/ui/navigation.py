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


SECTIONS: tuple[Section, ...] = (
    Section("create-book", "Create a book", ":material/auto_stories:", 3,
            "A guided path from a topic to finished book files, one step at a time.", built=True),
    Section("coloring-book", "Coloring book", ":material/brush:", 5,
            "The app draws mandala, geometric, doodle and quilt pages and makes the print PDF and cover.",
            built=True),
    Section("dashboard", "Dashboard", ":material/dashboard:", 1,
            "Overview of projects, research and system status.", built=True),
    Section("market-scanner", "Market Scanner", ":material/travel_explore:", 2,
            "Record Amazon.com competitor metadata from URLs you provide, manual entry or CSV import.", built=True),
    Section("opportunities", "Opportunities", ":material/insights:", 2,
            "Score niches with configurable weights, evidence and confidence.", built=True),
    Section("research-library", "Research Library", ":material/library_books:", 2,
            "Browse research sources, add public sources and download research reports.", built=True),
    Section("book-factory", "Book Factory", ":material/factory:", 3,
            "Concepts, outlines and chapters via manual Claude prompts or local Ollama.", built=True),
    Section("manuscript-editor", "Manuscript Editor", ":material/edit_note:", 3,
            "Edit chapters with full version history.", built=True),
    Section("cover-studio", "Cover Studio", ":material/palette:", 5,
            "Production files: interior PDF, DOCX, Kindle EPUB, front and paperback covers, with formatting checks.", built=True),
    Section("originality-guard", "Originality Guard", ":material/policy:", 4,
            "Similarity, repetition, title, trademark and copyright-risk checks.", built=True),
    Section("quality-control", "Quality Control", ":material/fact_check:", 4,
            "Content, formatting and compliance checks (PASS / WARNING / FAIL / NOT_EVALUABLE).", built=True),
    Section("kdp-listing-builder", "KDP Listing Builder", ":material/sell:", 6,
            "Description, keywords, categories, prices, specifications and the rights and AI checklists, "
            "checked and saved as versions.", built=True),
    Section("publishing-manager", "Publishing Manager", ":material/publish:", 6,
            "Owner sign-in, approval tied to exact file versions, publishing checklist, guided KDP steps, "
            "status tracking and ASINs.", built=True),
    Section("sales-analytics", "Sales Analytics", ":material/monitoring:", 7,
            "Import KDP reports, royalties, KENP, expenses and profit dashboards, with export.", built=True),
    Section("settings", "Settings", ":material/settings:", 1,
            "Effective configuration and cost-control limits.", built=True),
)

HEALTH_SECTION = Section(
    "system-health", "System Health", ":material/health_and_safety:", 1,
    "Live status checks for configuration, database and cost control.", built=True,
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
