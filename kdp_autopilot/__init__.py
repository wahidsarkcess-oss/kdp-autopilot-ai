"""KDP AUTOPILOT AI - AI-assisted Amazon KDP publishing workflow.

Phase 1 (foundation): configuration, logging, SQLite database layer,
initial models, Streamlit application shell and health/status page.
Phase 2 (market intelligence): research import, competitor management,
opportunity scoring and research reports.
Phase 3 (AI book factory): AI provider layer with cost control, manual
Claude workflow, optional local Ollama, concept, title, reader, outline,
brief and chapter generation, manuscript revisions and versions.
Phase 4 (originality and quality): Originality Guard (similarity, phrase,
title, citation, quotation, trademark and character checks), Quality Control
(content, formatting and compliance checks), owner review and the approval gate.
Phase 5 (production studio): configurable KDP spec profile, DOCX, print-ready
interior PDF, Kindle EPUB, front cover PNG, Kindle cover JPG, paperback
full-cover PDF, research and QC report PDFs, and formatting validation of the
generated files.
Phase 6 (KDP management): listing builder, owner password approval tied to
exact file versions, publishing checklist, guided KDP steps and status tracking.
Phase 7 (business analytics): KDP report CSV import with duplicate detection,
royalty and KENP calculations, sales dashboards, expenses, profit estimates
and report export.
Phase 8 (hardening): owner sign-in on every page, security audit and hardened
web server settings, full backups with verification and restore, deployment
scripts and checks for Windows and iPhone access, and mobile layout checks.
"""

__version__ = "0.17.3"
APP_NAME = "KDP AUTOPILOT AI"
CURRENT_PHASE = 8
