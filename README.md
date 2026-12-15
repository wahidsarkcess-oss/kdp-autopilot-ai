# KDP AUTOPILOT AI

AI-assisted Amazon KDP publishing workflow: research, book production, quality
checks and listing preparation, with **mandatory owner approval** before any
book is submitted. Primary marketplace: Amazon.com. Zero recurring API cost by
default.

> **Status: Phase 3 (AI book factory) complete.** Phases 1-3 are built.
> Every later section in the app says plainly which phase delivers it and has
> no controls until then. Phase 4 starts only on the owner's go-ahead.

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

Current schema version: **3**. Version 2 adds ASIN, Best Sellers Rank, page
count and publication date to `competitors` (unique ASIN per niche) and the
`competitor_snapshots`, `niche_evidence` and `opportunity_scores` tables.
Version 3 links `projects` to the opportunity score they started from and adds
`generation_requests`, `book_ideas`, `manuscripts`, `chapters`,
`chapter_revisions` and `manuscript_versions`, with triggers that keep
revisions and approved versions unchanged. Older databases upgrade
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

## Test results

`python -m pytest` on Python 3.13, Streamlit 1.68, SQLAlchemy 2.1, Pydantic 2.14,
pandas 3.0: **277 passed**. The 189 tests from Phases 1-2 still pass, plus 88
for Phase 3: providers and cost guard (Ollama is mocked, no server needed),
answer parsing and checks, the full manual workflow from concept to approved
version, revision and version immutability, a v2 to v3 upgrade, and headless
UI tests of the Book Factory and Manuscript Editor. The app was also started
with `streamlit run` and its health endpoint answered `ok`.

## Known limitations

- No owner authentication yet. Run locally only. Login and approval security arrive in Phase 6, hardening in Phase 8.
- Settings are read-only in the UI; change them through environment variables.
- Assets, metadata, approvals, publications, sales and expenses are added by the phases that use them, through the upgrade process.
- Ollama was tested only against a simulated server, not a real one. Answer quality depends on the model you run.
- Book Factory checks are basic safeguards, not an originality, plagiarism, fact or legal review. Similarity, consistency, fact-check and editorial checks arrive in Phase 4, which is also where a manuscript must pass quality control.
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
- Later-phase libraries (plotly, Pillow, python-docx, ReportLab, EbookLib, RapidFuzz, scikit-learn) are not installed yet, by design.

## Next phase

**Phase 4: Originality and quality** waits for the owner's go-ahead. It adds
the similarity, consistency, fact and editorial checks to the manuscripts the
Book Factory produces.
