# KDP AUTOPILOT AI

AI-assisted Amazon KDP publishing workflow: research, book production, quality
checks and listing preparation, with **mandatory owner approval** before any
book is submitted. Primary marketplace: Amazon.com. Zero recurring API cost by
default.

> **Status: Phase 4 (originality and quality) complete.** Phases 1-4 are built.
> Every later section in the app says plainly which phase delivers it and has
> no controls until then. Phase 5 starts only on the owner's go-ahead.

## What Phase 1 delivers

| Area | What is real and tested |
| --- | --- |
| Configuration | `kdp_autopilot/config.py`: validated settings from `KDP_*` environment variables or a local `.env`. External AI is off and the spend cap is $0 by default; a non-zero cap is rejected unless external AI is explicitly enabled. |
| Logging | `kdp_autopilot/logging_setup.py`: console plus rotating file in `data/logs/`, with a filter that masks API keys, tokens and passwords. |
| Database | `kdp_autopilot/db/`: SQLite via SQLAlchemy 2, foreign keys enforced on every connection, transactional schema changes. |
| Initial models | `user_settings`, `audit_logs`, `ai_usage`, `niches`, `research_sources`, `competitors`, `projects` (UUID project IDs, 13 publication statuses). Unknown ratings, review counts and prices stay empty, never zero. Money is stored as integers. |
| Schema upgrades | `kdp_autopilot/db/migrations.py`: versioned upgrades, automatic SQLite backup before any pending migration, refusal to touch unknown or newer databases. |
| App shell | `app.py` + `kdp_autopilot/ui/`: Streamlit app with the 13 navigation sections from the spec plus System Health. Responsive layout for desktop and iPhone browsers. |
| Dashboard | Live counts from the database, external AI spend, system status and build progress. |
| System Health | Python version, packages, data folder, database connection, foreign keys, schema version and cost control, each PASS / WARNING / FAIL / NOT_EVALUABLE, plus the recent audit log. |
| Settings | Read-only view of the effective configuration and cost limits. |
| Tests | 63 automated tests (pytest), synthetic data only, no network. |

## What Phase 2 delivers

| Area | What is real and tested |
| --- | --- |
| Market Scanner | Create niches, then add competitor books one at a time (form) or by CSV import with a preview, row-level errors and a downloadable template. Search, filter, open a book's observation history (with a rank chart), edit its details or delete it. |
| Amazon.com links | `research/amazon_urls.py` reads the ASIN from a link you paste and stores a clean `https://www.amazon.com/dp/<ASIN>` link. The app **never opens the link**. Other marketplaces, ports, credentials in links and non-http schemes are refused. |
| Snapshots | Every save records a dated observation (price, rating, review count, Best Sellers Rank) with its source. Saving the same ASIN again in a niche adds an observation instead of a duplicate. An older observation is kept as history only. |
| Research sources | Each entry is tied to how it was gathered: manual entry, user-provided URL, CSV import or a public source you note down (forum, blog, search page). Research Library lists them all. |
| Owner research notes | 1-5 ratings with notes for content gaps, production feasibility, long-term relevance and the other factors, each dated, optionally with a public source link. |
| Opportunity scoring | `research/scoring.py`: seven weighted factors (reader demand 25, competition 20, content gaps 20, pricing 10, evidence quality 10, production feasibility 10, long-term relevance 5). Weights are editable and must add up to 100. Each run is saved with its weights, factor detail, confidence, evidence freshness and recommendation. |
| INSUFFICIENT_DATA | A niche gets no score when fewer than 3 competitors have market data, when reader demand can't be measured (needs 3+ Best Sellers Ranks) or when less than 70% of the weight could be scored. The app then says what is missing. Nothing is filled in with invented numbers. |
| Research reports | Markdown, competitor CSV (re-importable) and JSON per niche, from Research Library. |
| Provider adapter | `research/providers.py`: an interface for future authorized data providers. None ships; paid ones stay off unless explicitly allowed. The app needs no Amazon credentials. |

## What Phase 3 delivers

| Area | What is real and tested |
| --- | --- |
| AI provider layer | `kdp_autopilot/ai/`: one interface for every provider. **Manual Claude** (default, no API, no cost), **Ollama** (optional, local) and a disabled placeholder for future paid APIs. No paid AI client is installed, and a test fails if one is imported. |
| Cost control | `ai/cost.py`: every request passes a spend check. Local providers always pass. A paid provider would need external AI enabled, a cap above $0, a cost estimate within the remaining cap and the owner's confirmation; with the defaults it is always refused. Usage is recorded in `ai_usage`. |
| Manual Claude workflow | The Book Factory shows each prompt in a copy box. You paste it into Claude yourself, paste the answer back, and the app checks it before using it. Claude Code is never assumed to give free API access. |
| Ollama | `ai/ollama.py`: model list, connection test, generation with editable model, context length, temperature, top-p, answer length and timeout (saved in the database). Only `localhost` or private-network addresses are accepted, system proxies are bypassed, and a missing server or model gives a clear message instead of a crash. |
| Book projects | Started from a niche with a usable opportunity score (a NOT RECOMMENDED niche needs an extra confirmation). Each project has a unique ID, its own manuscript and a link to the score it was started from. |
| Factory stages | Spec stages 1-9: five distinct concepts, title options (or your own), target reader and learning outcomes (editable), table of contents (review, then accept), chapter briefs, then each chapter separately. Stages are unlocked in order, and every prompt and answer is stored. |
| Answer checks | Answers must match a strict JSON shape (chapters are Markdown). They are refused when they reuse a competitor title (85% similarity), name a competitor author, ask to write in a named author's style, or contain placeholders or AI remarks ("As an AI…", "Here is your chapter"). Refused answers are kept in the request history with the reason. |
| Chapter checks | Content present, length against the brief's target, chapter heading, no placeholders or AI remarks, complete ending, brief points covered, no repeated paragraphs, and facts needing a source flagged as `[SOURCE NEEDED: …]`. Each is PASS / WARNING / FAIL / NOT_EVALUABLE. |
| Manuscript Editor | Edit any chapter; each save is a new numbered revision (never an overwrite), with history and a side-by-side diff. Save manuscript versions, download one as Markdown, and approve (lock) the newest version once every chapter is written and none fails its checks. |
| Never overwritten | Revisions can't be changed or deleted, and an approved version can't be changed or deleted, enforced by database triggers as well as by the app. Editing after approval needs an explicit confirmation, is audited, and starts a new version. |

### Using the Book Factory

1. Score a niche on the Opportunities page.
2. Book Factory → Start a book project.
3. Pick **Manual Claude (copy and paste)** or **Ollama (local)**.
4. Press Generate for each stage. In manual mode, copy the prompt into a Claude
   chat and paste the whole answer back into "Claude's answer".
5. Select a concept, choose a title, check the reader profile, accept a table of
   contents, generate briefs, then write chapters one by one.
6. Edit and approve in the Manuscript Editor.

For Ollama, install it from ollama.com, run `ollama pull <model>` (for example
`llama3.2`), enter the model name under "AI provider settings" and press
"Test Ollama connection". Quality depends heavily on the model; small models
often fail the JSON checks, and a refused answer can simply be generated again.

## What Phase 4 delivers

Both pages work on a **saved manuscript version**, so every result is tied to
exact, unchangeable text (its content hash is stored with the report).

| Area | What is real and tested |
| --- | --- |
| Originality Guard | `quality/originality.py`: TF-IDF similarity to other documents, chapter-to-chapter repetition (8-word shingles plus TF-IDF), phrase matching against the comparison library and your other books, fuzzy title matching (RapidFuzz) against competitor titles, your other books and comparison titles, citation structure (undefined or unused footnotes, `[SOURCE NEEDED]` markers, author-year citations without references, unusable links; links are never opened), quotation checks (long or unattributed quotes), a trademark screen (built-in list plus your own watch list), a character and franchise screen, competitor author names, and an optional meaning check with a local Ollama embedding model. |
| Findings | Each finding is stored with its severity (LOW, MEDIUM, HIGH, SERIOUS), confidence, location and source evidence (matched excerpt, scores, compared title). A missing input makes a check NOT_EVALUABLE, never PASS. The summary always says it is a risk screen, not legal clearance. |
| Serious findings | SERIOUS findings (for example a long passage shared with a text you only hold as a short excerpt, a title almost identical to a competitor's, a trademark in the title, another's character in a story) block publishing approval until you change the text and review the new version, or dismiss the finding with a written reason. Dismissals are audited and the database refuses a dismissal without a note. |
| Comparison library | Add text you may keep (your own writing, public domain, licensed text, short excerpts) by pasting or uploading `.txt`/`.md`, with the reason you may keep it. Competitor interiors and reviews are never collected. |
| Quality Control | `quality/checks.py`: 28 checks in three groups, each PASS / WARNING / FAIL / NOT_EVALUABLE. **Content**: grammar (rule-based), spelling (offline US English dictionary plus your own word list), readability (Flesch, grade level against the age range), chapter completeness, repetition, accuracy (always your job, confirmed in your review), unsupported claims and statistics, citation integrity, audience suitability, consistency across chapters. **Formatting**: page size, margins, gutter, bleed, pagination, fonts, images, missing pages, cover, EPUB (all NOT_EVALUABLE until Phase 5 builds the files). **Compliance**: rights, AI-content disclosure (checked against which tools wrote the text), title and subtitle rules, listing metadata and description (Phase 6), a KDP content policy screen, trademark and copyright risk from the Originality Guard, target audience. |
| Rights and AI declaration | Your own statement of rights and AI use for text, images and translation. Declarations are append-only (a database trigger refuses changes); the newest applies. If this app's records show AI-written chapter text, declaring "no AI" fails. |
| Owner review | Both reports need your sign-off. The quality sign-off requires a confirmation that you checked facts, citations and the listed items, and is refused while the report is out of date (newer originality report, a dismissed finding or a new declaration since). |
| Approval gate | `services/quality.readiness`: the newest version must be approved, both reports current and reviewed, no open serious finding and no blocking check. The project moves between CONTENT_COMPLETE, QUALITY_REVIEW, QUALITY_FAILED and READY_FOR_APPROVAL. Because formatting and listing checks stay NOT_EVALUABLE until Phases 5 and 6, **no book can be READY_FOR_APPROVAL yet**; that is deliberate. |
| Reports | The Quality Control page downloads the combined report as Markdown or JSON (PDF with Phase 5). |

### Using the checks

1. Approve a manuscript version in the Manuscript Editor.
2. Originality Guard: add comparison texts if you have any, then press
   "Run originality review". Read each finding; dismiss only with a real reason,
   or change the text and save a new version. Mark the report reviewed.
3. Quality Control: save the rights and AI declaration, press "Run quality
   checks", work through the warnings, then confirm your review.

### CSV columns

Only `title` is required. Accepted headers (case and spacing ignored):
`title`, `author`, `format` (paperback, hardcover, kindle ebook...), `category`,
`price` (USD), `rating` (0-5), `review_count`, `bsr` / `best_sellers_rank`,
`page_count`, `publication_date`, `amazon_url`, `asin`, `captured_at`, `notes`.
Other columns are ignored with a warning. A file with a column for review text,
descriptions, excerpts or book interiors is refused, because that content must
not be copied. Limits: 2 MB, 2,000 rows, UTF-8 text. Blank cells stay unknown.

### How the score works

Reader demand comes from the median Best Sellers Rank, competition from review
counts (with a bonus where many books rate under 4.0), pricing from the median
price by format. Content gaps, production feasibility and long-term relevance
come only from your research notes. Evidence quality looks at how much data
there is, how complete and recent it is, and how it was gathered. When your
notes and the market data both cover a factor, your notes count for 30%.
The score is weighted over the factors that could be scored.
70+ with medium or high confidence is PURSUE, 50+ is INVESTIGATE FURTHER,
anything lower is NOT RECOMMENDED; an unscored niche is GATHER MORE DATA.
Evidence older than 90 days gives low confidence.

Scores are internal decision-support estimates, not Amazon ranking or sales
predictions. The rank and review bands are fixed heuristics in
`research/scoring.py` (engine version 2.0).

## Project layout

```
app.py                       Streamlit entry point (thin)
kdp_autopilot/
  config.py                  Settings and cost-control validation
  logging_setup.py           Logging with secret redaction
  domain/enums.py            Publication statuses, check results, book types, source types
  db/base.py                 Declarative base, naming conventions, timestamps
  db/session.py              Engine (FK + transactional DDL), session scope
  db/models.py               Initial SQLAlchemy models
  db/migrations.py           Schema versioning, backup-before-upgrade
  db/schema_v1.py            Frozen Phase 1 DDL (baseline for upgrades)
  files.py                   Filename and upload checks, spreadsheet-safe text
  research/amazon_urls.py    Amazon.com link parsing (never fetches)
  research/schemas.py        Validated competitor, evidence and weights input
  research/csv_import.py     CSV preview and validation
  research/scoring.py        Opportunity scoring engine
  research/reports.py        Markdown / CSV / JSON reports
  research/providers.py      Adapter interface for authorized data providers
  services/research.py       Niches, competitors, snapshots, sources, notes
  services/opportunities.py  Weights, scoring runs, report data
  services/bootstrap.py      Start-up: settings, logging, database, audit
  services/health.py         Health/status checks
  services/audit.py          Audit trail
  services/stats.py          Dashboard counts
  ui/navigation.py           Sections and phases (pure data)
  ui/pages.py                Page renderers
  ui/shell.py                Page config, start-up errors, navigation
  ui/research_pages.py       Market Scanner, Opportunities, Research Library
  ui/factory_pages.py        Book Factory, Manuscript Editor
  ai/base.py                 Provider interface, requests and results
  ai/cost.py                 Spend checks and usage records
  ai/manual.py               Manual Claude (copy and paste) provider
  ai/ollama.py               Local Ollama client (the only network code)
  ai/external.py             Disabled placeholder for paid APIs
  ai/registry.py             Builds the chosen provider
  factory/schemas.py         Validated concept, title, reader, outline, brief shapes
  factory/parsing.py         JSON extraction from model answers
  factory/prompts.py         Prompt builders with the originality rules
  factory/guards.py          Competitor title/author, style and placeholder checks
  factory/chapter_checks.py  Chapter structure checks
  services/book_factory.py   Projects and the generation workflow
  services/manuscripts.py    Revisions, versions, approval, Markdown export
  services/ai_settings.py    Saved Ollama options
  quality/text.py            Text helpers: words, sentences, shingles, syllables
  quality/reference_lists.py Built-in trademark, character and adult-theme lists
  quality/originality.py     Originality Guard checks and findings
  quality/checks.py          Content, formatting and compliance checks
  services/originality.py    Comparison library, watch list, reviews, dismissals
  services/quality.py        Declarations, quality reports, review, approval gate, export
  ui/quality_pages.py        Originality Guard, Quality Control
tests/                       pytest suite
.streamlit/config.toml       Local-only server settings
```

UI, database, services and domain vocabulary are separate packages. Later
phases add `production/` and `analytics/` packages beside them.

## Install

Requires Python 3.11 or later.

**Windows (PowerShell)**

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env   # optional
```

**macOS / Linux**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env     # optional
```

## Run

```bash
streamlit run app.py
```

Open http://localhost:8501. The database, logs and backups are created in
`./data/` on first start (excluded from Git).

To use it from an iPhone on the same Wi-Fi, run
`streamlit run app.py --server.address 0.0.0.0` and open
`http://<your-computer-ip>:8501`. Only do this on a trusted network: owner
login does not exist until Phase 6.

## Test

```bash
python -m pytest
```

GitHub Actions is not set up; run tests locally.

## Configuration

All settings are optional. See `.env.example`.

| Variable | Default | Notes |
| --- | --- | --- |
| `KDP_DATA_DIR` | `./data` | Database, logs, backups |
| `KDP_DB_PATH` | `<data>/kdp_autopilot.db` | Override the database file |
| `KDP_LOG_LEVEL` | `INFO` | DEBUG, INFO, WARNING, ERROR, CRITICAL |
| `KDP_ENVIRONMENT` | `development` | development, test, production |
| `KDP_MARKETPLACE` | `amazon.com` | Only Amazon.com is supported |
| `KDP_EXTERNAL_AI_ENABLED` | `false` | Paid providers stay off unless true |
| `KDP_MAX_EXTERNAL_API_SPEND_USD` | `0` | Rejected above 0 unless external AI is enabled |
| `KDP_OLLAMA_BASE_URL` | `http://localhost:11434` | Optional; contacted only when you choose Ollama. Local or private-network addresses only |

## Schema upgrades

A new database is built from the models and stamped with the latest version.
For an existing database, pending migrations run in order, each in its own
transaction, after the file is backed up to `data/backups/`. To add a
migration, append a `Migration` to `MIGRATIONS` in `kdp_autopilot/db/migrations.py`
with explicit DDL, and add a test that upgrades from the previous version.

Current schema version: **4**. Version 2 adds ASIN, Best Sellers Rank, page
count and publication date to `competitors` (unique ASIN per niche) and the
`competitor_snapshots`, `niche_evidence` and `opportunity_scores` tables.
Version 3 links `projects` to the opportunity score they started from and adds
`generation_requests`, `book_ideas`, `manuscripts`, `chapters`,
`chapter_revisions` and `manuscript_versions`, with triggers that keep
revisions and approved versions unchanged. Version 4 adds
`comparison_documents`, `originality_reports`, `originality_findings`,
`compliance_declarations` (append-only trigger) and `quality_reports`. Older databases upgrade
automatically on first start, after a backup.

## Safety rules built in from the start

- No Amazon or KDP connection, credentials or passwords; nothing is published.
- No crawling: Amazon links are only parsed, never opened. A test fails if any network library is imported outside the Ollama client.
- No copying of reviews, descriptions or book interiors; CSV files with such columns are refused.
- Uploads are checked for type, size, NUL bytes and binary content; filenames are sanitized; CSV exports are protected against spreadsheet formula injection.
- No paid API clients in the dependencies; external AI spend is capped at $0. Only the Ollama client may make a network call, and only to a local or private address.
- Prompts tell the model not to copy competitors or imitate any author; answers that do are refused.
- Database, logs, `.env` and secrets are excluded from Git.
- Server binds to `localhost` by default.
- A crashing or missing check reports FAIL or NOT_EVALUABLE, never PASS.
- Originality results never claim legal clearance; serious findings block approval until resolved, and human review is required.

## Test results

`python -m pytest` on Python 3.13, Streamlit 1.68, SQLAlchemy 2.1, Pydantic 2.14,
pandas 3.0, RapidFuzz 3.14, scikit-learn 1.10, pyspellchecker 0.9: **321 passed**.
The 277 tests from Phases 1-3 still pass, plus 44 for Phase 4: every originality
check (including severity by rights basis and an injected embedding model), every
quality check group, the services end to end (serious finding blocks, dismissal
with note, append-only declarations, stale reports, the approval gate, a gate
that passes once later-phase checks exist), the Ollama embedding call (mocked),
a v3 to v4 upgrade, and headless UI tests of both new pages. The app was also
started with `streamlit run` and its health endpoint answered `ok`.

## Known limitations

- No owner authentication yet. Run locally only. Login and approval security arrive in Phase 6, hardening in Phase 8.
- Settings are read-only in the UI; change them through environment variables.
- Assets, metadata, approvals, publications, sales and expenses are added by the phases that use them, through the upgrade process.
- Ollama was tested only against a simulated server, not a real one. Answer quality depends on the model you run.
- Originality checks only compare against what the app holds: your comparison library, your other books and recorded competitor titles. They cannot search the web or other published books, so a clean result is not proof of originality and never legal clearance.
- The trademark and character lists are short and not complete; add your own terms to the watch list.
- Grammar checks are rule-based (repeated words, a/an, spacing, sentence case, long sentences), not a full grammar review. Spelling uses a US English dictionary; names and capitalised words are skipped.
- Facts are never verified automatically and links are never opened; accuracy is confirmed by you in the review.
- Formatting checks are NOT_EVALUABLE until Phase 5 produces the files; description and listing checks until Phase 6. So no book can reach READY_FOR_APPROVAL yet.
- A change to the comparison library or watch list does not mark old originality reports out of date; run the review again after changing them.
- The embedding check was tested only with a simulated Ollama server.
- Approving a manuscript version locks its content only. Publication approval tied to the exact files, cover, metadata and quality report, with owner login, arrives in Phase 6.
- Manuscript export is Markdown only; DOCX, PDF and EPUB arrive in Phase 5.
- Chapters are generated one at a time on request; there is no batch "write the whole book" run.
- Answers longer than about 400,000 characters are refused; very long chapters should be split.
- Market data comes only from what you enter or import. There is no automatic data provider; the adapter interface is ready for an authorized one.
- A new observation replaces all of a book's latest market values, so a field left blank in it becomes unknown (the older value stays in history).
- Duplicates are detected by ASIN only; books saved without an ASIN are not matched.
- Rank bands mix formats and categories; treat scores as rough guidance.
- Research reports are Markdown, CSV and JSON. PDF export arrives with the document tooling in Phase 5.
- No restore command yet (backups are plain SQLite files; restore by copying one back while the app is stopped). Backup and restore tooling is Phase 8.
- Streamlit's responsive layout was checked through headless tests, not on a physical iPhone.
- Later-phase libraries (plotly, Pillow, python-docx, ReportLab, EbookLib) are not installed yet, by design.

## Next phase

**Phase 5: Production Studio** waits for the owner's go-ahead. It builds the DOCX,
print PDF, EPUB, cover and Markdown files, which is what lets the formatting
checks run.
