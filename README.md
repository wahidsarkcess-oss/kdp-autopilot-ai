# KDP AUTOPILOT AI

AI-assisted Amazon KDP publishing workflow: research, book production, quality
checks and listing preparation, with **mandatory owner approval** before any
book is submitted. Primary marketplace: Amazon.com. Zero recurring API cost by
default.

> **Status: Phase 6 (KDP management) complete.** Phases 1-6 are built.
> Every later section in the app says plainly which phase delivers it and has
> no controls until then. Phase 7 starts only on the owner's go-ahead.

## What Phase 6 delivers

The KDP Listing Builder and the Publishing Manager. **This app still never
submits, uploads or publishes anything, and never connects to Amazon or KDP.**
It prepares what you enter on KDP yourself and records what you say happened
there.

| Area | What is real and tested |
| --- | --- |
| Listing rules | `listing/rules.py`: an editable profile of KDP's listing limits as known when this was written (title and subtitle length, description 4,000 characters, 7 keywords of 50 characters, 3 categories, reading age 0-18, allowed description HTML tags, Kindle price range and the 70% price band, delivery cost per MB, paperback royalty rates and printing cost per page for each paper type). Saved as JSON, validated and audited; each listing stores the rules it was checked with. Royalty and printing-cost figures are estimates; KDP shows the real ones. |
| Listing draft | `listing/draft.py`: a first draft built only from your approved manuscript and your research: title and subtitle from the version, author from the cover, a description from your premise, reader and chapter titles, keywords only from phrases that appear in your book, categories you recorded for competitors, and median competitor prices when at least 3 are known (otherwise left empty, never invented). The rights and AI checklists and the description confirmation are always left for you to tick. |
| Listing checks | `listing/validate.py`, 12 checks: title matches the approved version, author matches the cover and is not a competitor author, keywords (count, length, no competitor titles or authors, no trademarks, no promotional or ranking claims, no store terms), categories, reading age, marketplace and language, formats (needs a production build whose files are unchanged), prices (KDP price ranges, 70% band, paperback price above printing cost, ISBN-13 check digit), rights declaration checklist, AI disclosure checklist (from your Quality Control declaration), description rules (length, allowed HTML only, no promotional claims, guarantees, review requests, links, contact details, competitor names or store terms), and description accuracy (chapter and page counts claimed must match the book, wording must come from the book, and you must confirm it). |
| Listing files | Each save is a new, append-only listing version with its **description TXT** and **listing metadata JSON** written once under `data/listing/` and recorded by SHA-256. A listing goes out of date when the version, build, cover, declaration or rules change, or a file is changed on disk. |
| Quality Control link | The "Metadata" and "Accurate book description" checks now come from the newest listing for the version. Without one, or with an out-of-date one, they stay NOT_EVALUABLE. A good book can now reach **READY_FOR_APPROVAL**. |
| Owner sign-in | `services/owner_auth.py`: one owner password, stored only as a salted scrypt hash. Set it up with the one-time code the app prints in the terminal and log at start (or with `python -m kdp_autopilot.owner_cli`). 12 characters minimum; 5 wrong answers lock it for 5 minutes; sessions end after 30 idle minutes or 8 hours; sign-in tokens are stored only as hashes; changing the password ends every session. This is never your Amazon password. |
| Approval | Only the signed-in owner can approve, and only after re-entering the password (one confirmation, one approval). The approval records the exact manuscript version and its hash, the production build and each file's hash, the cover design, the listing version and its two files, the rights and AI declaration, the quality and originality reports, and the time, with a fingerprint over all of it. Approval records cannot be changed or deleted (database triggers). |
| Invalidation | Every time the Publishing Manager loads, and before any status change or export, the approved items are compared with the book as it is now and every file is re-hashed. Any difference (new manuscript version or edited chapter, new build, changed file on disk, new cover design, new listing, new declaration, new report) cancels the approval with the reason, and the book goes back to quality review. After you have submitted on KDP, a change only warns you. |
| Status tracking | The owner moves the book through: approved, uploading on KDP, submitted, published, rejected (with a note), on hold (with a note), and reopen. "I submitted it" needs every publishing-checklist item ticked; "Published" needs an ASIN. Every change is an append-only event with time, actor and note. |
| Checklist and guidance | A publishing checklist for the formats you sell (ticks belong to one approval), step-by-step KDP instructions, and the official KDP website address shown as a link you open yourself. |
| ASIN entry | Record the ASIN KDP gives each format: format-checked, unique across your books, refused when it is a competitor's ASIN from your research. The Amazon product address is shown as text and never opened. |
| File export | A zip of exactly what was approved (print interior PDF, cover PDF, EPUB, Kindle cover, description TXT, metadata JSON, quality report, KDP steps) with a manifest of SHA-256 hashes. Only available while the approval is valid. |

### Using the KDP pages

1. In Quality Control, record the rights and AI declaration. In Cover Studio,
   build the production files.
2. **KDP Listing Builder**: start from the draft, add keywords and categories,
   set prices, tick the rights and AI checklists yourself, read the
   description and confirm it, then "Check and save listing". Download the
   description TXT and metadata JSON if you want them.
3. Run the originality and quality reviews again and mark them reviewed. The
   book becomes "Ready for your approval".
4. **Publishing Manager**: set up the owner password (first time only), sign
   in, re-enter the password and approve.
5. Download the approved package, open KDP yourself and follow the steps, tick
   the checklist, and record each status change and ASIN here.

## What Phase 5 delivers

Cover Studio turns a **saved manuscript version** and a **cover design** into
the files KDP asks for, then checks those files. Nothing is uploaded anywhere.

| Area | What is real and tested |
| --- | --- |
| KDP spec profile | `production/kdp_specs.py`: trim sizes, bleed, minimum outside margins, gutter steps by page count, page limits and paper thickness per paper type, spine text minimum, cover safe zone, barcode area, minimum image resolution and Kindle cover sizes. The starting values come from KDP's published guidance as known when this was written; every number can be edited in Cover Studio (saved as JSON, validated, audited), and each build stores the profile it used. Calculations: interior page size, gutter, margins, bleed, spine width, full-cover size, pixels needed. |
| Print interior PDF | `production/pdf_interior.py` (ReportLab): title page, copyright page, contents with page numbers, one chapter per page start, mirrored inside and outside margins, page numbers in the footer, headings, lists, quotes, tables, footnotes. Fonts are embedded (Bitstream Vera, or Liberation where installed). The gutter widens by itself when the page count needs it, and short books can be padded to KDP's minimum page count. |
| Editable DOCX | `production/docx_writer.py` (python-docx): same trim size and mirrored margins, page-number footer, Heading 1 per chapter so Word's navigation and contents work. |
| Kindle EPUB | `production/epub_writer.py` (EbookLib): EPUB 3 with title, author, language and a unique identifier, cover image, navigation document and NCX, one XHTML file per chapter, no scripts or remote resources. |
| Covers | `production/cover.py` (Pillow): three layouts, colours, font, optional uploaded picture (you confirm you have the rights). Writes a front cover PNG at trim size and 300 dpi, a 1600 x 2560 Kindle JPG, and a one-page paperback full-cover PDF (back, spine, front, bleed) sized from the interior's real page count, with back text kept clear of the barcode area and spine text only when the book is thick enough. A contrast warning appears for hard-to-read colours. |
| Cover picture uploads | `production/images.py`: only real PNG or JPEG files (decoded, not just named so), 25 MB and 80 million pixel limits ("decompression bomb" files refused), at least 200 px a side. Each picture is re-encoded as a clean PNG, which drops camera data and anything hidden after the image; the original bytes are never stored. |
| Formatting checks | `production/validate.py` reads the files back and runs the ten checks from the spec: page dimensions, margins (text measured from the fonts' glyph widths and word spacing), gutter, bleed, pagination (page numbers read back from the footer), font embedding, image resolution, missing pages (chapter titles found on the pages the layout recorded), cover dimensions (recalculated from the interior's page count) and EPUB structure (mimetype, container, package metadata, manifest, spine, navigation, well-formed XHTML, no scripts, remote resources or XML entities). Each is PASS / WARNING / FAIL; a missing or unreadable file is FAIL, never PASS. |
| Stored files | Every file is stored by its SHA-256 hash under `data/production/`, recorded in the `assets` table and linked to its build. Builds, files, cover designs and their links are append-only (database triggers). |
| Quality Control link | The ten formatting checks in Quality Control now come from the newest build of the version. Before they are used, every file is re-hashed: a missing or changed file, or a build of different text, makes every formatting check FAIL. Without a build they stay NOT_EVALUABLE. A newer build marks the quality report out of date. |
| Report PDFs | The Quality Control report and the research report can now be downloaded as PDF as well (fonts embedded). |

### Using Cover Studio

1. Save (and ideally approve) a manuscript version.
2. Cover Studio, **Cover design**: enter the author name, pick a layout,
   colours and font, optionally upload a picture and confirm your rights to it,
   and save. The preview shows the front cover.
3. **Print settings and build**: pick trim size, paper, bleed, font size,
   spacing and margins, then press "Build production files". The cover
   calculator shows spine width and cover size for any page count.
4. **Files and checks**: download the files and read each formatting check.
5. Run Quality Control again so it uses the new build.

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
| Quality Control | `quality/checks.py`: 28 checks in three groups, each PASS / WARNING / FAIL / NOT_EVALUABLE. **Content**: grammar (rule-based), spelling (offline US English dictionary plus your own word list), readability (Flesch, grade level against the age range), chapter completeness, repetition, accuracy (always your job, confirmed in your review), unsupported claims and statistics, citation integrity, audience suitability, consistency across chapters. **Formatting**: page size, margins, gutter, bleed, pagination, fonts, images, missing pages, cover, EPUB (from the newest Cover Studio build since Phase 5; NOT_EVALUABLE without one). **Compliance**: rights, AI-content disclosure (checked against which tools wrote the text), title and subtitle rules, listing metadata and description (Phase 6), a KDP content policy screen, trademark and copyright risk from the Originality Guard, target audience. |
| Rights and AI declaration | Your own statement of rights and AI use for text, images and translation. Declarations are append-only (a database trigger refuses changes); the newest applies. If this app's records show AI-written chapter text, declaring "no AI" fails. |
| Owner review | Both reports need your sign-off. The quality sign-off requires a confirmation that you checked facts, citations and the listed items, and is refused while the report is out of date (newer originality report, a dismissed finding or a new declaration since). |
| Approval gate | `services/quality.readiness`: the newest version must be approved, both reports current and reviewed, no open serious finding and no blocking check. The project moves between CONTENT_COMPLETE, QUALITY_REVIEW, QUALITY_FAILED and READY_FOR_APPROVAL. Until Phase 6 the listing and description checks stayed NOT_EVALUABLE, so no book could reach READY_FOR_APPROVAL; since Phase 6 they come from the saved KDP listing. |
| Reports | The Quality Control page downloads the combined report as Markdown, JSON or PDF. |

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
  production/kdp_specs.py    Editable KDP spec profile and print calculations
  production/fonts.py        Free fonts found on this computer (embedded in PDFs)
  production/markdown.py     Small Markdown parser shared by all writers
  production/book.py         Book content passed to the writers
  production/pdf_flow.py     PDF styles and Markdown-to-PDF blocks
  production/pdf_interior.py Print interior PDF
  production/docx_writer.py  Editable DOCX
  production/epub_writer.py  Kindle EPUB 3
  production/images.py       Cover picture upload checks
  production/cover.py        Front, Kindle and paperback full covers
  production/validate.py     Ten formatting checks on the files
  production/report_pdf.py   PDF versions of the reports
  services/production.py     Spec profile, stored files, cover designs, builds
  ui/production_pages.py     Cover Studio
  listing/rules.py           Editable KDP listing limits, royalty and printing-cost estimates
  listing/model.py           Listing fields, rights and AI checklists
  listing/validate.py        The 12 listing checks
  listing/draft.py           First draft from the approved book and your research
  services/listing.py        Listing rules, versions, files and staleness
  services/owner_auth.py     Owner password, sessions, lockout, re-entry
  services/publishing.py     Approval, invalidation, statuses, checklist, ASINs, export
  owner_cli.py               Set or reset the owner password from the terminal
  ui/kdp_pages.py            KDP Listing Builder, Publishing Manager
tests/                       pytest suite
.streamlit/config.toml       Local-only server settings
```

UI, database, services and domain vocabulary are separate packages. A later
phase adds an `analytics/` package beside them.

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
`http://<your-computer-ip>:8501`. Only do this on a trusted network: the
owner password protects approval and publishing actions only; every other
page is open to anyone who can reach the address until Phase 8.

### Owner password

On the first start the terminal (and `data/logs/`) shows a one-time owner
setup code. Enter it on the Publishing Manager page with a new password. A new
code is made at each start until the owner is set up. To set or reset the
password from the computer that runs the app:

```bash
python -m kdp_autopilot.owner_cli
```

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

Current schema version: **6**. Version 2 adds ASIN, Best Sellers Rank, page
count and publication date to `competitors` (unique ASIN per niche) and the
`competitor_snapshots`, `niche_evidence` and `opportunity_scores` tables.
Version 3 links `projects` to the opportunity score they started from and adds
`generation_requests`, `book_ideas`, `manuscripts`, `chapters`,
`chapter_revisions` and `manuscript_versions`, with triggers that keep
revisions and approved versions unchanged. Version 4 adds
`comparison_documents`, `originality_reports`, `originality_findings`,
`compliance_declarations` (append-only trigger) and `quality_reports`. Version 5
adds `assets`, `cover_designs`, `production_builds` and
`production_build_assets` (all append-only) and links each quality report to
the production build it used. Version 6 adds `owner_accounts` (one row),
`owner_sessions`, `listing_versions` and `publication_events` (append-only),
`publication_approvals` (no deletes; approved fields can never change) and
`publications` (unique ASIN), and links each quality report to the listing it
used. Older databases upgrade automatically on first start, after a backup.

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
- Uploaded pictures are decoded and re-encoded before storage; stored files are checked against their SHA-256 hash before they are offered for download or used by Quality Control.
- Only the signed-in owner, after re-entering the password, can approve publication. The approval is tied to exact versions and file hashes and is cancelled by any change. Nothing is submitted automatically; the KDP website is only shown as a link.

## Test results

`python -m pytest` on Python 3.13, Streamlit 1.68, SQLAlchemy 2.1, Pydantic 2.14,
pandas 3.0, RapidFuzz 3.14, scikit-learn 1.10, pyspellchecker 0.9, Pillow 13.0,
python-docx 1.2, ReportLab 5.1, EbookLib 0.21, pypdf 7.4: **445 passed**.

The 364 tests from Phases 1-5 still pass (seven were updated for the v6
schema, the owner setup code at start, the two new pages and the KDP address
now kept in the Amazon link module), plus 81 for Phase 6: listing rules,
royalty and printing-cost estimates, ISBN check digits, every listing check
on good and bad input (competitor names, promotional claims, guarantees,
review requests, links, scripts, wrong counts, unticked checklists), the
draft, owner sign-in (setup code, hashing, lockout, idle and absolute expiry,
password re-entry, password change and local reset, the command line), the
listing service (files, append-only records, out-of-date listings, edited
files), Quality Control using the listing, approval (owner and fresh password
required, exact items linked, records that cannot be changed), invalidation by
each kind of change including files edited on disk, every status change, the
checklist, ASIN rules, the export package and its hashes, a v5 to v6 upgrade
that keeps quality reports, and headless UI tests of both pages, including a
full approve-to-published run.

Phase 5 had 43 new tests; the 321 tests from Phases 1-4 still pass (six were updated for the new PDF
download buttons, the Cover Studio page and the v5 schema), plus 43 for Phase 5: the KDP calculations
and spec validation, the Markdown parser, every writer (interior PDF, DOCX,
EPUB, all cover layouts, report PDFs), the ten formatting checks on good files
(with and without bleed, uneven margins) and on deliberately broken ones
(unembedded font, wrong page size, text in the margin, cover that no longer
matches the page count, low-resolution artwork, small Kindle cover, seven kinds
of broken EPUB, missing and unreadable files), picture upload checks (renamed,
damaged, cut-short, too small, too large, decompression bomb, metadata
removed), the services end to end (stored hashes, append-only records, changed
or missing files failing Quality Control, stale reports, refused requests), a
Phase 4 to v5 upgrade, and headless UI tests of Cover Studio.

Phase 4 had 44 new tests: every originality
check (including severity by rights basis and an injected embedding model), every
quality check group, the services end to end (serious finding blocks, dismissal
with note, append-only declarations, stale reports, the approval gate, a gate
that passes once later-phase checks exist), the Ollama embedding call (mocked),
a v3 to v4 upgrade, and headless UI tests of both new pages. The app was also
started with `streamlit run` and its health endpoint answered `ok`.

## Known limitations

- The owner password protects approval, status changes, the checklist, ASIN entry and the export only. The other pages have no login; run locally or on a trusted network. App-wide login and hardening are Phase 8.
- One owner only. There is no password recovery by email: reset it with `python -m kdp_autopilot.owner_cli` on the computer running the app.
- This app never submits, uploads or publishes, and cannot see KDP. Statuses, dates and ASINs are only what you record; it cannot tell whether KDP really published or rejected a book.
- The listing limits, royalty rates and printing costs are starting values from KDP's published guidance as known when this was written, not checked against KDP's live site. Colour printing costs are the least certain. Check them on KDP and edit the rules where they differ; royalties shown are estimates and nothing predicts sales or ranking.
- Categories are free text: the app cannot see KDP's category list, so check each one exists in KDP's picker. Only Amazon.com and English are supported.
- Listing checks are rule-based (word lists, patterns and comparisons with your book and research). They cannot judge whether a description is fair or appealing; you confirm that yourself.
- The draft description is plain and built from your own premise and chapter titles; expect to rewrite it.
- Settings are read-only in the UI; change them through environment variables.
- Sales and expenses are added by Phase 7, through the upgrade process.
- Ollama was tested only against a simulated server, not a real one. Answer quality depends on the model you run.
- Originality checks only compare against what the app holds: your comparison library, your other books and recorded competitor titles. They cannot search the web or other published books, so a clean result is not proof of originality and never legal clearance.
- The trademark and character lists are short and not complete; add your own terms to the watch list.
- Grammar checks are rule-based (repeated words, a/an, spacing, sentence case, long sentences), not a full grammar review. Spelling uses a US English dictionary; names and capitalised words are skipped.
- Facts are never verified automatically and links are never opened; accuracy is confirmed by you in the review.
- The KDP numbers in the spec profile are starting values from KDP's published guidance as known when this was written. They were not checked against KDP's live site; compare them with KDP's current help pages before publishing and edit the profile where they differ.
- The EPUB check is the app's own structural check, not the official EPUBCheck tool (which needs Java). KDP's previewer may still find problems it does not.
- The formatting checks cannot see the page the way a person does: they do not judge overlapping text, widows and orphans, or how a cover looks. Use KDP's previewer and look at the files yourself.
- The paperback cover PDF is one 300 dpi picture, so its text is not selectable and the file is larger than a vector cover would be.
- DOCX files do not embed fonts; they use the font name, and Word substitutes it if the font is not installed.
- Images written in Markdown (`![...](...)`) are not embedded in the PDF, DOCX or EPUB; their description is shown instead, with a note on the build.
- Only Latin-script text is tested; the bundled fonts may not cover other scripts.
- Hardcover covers, colour interiors with pictures, and fixed-layout eBooks are not supported.
- EbookLib is licensed AGPL-3.0. That is fine for running this app yourself; check the licence before distributing the app to others.
- A change to the comparison library or watch list does not mark old originality reports out of date; run the review again after changing them.
- The embedding check was tested only with a simulated Ollama server.
- Chapters are generated one at a time on request; there is no batch "write the whole book" run.
- Answers longer than about 400,000 characters are refused; very long chapters should be split.
- Market data comes only from what you enter or import. There is no automatic data provider; the adapter interface is ready for an authorized one.
- A new observation replaces all of a book's latest market values, so a field left blank in it becomes unknown (the older value stays in history).
- Duplicates are detected by ASIN only; books saved without an ASIN are not matched.
- Rank bands mix formats and categories; treat scores as rough guidance.
- Research reports are Markdown, CSV, JSON and PDF.
- No restore command yet (backups are plain SQLite files; restore by copying one back while the app is stopped). Backup and restore tooling is Phase 8.
- Streamlit's responsive layout was checked through headless tests, not on a physical iPhone.
- Plotly (analytics) is not installed yet, by design.

## Next phase

**Phase 7** (sales analytics) waits for the owner's go-ahead.
