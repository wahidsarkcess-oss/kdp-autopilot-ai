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
"""

__version__ = "0.4.0"
APP_NAME = "KDP AUTOPILOT AI"
CURRENT_PHASE = 4
