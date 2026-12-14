# KDP AUTOPILOT AI

AI-assisted Amazon KDP publishing workflow: research, book production, quality
checks and listing preparation, with **mandatory owner approval** before any
book is submitted. Primary marketplace: Amazon.com. Zero recurring API cost by
default.

> **Status: Phase 1 (Foundation) complete.** Only the foundation is built.
> Every later section in the app says plainly which phase delivers it and has
> no controls until then.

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
  services/bootstrap.py      Start-up: settings, logging, database, audit
  services/health.py         Health/status checks
  services/audit.py          Audit trail
  services/stats.py          Dashboard counts
  ui/navigation.py           Sections and phases (pure data)
  ui/pages.py                Page renderers
  ui/shell.py                Page config, start-up errors, navigation
tests/                       pytest suite
.streamlit/config.toml       Local-only server settings
```

UI, database, services and domain vocabulary are separate packages. Later
phases add `providers/` (AI), `research/`, `production/` and `analytics/`
packages beside them.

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
| `KDP_OLLAMA_BASE_URL` | `http://localhost:11434` | Optional, not contacted in Phase 1 |

## Schema upgrades

A new database is built from the models and stamped with the latest version.
For an existing database, pending migrations run in order, each in its own
transaction, after the file is backed up to `data/backups/`. To add a
migration, append a `Migration` to `MIGRATIONS` in `kdp_autopilot/db/migrations.py`
with explicit DDL, and add a test that upgrades from the previous version.

## Safety rules built in from the start

- No Amazon or KDP connection, credentials or passwords; nothing is published.
- No paid API clients in the dependencies; external AI spend is capped at $0.
- Database, logs, `.env` and secrets are excluded from Git.
- Server binds to `localhost` by default.
- A crashing or missing check reports FAIL or NOT_EVALUABLE, never PASS.

## Phase 1 test results

`python -m pytest` on Python 3.13, Streamlit 1.68, SQLAlchemy 2.1, Pydantic 2.14:
**63 passed**. The app was also started with `streamlit run` and its health
endpoint answered `ok`.

## Known limitations

- No owner authentication yet. Run locally only. Login and approval security arrive in Phase 6, hardening in Phase 8.
- Settings are read-only in the UI; change them through environment variables.
- Only the foundation tables exist. Manuscripts, chapters, versions, reports, assets, metadata, approvals, publications, sales, expenses, opportunity scores and book ideas are added by the phases that use them, through the upgrade process.
- No restore command yet (backups are plain SQLite files; restore by copying one back while the app is stopped). Backup and restore tooling is Phase 8.
- Streamlit's responsive layout was checked through headless tests, not on a physical iPhone.
- Later-phase libraries (pandas, plotly, Pillow, python-docx, ReportLab, EbookLib, RapidFuzz, scikit-learn) are not installed yet, by design.

## Next phase

**Phase 2: Market intelligence** — research import (user-provided Amazon.com
URLs recorded as evidence without crawling, manual entry, CSV import),
competitor management with snapshots, the opportunity scoring engine with
configurable weights and INSUFFICIENT_DATA handling, and research reports.
