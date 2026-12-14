# KDP AUTOPILOT AI

AI-assisted Amazon KDP publishing workflow: research, book production, quality
checks and listing preparation, with **mandatory owner approval** before any
book is submitted. Primary marketplace: Amazon.com. Zero recurring API cost by
default.

> **Status: Phase 2 (Market intelligence) complete.** Phases 1-2 are built.
> Every later section in the app says plainly which phase delivers it and has
> no controls until then. Phase 3 starts only on the owner's go-ahead.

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
tests/                       pytest suite
.streamlit/config.toml       Local-only server settings
```

UI, database, services and domain vocabulary are separate packages. Later
phases add `providers/` (AI), `production/` and `analytics/` packages beside them.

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
| `KDP_OLLAMA_BASE_URL` | `http://localhost:11434` | Optional, not contacted yet |

## Schema upgrades

A new database is built from the models and stamped with the latest version.
For an existing database, pending migrations run in order, each in its own
transaction, after the file is backed up to `data/backups/`. To add a
migration, append a `Migration` to `MIGRATIONS` in `kdp_autopilot/db/migrations.py`
with explicit DDL, and add a test that upgrades from the previous version.

Current schema version: **2**. Version 2 adds ASIN, Best Sellers Rank, page
count and publication date to `competitors` (unique ASIN per niche) and the
`competitor_snapshots`, `niche_evidence` and `opportunity_scores` tables. A
Phase 1 database upgrades automatically on first start, after a backup.

## Safety rules built in from the start

- No Amazon or KDP connection, credentials or passwords; nothing is published.
- No crawling: Amazon links are only parsed, never opened. A test fails if any network library is imported.
- No copying of reviews, descriptions or book interiors; CSV files with such columns are refused.
- Uploads are checked for type, size, NUL bytes and binary content; filenames are sanitized; CSV exports are protected against spreadsheet formula injection.
- No paid API clients in the dependencies; external AI spend is capped at $0.
- Database, logs, `.env` and secrets are excluded from Git.
- Server binds to `localhost` by default.
- A crashing or missing check reports FAIL or NOT_EVALUABLE, never PASS.

## Test results

`python -m pytest` on Python 3.13, Streamlit 1.68, SQLAlchemy 2.1, Pydantic 2.14,
pandas 3.1: **189 passed** (63 from Phase 1, still passing, plus 126 for Phase 2,
including headless UI tests of the three research pages and a v1 to v2 upgrade
test). The app was also started with `streamlit run` and its health endpoint
answered `ok`.

## Known limitations

- No owner authentication yet. Run locally only. Login and approval security arrive in Phase 6, hardening in Phase 8.
- Settings are read-only in the UI; change them through environment variables.
- Manuscripts, chapters, versions, assets, metadata, approvals, publications, sales, expenses and book ideas are added by the phases that use them, through the upgrade process.
- Market data comes only from what you enter or import. There is no automatic data provider; the adapter interface is ready for an authorized one.
- A new observation replaces all of a book's latest market values, so a field left blank in it becomes unknown (the older value stays in history).
- Duplicates are detected by ASIN only; books saved without an ASIN are not matched.
- Rank bands mix formats and categories; treat scores as rough guidance.
- Research reports are Markdown, CSV and JSON. PDF export arrives with the document tooling in Phase 5.
- No restore command yet (backups are plain SQLite files; restore by copying one back while the app is stopped). Backup and restore tooling is Phase 8.
- Streamlit's responsive layout was checked through headless tests, not on a physical iPhone.
- Later-phase libraries (plotly, Pillow, python-docx, ReportLab, EbookLib, RapidFuzz, scikit-learn) are not installed yet, by design.

## Next phase

**Phase 3: Book Factory and Manuscript Editor** waits for the owner's go-ahead. It follows the
spec's Phase 3 scope and builds on the niches, competitors and scores from
Phase 2.
