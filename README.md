# KDP AUTOPILOT AI

AI-assisted Amazon KDP publishing workflow: research, book production, quality
checks and listing preparation, with **mandatory owner approval** before any
book is submitted. Zero recurring API cost by default: everything runs on your
own computer with free tools.

> **Status: v0.39.2.** All eight phases of the build specification are built,
> plus smarter best-seller research (v0.13.0) and an online mode (v0.14.0).
> The app runs on your own computer, or free on Streamlit Community Cloud with
> your data kept in a private GitHub repository
> ([docs/STREAMLIT_CLOUD.md](docs/STREAMLIT_CLOUD.md)). See
> [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)
> to install and use it on Windows and an iPhone, [SECURITY.md](SECURITY.md)
> for the security audit and [CHANGELOG.md](CHANGELOG.md) for what changed in
> each version.

Profit-focused tools are documented in [docs/PROFIT_FEATURES.md](docs/PROFIT_FEATURES.md): import provider keyword
metrics, compare saved niches by owner-entered budget, estimate per-sale royalties and target prices, and model
Kindle promotion scenarios from your own assumptions.

## Start here

1. **Install** on Windows: double-click `scripts\windows\install.bat`, then
   `scripts\windows\start.bat`. It opens the app in your browser (it picks
   another port by itself if 8501 is busy).
2. **Sign in:** on the first start, type the setup code shown in the black
   window and choose a password. On your own phone or computer, tick **Keep me
   signed in on this device for 7 days** so a reload doesn't ask again.
3. **Research a niche:** open *Research > Research a niche* and follow the 8
   steps. Copy an Amazon Best Sellers page in your own browser and paste it in
   step 3; the app reads it, sorts competitors and gives one plain verdict, or says
   *No verdict yet* and what to add when there is too little to go on.
4. **Make a book:** *Create a book* (written books), *Coloring book*, *Puzzle
   book*, *Journal and planner*, *Tracing book* or *Why book*, all under *Make a book*.
5. **Publish yourself:** the *KDP Listing Builder* and *Publishing Manager*
   prepare the listing and files and need your password to approve. The app
   never uploads or publishes anything; you do that on KDP.

## Home: the Creator Studio

Home opens with a top bar (greeting, **Search** your books by title,
**Alerts** for problems the tracker found on a book, and the **AI** services
the app can use), then:

* four cards: **Books in progress**, **Ready to publish**, **Research
  opportunities** (niches you scored, and how many are worth pursuing) and
  **Quality score** (checks passed in each book's latest quality report, or
  "Not checked yet"). Every number comes from your own records;
* **Continue your work**: your unpublished books with cover, stage, progress,
  last change and a **Continue** button;
* **Publishing readiness** of a written book: manuscript, claims, originality,
  quality, files, listing and your approval, green / amber / red / grey;
* **Research spotlight**: your best scored niches, with their real score,
  demand and competition, or "not evaluated" where there was too little data;
* **AI assistant**: Claude by copy and paste (always on), Ollama (only on your
  own computer) and paid AI (off unless you turn it on). There is no chat;
* **Quick tools**, the start cards, sales and recent activity.

## Light and dark mode

Use the **Light / Dark** switch in the sidebar or in Settings. The choice is
saved and follows you to your phone. Streamlit switches theme only when the
page loads, so the switch reloads the page once; when you are not kept
signed in on that device it saves the choice for the next visit instead
(Streamlit's own ⋮ > Settings switches at once).

## The menu

The menu has seven entries, so it fits on a phone screen without scrolling.
**Home** and **My books** open straight away. Each of the others opens a short
list of pages, with one line on what each page is for:

* **Make a book**: Create a book, Coloring book, Puzzle book, Journal and
  planner, Tracing book, Why book;
* **Publish and sell**: KDP Listing Builder, Publishing Manager, Sales
  Analytics, Pricing and Promotions, Ads and True Profit;
* **Research**: Research a niche, Market Scanner, Research Dashboard,
  Opportunities, Keyword Intelligence, Research Library;
* **Edit and check**: Book Factory, Manuscript Editor, Cover Studio,
  Originality Guard, Quality Control;
* **Settings, backups, help**: Settings, Backups (a tab of Settings), Help,
  System Health.

The arrow at the top of a page goes back to its list. To have every page in
the menu instead, turn on **Always show every page in the menu** in Settings.

## AI models (OpenRouter, optional)

Copy and paste with Claude stays the main way to write, and costs nothing.
If you want the app to ask an AI model itself, you can use
[OpenRouter](https://openrouter.ai): one key, many models, several of them
free.

1. Make a key on openrouter.ai. Put it in the app's secrets, never on a
   page: on Streamlit Community Cloud open the app's **Settings > Secrets**
   and add `OPENROUTER_API_KEY = "your key"`; on your computer add
   `OPENROUTER_API_KEY=your key` to `.env`. Restart the app.
2. Open **Settings > AI models**, turn OpenRouter on and save. Free-only mode
   is on by default and the default model is `openrouter/free`, which picks
   a free model.
3. Press **Refresh the model list** to choose a model for each task (book
   planning, writing, editing, marketing; market research, quality control
   and claims assistance can be set too, for later).
4. In **Create a book**, "Who writes the text?" now offers OpenRouter. Press
   the button to plan the book or write the next chapter; in the writing
   check, "Or let OpenRouter write the fixes" fills in the fixes. In the
   **KDP Listing Builder**, "Draft the description, keywords and
   categories with OpenRouter" fills those three fields from the approved
   text; you check them, tick that the description is accurate and save. The
   same draft works without OpenRouter: copy the prompt into Claude and paste
   the answer back.
   In the **Book Factory**, choose OpenRouter as the "AI provider" and each
   stage button (concepts, titles, reader, table of contents, briefs,
   chapters) asks OpenRouter when you press it.
   In **Quality Control > Fix and proofread**, choose what to do at the
   top: fix sentences that need a source, proofread spelling and grammar,
   or make a chapter longer (the tab opens on the one with work to do).
   Press the OpenRouter button, or copy the prompt into Claude and paste
   the answer. You see the fixes or the new pages first: untick or edit
   any, then press one button to save them as a new version (the approved
   version never changes), or send them to Corrections instead. Approve
   the new version right there, after ticking that you have read it.

The answer goes through the same checks as a pasted answer. AI never
approves, verifies a claim, settles an originality finding, publishes or
uploads anything, and every request and its cost are listed under Usage.

**Free and paid.** A model counts as free only when OpenRouter lists its
price as exactly $0; unknown pricing is never free. Free requests ask
OpenRouter for zero-price endpoints and name no fallback model, so nothing
can switch to a paid model quietly. Paid requests stay off unless every one
of these is true: free-only mode is off, paid requests are on in Settings >
AI models with a budget above $0, the app's paid-AI lock is open
(`KDP_EXTERNAL_AI_ENABLED = "true"` and `KDP_MAX_EXTERNAL_API_SPEND_USD`
above 0), the estimate fits both limits, and you tick the confirmation for
that one request. When OpenRouter does not report a request's cost, the
estimate (the most it could cost) is counted.

**The key** is used only for requests to openrouter.ai. It is never stored
in the database, a backup, a log, a prompt or an export, and never shown.
The model list is public and is fetched without it.

## My books

**My books**, right under Home in the menu, lists every book you have worked
on: written books, coloring books, puzzle books, journals and tracing books. Each has
**Open** (carry on where you left off), **Download (ZIP)** (the text and every
book file made so far) and **Delete** (tick to confirm). A deleted written
book can be restored under **Deleted books** at the bottom of the page; a
coloring, puzzle or journal book is deleted with its files. Any book can be
deleted, also one approved or published on KDP: its approval history can't
be erased, so it is taken off every list with its records (and files) kept,
and it can be restored under **Deleted books** too.

## Create a book

**Create a book** is the first page under *Make a book* in the menu. It takes you from a topic to
finished book files in six steps, with one thing to do in each step:

1. **Choose a topic.** Pick a niche you researched, or type a new topic. A
   topic without a market score can still become a book: tick the box to
   write it anyway (the choice is recorded). A market score only judges how
   well the book may sell; it is not needed to write it.
2. **Plan the book.** Choose the **kind of book** (novel, short stories,
   children's picture story, non-fiction, practical guide, self-help,
   business, course book, workbook, activity book, reference, guided
   journal, or let Claude choose), a length and who it is for. Under *More
   choices*: the way of writing, how deep, a structure, and your own number
   of chapters and words. One prompt asks Claude for the whole plan at once: title, subtitle, reader, every
   chapter and what each one covers. Copy it into claude.ai, paste the answer
   back, press **Save the plan**. You can plan again until the first chapter
   is written. The app then shows the **outline** with its own checks; change
   titles or points if you like and approve it before anything is written.
   Under **Structure** you can pick a template (educational
   workbook, nursing clinical skills manual, practice exercises, case
   studies, assessment checklists): every chapter then gets the same
   sections, with an answer key at the end. The clinical template also makes
   every clinical statement and figure need checking before approval.
3. **Write the chapters.** Each prompt asks for several chapters at once (as
   many as fit in one Claude answer). Paste the whole answer: the app splits
   it into chapters, removes Claude's chat lines ("Here are the chapters…",
   "Would you like me to continue?"), and checks every chapter. A chapter cut
   off at the end of an answer is kept, and the next prompt asks only for the
   rest. Each prompt carries the people, terms and facts of the plan and what
   the earlier chapters said. Right after you paste, the **writing check** lists every
   sentence Quality Control would block (a figure or clinical fact with no
   citation, research wording such as "studies show", a [SOURCE NEEDED]
   marker), with the reason and how to fix it. It gives a ready-made fix
   prompt: paste it into Claude, paste Claude's "FIX 1: …" lines back and
   press **Put Claude's fixes in**. The next chapters' prompt waits until the
   flags are fixed, or until you tick that you will fix them before
   approving. Case studies, exercises and answers under their own headings
   are not flagged. The writing prompts list the sources in your Reference
   library, the only ones Claude may cite.
4. **Read and approve.** The step starts with the **score** of the book, what
   to fix first, the pictures of a picture story, and the **editing round**
   (see *Edit and score a book* below). Read each chapter on the page or download the text.
   Chapters with a problem (for example a leftover placeholder) are listed
   with a link to the Manuscript Editor. The writing check runs again: fix
   what is left with Claude, or tick that you keep those sentences on
   purpose and will verify each with a source in Quality Control. Tick the
   box and approve.
5. **Make the book files.** Type the author name, pick the cover colors
   and one of the cover designs (the pictures show them with your own title), the
   paperback size, paper and **page design**, and check the back cover text.
   A book with pictures can have one of them on its cover.
   One click makes the interior PDF, the full cover PDF, the Kindle EPUB, the
   Kindle cover picture and a Word file.
6. **Get it ready for KDP.** Download the files. The page lists what is
   still needed before publishing (originality check, quality checks, the
   KDP listing and your password approval) with links to those pages.

To remove a book, open **Delete this book** under it and tick to confirm.
It disappears from the app but its records are kept, so **Deleted books**
(at the bottom of the page) can restore it. A book approved, submitted or
published on KDP can't be deleted.

Under each book, **The whole way to Amazon** lists its sixteen stages, from
researching the niche to recording the KDP status, ticks the ones done,
names anything that went wrong or out of date, and links to the next stage.

With **Ollama** installed on your computer, steps 2 and 3 can run by
themselves instead of copy and paste. The other pages (Book Factory,
Manuscript Editor, Cover Studio) stay for fine control and show the same book.

## Edit and score a book

**Edit and score a book** is under *Check* in the menu, and part of step 4 of *Create a book*. It works
for any written book.

* **Is it ready?** One card gives the answer: not assessed, in progress, needs attention, awaiting
  verification, blocked or publication-ready. Under it stand the next step and a button to the place
  where you do it. The same card is in step 4 and 6 of *Create a book* and in the Publishing Manager.
  A high score alone never makes a book ready.
* **What stops it** lists each problem with a number, the place, the exact words, why it matters and what
  to do. A problem closes when a new check no longer finds it. Where a check can be wrong you can keep
  something as it is, with an explanation.
* **Look up** and **Work out by hand** hold the statements and answers that no program can settle. Say where
  you looked; "looked up" is no source. Claude can look for sources first.
* **A second, cold reading** is one copy and paste into a new chat for most books. It lists problems only.
* **Paste Claude's whole answer.** It starts with a line from the prompt that names the chapters or statements it is
  about, so the answer counts for those, even when the list changed while you were away.
* **The ten scores** (content, accuracy, originality, structure, readability, readers, completeness,
  editing, look, ready for the shop) each say what they rest on and how sure they are.
* **Show the whole report** adds the files (each one is opened and compared with your approved text), every
  requirement, the eight stages and every check. **Download the report** saves it all.
* **Edit with Claude.** One prompt holds as many chapters as fit. Claude answers with ratings (each must
  quote the book, or it doesn't count), changes word for word, parts to write again and statements to
  look up. You see every change first and untick what you don't want. The text before each change stays
  in the chapter's history.
* **Tidy the text** corrects small slips (double spaces, quotes, dashes, a space before a comma).
* **Write one part again** replaces one section and leaves the rest of the chapter letter for letter.
* **Facts to look up** lists what the plan rests on and what the editor doubts. Your tick is your word.
* **What it can't tell** is listed in the report: it can't search the web or other books, and it can't
  tell whether a statement is true. An editor's rating is an AI's reading.

**Figures.** Claude may add a figure as a small block of text; the app draws it: steps, cycle, timeline,
bars, line, number line, dot plot, scatter plot, fraction, tree and comparison. `[lines: 4]` makes
writing lines and `[ ]` a tick box.

**Pictures for a picture story.** Step 4 asks Claude to draw three pages at a time, as SVG code. Paste
the answer; the app checks it (shapes only: no scripts, links or fonts) and turns it into a picture for
print. Use one chat for the whole book so the characters stay the same, or upload your own pictures.

How it is built, and how to add a kind or a check: [docs/WRITTEN_BOOKS.md](docs/WRITTEN_BOOKS.md).
What stops a book and why, and how a fact is checked: [docs/PUBLICATION_GATE.md](docs/PUBLICATION_GATE.md).

## Coloring book (the app draws the pages)

**Coloring book** is under *Make a book* in the menu. The app draws coloring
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
3. **Cover.** Pick the colors, then one of the three designs; each is shown
   with your own title: **Half colored, with pencils**, **Full pattern with a
   label** or **Light, with an arched window**. **New picture** draws the art
   again. The back shows your back cover text and three pages of the book. The
   titles inside the book match the cover. A book made before v0.28 keeps its
   older cover until you press **Use this design** under one of the new ones.
4. **Make the book files.** One click makes the print interior PDF, the full
   paperback cover PDF (back, spine and front, with bleed) and a front cover
   picture, then checks them: page size, page count, designs inside the
   margins, one design per right-hand page with a blank back, fonts embedded,
   cover size for the page count, and cover picture resolution.
5. **Listing.** Press **Next: write the KDP listing** under the files (or open
   **KDP Listing Builder** and choose **Coloring book** under "Which book?").
   The app drafts the description (design count, styles,
   detail level, size, paper), keywords, categories and a paperback price
   from the real page count, and says what one sale earns at that price. Tick the rights and AI checklists, read the
   description and press **Check and save listing**. The checks are made for
   coloring books: the title must match the cover, the description's design
   and page numbers must match the book, no Kindle or "printable" claims, no
   trademarks, KDP's keyword and category rules, and a price above the
   printing cost. The text originality checks for written books are skipped.
   What you type here is kept as you go (v0.33): if you are signed out, reload or
   open another page before saving, it is back when you return, marked **Not
   saved yet**. Tap outside a box before you leave, so its last words are kept
   too. Your saved listing and an approval change only when you press the button.
   The same goes (v0.34) for a book's title, author and **back cover text**, for
   the words or weekly questions of a designed journal, for step 5 of **Create a
   book** and for the cover design in **Cover Studio**.
6. **Approve and publish.** Press **Next: approve it in Publishing Manager**
   under the saved listing (or open **Publishing Manager** and choose
   **Coloring book**) and sign in as the owner. Look at the cover and every
   printed page, 12 at a time, then re-enter your password to approve. Then
   follow **Put it on KDP** on the same page (see "From your phone to KDP"
   below) and record what happened: submitted, published with its ASIN, or
   rejected. A coloring book is a paperback only. The steps say to leave KDP's
   low-content box unticked (KDP's help says coloring books are generally not
   low-content, which also keeps the free ISBN) and how to answer KDP's AI
   questions: the designs come from the app's own pattern code, not an AI
   image tool, but you give the answer yourself. If you redraw a page, change
   the cover or details, make the files again, save a new listing, or a file
   changes on disk, the approval is cancelled and you approve again. The app
   never uploads anything to KDP.
7. **Make the next book.** On the book's page, **Make another like this**
   starts the next book of a series: the same styles, detail level, author,
   paper, cover colors and back text, with every design new. The title is
   filled in as "..., Volume 2" and you can change the size, level and number
   of designs. Its listing starts from the earlier book's keywords,
   categories, reading age and price (raised if the new book's printing costs
   more); the description is drafted fresh. You still check the new book,
   make its files, tick the rights boxes and approve it. Puzzle books and
   journals have the same button.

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

## Puzzle books, journals and planners

Two makers under *Make a book*, built like the Coloring book page. Both are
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
* **Puzzle book in large print.** Choose *Large print* under *Print size* (8.5 x 11
  or 8 x 10 in). Every letter and number in the book, the answers too, is then 18
  point or bigger, black and without serifs, the squares and paths are bigger, and
  the cover says LARGE PRINT. KDP's own large-print box asks for 16 point. The app
  measures the finished pages, and only then lets the cover and listing say "large
  print" and tells you to tick KDP's box. The answers take 2 word searches or 4
  sudoku or mazes to a page.
* **Journal and planner, Simple pages.** Pick page types (lined, dot grid, graph paper, daily
  planner, weekly planner, gratitude journal) in the order you want the
  sections, the line spacing (wide, college or narrow), how many pages (22 to
  400), the size and the paper. The book starts with a title page and a "This
  journal belongs to" page. Planner pages are undated, so they work in any year.
* **Journal and planner, Designed journal.** Guided pages with painted artwork and
  a matching cover, for any readers (v0.36). Type **who** will write in it and
  **what** it is about, pick a log book, a guided journal or a planner, then
  copy the app's prompt into Claude and paste the answer: the questions, the log
  page, the table, the title and the listing words are then written for these
  readers. Or use the app's own general questions, without Claude. The app leaves
  out quotations, brand names, health promises and anything that doesn't fit, tells
  you what it left out, and writes the safety note itself. Read every page: the
  app can't judge whether a question is good.
  Five ready-made journals (self-care, the first months with a baby, caring for
  someone at home, living with a long-term condition, a nurse's first year) are
  in the same list. Change what you like: how many months and weeks, how often
  each of the 27 page types comes back, the printed words (or, in a ready-made
  journal, your own weekly questions), the look (wild rose, lavender, meadow,
  eucalyptus, bluebell, or map lines without flowers in navy, green or charcoal),
  size, paper and cover. Color paper gets paintings; black-and-white paper gets
  fine ink drawings of the same shapes. All artwork is drawn by the app's own code
  and runs to the edge of the page, so these books use KDP's *Bleed (PDF only)*
  setting. Making a color book takes about 10 seconds to half a minute.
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

## Tracing books

*Tracing book*, under *Make a book*, makes workbooks for young children with real
lines, shapes, letters, numbers and first words to trace. The app's own code
draws every page and picture: no AI, no account, no cost.

1. Pick a ready-made book: **The full workbook** (lines to first words, 108
   pages, ages 3-5), **Lines, curves and shapes** (40 pages, ages 2-4), **ABC
   letters, big and small** (62 pages, ages 3-6), **Numbers 0 to 20** (30 pages,
   ages 3-5) or **First words** (44 pages, ages 4-6). The cover and sample pages
   show under it.
2. Type your author name (after the first book it is filled in) and press
   **Make this book**.
3. Look through the pages. If you like, change the title, the size (8.5 x 11 or
   8 x 10), the cover color or which parts are in the book.
4. Press **Make the book files**, then go on to the KDP listing, the page check,
   approval and "Put it on KDP" as for every other book.

How the letters work: upright print ("ball and stick") with a numbered start dot
for each stroke, arrows, evenly spaced dots, a row with fewer dots and a row to
write alone. Letters start at the top and round letters go anticlockwise, the way
plain print is usually taught (University of Utah Reading Clinic letter formation;
New Zealand Ministry of Education, *Teaching Handwriting*, 2025). Schools differ in
a few letters, and the book says so on its page for grown-ups. The letters are the
app's own strokes, not a font, and the 96 pictures are its own drawings.

KDP: black and white on white paper, no bleed. KDP's help does not name tracing
workbooks in its low-content question; it says activity books and children's books
are generally not low-content, so the app leaves that box for you to answer, with
that advice. The AI answers start at "AI-generated" for text and images, because
an AI assistant wrote the texts and the drawing code.

KDP rules used (from KDP's own help pages on trim sizes, margins and
low-content books): no bleed inside (except designed journals, whose artwork
runs 0.125 in past the page edge), outside margins of at least 0.25 in, the
inside (gutter) margin grows with the page count, 24 pages at least, and
journals, planners and notebooks count as low-content. KDP's page maximum for
8.5 x 11 in books is lower than for smaller sizes (590 white, 550 cream); the
makers stay far below it.

## Why book (Why questions, life lessons, fun facts, Would you rather)

A maker under *Make a book* for books with one idea on every page, for children
and teens. Choose the kind of book when you start a new one:

| Kind | On every page | Pictures |
| --- | --- | --- |
| Why questions | a question, the answer, a quick fact, a myth and the truth | needed |
| Life lessons | a funny rule of things going wrong, a short story of it, why it happens, a fix ("cheat code" for teens), one thing to try | optional |
| Fun facts | one amazing fact, explained, and a "did you know" | needed |
| Would you rather | two choices, a follow-up question and lines to answer on | optional |

All four work the same way. The steps below describe a Why book; for the others
the prompt, the page's parts and the box you tick follow the kind of book. A page
without an optional picture gets a bigger colored layout. Life lessons and Would
you rather can also be printed on black-and-white paper, in shades of grey, and
in 6 x 9 in.

1. **Plan the questions with Claude.** Say what the book is about, pick the
   reading age (4 to 7, 8 to 12, or 12 to 17) and how many questions, copy the prompt into
   claude.ai and paste the whole answer back (or press one button with
   OpenRouter). Claude gives each page a question, an answer, a quick fact, a
   myth and the truth, a picture idea, and the facts an adult should check. Ask
   for about 35 at a time and add more later; questions already in the book are
   left out.
2. **Make each picture** with ChatGPT, Gemini or another picture tool you may
   use: the page shows a ready prompt that asks for a landscape picture (3:2,
   1536 x 1024) with no words in it. Upload it on the question's page.
3. **Check the facts.** Each page lists its facts, plus any sentence with a
   number or a word like "biggest" or "only". Look them up, fix the words if
   needed, and tick "I checked the facts on this page". Changing the words asks
   for the check again.
4. **Make the book files.** The app sets every word itself, so the text prints
   sharp and spelled as written: the question in a colored band, the picture,
   "The answer", a quick fact and "Myth or truth?". The book gets a title page,
   a copyright page and a "What's inside" list, and the cover shows the book's
   pictures under its title. The checks cover KDP's sizes, every picture (one
   per question, sharp enough, the right shape), text that fits, your fact
   checks and leftover placeholders.

Standard color paper costs less to print but KDP needs at least 72 pages (about
70 questions); premium color allows books from 24 pages. "Your turn" pages (the
reader's own question and a box to draw in) fill any pages left to KDP's
minimum, and more than four of them is flagged. Listing, approval and the
package work as for coloring books; the draft sets the reading age, and the AI
answers start at "AI-generated" for the text and the pictures (for the text only
when the book has no pictures).

**A cover picture.** Under *Cover* you can add one picture for the front cover,
with its own prompt to copy. Without it the cover shows up to six of the book's
pictures, or small drawings of the app's own when there are none.

**Titles that may be trademarks.** When a title uses a phrase such as "Murphy's
Law" or "Would You Rather", the page says to search it in the official US
trademark database (https://tmsearch.uspto.gov) before publishing. The listing's
title check says it too, for every kind of book. The app only knows a short list
of phrases and can't look anything up for you, so no warning does not mean a
title is free to use.

Create a book now says when a topic or title looks like a coloring, tracing,
dot-to-dot, picture or Why book, because copy and paste brings back words only,
and points to the page that can make it. Quality Control fails a written book
whose title promises pages to color or trace.

## Researching a niche

Research comes only from what you paste, type or import; the app never visits Amazon.
Start with **Research > Research a niche**, which walks you through every step.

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
7. **Analysis:** score the niche for one plain verdict (yes, maybe, no, or no
   verdict yet), why, and what to add next. The score, competition level,
   demand indicators and confidence are under *The numbers behind this*.
8. **Save or export:** Markdown, CSV, JSON or PDF. The report now includes the
   category, the planned book, each book's class and list position, the store
   of each rank, the demand indicators and, when the niche has two research
   sessions, what changed since the last one. The CSV adds `bsr_store`,
   `list_position` and `competitor_class` columns, and the importer reads it
   back (the class column is ignored on import, because classes come from your
   planned book).


### Best-seller list paste (Market Scanner)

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
| Result | The niche is scored straight away and the page shows one plain verdict (`research/verdict.py`): yes, maybe, no, or no verdict yet, with the reasons and what to add next. There is no yes while competition is hard. Missing ranks and notes can be typed right there; the app picks books from across the list and gives a plain link that finds each on Amazon. A quick read of the list (median ratings, how many books have under 400 ratings, how many are under 4 stars, price range, formats) and the books in list order are under *About the list you pasted*. |
| Up to 50 books | The first 50 books are ticked to keep; more can be ticked by hand. |
| Rank is not sales | The list position (#1, #2 ...) is stored as the book's **List #**, **not** as its Best Sellers Rank, because the demand bands expect Amazon's overall rank ("#12,345 in Books"). A list alone therefore scores competition and pricing but not reader demand. The verdict then says what is missing: usually the Amazon BSR of 3 books and one research note (for example on content gaps). No sales figures are calculated. |

### Copying a list

The buttons above the paste box (**Nursing**, **Journals**, **Adult coloring**
and more) open Amazon's Best Sellers page for that category in a new tab. They
follow the store you pick: categories for Amazon.com and Amazon.co.uk, and the
whole Books list for the other stores. They are plain links that your own
browser opens. The app still never visits Amazon.

- **iPhone (Safari):** tap a button, scroll down past the books you want so they
  all load, go back up and press and hold **#1**, drag the lower handle down to
  the last book, tap **Copy**, then press and hold in the paste box and tap
  **Paste**. Safari has no Select All for a web page. If the Amazon app opens
  instead, press and hold the button and choose **Open in New Tab**.
- **PC:** click a button, scroll to the bottom once, select from just above #1
  to the last book (or Ctrl+A), Ctrl+C, then paste into **Market Scanner > Paste
  best-seller list**.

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

## Guides for each page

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

### Using the checks

1. Approve a manuscript version in the Manuscript Editor.
2. Originality Guard: add comparison texts if you have any, then press
   "Run originality review". Read each finding; dismiss only with a real reason,
   or change the text and save a new version. Mark the report reviewed.
3. Quality Control, **Claims to verify**: every claim found, with search and
   chapter, type and status filters, the reason it was found and its severity.
   Attach a source from your **Reference library** (or type a new one from the
   source itself), and tick that you opened it and it supports the sentence,
   with the page or section; then mark the claim verified. A source that is
   only "supplied" is not enough. Health, medical, research and science
   claims (and every figure, once "clinical material" is switched on) can only
   be verified this way and never dismissed. Two exceptions may be recorded
   as "not a factual claim" with a note on why: a claim picked up only by a
   word for a person (nurse, patient), with no clinical term or figure; and
   a worked calculation or calculation exercise ("0.5 × 1000 = 500 mg",
   "Convert 75 mg to g."), with no dosing guidance such as "every 4 hours"
   or "maximum". Each is recorded under your name and can be reopened.
   Case-study readings, practice prescriptions, exercises, tables of case
   data and answer guides may be recorded as **teaching material**, with a
   note saying what each is: never a sentence marked SOURCE NEEDED (or
   tracked after one was replaced) or one with research wording. Each is
   listed in the findings report with your note, the quality check says how
   many there are, and any of them can be reopened. **Case studies and
   exercises: record them together** lists the open claims under a case
   study, exercise, question or answers heading (Markdown headings, bold
   labels such as **Case Study 1: Mr Silva**, or a paragraph starting
   "Case study:"), ticked, and those naming a patient, not ticked. Untick
   what the reader must learn as fact, write one note and record them in
   one step; each follows the same rules as a single verdict. Questions and
   clock times (07:30 to 19:30) are not claims; a question with a claim word
   or figure is listed as a possible miss. Possible false positives and
   possible missed claims are shown as hints; nothing is decided for you.
   A sentence marked [SOURCE NEEDED] is always a claim that must be verified.
   When an applied correction replaces the marker (with a citation, or by
   rewording), the new sentence is tracked automatically as a claim
   ("Tracked after a correction"): a citation is not proof, so it still
   needs a checked source.
   The screen cannot find every clinical statement: use **Add a claim the
   screen missed** (or "Track as a claim" on a possible miss) to add one from
   the exact passage. It then follows the same rules as a found claim.
   Claims verified before v0.16 with a typed source are reopened: the old
   verdict and its source text stay in the history and are shown on the
   claim, but you verify it again with a checked library source.
4. **Citations**: citations against the reference list (APA/Harvard,
   institutional authors, Vancouver numbers, footnotes, links and DOIs,
   SOURCE NEEDED markers), with the exact passage of each problem. Numbered
   (Vancouver) citations are matched against the numbered list, including
   ranges [2-4], groups [1,3] and superscripts; missing, unused, duplicated,
   skipped and malformed entries are reported. A reference entry is never
   taken as proof that a source supports a claim.
5. **Quotations**: every quoted passage, classified (dialogue, terminology,
   emphasis, block, attributed, possibly external) with its word count, in
   double or single quotes (apostrophes, contractions, elisions and short
   single-quoted terms are left alone). Record
   what each is: your own wording, attributed, public domain, licensed, used
   with permission, needs rewriting or needs further review. The app never
   declares copyright clearance, and a decision never dismisses an Originality
   Guard finding. "Needs rewriting" and "needs further review" block approval.
6. **Corrections**: propose a replacement for a passage from any finding,
   then accept, edit or reject it, chapter by chapter. Accepted corrections are
   applied together as new chapter revisions and a **new** manuscript version;
   the approved version and its content hash never change.
7. **Exports**: a CSV of every finding and reports (unresolved claims,
   citation repair, quotation review, chapter repetition, source inventory,
   corrections), each naming the manuscript version and its content hash.
8. **Reference library**, optional: switch on online checks to check a
   source's https address or DOI when you press its button. Results are shown
   as reachable, unreachable or not verified, separately. A reachable link
   does not show that the source supports a claim, and nothing is approved
   by a check. For a DOI, Crossref's title and year are shown beside yours for
   comparison, never copied in.
9. Quality Control: save the rights and AI declaration, press "Run quality
   checks", work through the warnings, then confirm your review. A report that
   is out of date (claims, quotation decisions or the clinical setting changed
   after it, or manual claims added or withdrawn) can't be used for approval.
   Content reads NOT EVALUABLE on every book because no app can check facts
   (Accuracy): the line under the badge names the checks left to you, and
   your review covers them.

To try the screens on real data without touching it, run the rehearsal on a
backup or a copy of the database: `python -m kdp_autopilot.rehearsal --backup
FILE.zip --version 1 --hash <first 16 characters> --old-csv findings-v1.csv
--expect claims_blocking=75 claims_other=12 citations=56 quotations=21`. It
works in a temporary folder, confirms your file is unchanged, and lists the
findings only in the old report and only in the new one for you to read. A synthetic clinical-nursing manuscript with known answers
(`tests/clinical_benchmark.py`) is checked on every test run, so false
positives and misses that were fixed can't quietly return.

### Using Cover Studio

1. Save (and ideally approve) a manuscript version.
2. Cover Studio, **Cover design**: enter the author name, pick a cover design and
   its colours (or a plain layout, colours and font), optionally upload a picture and confirm your rights to it,
   and save. The preview shows the front cover.
3. **Print settings and build**: pick trim size, paper, bleed, font size,
   spacing and margins, then press "Build production files". The cover
   calculator shows spine width and cover size for any page count. The app
   makes the copyright page: put your ISBN (KDP gives a free one on its
   Paperback Content page), edition or disclaimers in "Extra copyright page
   lines". A fill-in such as "[KDP-assigned ISBN]" or "[Year]" there, or
   anywhere in the chapters, stops the book until it is replaced.
4. **Files and checks**: download the files and read each formatting check.
   For the official EPUBCheck (optional, needs Java), run the command shown
   on your computer and upload its report; the app checks the report is for
   this exact EPUB.
5. Run Quality Control again so it uses the new build.
6. Under **KDP spec profile**, after comparing the numbers with KDP's help
   pages, press "I checked these against KDP's help pages today".

### Using the KDP pages

1. In Quality Control, record the rights and AI declaration. In Cover Studio,
   build the production files.
2. **KDP Listing Builder**: after comparing the listing rules with KDP's help
   pages, record the day ("I checked these against KDP's help pages today";
   a date older than 180 days shows a warning). Start from the draft, add keywords and categories,
   set prices, tick the rights and AI checklists yourself, read the
   description and confirm it, then "Check and save listing". Download the
   description TXT and metadata JSON if you want them.
3. Run the originality and quality reviews again and mark them reviewed. The
   book becomes "Ready for your approval".
4. **Publishing Manager**: set up the owner password (first time only), sign
   in, re-enter the password and approve. If the book isn't ready yet, the
   page lists what is left, each item with a button that opens the page that
   fixes it, on the same book.
5. Follow **Put it on KDP** on the same page, then record each status change and
   ASIN here.

### From your phone to KDP

After you approve a book, of any kind, Publishing Manager shows **Put it on
KDP**. It stays only while the approval holds.

1. **Save the files.** One button for each file KDP needs: the inside pages and
   the cover as PDF, and for a Kindle eBook the EPUB and its cover. Each name
   starts with the book's title. Every file is compared with the one you
   approved before you can save it.
2. **Copy the details.** Three tabs in the order of KDP's own pages: Details,
   Content and Pricing. A text box on KDP has a **Copy** button here. A list or
   tick box on KDP shows what to pick. Lines marked **Your answer** are
   questions only you can answer, such as publishing rights, AI content,
   the low-content box and KDP Select: the app shows what it has on record and never
   tells you what to declare. What you copied stays marked on that phone.
3. **Tell the app when it's submitted.** Tick the checklist and press **I
   submitted it on KDP**.
4. **Pictures for the book's Amazon page.** One wide picture (1940 x 600) and up
   to three squares (600 x 600) of inside pages, for KDP's A+ Content. The app
   picks pages that look different, and you can change them. They matter most
   for a journal without an ISBN, because Amazon shows no sample of it. A+
   Content can be added once the book is live.

A ZIP with everything is still there for use on a computer.

### Using Sales Analytics

1. On KDP's Reports page, download your royalty report (and the KENP and
   orders reports if you want them).
2. **Import reports**: upload the .xlsx file (or a CSV), pick the sheet, read the preview (new lines, lines
   already counted, lines with different figures, rows with problems), choose
   which figures count if asked, then "Import report".
3. **Royalties and payments**: enter the KENP per-page rate KDP published for
   each month, and record what KDP paid you.
4. **Expenses**: add your costs, or import them from CSV.
5. **Books**: link any ASIN or ISBN the app could not match to a book.
6. **Dashboard** and **Export**: pick dates and filters, read the figures and
   download the reports.

### Backing up and restoring

```bash
python -m kdp_autopilot.backup_cli create          # make a full backup now
python -m kdp_autopilot.backup_cli list            # newest first
python -m kdp_autopilot.backup_cli verify FILE     # check a backup
python -m kdp_autopilot.backup_cli restore FILE    # stop the app first
```

You can also restore without a command window: **Settings > Backups >
Restore from a backup file**, pick the zip, then type the owner password and
`RESTORE`. The file is checked first, your current data is backed up and
moved aside, and you sign in again afterwards.

Full backups are in `data/backups/full/`. Copy them to a USB drive or another
computer regularly: a backup on the same disk does not help if the disk fails.
Backups are not encrypted; keep them as private as the app itself.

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

**No yes while competition is hard.** Competition is a fifth of the score, so a
niche with keen readers and good prices can pass 70 even when its books have
thousands of ratings. Such a niche stays at INVESTIGATE FURTHER, shown as
*Maybe, hard competition*. Competition is hard from a typical (median) 1,000
ratings a book on; a competition note of your own can move that a little. The
score itself doesn't change, scores saved earlier are read with the same rule,
and lists put every yes above these niches. If you give competition a weight of
0, the rule is off.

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

### Online, without your computer

The app can run free on Streamlit Community Cloud from this private
repository and keep your data in a second private repository, saved after
each change and loaded on start. Steps you can follow on an iPhone:
[docs/STREAMLIT_CLOUD.md](docs/STREAMLIT_CLOUD.md).

### Owner password

On the first start the terminal (and `data/logs/`) shows a one-time owner
setup code. Open the app, enter the code on the sign-in page and choose a
password (12 characters or more). A new
code is made at each start until the owner is set up. To set or reset the
password from the computer that runs the app:

```bash
python -m kdp_autopilot.owner_cli
```

Or set `KDP_OWNER_PASSWORD` (environment, `.env` or online secret): the app
sets the password from it at start when it is new or changed, with no setup
code. A password changed later in the app is kept until the secret changes.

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
| `OPENROUTER_API_KEY` | not set | Optional OpenRouter key (also `KDP_OPENROUTER_API_KEY`). Put it in secrets; never stored or shown |
| `KDP_FEATURE_AD_AUTOMATION` | `false` | The page Ads and True Profit (docs/AD_AUTOMATION.md) |
| `KDP_FEATURE_DATAFORSEO_KEYWORDS` | `false` | Paid keyword service. Needs `KDP_DATAFORSEO_LOGIN` and `KDP_DATAFORSEO_PASSWORD`. Every other `KDP_FEATURE_*` tool is on (docs/PROFIT_FEATURES.md) |

## Schema upgrades

A new database is built from the models and stamped with the latest version.
For an existing database, pending migrations run in order, each in its own
transaction, after the file is backed up to `data/backups/`. To add a
migration, append a `Migration` to `MIGRATIONS` in `kdp_autopilot/db/migrations.py`
with explicit DDL, and add a test that upgrades from the previous version.

Current schema version: **19**. Version 2 adds ASIN, Best Sellers Rank, page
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
who set it and why to competitors. Version 14 adds remembered sign-ins
("Keep me signed in"). Version 15 adds `claim_reviews`: the owner's verdict
and source for each factual claim. Version 16 makes those verdicts append-only
with triggers (no change or delete). Version 17 adds the quality workspaces, version 18
manual claims and source checks, and version 19 an optional startup cost on each niche.
Older databases upgrade automatically on first start, after a backup.

## Safety rules built in from the start

- No Amazon or KDP connection, credentials or passwords; nothing is published.
- No crawling: Amazon links are only parsed, never opened, and the source checker refuses Amazon hosts. A test fails if any network library is imported outside the Ollama client, the online-mode sync, the optional source checker the optional OpenRouter client (which may contact only openrouter.ai) and the optional DataForSEO keyword client (switched off, needs your own paid account).
- No copying of reviews, descriptions or book interiors; CSV files with such columns are refused.
- Uploads are checked for type, size, NUL bytes and binary content; filenames are sanitized; CSV exports are protected against spreadsheet formula injection.
- No paid API clients in the dependencies; external AI spend is capped at $0. OpenRouter is optional, off by default and free-only by default; a paid request needs every lock open and your confirmation. The Ollama client may contact only a local or private address; the optional source checker only public https addresses, and only when you press its button.
- Prompts tell the model not to copy competitors or imitate any author; answers that do are refused.
- Database, logs, `.env` and secrets are excluded from Git.
- Server binds to `localhost` by default.
- A crashing or missing check reports FAIL or NOT_EVALUABLE, never PASS.
- Originality results never claim legal clearance; serious findings block approval until resolved, and human review is required.
- Uploaded pictures are decoded and re-encoded before storage; stored files are checked against their SHA-256 hash before they are offered for download or used by Quality Control.
- Sales reports are only files you import; imported lines are append-only, the same file or line is never counted twice, and missing figures are never treated as zero.
- Since Phase 8 every page needs the owner's sign-in, full backups are made daily and checked before any restore, and the app refuses to open to the home network until the readiness checks pass.
- Only the signed-in owner, after re-entering the password, can approve publication. The approval is tied to exact versions and file hashes and is cancelled by any change. Nothing is submitted automatically; the KDP website is only shown as a link.

## Known limitations

- Competitor classes come from English word lists and the book's title and category only (no descriptions are read). Books in German, French, Spanish or Italian stores are matched only on the words you type in your planned book, so check their classes by hand.

- Puzzle books and journals: puzzles are word searches, sudoku (9 x 9) and mazes (square grids); simple journals are the six page types listed above, and designed journals have five looks with plants and three without. The ready-made questions are in English; Claude can write yours in another language with the Latin alphabet, but the page names and headings the app prints stay English. All of them were written with an AI assistant, so the AI answer for the text starts at "AI-generated". Their health pages are places to write, not medical advice. Order a proof copy to see the printed colors. Like coloring books, they skip the Originality Guard and Quality Control pages. Word search words are English. Categories in the draft are suggestions; check them on KDP's own category picker. Low-content rules can change: read KDP's help page before you publish a journal.

- Tracing books: print letters only (no cursive or other school styles), in English, in black and white, with no dot-to-dot pictures. The order and the letter shapes follow published teaching guides, but no teacher and no child has tried the pages. Order a proof copy before you publish.

- Why books and the other page books: the app does not make, fetch or check the pictures' content: you make them with a picture tool whose terms let you sell them, and you check that each shows no words and nothing wrong. The fact check is yours; the app only lists the facts and sentences to look up. Fonts are the built-in sans serif. Pages have no bleed, so colors stop at the margins. They skip the Originality Guard and Quality Control pages, like coloring books.

- Coloring books: the patterns are geometric (mandalas, tiles, doodles, quilt blocks). The app cannot draw animals, people or scenes. A few designs have some very small shapes where lines meet; redraw a page if it looks too busy. Coloring books go through the KDP Listing Builder and Publishing Manager, but not the Originality Guard or Quality Control pages, which check text. Coloring categories in the draft are suggestions; check them on KDP's own category picker.

- Use on the home network is plain HTTP: anyone else on the same Wi-Fi could read what is sent, including the password as you sign in. There is no HTTPS setup; use it only on your own trusted network. Use away from home is not set up (see docs/DEPLOYMENT.md for the options, which need your decision).
- Refreshing the browser page signs you out, because the sign-in lives in the open page only.
- Someone on the same network can lock the owner out for 5 minutes at a time by typing wrong passwords.
- The first-time setup code is written to the terminal and the log file until the owner password is set.
- Backups are not encrypted and are kept on the same disk unless you copy them elsewhere.
- The Windows `.bat` scripts were written for Windows but could only be checked by tests on Linux, not run on a Windows computer. The iPhone layout was checked by headless tests and layout rules, not in a real iPhone browser.
- No Content-Security-Policy or other extra browser security headers: Streamlit does not let an app set them. No outside penetration test was done.
- No Docker image is provided.
- One owner only. There is no password recovery by email: reset it with `python -m kdp_autopilot.owner_cli` on the computer running the app, or online by putting a new `KDP_OWNER_PASSWORD` in the app's Secrets and rebooting it.
- This app never submits, uploads or publishes, and cannot see KDP. Statuses, dates and ASINs are only what you record; it cannot tell whether KDP really published or rejected a book.
- The listing limits, royalty rates and printing costs are starting values from KDP's published guidance as known when this was written, not checked against KDP's live site. Exceptions, read on KDP's help pages in December 2026: the US printing costs and the 70% Kindle price limit. Check them on KDP and edit the rules where they differ; royalties shown are estimates and nothing predicts sales or ranking.
- Categories are free text: the app cannot see KDP's category list, so check each one exists in KDP's picker. Book writing, listings and publishing target Amazon.com in English. Research can use eight Amazon stores; pasted lists from the non-English stores were tested with typed samples, not real copied pages.
- Research prices stay in each store's currency. The price bands in the score are set for US dollars, so prices from other stores are shown but scored only through your own Pricing note.
- Listing checks are rule-based (word lists, patterns and comparisons with your book and research). They cannot judge whether a description is fair or appealing; you confirm that yourself.
- The draft description is plain and built from your own premise and chapter titles; expect to rewrite it.
- Settings are read-only in the UI; change them through environment variables.
- Sales Analytics reads KDP's .xlsx workbooks and CSV files (not the old .xls format, and not password-protected workbooks). The column names it accepts come from KDP's report layout as known when this was written and were not checked against live KDP downloads; a renamed column is reported as missing rather than guessed. Report layouts in other languages are not read.
- Royalty recalculation uses the published plan percentages and the prices in the report. VAT, KDP's own rounding, price changes within a period, expanded distribution and region-specific rules can make it differ; a difference is a prompt to check, not proof of an error.
- No currency conversion: profit is USD only and other currencies are listed separately. KENP royalties need you to enter the KDP Select per-page rate for each month and marketplace.
- Estimated royalties are what the reports say was earned, not what KDP paid; paid royalties are only what you record. The app cannot tell whether a month's report is complete, and it treats a month as covered once any royalty report line for it is imported.
- A month covered by a royalty report but with no lines for a marketplace counts as zero for that marketplace, because KDP's report lists every marketplace with sales.
- Page-read royalties are included in a month's estimate only when you imported a KENP report for it; the app cannot tell whether a book is in KDP Select.
- Ollama was tested only against a simulated server, not a real one. Answer quality depends on the model you run.
- Originality checks only compare against what the app holds: your comparison library, your other books and recorded competitor titles. They cannot search the web or other published books, so a clean result is not proof of originality and never legal clearance.
- The page check knows a few kinds of mistake (leftover notes, empty boxes, described pictures, an activity book with no drawings). It cannot tell whether a page is good, which is why you look at every one.
- Symbols that the book fonts lack (SpO₂, CO₂, ✓, ★, ☐, ■, arrows, maths signs, circled numbers) are printed in Fira Sans or one of three free Noto fonts that come with the app. Emoji are in none of them: the file check "Font embedding" names them as soon as the files are made, and you replace them with words.
- The trademark and character lists are short and not complete; add your own terms to the watch list.
- Grammar checks are rule-based (repeated words, a/an, spacing, sentence case, long sentences), not a full grammar review. Spelling uses a US English dictionary; names and capitalised words are skipped.
- Facts are never verified automatically and links are never opened; accuracy is confirmed by you in the review. The claim list comes from patterns (figures, medical and scientific words, absolutes): it misses some claims and lists some harmless sentences. The contradiction check only compares figures with the same subject and unit.
- The KDP numbers in the spec profile are starting values from KDP's published guidance as known when this was written. They were not checked against KDP's live site; compare them with KDP's current help pages before publishing and edit the profile where they differ.
- The EPUB check is the app's own structural check. The official EPUBCheck needs Java, which the app never starts itself: run it on your computer and upload its report in Cover Studio. KDP's previewer may still find problems either misses.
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
  services/studio.py         Creator Studio (Home) data: cards, readiness, spotlight, AI status
  ui/navigation.py           Sections and phases (pure data)
  ui/pages.py                Page renderers
  ui/studio_page.py          Home (Creator Studio dashboard)
  ui/appearance.py           Light / dark switch
  ui/help_page.py            Help
  ui/shell.py                Page config, start-up errors, navigation
  ui/research_pages.py       Market Scanner, Opportunities, Research Library
  ui/dashboard_pages.py      Research Dashboard (overview and history charts)
  ui/research_flow_page.py   Research a niche (the guided 8 steps)
  ui/factory_pages.py        Book Factory, Manuscript Editor
  ai/base.py                 Provider interface, requests and results
  ai/cost.py                 Spend checks and usage records
  ai/manual.py               Manual Claude (copy and paste) provider
  ai/ollama.py               Local Ollama client (local or private addresses only)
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
  quality/page_check.py      What must not be printed: notes, empty boxes, missing drawings
  services/originality.py    Comparison library, watch list, reviews, dismissals
  services/quality.py        Declarations, quality reports, review, approval gate, export
  ui/quality_pages.py        Originality Guard, Quality Control
  production/kdp_specs.py    Editable KDP spec profile and print calculations
  production/fonts.py        Free fonts found on this computer (embedded in PDFs)
  production/glyphs.py       Every character in a font that has it (Fira Sans and Noto fonts for symbols)
  production/markdown.py     Small Markdown parser shared by all writers
  production/book.py         Book content passed to the writers
  production/pdf_flow.py     PDF styles and Markdown-to-PDF blocks
  production/pdf_interior.py Print interior PDF
  production/docx_writer.py  Editable DOCX
  production/epub_writer.py  Kindle EPUB 3
  production/images.py       Cover picture upload checks
  production/page_images.py  Pictures and text of the finished PDF pages
  production/cover.py        Front, Kindle and paperback full covers
  makers/covers/             The drawn covers: lettering, color sets, pictures, layouts, back and spine
  services/book_covers.py    Which cover and lettering a coloring book, puzzle book, journal or page book has
  production/validate.py     Ten formatting checks on the files
  production/report_pdf.py   PDF versions of the reports
  services/production.py     Spec profile, stored files, cover designs, builds
  ui/production_pages.py     Cover Studio
  listing/market_rules.py    KDP's prices, royalties and printing costs, with the date and pages they come from
  listing/rules.py           Editable KDP listing limits, royalty and printing-cost estimates
  listing/promotions.py      Countdown Deal and free promotion scenarios
  ui/pricing_page.py         Pricing and Promotions
  listing/model.py           Listing fields, rights and AI checklists
  listing/validate.py        The 12 listing checks
  listing/draft.py           First draft from the approved book and your research
  services/listing.py        Listing rules, versions, files and staleness
  services/owner_auth.py     Owner password, sessions, lockout, re-entry
  services/publishing.py     Approval, invalidation, statuses, checklist, ASINs, export
  owner_cli.py               Set or reset the owner password from the terminal
  ui/kdp_pages.py            KDP Listing Builder, Publishing Manager
  listing/kdp_sheet.py       What to enter on KDP, box by box, for every kind of book
  services/kdp_upload.py     The approved files one by one, and "I submitted it"
  production/listing_pictures.py  Pictures of inside pages for the book's Amazon page
  ui/kdp_upload_panel.py     "Put it on KDP" in Publishing Manager
  ui/copy_sheet.py           The list with one-tap copy buttons
  analytics/values.py        Numbers, money in micro-units, dates, marketplaces, ASIN/ISBN
  analytics/kdp_reports.py   KDP report CSV reading, line keys for duplicate detection
  analytics/ad_automation.py Ad report reading, search term actions, true profit, break-even ACoS
  ui/ad_automation_page.py   Ads and True Profit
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
  makers/kinds.py            The made-book kinds: their choices, sizes and limits
  makers/puzzles.py          Word search, sudoku and maze makers, each checked as it is made
  makers/wordlists.py        Built-in word lists for word searches
  makers/puzzle_book.py      Puzzle book interior: puzzles, answers, notes pages
  makers/large_print.py      What counts as large print, and which words claim it
  makers/journal_book.py     Journal and planner interior pages
  makers/designed/           Designed journals: plants, painting and ink, looks, page plans, pages, book, cover
  makers/designed/own.py     Journals for any readers: Claude's prompt and answer, the general words, safety notes
  makers/designed/lines.py   The artwork without flowers: map lines, ridges and a compass ring
  services/designed_journals.py  Designed journals: ready-made plans, words, look, questions, cover, previews
  listing/designed_journals.py   Designed journal listing words and claim checks
  ui/designed_journal_page.py    Designed journal tab
  makers/tracing/            Tracing books: the stroke alphabet, pictures, parts and ready-made books, pages, book, cover
  services/tracing_books.py  Tracing books: create, parts, cover color, previews
  listing/tracing_books.py   Tracing book listing words and claim checks
  ui/tracing_page.py         Tracing book page
  makers/layout.py           Title, copyright and notes pages; margins; PDF writing
  makers/drawing.py          Simple shapes drawn to PDF and to screen pictures
  ui/maker_pages.py          Puzzle book and Journal and planner pages
  ui/login.py                Sign-in gate, first-time setup, sign-out
  ui/restore_panel.py        Restore by upload, online copy and restore points (Settings > Backups)
  backup.py                  Full backups, checks, restore with roll-back, heartbeat
  backup_cli.py              Backup command line (create, list, verify, restore)
  cloud_sync.py              Online mode: save to / load from the private data repository
  rehearsal.py               Read-only rehearsal of the quality screens on a copy of real data
  deploy_check.py            Readiness checks before opening the app to other devices
scripts/windows/*.bat        Install, start, home Wi-Fi, backup, restore, password, checks
scripts/run.sh               Start on macOS and Linux
scripts/lan_address.py       Shows the computer's home network address
tests/                       pytest suite
.streamlit/config.toml       Hardened local-only server settings
SECURITY.md                  Security audit and remaining risks
docs/DEPLOYMENT.md           Windows, iPhone, backups, deployment choices
docs/STREAMLIT_CLOUD.md      Running it online for free, with the data in a private repository
```

UI, database, services, analytics and domain vocabulary are separate packages.

## Project status

All eight phases of the build specification, the seven research phases of
v0.13.0 and the online mode of v0.14.0 are built and tested (2,355 tests at v0.39.2).
The online mode is ready but deploying it is your step, from your own
Streamlit account: docs/STREAMLIT_CLOUD.md has the steps. It has not yet been
tried on the real Streamlit Community Cloud.
