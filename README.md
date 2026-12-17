# KDP AUTOPILOT AI

AI-assisted Amazon KDP publishing workflow: research, book production, quality
checks and listing preparation, with **mandatory owner approval** before any
book is submitted. Primary marketplace: Amazon.com. Zero recurring API cost by
default.

> **Status: v0.12.0.** All eight phases of the build
> specification are built. The app runs on your own computer; nothing is put
> online. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) to install and use it
> on Windows and an iPhone, and [SECURITY.md](SECURITY.md) for the security
> audit.

## Puzzle books, journals and planners (v0.12.0)

Two new makers under *Start here*, built like the Coloring book page. Both are
made by the app's own code on your computer: no AI, no account, no cost.

* **Puzzle book.** Pick word searches, sudoku and mazes (one or more), the
  difficulty (easy, medium or hard), how many puzzles (1 to 200), the book size
  and paper. Word searches use the built-in word lists (18 themes such as
  animals, fruit, ocean, space and sports) or your own words. Every puzzle is
  checked as it is made: each hidden word appears exactly once, each sudoku has
  exactly one solution, and each maze has one way through. The book has a title
  page, a page with the copyright line and how to play, one numbered puzzle on
  every page and all the answers at the back, 4 to a page. Notes pages are added
  at the end when the book needs more pages for KDP's 24-page minimum or an even
  page count. Look through the puzzles (with or without answers), make any one
  again, then make the print PDF, the full cover PDF and a front cover picture.
* **Journal and planner.** Pick page types (lined, dot grid, graph paper, daily
  planner, weekly planner, gratitude journal) in the order you want the
  sections, the line spacing (wide, college or narrow), how many pages (22 to
  400), the size and the paper. The book starts with a title page and a "This
  journal belongs to" page. Planner pages are undated, so they work in any year.
* **KDP Listing Builder and Publishing Manager.** Both pages now offer
  *Puzzle book* and *Journal or planner* under **Which book?**, with the same
  draft, checks, owner approval with your password, approved package, KDP steps,
  checklist and ASIN as coloring books. The draft description, keywords and
  categories are made for each kind, and the "matches the book" check catches a
  description that gets the puzzle or page counts wrong. Journals and planners
  are low-content books on KDP: the listing, the KDP steps and the checklist
  tell you to tick KDP's *Low-content book* box, and that KDP gives no free ISBN
  to them. Puzzle books are generally not low-content, so that box stays
  unticked.
* **Sales Analytics.** Report lines now match coloring books, puzzle books and
  journals too: by the ASIN you record in Publishing Manager, by the paperback
  ISBN in their listing, or by your own link on the Books tab. They show under
  their own kind (Coloring books, Puzzle books, Journals and planners) in the
  niche tables.
* **Home** has start cards for a puzzle book and a journal, and shows those
  books with their stage and next step.

KDP rules used (from KDP's own help pages on trim sizes, margins and
low-content books): no bleed inside, outside margins of at least 0.25 in, the
inside (gutter) margin grows with the page count, 24 pages at least, and
journals, planners and notebooks count as low-content. KDP's page maximum for
8.5 x 11 in books is lower than for smaller sizes (590 white, 550 cream); the
makers stay far below it.

## Fixes from the full test run (v0.11.1)

Every page was opened and both book makers were taken through to finished files
in a test run. Three problems in Create a book were fixed:

- When Claude sends a chapter that is too short or fails another check, step 3
  now says why, and step 4 has an **Ask Claude for these chapters again** box
  with a ready prompt, so you no longer have to fix it by hand in the
  Manuscript Editor.
- If Claude's answer has an extra chapter you didn't ask for, it is left out
  instead of being stuck onto the end of the chapter before it.
- The back cover's "Inside, you will learn to:" list no longer repeats "By the
  end, the reader can" on every line; it now reads "- choose five herbs that
  suit your window".

Book status and the AI declaration in the approval summary now read as words
(for example "Content complete" and "AI-generated") instead of codes.

## Premium look and Home page (v0.11.0)

The app has its own look: an indigo and gold theme, a dark sidebar with the
KDP Autopilot AI logo, a clean sign-in card, and cards, buttons and messages
styled the same way on every page. It all works offline: no web fonts, no
downloads, nothing new to install.

* **Home** is the first page after sign-in. It greets you, has two big
  buttons to start a book or a coloring book, and counts your books (in
  progress, ready to publish, published). Under **Your books** every written
  book and coloring book has a card with its stage, a progress bar, the one
  next thing to do and a **Continue** button that opens that book on the right
  page. **Sales** shows your estimated royalties and units once a KDP report is
  imported, and **Recent activity** lists what you did last, in plain words.
  System status and AI spending are folded into one line at the bottom.
* **The menu is grouped**: *Start here* (Home, Create a book, Coloring book,
  Puzzle book, Journal and planner),
  *Research*, *Write and design*, *Check*, *Publish and sell* and *System*.
  Most books only need the first group.
* **Create a book** shows its six steps as numbered chips: done steps are
  ticked in green and the current step is highlighted.
* Pages that have nothing to show yet (for example Cover Studio before any
  book has text) now link straight to the page that starts the work.
* On a phone the menu folds into the button at the top left, the logo shrinks
  to its icon and every card stacks in one column.

The look is set in `.streamlit/config.toml` (colors, corners) and
`kdp_autopilot/ui/theme.py` (a small stylesheet); the logo is in
`kdp_autopilot/ui/assets/`. The Home page's data comes from
`kdp_autopilot/services/home.py`, which only reads the database.

## Create a book (start here)

**Create a book** is the second page in the menu, right after Home. It takes you from a topic to
finished book files in six steps, with one thing to do in each step:

1. **Choose a topic.** Pick a niche you researched, or type a new topic. A
   topic without a market score can still become a book: tick the box to
   write it anyway (the choice is recorded). A market score only judges how
   well the book may sell; it is not needed to write it.
2. **Plan the book.** Choose a length (short, standard or long). One prompt
   asks Claude for the whole plan at once: title, subtitle, reader, every
   chapter and what each one covers. Copy it into claude.ai, paste the answer
   back, press **Save the plan**. You can plan again until the first chapter
   is written.
3. **Write the chapters.** Each prompt asks for several chapters at once (as
   many as fit in one Claude answer). Paste the whole answer: the app splits
   it into chapters, removes Claude's chat lines ("Here are the chapters…",
   "Would you like me to continue?"), and checks every chapter. A chapter cut
   off at the end of an answer is not saved and is asked for again in the
   next prompt.
4. **Read and approve.** Read each chapter on the page or download the text.
   Chapters with a problem (for example a leftover placeholder) are listed
   with a link to the Manuscript Editor. Tick the box and approve.
5. **Make the book files.** Type the author name, pick one of four cover
   styles, the paperback size and paper, and check the back cover text.
   One click makes the interior PDF, the full cover PDF, the Kindle EPUB, the
   Kindle cover picture and a Word file.
6. **Get it ready for KDP.** Download the files. The page lists what is
   still needed before publishing (originality check, quality checks, the
   KDP listing and your password approval) with links to those pages.

With **Ollama** installed on your computer, steps 2 and 3 can run by
themselves instead of copy and paste. The other pages (Book Factory,
Manuscript Editor, Cover Studio) stay for fine control and show the same book.

## Coloring book (the app draws the pages)

**Coloring book** is the third page in the menu. The app draws coloring
pages itself, with its own pattern engine. Nothing is downloaded, no AI model
or account is needed, and it works on any computer.

1. **Start a coloring book.** Type the title and author, pick one or more
   pattern styles, the detail level, the number of designs (1 to 100, 30 to
   start), the book size (8.5" x 11", 8" x 10", 8.5" x 8.5", 8.25" x 8.25" or
   6" x 9", from the KDP sizes saved in the app) and the paper (black ink on
   white or cream). Press **Draw the pages**.
   * **Styles:** mandalas, geometric tiles (hexagons, curved tiles, circles,
     diamonds, triangles, squares), doodle patterns (a page split into shapes,
     each filled with stripes, waves, scales, bricks and more) and quilt blocks.
   * **Detail:** Easy (big shapes, bold lines, for children), Medium (teens and
     adults) or Detailed (fine lines and small shapes, for adults).
2. **Look at your designs.** Every page is shown. Press **New design** under a
   page you don't like, or pick another style for that page. **Draw all pages
   again** replaces them all. Each design is kept as a style and a number, so
   it is drawn exactly the same way every time.
3. **Cover.** The cover is one of the app's designs filled with colors, with
   the title in a band at the top. Pick the colors and the design style, or
   press **New cover design**.
4. **Make the book files.** One click makes the print interior PDF, the full
   paperback cover PDF (back, spine and front, with bleed) and a front cover
   picture, then checks them: page size, page count, designs inside the
   margins, one design per right-hand page with a blank back, fonts embedded,
   cover size for the page count, and cover picture resolution.
5. **Listing.** Open **KDP Listing Builder** and choose **Coloring book** under
   "Which book?". The app drafts the description (design count, styles,
   detail level, size, paper), keywords, categories and a paperback price
   from the real page count. Tick the rights and AI checklists, read the
   description and press **Check and save listing**. The checks are made for
   coloring books: the title must match the cover, the description's design
   and page numbers must match the book, no Kindle or "printable" claims, no
   trademarks, KDP's keyword and category rules, and a price above the
   printing cost. The text originality checks for written books are skipped.
6. **Approve and publish.** Open **Publishing Manager**, choose **Coloring
   book**, sign in as the owner and re-enter your password to approve. Download
   the approved package (interior PDF, cover PDF, front cover picture,
   description, listing details and the KDP steps), tick the checklist and
   record what happened on KDP: submitted, published with its ASIN, or
   rejected. A coloring book is a paperback only. The steps say to leave KDP's
   low-content box unticked (KDP's help says coloring books are generally not
   low-content, which also keeps the free ISBN) and how to answer KDP's AI
   questions: the designs come from the app's own pattern code, not an AI
   image tool, but you give the answer yourself. If you redraw a page, change
   the cover or details, make the files again, save a new listing, or a file
   changes on disk, the approval is cancelled and you approve again. The app
   never uploads anything to KDP.

The interior starts with a title page, a copyright page with coloring tips, a
"This book belongs to" page with circles to test colors, and a blank page.
Then each design sits on a right-hand page with a blank back, so markers that
bleed through never spoil the next design. If the book is shorter than the
paper's minimum page count, blank pages are added at the end. The designs are
vector lines, so they print sharp at any size.

Files are kept in `data/coloring/<book>/` and listings in
`data/coloring_listing/<book>/` (both included in full backups) with their
SHA-256; a file changed or lost on disk is refused at download. A coloring
book approved for KDP is kept with its history and cannot be deleted.

## Best-seller list paste (Market Scanner)

The Market Scanner can read a whole Amazon best-seller list that you copy
and paste, so you can size up a niche in one step. Each niche is researched on
one Amazon store (Amazon.com, .co.uk, .ca, .com.au, .de, .fr, .es or .it), and
the list is read in that store's words and currency. The app still never visits
Amazon: you open the page in your own browser and copy the text.

| Area | What is real and tested |
| --- | --- |
| Paste reader | `research/bestseller_paste.py` reads text copied from a Best Sellers page on a PC or in iPhone Safari (`#1`, `#2` ... with title, author, star rating, number of ratings, format and price) and from a search results page (books found by their "by Author" line, kept in page order, sponsored ads left out by default). Delivery lines, buttons, badges, reseller offers and page footers are skipped. The list name and category ("Best Sellers in Nursing") are picked up and suggested as the niche name. |
| Unknown stays unknown | A field that is not on the page stays empty, never zero. Blocks with no readable title are listed as unread, never guessed. Rounded counts ("12.3K"), prices shown as a range and prices in another currency than the niche's store are flagged; the last two are left empty and never converted. Repeated books are flagged and left out unless you tick them. |
| Check before saving | An editable table: fix titles, authors, stars, ratings, prices and formats, untick rows, and optionally type each book's **Amazon BSR** (from its own page). Rows with a problem are listed and nothing is saved until they are fixed or unticked. |
| Saving | Books are saved as competitors in a niche you pick or a new one, with one research source (the optional page link is checked to be on the niche's Amazon store and stored without tracking parts, never opened) and a dated snapshot each. Pasting the same list again matches books by title, author and format and adds a new observation instead of a duplicate. The pasted text itself is not stored, and nothing from reviews or descriptions is kept. |
| Result | The niche is scored straight away with the scoring engine, with a quick read of the list (median ratings, how many books have under 400 ratings, how many are under 4 stars, price range, formats) and the books in list order. |
| Up to 50 books | The first 50 books are ticked to keep; more can be ticked by hand. |
| Rank is not sales | The list position (#1, #2 ...) is stored as the book's **List #**, **not** as its Best Sellers Rank, because the demand bands expect Amazon's overall rank ("#12,345 in Books"). A list alone therefore scores competition and pricing but not reader demand. Type the Amazon BSR for at least 3 books and add one research note (for example on content gaps) for a full score. No sales figures are calculated. |

### Copying a list

- **PC:** open the category's Best Sellers page, select from just above #1 to
  the last book (or Ctrl+A), Ctrl+C, then paste into **Market Scanner > Paste
  best-seller list**.
- **iPhone (Safari):** open the page, press and hold on #1, tap **Select
  All** (or drag the handles), tap **Copy**, then press and hold in the paste
  box and tap **Paste**.

### Sorting competitors (direct, related, indirect, unrelated)

Describe your planned book on a niche (**Market Scanner > Your planned
book**: kind of book, subject, audience and optional extra words). The app
then sorts every competitor by its title and category:

| Class | Meaning | Example for an animal coloring book for kids |
| --- | --- | --- |
| Direct | Same kind of book and same subject | "Cute Animals Coloring Book for Kids" |
| Related | Same kind of book, other subject, or written plainly for another audience | "Mandala Coloring Book", "Animal Coloring Book for Adults" |
| Indirect | Same subject, other kind of book | "Farm Animals Sticker Book" |
| Unrelated | Neither | "NCLEX-RN Review" |

Each book shows the class, the reason ("Same kind of book ('coloring book' in
its title) and subject ('cat' in its title)") and who set it. Change any class
in the Competitors table and press **Save class changes**: your choice is kept
when the app sorts again, until you press **Let the app decide the class
again** on that book. Unrelated books are kept and shown, never deleted. New
books are sorted as they are saved or pasted. The word lists are in
`research/classify.py` (`PRODUCT_TYPES`, `SUBJECT_SYNONYMS`, `AUDIENCES`);
a kind of book that is not listed is matched by its own words.

### Research Dashboard and history

**Research > Research Dashboard** shows one niche in charts (Plotly, drawn in
your browser, nothing sent anywhere):

- **Overview:** books researched, direct and related counts, how many books
  have a Best Sellers Rank, average stars, the latest opportunity score with
  its confidence and competition level, research progress (store, planned
  book, books, ranks, notes, scored), books by class, stars against number of
  ratings, the best ranks (one Amazon store at a time) and price ranges by
  format, plus the top of the pasted list.
- **History:** pick an earlier and a later research session (each paste, CSV
  import or day of typed books is one session) and see per book how its list
  position, rank, ratings, stars and price changed, which books are new and
  which dropped off, and a trend chart. Ranks from different Amazon stores and
  prices in different currencies are never compared. Ratings gained show
  reader activity, not sales.

The Home page has a small Research card with the number of niches, books and
the best score so far.

### Research a niche (guided, 8 steps)

**Research > Research a niche** walks you through one niche from start to
finish. Each step has a short explanation, help on every field and a message
when something is missing. Your place is saved per niche, so you can stop and
come back; **Back a step**, **Go to a step** and **Start this path again** never
delete what you saved.

1. **Objective:** why you are researching (a new idea, comparing niches,
   checking a niche you publish in, or watching a list over time), and the
   niche's name. Kept with the niche; it does not change the score.
2. **Store and category:** the Amazon store and category of the best-seller
   list, and the book you plan to make (kind of book, subject, audience).
3. **Import books:** paste a Best Sellers page, import a CSV file or type books
   in. Nothing is fetched from Amazon.
4. **Review books:** every saved book with what it is missing (format, price,
   number of ratings, rank). Remove anything read wrongly. Missing values stay
   unknown.
5. **Sort competitors:** direct, related, indirect and unrelated, with your
   corrections kept.
6. **Add ranks and prices:** a table of the competing books that have no Best
   Sellers Rank or price. Type what you copy from each book's own page; only
   empty values are filled, and they join the same research session in the
   history.
7. **Analysis:** score the niche (opportunity score or INSUFFICIENT DATA,
   competition level, demand indicators, confidence, missing information).
8. **Save or export:** Markdown, CSV, JSON or PDF. The report now includes the
   category, the planned book, each book's class and list position, the store
   of each rank, the demand indicators and, when the niche has two research
   sessions, what changed since the last one. The CSV adds `bsr_store`,
   `list_position` and `competitor_class` columns, and the importer reads it
   back (the class column is ignored on import, because classes come from your
   planned book).

## What Phase 8 delivers

| Area | What is real and tested |
| --- | --- |
| Sign-in on every page | `ui/login.py` and `ui/shell.py`: no page, not even the Dashboard, shows before the owner signs in. The first start shows a setup form that takes the one-time code from the terminal and log. Sign-out is in the sidebar. Uses the existing owner password rules (scrypt, 12 characters, lockout after 5 wrong answers, 30-minute idle and 8-hour limits). `KDP_REQUIRE_LOGIN=false` turns the gate off for development only; it is refused when `KDP_ENVIRONMENT=production`. |
| Full backups | `backup.py`: one zip holding a consistent copy of the database (SQLite online backup, safe while the app runs) and every stored file (production files, listings, uploads), with a manifest of SHA-256 hashes. Logs and older backups are left out. A backup is written under a temporary name and only then renamed, so a half-written zip never looks finished. Backup files are readable only by your user account where the system allows it. |
| Automatic backup | At each start, if the newest full backup is more than 24 hours old, one is made (not on a brand-new empty database). The 14 newest automatic and manual backups are kept (`KDP_BACKUP_KEEP`); safety copies made before a restore are never deleted automatically. A backup failure is logged and does not stop the app. |
| Checking a backup | Before anything is restored, the zip is checked: known format, no paths that escape the folder, no links, size limits against zip bombs, every file present with the hash in the manifest, the database passes SQLite's integrity and foreign-key checks, and its schema is not newer than this app. |
| Restore | `python -m kdp_autopilot.backup_cli restore FILE` (or `restore.bat`). It refuses while the app is running (the app writes a heartbeat file every page load), checks the zip, makes a safety backup of what you have now, unpacks into a staging folder, moves your current data to `data/restore-previous-<time>/` and puts the backup in place. If anything fails, your current data is put back. Afterwards an older database is upgraded and the restore is written to the audit log. You type RESTORE to confirm unless you pass `--yes`. |
| Backups page | Settings > Backups: make a full backup, list them, check one, and download one (the download is recorded in the audit log). Restore stays a command on the computer, because a restore must not happen while someone is using the app. |
| Readiness checks | `deploy_check.py` and Settings > Security: owner password set, sign-in on, production mode, a full backup in the last 7 days, paid AI off, and the web server settings (local address, XSRF and CORS protection, error details hidden, no static file serving). `--network` exits with an error when any line fails; the home Wi-Fi start scripts run it first and refuse to start. |
| Web server settings | `.streamlit/config.toml`: local address only, 25 MB upload limit, XSRF protection, error details hidden from the browser, no static file serving, no file watcher, no usage statistics. |
| Windows scripts | `scripts/windows/`: `install.bat`, `start.bat`, `start-home-wifi.bat`, `backup.bat`, `restore.bat`, `set-owner-password.bat`, `check.bat`. `scripts/run.sh` does the same on macOS and Linux. Windows line endings are kept by `.gitattributes`. |
| Mobile layout | The sidebar collapses on narrow screens; no page puts more than four columns side by side (Sales Analytics profit figures now use three and two), and a test checks every page for this. |
| Security audit | `SECURITY.md` maps each security rule in the specification to the code and the test that covers it, and lists the risks that remain. A test fails if `eval`, `exec`, `pickle`, `shell=True`, `os.system` or an unchecked upload widget appears in the code. |
| Documentation | `docs/DEPLOYMENT.md`: install and start on Windows, use from an iPhone on home Wi-Fi, back up and restore, readiness checks, macOS and Linux, and the choices for use away from home. |

### Backing up and restoring

```bash
python -m kdp_autopilot.backup_cli create          # make a full backup now
python -m kdp_autopilot.backup_cli list            # newest first
python -m kdp_autopilot.backup_cli verify FILE     # check a backup
python -m kdp_autopilot.backup_cli restore FILE    # stop the app first
```

Full backups are in `data/backups/full/`. Copy them to a USB drive or another
computer regularly: a backup on the same disk does not help if the disk fails.
Backups are not encrypted; keep them as private as the app itself.

## What Phase 7 delivers

The Sales Analytics page. **Nothing here contacts Amazon or KDP.** You download
reports from KDP's Reports page yourself, save them as CSV and import them.

| Area | What is real and tested |
| --- | --- |
| Report import | `analytics/kdp_reports.py` reads three KDP report kinds saved as CSV: the royalty report (units sold, refunded, net units, list, offer and delivery or printing cost, royalty type, transaction type, royalty, currency), the KENP read report (pages read) and the orders report (paid and free units). It finds the header row below any title lines, accepts common column-name variants, skips total rows, reads daily dates (2026-11-14, 11/14/2026) and monthly ones (2026-11, Nov 2026), and refuses future dates, unknown marketplaces, currencies that do not match the marketplace, and unit counts that do not add up, naming the row. Files up to 10 MB and 50,000 rows. Download a blank template for each kind. |
| No double counting | The same file (same SHA-256) is refused while its earlier import is active. Each line gets a key (report kind, period, book, marketplace, format, royalty and transaction type); a line already counted from another file is skipped as a duplicate. When the same line comes with **different** figures (a corrected report) the import stops until you choose: use the newer figures or keep the ones already counted. Exactly one line counts per key. Withdrawing an import (with a reason) stops its lines counting and lets any line it replaced count again. Imported lines can never be changed or deleted (database triggers), so the record of what was imported is complete. When a month has daily and monthly lines for the same book, monthly figures use the monthly lines. |
| Missing is never zero | Blank figures are stored as unknown and shown as "unknown". Every total says how many lines had no value, and a total with no known value is unknown. A month with no royalty report imported is listed as unknown, not zero. KENP royalties stay unknown until you enter that month's per-page rate. |
| Royalties | `analytics/royalties.py` recalculates each royalty line from its prices and plan (Kindle 70%: offer price minus delivery cost times 70%; Kindle 35%: offer price times 35%; print: list price times the rate minus printing cost; free promotions: zero) and shows where KDP's figure differs. KENP royalty = pages read times the rate you enter. Estimated royalties (reports plus KENP) and paid royalties (payments you record) are separate everywhere. |
| Dashboards | Profit in USD (estimated royalties, paid royalties, expenses, estimated profit, profit on paid), net profit by month, revenue trend, monthly and daily performance, book comparison and royalties by title, format comparison, marketplaces, best-performing niches and expenses by category, with filters for dates, books, marketplaces and formats. Charts use Plotly; unknown values are gaps, not zeros. |
| Books and niches | Report lines are matched to your book projects by ASIN or ISBN: your own links first, then ASINs recorded in Publishing Manager, then the paperback ISBN in a KDP listing. Matched books count under their niche. Unmatched identifiers are listed for you to link. |
| Expenses and payments | Add, change and delete expenses (advertising, cover design, editing, illustration, ISBNs, author copies, software, marketing, other), for one book or the business; import them from CSV. An entry with the same date, amount, category, book, description and vendor is refused unless you say it is a real second expense. Record royalty payments by month and marketplace or import them from CSV; a payment already recorded is skipped; references that look like bank or card numbers are refused. Every change is in the audit log. |
| Currencies | Money is kept in each line's own currency and never converted. Profit is worked out in USD only; lines and expenses in other currencies are listed separately and left out of profit with a note. |
| Export | A business report as Markdown or PDF, and CSV files for monthly and daily performance, royalties by title, formats, marketplaces, niches, profit by month, the sales lines, royalty checks, expenses and payments. Blank CSV cells mean unknown; text cells are protected against spreadsheet formulas. |

### Using Sales Analytics

1. On KDP's Reports page, download your royalty report (and the KENP and
   orders reports if you want them). Open each in a spreadsheet and save the
   sheet you need as CSV.
2. **Import reports**: upload the CSV, read the preview (new lines, lines
   already counted, lines with different figures, rows with problems), choose
   which figures count if asked, then "Import report".
3. **Royalties and payments**: enter the KENP per-page rate KDP published for
   each month, and record what KDP paid you.
4. **Expenses**: add your costs, or import them from CSV.
5. **Books**: link any ASIN or ISBN the app could not match to a book.
6. **Dashboard** and **Export**: pick dates and filters, read the figures and
   download the reports.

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
| Dashboard | Live counts from the database, external AI spend, system status and build progress. Replaced by the Home page in v0.11.0. |
| System Health | Python version, packages, data folder, database connection, foreign keys, schema version and cost control, each PASS / WARNING / FAIL / NOT_EVALUABLE, plus the recent audit log. |
| Settings | Read-only view of the effective configuration and cost limits. |
| Tests | 63 automated tests (pytest), synthetic data only, no network. |

## What Phase 2 delivers

| Area | What is real and tested |
| --- | --- |
| Market Scanner | Create niches, then paste a best-seller list (see above), add competitor books one at a time (form) or by CSV import with a preview, row-level errors and a downloadable template. Search, filter, open a book's observation history (with a rank chart), edit its details or delete it. |
| Amazon links | `research/amazon_urls.py` reads the ASIN from a link you paste and stores a clean `https://www.amazon.<store>/dp/<ASIN>` link for the niche's store (`research/marketplaces.py`). The app **never opens the link**. Links from another store than the niche's, look-alike hosts, ports, credentials in links and non-http schemes are refused. |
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
| Book projects | Started from a niche with a usable opportunity score (a NOT RECOMMENDED niche needs an extra confirmation), or from a niche without one after you tick "Start without a market score" (recorded in the audit log). Each project has a unique ID, its own manuscript and a link to the score it was started from. |
| Factory stages | Spec stages 1-9: five distinct concepts, title options (or your own), target reader and learning outcomes (editable), table of contents (review, then accept), chapter briefs, then each chapter separately. Stages are unlocked in order, and every prompt and answer is stored. |
| Answer checks | Answers must match a strict JSON shape (chapters are Markdown). They are refused when they reuse a competitor title (85% similarity), name a competitor author, ask to write in a named author's style, or contain placeholders or AI remarks ("As an AI…", "Here is your chapter"). Refused answers are kept in the request history with the reason. |
| Chapter checks | Content present, length against the brief's target, chapter heading, no placeholders or AI remarks, complete ending, brief points covered, no repeated paragraphs, and facts needing a source flagged as `[SOURCE NEEDED: …]`. Each is PASS / WARNING / FAIL / NOT_EVALUABLE. |
| Manuscript Editor | Edit any chapter; each save is a new numbered revision (never an overwrite), with history and a side-by-side diff. Save manuscript versions, download one as Markdown, and approve (lock) the newest version once every chapter is written and none fails its checks. |
| Never overwritten | Revisions can't be changed or deleted, and an approved version can't be changed or deleted, enforced by database triggers as well as by the app. Editing after approval needs an explicit confirmation, is audited, and starts a new version. |

### Using the Book Factory

For a guided path, use **Create a book** instead (see the top of this file).

1. Score a niche on the Opportunities page (optional: you can also start without a score).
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
`price` (in the niche's store currency), `currency` (optional; a row in another
currency is refused, never converted), `rating` (0-5), `review_count`,
`bsr` / `best_sellers_rank`, `bsr_store` (books, kindle or audible),
`list_position`, `page_count`, `publication_date`, `amazon_url`, `asin`,
`captured_at`, `notes`.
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

Since engine 3.0, competition, demand and pricing are measured on the books
that compete with your planned book: direct competitors count fully, related
ones at half weight, and indirect or unrelated books are shown but not scored.
Until you describe your planned book, every book counts. Best Sellers Ranks
from the Books store and the Kindle Store are never mixed: the store with most
ranks is scored and the other is shown apart. When most sorted books are direct
competitors the list is crowded (competition 5 points harder); when few are,
it is open (5 points easier). When under 40% of the books are direct or related,
confidence drops one level, because the list is mostly other kinds of books.

Beside the score the page shows the **competition level** (low, medium or
high, from the competition factor), the share of direct or related books, and
**demand indicators**: how many books have a rank, how many rank inside the top
10,000, list positions, average stars and, when a book was observed in two
sessions, the median ratings gained a month. Ratings growth shows readers are
active; it is never turned into a sales figure, and it is not scored. Production
feasibility gets a hint about what the app's own makers can produce (for
example, the coloring maker draws patterns, not animals), but only your own
Production feasibility notes are scored. There is still no eighth factor: market
relevance and direct competitor share feed the existing factors, so saved
weights keep working.

Scores are internal decision-support estimates, not Amazon ranking or sales
predictions. The rank and review bands are fixed heuristics in
`research/scoring.py` (engine version 3.0). Scores saved by engine 2.0 still
open as they were saved.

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
  research/amazon_urls.py    Amazon link parsing (never fetches)
  research/marketplaces.py   Amazon stores, currencies and local words
  research/schemas.py        Validated competitor, evidence and weights input
  research/csv_import.py     CSV preview and validation
  research/bestseller_paste.py  Pasted best-seller list reader and table checks
  research/classify.py       Direct, related, indirect or unrelated competitor classes
  research/feasibility.py    What the app's own makers can produce for a planned book
  research/history.py        What changed between research sessions
  research/scoring.py        Opportunity scoring engine
  research/reports.py        Markdown / CSV / JSON reports
  research/providers.py      Adapter interface for authorized data providers
  services/research.py       Niches, competitors, snapshots, sources, notes
  services/dashboard.py      Research Dashboard data and the Home research card
  services/research_flow.py  Progress through the guided Research a niche path
  services/opportunities.py  Weights, scoring runs, report data
  services/bootstrap.py      Start-up: settings, logging, database, audit
  services/health.py         Health/status checks
  services/audit.py          Audit trail
  services/stats.py          Dashboard counts
  ui/navigation.py           Sections and phases (pure data)
  ui/pages.py                Page renderers
  ui/shell.py                Page config, start-up errors, navigation
  ui/research_pages.py       Market Scanner, Opportunities, Research Library
  ui/dashboard_pages.py      Research Dashboard (overview and history charts)
  ui/research_flow_page.py   Research a niche (the guided 8 steps)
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
  analytics/values.py        Numbers, money in micro-units, dates, marketplaces, ASIN/ISBN
  analytics/kdp_reports.py   KDP report CSV reading, line keys for duplicate detection
  analytics/royalties.py     Royalty recalculation, KENP royalty, known/unknown sums
  analytics/ledger_csv.py    Expense and payment CSV reading
  analytics/aggregate.py     Dashboard tables, monthly profit, unknown months
  analytics/export.py        CSV tables and the Markdown business report
  services/sales.py          Imports, duplicates, withdrawal, book matching, KENP rates, payments, expenses
  ui/analytics_pages.py      Sales Analytics
  coloring/scene.py          Line drawings as shapes: PDF output and screen pictures
  coloring/patterns.py       The pattern engine: mandala, geometric, doodle and quilt designs
  coloring/book.py           Coloring book interior PDF, colored cover art, file checks
  services/coloring.py       Coloring books: designs, redraws, cover choice, build, stored files
  listing/coloring.py        Coloring book listing: draft, checks for a paperback-only coloring book
  services/coloring_publishing.py  Coloring books on KDP: listings, owner approval, status, ASIN, package
  ui/coloring_page.py        Coloring book page
  ui/coloring_kdp_pages.py   Coloring book, puzzle book and journal sections of the Listing Builder and Publishing Manager
  makers/kinds.py            The three made-book kinds: their choices, sizes and limits
  makers/puzzles.py          Word search, sudoku and maze makers, each checked as it is made
  makers/wordlists.py        Built-in word lists for word searches
  makers/puzzle_book.py      Puzzle book interior: puzzles, answers, notes pages
  makers/journal_book.py     Journal and planner interior pages
  makers/layout.py           Title, copyright and notes pages; margins; PDF writing
  makers/drawing.py          Simple shapes drawn to PDF and to screen pictures
  ui/maker_pages.py          Puzzle book and Journal and planner pages
  ui/login.py                Sign-in gate, first-time setup, sign-out
  backup.py                  Full backups, checks, restore with roll-back, heartbeat
  backup_cli.py              Backup command line (create, list, verify, restore)
  deploy_check.py            Readiness checks before opening the app to other devices
scripts/windows/*.bat        Install, start, home Wi-Fi, backup, restore, password, checks
scripts/run.sh               Start on macOS and Linux
scripts/lan_address.py       Shows the computer's home network address
tests/                       pytest suite
.streamlit/config.toml       Hardened local-only server settings
SECURITY.md                  Security audit and remaining risks
docs/DEPLOYMENT.md           Windows, iPhone, backups, deployment choices
```

UI, database, services, analytics and domain vocabulary are separate packages.

## Install

Requires Python 3.11 or later.

**Windows (easiest)**: double-click `scripts\windows\install.bat`, then
`scripts\windows\start.bat`. See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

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

For everyday use set `KDP_ENVIRONMENT=production` (the Windows and shell
start scripts do this), which makes sign-in impossible to switch off.

To use it from an iPhone on the same home Wi-Fi, run
`scripts\windows\start-home-wifi.bat` (or `scripts/run.sh --home-wifi`). It
runs the readiness checks first, refuses to start if any fails, and prints the
address to open on the phone. Only do this on your own trusted network: the
connection is plain HTTP, so others on the same Wi-Fi could read the traffic.
Never forward a router port to the app.

### Owner password

On the first start the terminal (and `data/logs/`) shows a one-time owner
setup code. Open the app, enter the code on the sign-in page and choose a
password (12 characters or more). A new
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
| `KDP_MARKETPLACE` | `amazon.com` | Publishing marketplace. Research niches pick their own Amazon store |
| `KDP_EXTERNAL_AI_ENABLED` | `false` | Paid providers stay off unless true |
| `KDP_MAX_EXTERNAL_API_SPEND_USD` | `0` | Rejected above 0 unless external AI is enabled |
| `KDP_OLLAMA_BASE_URL` | `http://localhost:11434` | Optional; contacted only when you choose Ollama. Local or private-network addresses only |
| `KDP_REQUIRE_LOGIN` | `true` | Sign-in on every page. Cannot be false in production |
| `KDP_AUTO_BACKUP` | `true` | Full backup at start when the newest is over 24 hours old |
| `KDP_BACKUP_KEEP` | `14` | Automatic and manual full backups kept (1-365) |

## Schema upgrades

A new database is built from the models and stamped with the latest version.
For an existing database, pending migrations run in order, each in its own
transaction, after the file is backed up to `data/backups/`. To add a
migration, append a `Migration` to `MIGRATIONS` in `kdp_autopilot/db/migrations.py`
with explicit DDL, and add a test that upgrades from the previous version.

Current schema version: **13**. Version 2 adds ASIN, Best Sellers Rank, page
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
used. Version 7 adds `sales_imports` (no deletes; only a withdrawal can be
recorded), `sales_records` (append-only), `sales_identifiers`, `kenp_rates`,
`royalty_payments` and `expenses`. Version 8 adds `coloring_books` (each
design stored as a pattern style and seed, plus the last build and its file
hashes). Version 9 adds `coloring_listings` (append-only), `coloring_approvals`
(no deletes; approved fields can never change), `coloring_publications`
(unique ASIN) and `coloring_events` (append-only) for coloring books on KDP.
Version 10 adds a `kind` (coloring, puzzle or journal) and `options_json` (the
word lists) to `coloring_books`, so puzzle books and journals use the same
tables, and `maker_identifiers` for your own sales links to those books.
Version 11 adds the list position, list name, rank store and import note to
competitors. Version 12 adds the niche's Amazon category. Version 13 adds the
planned book (kind, subject, audience, keywords) to niches and the class,
who set it and why to competitors.
Older databases upgrade automatically on first start, after a backup.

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
- Sales reports are only files you import; imported lines are append-only, the same file or line is never counted twice, and missing figures are never treated as zero.
- Since Phase 8 every page needs the owner's sign-in, full backups are made daily and checked before any restore, and the app refuses to open to the home network until the readiness checks pass.
- Only the signed-in owner, after re-entering the password, can approve publication. The approval is tied to exact versions and file hashes and is cancelled by any change. Nothing is submitted automatically; the KDP website is only shown as a link.

## Test results

Phase 8: `python -m pytest` on Python 3.13 with the same packages: **582 passed**. With the best-seller list paste: **613 passed**. With the Create a book page: **637 passed**. With the Coloring book maker: **696 passed** (59 new: the pattern engine, the print files and their checks, the service, a v7 to v8 upgrade and a headless test of the page). With coloring books in the KDP Listing Builder and Publishing Manager: **743 passed** (47 new: the coloring listing draft and checks, approval and its cancellation when anything changes, the KDP steps, checklist, ASIN and package, a v8 to v9 upgrade and headless tests of both pages). With the premium look and Home page (v0.11.0): **753 passed** (10 new: every book's stage and next step, the publishing status after approval, coloring book steps, recent activity in plain words, the sales summary, the grouped menu, escaping of book titles, and headless tests of the Home page and its Continue button; three updated because the Dashboard is now called Home). After the full test run (v0.11.1): **758 passed** (5 new: asking Claude again for short chapters, leaving out a chapter that was not asked for, the back-cover list, plain status words, and a headless test of the new step 4 box). With puzzle books, journals and made-book sales (v0.12.0): **779 passed** (21 new: word searches with every word exactly once, sudoku with one solution, mazes with one way through, the word lists, journal sections and pages inside the margins, both books to checked files, the listing drafts and checks for each kind, a journal through approval and its package, sales matched by ASIN and by your own link, Home cards, and headless tests of both new pages and of the KDP pages; older tests updated for the new menu entries and the v10 upgrade).

The 525 tests from Phases 1-7 still pass (three were updated: the Dashboard
test now signs in first, the Settings test expects the new backup button, and
the start-up test expects the daily backup on the second start), plus 57 for
Phase 8: the sign-in gate (no page before sign-in, first-time setup with the
code, wrong password, sign-out, gate switched off in development, production
refusing to switch it off), full backups (contents, hashes, excluded folders,
consistent copy while the database is open, naming, pruning that keeps
pre-restore copies, the daily automatic backup), backup checks against
tampered files, missing files, path tricks, links, oversized entries, a
damaged database and a newer schema, restore (refused while the app runs,
safety copy, previous data kept, roll-back when placing fails, an older
database upgraded, the audit entry), the command line, the Backups page, the
readiness checks on good and weakened server settings, the scan for dangerous
calls and unchecked uploads, `.gitignore`, passwords never reaching the log,
the Windows scripts, the home network address helper, and the mobile layout
rule on every page. The app was also started with `streamlit run` in
production mode; it listened on localhost only and its health endpoint
answered `ok`.

Phase 7: `python -m pytest` on Python 3.13, Streamlit 1.68, SQLAlchemy 2.1, Pydantic 2.14,
pandas 3.0, RapidFuzz 3.14, scikit-learn 1.10, pyspellchecker 0.9, Pillow 13.0,
python-docx 1.2, ReportLab 5.1, EbookLib 0.21, pypdf 7.4, Plotly 7.2: **525 passed**.

The 445 tests from Phases 1-6 still pass (six were updated for the v7 schema
and because Sales Analytics is now built, so the "not built yet" page is
tested with a made-up section), plus 80 for Phase 7: number, money and date
reading, marketplaces and ASIN/ISBN spelling, royalty, KENP and orders report
reading (header search, total rows, column variants, defaults, bad rows with
row numbers, repeated lines, size limits), royalty recalculation for Kindle
70% and 35%, paperback and free promotions, KENP royalty, expense and payment
CSVs, duplicate imports (same file refused, same lines in another file
skipped, conflicts needing a choice, use-newer and keep-existing, withdrawal
restoring the older line, re-import after withdrawal), append-only triggers,
daily and monthly lines not added together, unknown figures and months never
becoming zero, KENP royalty unknown until a rate is entered, book and niche
matching by link, ASIN and listing ISBN, paid versus estimated royalties,
expense add, change, delete and duplicate checks, other currencies left out of
USD profit, the Markdown, PDF and CSV exports, filters, a v6 to v7 upgrade, and
headless UI tests of the page (import preview, duplicate refusal, conflict
choice, dashboard and charts, withdrawal, forms and export). The app was also
started with `streamlit run` and the Sales Analytics page answered.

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

- Competitor classes come from English word lists and the book's title and category only (no descriptions are read). Books in German, French, Spanish or Italian stores are matched only on the words you type in your planned book, so check their classes by hand.

- Puzzle books and journals: puzzles are word searches, sudoku (9 x 9) and mazes (square grids); journals are the six page types listed above. Like coloring books, they skip the Originality Guard and Quality Control pages. Word search words are English. Categories in the draft are suggestions; check them on KDP's own category picker. Low-content rules can change: read KDP's help page before you publish a journal.

- Coloring books: the patterns are geometric (mandalas, tiles, doodles, quilt blocks). The app cannot draw animals, people or scenes. A few designs have some very small shapes where lines meet; redraw a page if it looks too busy. Coloring books go through the KDP Listing Builder and Publishing Manager, but not the Originality Guard or Quality Control pages, which check text. Coloring categories in the draft are suggestions; check them on KDP's own category picker.

- Use on the home network is plain HTTP: anyone else on the same Wi-Fi could read what is sent, including the password as you sign in. There is no HTTPS setup; use it only on your own trusted network. Use away from home is not set up (see docs/DEPLOYMENT.md for the options, which need your decision).
- Refreshing the browser page signs you out, because the sign-in lives in the open page only.
- Someone on the same network can lock the owner out for 5 minutes at a time by typing wrong passwords.
- The first-time setup code is written to the terminal and the log file until the owner password is set.
- Backups are not encrypted and are kept on the same disk unless you copy them elsewhere.
- The Windows `.bat` scripts were written for Windows but could only be checked by tests on Linux, not run on a Windows computer. The iPhone layout was checked by headless tests and layout rules, not in a real iPhone browser.
- No Content-Security-Policy or other extra browser security headers: Streamlit does not let an app set them. No outside penetration test was done.
- No Docker image is provided.
- One owner only. There is no password recovery by email: reset it with `python -m kdp_autopilot.owner_cli` on the computer running the app.
- This app never submits, uploads or publishes, and cannot see KDP. Statuses, dates and ASINs are only what you record; it cannot tell whether KDP really published or rejected a book.
- The listing limits, royalty rates and printing costs are starting values from KDP's published guidance as known when this was written, not checked against KDP's live site. Colour printing costs are the least certain. Check them on KDP and edit the rules where they differ; royalties shown are estimates and nothing predicts sales or ranking.
- Categories are free text: the app cannot see KDP's category list, so check each one exists in KDP's picker. Book writing, listings and publishing target Amazon.com in English. Research can use eight Amazon stores; pasted lists from the non-English stores were tested with typed samples, not real copied pages.
- Research prices stay in each store's currency. The price bands in the score are set for US dollars, so prices from other stores are shown but scored only through your own Pricing note.
- Listing checks are rule-based (word lists, patterns and comparisons with your book and research). They cannot judge whether a description is fair or appealing; you confirm that yourself.
- The draft description is plain and built from your own premise and chapter titles; expect to rewrite it.
- Settings are read-only in the UI; change them through environment variables.
- Sales Analytics reads CSV only. KDP gives XLSX workbooks: save each sheet as CSV first. The column names it accepts come from KDP's report layout as known when this was written and were not checked against live KDP downloads; a renamed column is reported as missing rather than guessed. Report layouts in other languages are not read.
- Royalty recalculation uses the published plan percentages and the prices in the report. VAT, KDP's own rounding, price changes within a period, expanded distribution and region-specific rules can make it differ; a difference is a prompt to check, not proof of an error.
- No currency conversion: profit is USD only and other currencies are listed separately. KENP royalties need you to enter the KDP Select per-page rate for each month and marketplace.
- Estimated royalties are what the reports say was earned, not what KDP paid; paid royalties are only what you record. The app cannot tell whether a month's report is complete, and it treats a month as covered once any royalty report line for it is imported.
- A month covered by a royalty report but with no lines for a marketplace counts as zero for that marketplace, because KDP's report lists every marketplace with sales.
- Page-read royalties are included in a month's estimate only when you imported a KENP report for it; the app cannot tell whether a book is in KDP Select.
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
- A new observation replaces a book's latest price, rating and number of ratings, so a field left blank there becomes unknown (the older value stays in history). A Best Sellers Rank or list place left blank keeps the last one you recorded, with the date it was seen.
- Books typed in or imported from CSV are matched by ASIN only; pasted lists are also matched by title and author. Books saved without an ASIN outside a paste are not matched.
- Rank bands mix formats and categories; treat scores as rough guidance.
- Research reports are Markdown, CSV, JSON and PDF.
- The automatic backup before a schema upgrade is still a plain SQLite file in `data/backups/`; full backups (database and files) are in `data/backups/full/`.

## Project status

All eight phases of the build specification are built and tested. Putting the
app online (reachable away from home) is deliberately not done: it needs your
decision, and possibly an account with a hosting or private-network service.
docs/DEPLOYMENT.md lists the choices and their risks.
