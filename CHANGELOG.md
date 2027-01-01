# Changelog

What changed in each version of KDP Autopilot AI. The README is the guide to
using the app; this file keeps the history.

## v0.39.3: the day's restore point survives a restart

- **A restart no longer replaces the day's restore point.** Online, the app keeps the first save of each day on a
  `restore-<weekday>` branch. It remembered that it had done so in a file that Streamlit wipes when the app restarts
  (a reboot, an update, waking from sleep), so the first save after a restart took the place of the restore point
  kept earlier that day. It now reads the day from the date of the restore point itself on GitHub.
- A restore point from a week ago is replaced by the day's first save, as before.
- No database change, no new package, no cost.

## v0.39.2: symbols print, and what can't print is named at once

- **Symbols that the book fonts lack now print.** The print PDF showed an empty box for subscript digits (SpO₂, CO₂, H₂O),
  ✓, ★, ☐, ■, arrows, ✏ and ☀, because Lora and the title fonts have no letter for them. Each such character is now set in
  the first font that has it: Fira Sans (already in the app), Noto Sans Symbols 2, Noto Sans Math or Noto Sans Symbols. The
  three Noto fonts are new in `assets/fonts`, free under the SIL Open Font License like the others, which allows embedding them.
  This covers the pages, the contents, the running heads and the figures of written books, and the pages of Why books, coloring,
  puzzle, journal and tracing books. The EPUB and the Word file were right already.
- **What no font of the app has is named as soon as the files are made.** This is most often an emoji. The file check "Font
  embedding" fails with the characters and their pages, and the fix says to replace them in the Manuscript Editor. Before,
  the file checks passed, and only the readiness check said "sentences are not in the print PDF — make the files again",
  which could not help.
- **The page check names only the characters that really print as a box,** and "sentences are not in the file" names the
  characters that are missing from the file and says to replace them.
- Invisible marks (the variation selector after a symbol, zero-width joiners) are left out of the print PDF, where they
  printed as boxes.
- The check of chapter openings compares letters and digits only, so a title with a symbol is found on its page.
- Covers are unchanged: their own check still names a character that their lettering can't print.
- No database change, no new package, no cost. Three new font files (2.6 MB) with their licences.

## v0.39.1: fixes from the review of v0.22 to v0.39

- **The price calculator pays 70% only inside KDP's price band.** Outside it KDP pays 35%: the calculator now says so and works
  the royalty out at 35%.
- **Ads advice adds up every day of the report.** A search term that wastes a little every day now reaches the threshold, and the
  same term in two campaigns is judged in each of them.
- **A comparison is a fact to look up** ("contains more water than a cucumber"). The app missed these.
- **A pasted answer counts for what its prompt held.** The prompts of the second reading, the look-up and the comparison end with a
  line that names their chapters or statements. Claude starts its answer with it, and the app goes by it, not by the list it shows
  when you paste. A chapter changed more than a little after you copied the prompt still waits for a reading, and a statement you
  set aside in the meantime gets nothing. An answer without the line is refused with a message that says what to do.
- **Quality Control and the facts agree.** A fact a person verified stays verified when a second source doesn't settle it.
- **A correction may keep the old sentence and add to it.** It was refused before.
- **A new suggestion after one you rejected is shown.**
- **An explained weak score no longer holds the book back,** and your explanation stays while something worse stops the book.
- **A new version of the publication check cancels no approval.**
- **Made books keep their approval after an update of the KDP rules** when their listing still passes the new rules. When it
  doesn't, the reason names the check: save the listing again, then approve again.
- No database change, no new package, no cost.

## v0.39.0: evidence for every fact, and your approval apart

- **Every fact has its own record** with a number, its chapter, its risk, its own source and a history. The states are: not
  checked, source suggested, source accessed, evidence insufficient, supported by source, contradicted by source, human
  verified, corrected and recheck required.
- **A named source proves nothing until it is read.** Claude can name one, the app can open the page (if you allow it) and look for the
  passage, Claude can compare them. Only a person makes a fact human verified, and advice that can harm somebody needs that.
- **Correct a fact or a problem where it is shown.** The old words, the new words, the reason, the source and the day stay on record.
- **The days of a story are followed:** somebody who left and is still there, somebody who died and acts again, a wrong weekday, a date that
  doesn't exist. Both places are shown. What may be meant that way is asked as a question.
- **Figures and tables of a course book** are compared with the text beside them.
- **Issues have states:** open, in progress, corrected, awaiting verification, verified resolved, accepted exception, reopened.
  Keeping a serious problem needs a reason and a confirmation, and it stays visible.
- **Technically ready, awaiting author approval, author approved and publication-ready** are four different things.
- **The report** has a code for the exact text, files and facts it is about, and can be saved as a PDF.
- **Quality Control and the facts share one memory.** What you confirm in one counts in the other.
- **Every page of the print PDF is drawn** to find a picture that stays blank.
- Database change 20 adds two tables and changes no older row. Make a backup first: v0.38.0 can't open the data afterwards.
  No new package, no cost.

## v0.38.0: a strict answer to "Is it ready?"

- **One card, one answer.** *Create a book*, *Edit and score a book* and the *Publishing Manager* show
  "Is it ready?": not assessed, in progress, needs attention, awaiting verification, blocked or
  publication-ready, with the next step and a button to the place where you do it.
- **A high score is no longer enough.** Quality, checked facts and files, editing and approval, shop
  rules, and the final answer are five separate questions. One serious problem stops the book, whatever
  it scores. The Publishing Manager refuses the approval for the same reasons.
- **Every score says what it rests on** and how sure it is: checked by the app, partly checked, limited
  verification or unverified. What nobody checked holds a score down. An AI's praise can lower a score
  and never lifts one.
- **Answers in course books and workbooks are worked out again** (mean, median, mode, range, quartiles,
  percent and other sums). A wrong answer in the key stops the book; what the app can't work out is
  listed for you.
- **Statements that need a source are listed** with a box for where you looked. "Looked up" alone is no
  source. Claude can look for sources first, by copy and paste; its word is a lead, not a proof.
- **A second, cold reading** of the finished text by a new chat, by copy and paste: it lists problems
  only and gives no scores. If somebody you trust read the text instead, say who and when.
- **People, ages, hands and dates of a story** are compared with the plan and across the chapters.
- **Every problem has a number**, a place, the exact words, why it matters and what to do. It closes by
  itself when a new check no longer finds it, and opens again when it comes back. You can keep something
  as it is with an explanation where a check can be wrong, never for a broken file, a missing part or
  a missing declaration.
- **The finished files are opened and read again**: every approved sentence, contents page, page numbers, names
  at the top, empty pages, words over words, figures, pictures and links in the PDF, the EPUB and the
  Word file. Without a report from EPUBCheck the app says that EPUBCheck was not run.
- **Puzzle books are solved again from the printed pages** (word search, sudoku, maze) and compared with
  their answer pages.
- **Your approval belongs to one text and its files.** A small change asks for a new approval and leaves
  the rest standing; a chapter that changed much also needs its edit and second reading again.
- **Fixed on the way:** a short book ended with up to 18 empty pages, more than KDP takes; more than ten
  are now lined pages for notes. The last page of text could lose its number.
- **Books made before stay as they are.** Approvals you gave still stand. Books from before v0.37 get
  most of this as advice; only broken files, wrong sums and missing declarations stop them.
- No database change, no new package, no cost. An older version of the app still opens the same data.

## v0.37.0: a proper way of working for every kind of book

- **Say what kind of book it is.** *Create a book*, step 2, has a list: non-fiction, practical guide,
  self-help, business, course book, workbook, novel, short stories, children's picture story,
  activity book, reference book and guided journal. Each has its own planning questions, writing
  rules, lengths, checks and page design. Word searches, sudoku, coloring, tracing and designed
  journals are in the same list and open their own page. *Let Claude choose* still works.
- **More to choose, if you want it.** Who it is for, the way of writing, how deep, and your own
  number of chapters and words.
- **You approve the outline first.** The app shows the promise, the chapters, the people of a story
  and what Claude assumed, checks the plan, and lets you change titles and points.
- **Chapters remember each other.** Every prompt carries the people, places, terms and facts of the
  plan, what earlier chapters said and how the last one ended. Claude adds short notes after its
  text; the app takes them out of the book.
- **Nothing is thrown away when Claude stops halfway.** The part you pasted is kept and the next
  prompt asks only for the rest.
- **An editing round.** New page *Edit and score a book*, also in step 4: one prompt has Claude read
  the text as an editor. You see each change in red and green and untick what you don't want. Weak
  parts can be written again one by one, and doubtful statements are listed for you to look up.
- **Ten scores and a report** (content, accuracy, originality, structure, readability, readers,
  completeness, editing, look, ready for the shop) with what to fix first, eight stages and a list
  of what the app can't tell. A serious problem (an invented study, a wrong sum, a question with no
  answer, a changed eye color, a missing picture) holds the total at 49 or lower and stops the
  book from being called ready.
- **Pages that look like the kind of book.** Eight page designs with chapter openings, names at the
  top of the page, boxes, tick boxes, writing lines, letters a) b) c), and eleven kinds of figure the
  app draws itself (steps, charts, number lines, dot plots and more). The Word file and the Kindle
  file follow the same design. The cover starts from a design that suits the kind; you can pick any other.
- **Pictures for a picture story, free.** Claude writes each drawing as code and the app turns it into
  a print picture (or upload your own). They fill the left pages, and one can go on the cover.
- **A theme for every word search.** The puzzle book page has a prompt for word lists on any topic;
  paste the answer and each puzzle gets its own list and name.
- **Fixed on the way:** the copy buttons of *Create a book*, *Why book* and *Designed journal* left the
  fixed rules out of the prompt (no invented facts, no copying); spoken lines in a story were read
  as quotations without a source; a word search book had a maze on its title page; of two books
  with the same title only one could be opened on *Create a book*.
- **OpenRouter** (optional): a free request that fails for a passing reason is sent once more. A paid
  one never is.
- Books made before stay as they are: same pages, same approvals. They can use the new page as
  advice. No database change, no new package, no cost. An older version of the app can open the
  new books but can't make the files of a picture story again.

## v0.36.0: designed journals for any readers and any topic

- **Type who and what.** *Journal and planner*, *Designed journal* starts with two boxes: who
  will write in it (weekend anglers) and what it is about (bass fishing). Pick a log book, a
  guided journal or a planner. The five ready-made journals are still in the same list.
- **Claude writes the words, by copy and paste.** The app makes the prompt; you paste the
  answer. You get 36 weekly questions (none repeats for 12 weeks), a welcome page, a log page
  and a table with their own headings, a title, a back cover text, a description, keywords and
  categories. Or use the app's own general questions, without Claude.
- **The answer is checked.** Quotations, verses, brand names, health promises, doses, years,
  web addresses, letters the fonts don't have and words too long for the page are left out, and
  the app tells you which. A missing part gets the app's general words. The safety note on the
  welcome page (health, grief, money, children and so on) is always the app's own. Journals about
  self-harm or eating disorders are refused, and so are brand names as a topic.
- **You can change every printed word**, or paste a new answer later. Text you didn't save is kept.
- **Two new pages:** a log page (date, two boxes, circles to tick, five prompts, a rating) and a
  table. **Three looks without flowers:** map lines in navy, green or charcoal, for the pages and
  the cover. Any designed journal can use them.
- **Everything after it follows:** page check, listing, approval and *Put it on KDP*. A new file
  check reads the printed words again each time you make the files.
- **From research to the book.** A niche whose book is a journal or planner opens the maker with
  its readers and subject filled in.
- **Nursing is one choice of many.** It moved down the list of ready-made journals, the
  best-seller buttons and the book templates, and the examples name other niches.
- Ready-made journals and books you made before stay as they are. No database change, no new
  package, no cost. An older version of the app can't open a journal made for your own readers.

## v0.35.0: no yes for a niche where competition is hard

- **What was wrong.** Competition is a fifth of the score, so keen readers and good prices could
  carry a very crowded niche past 70. The scanner then said yes to a list whose books have
  thousands of ratings each.
- **What happens now.** Such a niche gets *Maybe. Competition is too hard for a yes*, with the
  reason and what would change it. In lists it reads *Maybe, hard competition*.
- **When competition counts as hard.** From about 1,000 ratings for the typical (median) book.
  That is the same line the *Competition: hard* message already used. Below it nothing changes,
  so a small niche can still get a yes.
- **Told earlier.** A pasted list that is hard already says that the best it can get is a maybe,
  before you look up any Best Sellers Ranks for it.
- **The same everywhere.** Market Scanner, Opportunities, Research a niche, the Research
  Dashboard, Home, Create a book, Book Factory and the reports show the same verdict. Lists of
  niches put every yes above a held-back one, even when its score is lower.
- **Saved niches.** Their scores stay as they are, and verdicts saved earlier are read with the
  new rule. You can still make a book in any niche.
- The scoring sums and weights are unchanged. No database change, no new package, no cost.

## v0.34.0: back cover text and your own journal questions are no longer lost before you save them

- **The same loss as on the listing page, on seven more pages.** Coloring book, Puzzle book,
  Journal and planner, Tracing book, Why book, Create a book (step 5) and Cover Studio forgot
  what you typed after a sign-out, a reload or a visit to another page.
- **What happens now.** Each box is kept when you leave it, and it comes back marked *Not saved
  yet*. That covers the back cover text and every other box beside it (title, subtitle, author,
  size, paper, colors, your own puzzle words and so on), and your own weekly questions in a
  designed journal. The panel they are in opens by itself, so you see them.
- **Your book changes only when you press the button.** The saved book, its files and an
  approval stay as they are until then. *Throw away the unsaved text* goes back to the saved book.
- **Only what you changed is kept.** Any other box shows the book as it is saved now. If a box
  you typed in was saved again since, on another phone say, the app tells you to read it first.
- **Several books?** The page names every other book with unsaved text and opens it.
- **Making the files again keeps your words.** *Make the files again* on Create a book used to
  start from the app's own suggestion, so your back cover text was replaced unless you typed it
  again. It now starts from the author, back cover text, design, colors, size and paper you used
  last.
- **What it can't keep.** The words in the box you are still typing in, if the page goes away
  before you tap outside the box. A restart of the online app within about 90 seconds after
  typing can lose those last changes too.
- **Not covered yet:** the forms that start a new book, the words of one page of a Why book, the
  journal page plan, Cover Studio's print settings, and Book Factory's title and reader forms.
- No database change, no new package, no cost.

## v0.33.0: listing text is no longer lost before you save it

- **Why it was lost.** The listing boxes were one Streamlit form, and a form sends nothing to
  the app until its button is pressed. The app didn't know you were typing, so it signed you
  out after 30 minutes, and a reload, another page or the sign-in page threw the text away.
- **What happens now.** Each box is kept when you leave it: description, keywords, categories,
  author, prices, reading age, ISBN, AI answers and ticks, for every kind of book. After a
  sign-out, a reload, a visit to another page or a restart of the app, the text is back.
- **Clearly not saved.** The form says *Not saved yet* and when the text was typed. Your saved
  listing and an approval change only when you press *Check and save listing*. *Throw away the
  unsaved text* goes back to what was saved.
- **Asked again.** The line that says you read the description is never ticked for you. If the
  book or the saved listing changed after you typed, the app says so and the checklists start
  unticked.
- **Several books?** The page names every other book with unsaved listing text and opens it.
- **Private.** The text is kept with your own data, behind the sign-in, like the drafts of
  chapters. A tab that was signed out writes nothing until you sign in again in that tab.
- **What it can't keep.** The words in the box you are still typing in, if the page goes away
  before you tap outside the box. A restart of the online app within about 90 seconds after
  typing can lose those last changes too.
- Claude's draft of a written book's listing is kept in the same way, and *Remove the draft*
  now puts back only the three boxes it filled.
- No database change, no new package, no cost.

## v0.32.0: a short menu

- **Seven entries instead of 27 pages under six headings.** *Home* and *My books* open
  straight away. *Make a book*, *Publish and sell*, *Research*, *Edit and check* and
  *Settings, backups, help* each open a short list of pages, with one plain line on what
  each page is for.
- **No page is gone or renamed.** Links between pages and saved addresses still work, and
  an arrow at the top of a page goes back to its list.
- **Backups is easy to find.** It has its own button under *Settings, backups, help*, which
  opens Settings on the Backups tab.
- **Prefer the long menu?** Turn on *Always show every page in the menu* in Settings.
- The "View more" button is gone, and so is the older choice that went with it.
- Needs Streamlit 1.55 or newer (free, as before). No database change: your books and
  settings are as you left them.

## v0.31.0: one plain verdict on a niche

- **One verdict instead of a wall of numbers.** After you paste a best-seller list, the app
  says *Yes*, *Maybe*, *No* or *No verdict yet*, with the reasons in everyday words: how hard
  the competition is, whether readers are buying, and the prices. The same verdict stands on
  the Market Scanner, Opportunities and Research a niche.
- **What to add next, and a place to add it.** A pasted list alone can't give a verdict. The
  app now names what is missing, usually the Best Sellers Rank of three books and one sentence
  on what readers miss. It picks the books, gives a button that finds each one on Amazon, and
  you type the numbers right under the verdict. The buttons are plain links that your own
  browser opens; the app still never visits Amazon.
- **The "90 out of 100" that looked like a good score** was *Competition difficulty*, where 100
  is the hardest. Best-seller lists nearly always reach about 90 there. It is now folded away
  under *The numbers behind this* and says that a high number is bad news.
- **A hard list says so first,** and suggests a smaller category before you spend time on it.
- **When something changed after a verdict was made,** the app says so and offers to update it.
- **The scoring itself is the same.** No sums, limits or weights changed, your saved niches
  keep their scores, and there is no database change, new package or cost.

## v0.30.0: large-print puzzle books, and right maze answers

- **Large print for puzzle books.** Choose *Large print* under *Print size* on the Puzzle
  book page, for word searches, sudoku, mazes or a mix. Every letter and number in the
  book is 18 point or bigger and black, in a plain letter without serifs: the puzzles,
  the word lists, the titles, the how to play page and the answers. The word searches
  have fewer and bigger squares and the mazes wider paths and thicker walls.
- **Why 18 point.** KDP's large-print box asks for 16 point or more. The American Council
  of the Blind and the American Printing House for the Blind use 18.
- **"Large print" is said only when it is true.** The app measures the finished pages. The
  cover then says LARGE PRINT, the listing may say it, and *Put it on KDP* tells you to
  tick KDP's box. A book in normal print that calls itself large print is stopped.
- **Two book sizes**, 8.5 x 11 and 8 x 10 in. A 6 x 9 page is too small for it. The answers
  take a few more pages (70 instead of 66 for 50 mixed puzzles). KDP charges the same for
  every black-and-white book up to 110 pages; above that the price suggestion counts them.
- **Maze answers corrected, in normal print too.** The answers at the back of a puzzle book
  with mazes often showed another maze than the one in the book. The mazes themselves were
  fine. If you made such a book, the Puzzle book page says so: press *Make the book files*
  again. Word search and sudoku answers were always right.
- **Your saved books are not changed.** No database change, no new package, no cost.

## v0.29.0: ads and true profit, pricing tools and keyword ideas

- **New page: Ads and True Profit** (switched off until you turn it on). Upload an ad
  report and a KDP royalty report and see what each book earns after ad spend, the
  highest ACoS a book can carry, which search terms waste money, and which competitor
  books or categories to target. It only reads files you upload. It never changes an
  ad and never contacts Amazon.
- **True profit uses KDP's royalty as KDP reports it.** Printing is already taken off
  there, so it is shown but not taken off a second time. The break-even ACoS compares
  the royalty of one copy with the price of one copy sold through ads, so sales that
  did not come from ads never make the ad limit look higher than it is.
- **New page: Pricing and Promotions.** What you earn per copy, the lowest price for
  the margin you want, and Kindle Countdown and free promotion scenarios from your own
  assumptions. You pick the book size, because KDP charges more to print large books.
- **New page: Keyword Intelligence.** Sorts keyword ideas from a CSV file you upload by
  monthly searches and by how many of your saved competitor titles already use them.
- **Opportunities** shows how hard the competition is and can rank niches that fit
  your budget. A niche has a new optional field for its startup cost.
- **One dated price file.** KDP's prices, royalties and printing costs, with the higher
  costs for large books, now stand in `kdp_autopilot/listing/market_rules.py` with the
  date and KDP's help pages. No number changed.
- **A paid keyword service (DataForSEO) is included but switched off.** It needs its own
  switch and an account of yours. Nothing calls it otherwise.
- **Database: schema v19** (the optional startup cost). The app makes a backup file and
  upgrades by itself. Version 0.28.0 and older cannot open the upgraded data, so
  download a backup before you update (Settings > Backups).

## v0.28.0: better covers and lettering for the plainer books

- **New covers for coloring books, puzzle books and simple journals.** Coloring books
  show their own design half colored in, with pencils; puzzle books show their own
  puzzles, started with a pencil, and how many there are; journals have hills at
  sunset, waves with a label, painted flowers, colorful tiles or a rainbow. Three
  designs for coloring and puzzle books, five for journals, seven color sets.
- **You pick from pictures.** The Cover step shows every design with your own title.
- **Titles are large and set on even lines**, so they can be read on the small cover in
  a list of search results. A long title or subtitle is made to fit, never cut.
- **The back cover** has the title, larger text and three pages of the book. The
  barcode corner stays clear and the spine shows title and author.
- **Matching titles inside:** title page, "belongs to" page, puzzle numbers, answers
  and headings.
- **Why, life lessons, fun facts and Would you rather books** get playful lettering, and
  your pictures lie on the cover as prints. Without pictures the app puts small
  drawings of its own there.
- **Written books** have five drawn cover designs next to the four plain ones, also for
  the Kindle cover, and new ones are set in a book font (Lora).
- **Twi letters print.** Titles and pages with letters such as ɛ and ɔ use a font that
  has them, instead of empty boxes.
- **Your saved books are not changed.** A book from before keeps its cover, its pages
  and its approval until you press "Use this design" for it.
- New free fonts, all under the SIL Open Font License (in `kdp_autopilot/assets/fonts/`):
  DM Serif Display, Alfa Slab One, Lilita One, Fira Sans. No new package, no database
  change, no cost.

## v0.27.0: real tracing books

- **New page: Tracing book.** Pick one of five ready-made workbooks for children of
  2 to 6 (the full workbook, lines and shapes, letters A to Z, numbers 0 to 20, first
  words), type your author name and it is made. You can change the title, size, cover
  color and which parts are in it.
- **Something real to trace.** Dotted lines, curves, shapes, every capital and small
  letter, the numbers 0 to 20 and 36 first words, with numbered start dots, arrows,
  fewer dots from row to row and space to write alone. A star path, a certificate and
  pages for grown-ups come with every book.
- **Every letter and picture is the app's own drawing**, made from strokes and shapes in
  its code. No font of letters, no AI picture tool, no cost.
- **The same steps as every other book:** print PDF, full cover, file checks, listing,
  page check, approval and "Put it on KDP". The listing draft fills in keywords,
  categories, reading age and the AI answers for you to check.
- **A written book that should be a tracing book is now sent to the right page.** The
  warning used to say the app could not draw tracing pages.
- Your saved books are not changed.

## v0.26.1: the whole app checked from first tap to submitted

Every kind of book was taken through the whole app, with its real menu and in
online mode, from the first tap to "submitted". These faults were found and
corrected:

- **Why books, life lessons, fun facts and Would you rather no longer stop with an
  error** once their files are made. Two buttons on that page had the same inner
  name, which only showed in the real menu.
- **Back cover text keeps half an inch from the edge** on plain covers. It sat right
  in the corner. Covers made before keep their old look until you make the files again.
- **Every open item has the right button.** "Metadata: …" items had none, and rights
  and AI items now open the tab where you record them.
- **Home counts a book as ready to publish only when every check passed.** A book
  whose listing or pages still need work now says so, with the page that fixes it.
- **Failed checks are no longer shown in green**, and a saved listing says in plain
  words how many checks are open.
- **Online, nothing sends you to a computer.** The sign-in page, Settings, Create a
  book and Book Factory no longer mention command windows, .env files or Ollama; a
  forgotten password is changed in the app's Secrets on share.streamlit.io.
- **The listing draft by copy and paste into Claude is there**, for written books. Home
  promised it, but only OpenRouter had it.
- **Pasted answers are kept as drafts on every page** that asks for one: page books,
  proofreading, longer chapters and writing fixes.
- **Keyword boxes run 1 to 7 on a phone**, and "Save now" also updates the menu.
- Puzzle books no longer say "large print": their word lists are not large enough.

## v0.26.0: buttons to Amazon's best-seller lists

- **One tap opens the best-seller list you want** on Amazon, from beside the paste
  box in Market Scanner and Research a niche: nursing, journals, puzzles, word
  search, adult coloring, children's books, activity books, self-help and all
  books. The buttons follow the store you pick. They are plain links that open in
  your own browser; the app still never visits Amazon.
- **The iPhone steps for copying a list are corrected.** They told you to tap
  Select All, which Safari does not offer on a web page.

## v0.25.1: no light and dark button on Home

- The **Light / Dark** button is gone from the top of Home. The switch stays in
  the menu and in Settings, and the look you chose stays as it is.

## v0.25.0: put a book on KDP from your phone

- **Publishing Manager has one new part after you approve, "Put it on KDP"**, the
  same for every kind of book. It replaces the ZIP with a technical file (written
  books) and the boxes that needed two taps on a phone (all other books). The ZIP
  is still there for a computer.
- **A button for each file**, with the book's title in its name. Each file is
  compared with the one you approved before you can save it.
- **Every detail in the order of KDP's own pages**, compared with KDP's help pages
  in December 2026, each with a one-tap Copy button. New on the list: publishing
  rights, the sexually explicit question, publication and release date,
  territories, Expanded Distribution, cover finish, barcode, and for Kindle
  eBooks DRM, KDP Select and the royalty plan. What you copied stays marked on
  your phone after you go to KDP and back.
- **Questions only you can answer are marked "Your answer".** The app shows what
  you recorded and what KDP's help says, and no longer tells you what to tick.
- **Pictures of inside pages for the book's Amazon page** (A+ Content), in the
  sizes KDP's help gives: one wide and up to three square. You can choose the
  pages.
- **"I submitted it on KDP" is one step** with the checklist. The separate "I am
  starting the upload" button is gone.

## v0.24.0: look at every page before approving

- **Publishing Manager shows the printed pages before you approve**, for every
  kind of book. First the cover, then the pages 12 at a time, drawn from the
  PDF you would upload and not from the app's own preview. The approval form
  appears once you have been through them all. You can stop halfway and carry on
  another day. New files start the look again.
- **A page check runs when the files are made** and stops a book with leftover
  notes or placeholders ("[SOURCE NEEDED: ...]"), empty boxes where the font has no
  such character, "Illustration: ..." lines with no picture beside them, or an
  activity book (tracing, coloring, puzzles, mazes) with nothing to draw on. A
  book whose author, title or subtitle is still a stand-in ("Your name",
  "[Author Name]", "Untitled") is stopped too, and such an author name is refused
  as soon as it is typed. The open item names the pages, shows them and opens the
  page that fixes it. A Kindle-only book is not stopped for a character the print
  font lacks.
- **Old approvals are checked again** each time the app starts, against the rules
  of the version that is running. An approval that no longer holds is cancelled,
  and Publishing Manager says why. Because the printing costs below changed, a
  coloring, puzzle, journal or page book's listing has to be saved again once.
- **Printing costs and the Kindle price limit corrected** from KDP's help pages
  (read December 2026): books wider than 6.12 inches or taller than 9 inches
  use KDP's higher large-size rates, black-ink books of 24 to 110 pages cost
  $2.30 ($2.84 large), and the 70% Kindle royalty now goes up to $12.99. The
  suggested minimum price and the earnings of an 8.5 x 11 book change with it.
  Listing rules you saved yourself keep your own numbers.
- One new free package: pypdfium2, which draws the PDF pages.

## v0.23.0: designed journals

- **Journal and planner** has a new first tab, **Designed journal**: guided
  pages with painted flowers and leaves, drawn by the app's own code. No AI, no
  account, no cost. The old maker is the second tab, **Simple pages**, and books
  made with it are unchanged.
- **Five ready-made journals**, each with a full page plan you can change and a
  note on why it was chosen: a nurse's first year, the first months with a baby,
  caring for someone at home, living with a long-term condition, and a self-care
  journal. The reasons are about who the pages help. They are not sales figures.
- **25 page types:** month overview, habit tracker, a mood branch with a leaf to
  color each day, week plan, weekly reflection with new questions every week,
  weekly check-in, daily pages for each kind of journal, month review, letter to
  myself, appointment notes, skills log, photo page, lined and dotted notes and
  more. You can add your own weekly questions.
- **Five looks:** wild rose, lavender, meadow, eucalyptus and bluebell. Color
  paper gets paintings, black-and-white paper gets fine ink drawings of the same
  plants. "Draw the flowers again" gives a new arrangement.
- **A matching cover** with a wreath, corner flowers or a meadow, on a light or
  deep background.
- The artwork runs to the edge of the page, so these books use KDP's **Bleed**
  setting. The files, checks, listing, KDP steps and checklist all say so.
- Listing Builder, Publishing Manager, approval and Sales Analytics work as for
  other journals. The AI answer for the text starts at "AI-generated", because
  the journal's questions were written with an AI assistant when the app was
  made. A description that promises a health result, or color for a
  black-and-white book, fails its check.
- Health pages are for the writer's own notes: no advice, no targets, nothing
  about weight or calories. A measurements page exists, and is off unless you
  add it.
- **Research a niche** opens the matching ready-made journal when your topic
  names one of these groups.
- No leaf or flower covers a word: the app picks an arrangement that leaves the
  words of its pages free.
- New fonts: Lora and Nothing You Could Do, both under the SIL Open Font License
  (the licenses are in `kdp_autopilot/assets/fonts/`).

## v0.22.0: life lessons, fun facts and Would you rather books

- The **Why book** page now makes four kinds of book, chosen at the top when
  you start a new one: **Why questions** (as before), **Life lessons** (a
  funny rule of things going wrong, a short story of it, why it happens, a
  fix, called a "cheat code" for teens, and one thing to try), **Fun facts**
  (one amazing fact, explained, with a "did you know") and **Would you
  rather** (two choices, a follow-up question and lines to answer on).
- Why questions and fun facts still need a picture on every page. For life
  lessons and Would you rather pictures are optional: a page without one gets
  a bigger colored layout.
- New reading age for all four: ages 12 to 17. Life lessons and Would you
  rather can also print on black-and-white paper (all in shades of grey) and
  in 6 x 9 in.
- Any of these books can have a cover picture of its own, with a prompt to
  copy, shown big under the title.
- The new kinds go through the KDP Listing Builder, Publishing Manager, My
  books, Home and Sales Analytics with their own description, keywords,
  categories, reading age, rights items and AI notes. A description that
  promises color for a black-and-white book fails its check.
- **Titles that may be trademarks:** when a title uses a phrase like "Murphy's
  Law", "Would You Rather" or "For Dummies", the book's page, Create a book and
  the listing's title check say to search it in the official US trademark
  database (USPTO) before you publish. It is a warning, not a block, and a
  phrase that isn't on the app's short list is not cleared.
- Create a book points Would you rather, fun facts and life lessons (for kids or
  teens) titles to the Why book page.
- A Why page whose text didn't fit, although it kept to the lengths the prompt
  asks for, now gets a smaller picture and taller boxes. Why pages that
  already fit look exactly the same.

## v0.21.0: Why books, and no more coloring books with nothing to color

- New **Why book** page: full-color children's books of big questions, one per
  page. Claude (copy and paste, or OpenRouter) plans the questions, answers,
  quick facts, myths and truths, picture ideas and the facts to check. You make
  each picture with ChatGPT, Gemini or another picture tool from the prompt on
  the page, and upload it.
- The app sets every word itself (no text inside the pictures, so nothing prints
  blurry or misspelled): the question in a colored band, the picture, "The
  answer", a quick fact and "Myth or truth?". The book gets a title page with a
  picture, a copyright page, a "What's inside" list and, where KDP's minimum
  needs them, "Your turn" pages. The cover shows the book's own pictures.
- Every page has its fact check: the facts to look up plus any sentence with a
  number or "biggest", "only", "always"... You tick it yourself, and changing
  the words asks again. The files can't pass while a page has no picture, a
  picture would print blurry, text doesn't fit or facts are unchecked.
- Why books go through the KDP Listing Builder, Publishing Manager, My books
  and Home like coloring books, with their own description, keywords, reading
  age, categories, rights items and AI note, and color paper in the KDP steps.
- Create a book says when a topic or title looks like a coloring, tracing,
  dot-to-dot, picture or Why book, and points to the right page. Quality Control
  fails a written book whose title promises pages to color or trace.
- The short menu now shows its first 11 pages, so the new page pushed nothing
  out of sight.

## v0.20.3: fill-ins like "[KDP-assigned ISBN]" can't reach a printed book

- The placeholder check also finds fill-ins left for you to replace:
  "[KDP-assigned ISBN]", "[Year]", "[Publisher]", "[Author Name]",
  "[Book Title]", "[ISBN to come]", "ISBN placeholder", "ISBN:
  978-1-XXXX…" and "© 20XX". It leaves alone what a finished book can
  contain: links, citations such as "[12]", "[sic]", tick boxes,
  "[SOURCE NEEDED]", asides such as "[Two years later]", and "[Name]" or
  "[Date]" lines meant for the reader.
- It runs wherever text is checked: a pasted answer, a saved chapter, the
  KDP listing description and the quality report. The report now names
  the chapter ("Placeholder text in 'Welcome': [KDP-assigned ISBN]") and
  says what to do: delete it in the Manuscript Editor, and put an ISBN,
  year or publisher on the copyright page (Cover Studio, Extra copyright
  page lines).
- The approval gate reads the approved text itself, so a quality report
  made before this update can't let a fill-in through. Publishing Manager
  lists it with a "Delete it in the Manuscript Editor" button.
- Cover Studio won't build while the copyright page lines still have a
  fill-in, and Claude is asked never to write a copyright notice, ISBN or
  publisher line, since the app adds the copyright page.

## v0.20.2: every "not ready" item takes you to its fix

- Publishing Manager: the "Not ready for approval" list opens by itself,
  and each item has a button that opens the page that fixes it, on the
  same book and its approved version: "Review it in Quality Control",
  "Review it in Originality Guard", "Approve it in the Manuscript Editor",
  "Save it in the KDP Listing Builder", "Build them in Cover Studio" and
  so on. Coloring books, puzzle books and journals get the same buttons.
  The first button, in colour, is the one to start with.
- The list also shows while a book with a saved version is being changed
  again, so a new version waiting for your approval is never a dead end.
- Quality Control: the same buttons in "Not ready for publishing
  approval"; an item fixed on Quality Control itself says where to look
  on the page instead. A ready book gets "Approve it in Publishing
  Manager".
- The Content badge explains itself. Accuracy can't be checked by any
  app, so Content reads NOT EVALUABLE on every book; the line under the
  badge names it and says your review covers it. Under the badges, the
  report says when nothing in it blocks approval and your review is the
  last step.
- "Approve the newest manuscript version" now says to do it in the
  Manuscript Editor, where the button is. Counts read naturally: "1 open
  item", "1 item blocks approval".

## v0.20.1: bullet points are not long sentences

- Grammar check: each bullet or numbered point counts as its own sentence,
  so a list under a heading such as "On the page:" or "Helpful habits:"
  is no longer reported as one long sentence. A real long sentence,
  in prose or inside one point, is still found, and points written in
  lower case are not "sentences starting in lower case".
- The claim screen and the writing check read text exactly as before, so
  your decisions on claims keep matching.
- Counts read naturally in Fix and proofread: "1 fix", "4 findings",
  "2 new parts", "1 sentence in 1 chapter needs fixing", instead of
  "fix(es)" or "finding(s)".

## v0.20.0: fix and proofread made easy and safe with free models

- Quality Control > Fix and proofread shows one tool at a time, chosen at
  the top: "Fix sentences that need a source", "Proofread spelling and
  grammar" or "Make a chapter longer". It opens on the one with work to do
  (sentences flagged, then a much shorter chapter, then proofreading).
- Make a chapter longer: choose any chapter and how many words to aim
  for, and say what the new pages should add if you like. The model is
  asked only for NEW paragraphs and where each goes; your existing text
  is never taken from its answer, so nothing you wrote can change, even
  when the answer sends back the whole chapter with small differences
  (quote marks, list marks, a reworded or split paragraph).
- Answers from free models are understood in any shape: placed with
  ">>> AFTER P3" lines or not, a whole chapter, fenced, with "Here are the
  new pages" or "I hope this helps" remarks, or with thinking. Remarks,
  a second chapter heading, AI boilerplate and imitation of a named
  author are left out with a note; "[Your name]" becomes a writing line;
  quote marks follow the book, and a UK book gets UK spelling ("color" →
  "colour").
- You see the new parts or the fixes first, each with a tick box (new
  parts can be edited), and can read the whole chapter with them. "Add
  them and save a new version" (or "Apply the ticked fixes…") saves them
  at once as a new version; the approved version never changes. "Send to
  Corrections instead" keeps the old way. Corrections accepted earlier
  but not applied are left for you.
- After saving, the page shows the new version and offers to approve it
  there, after ticking "I have read version N and approve its content"
  (the same rule as the Manuscript Editor), or to keep fixing first.
- Proofreading: fixes are found even when the model writes straight
  quotes, other dashes or spacing. A fix is refused, with the reason, when
  its passage is not in the chapter or appears more than once, when it
  would delete text, only change UK spelling to US, or overlap another
  fix. Answers with other key names, a bare list or trailing commas are
  read.
- The Report tab says where to fix a grammar, spelling, short chapter or
  quotations warning.

## v0.19.5: make a short chapter longer

- Quality Control > Fix and proofread: "Make a short chapter longer" lists
  chapters shorter than the others (shortest first) with the length to aim
  for: 90% of the typical chapter, or the chapter's own target if larger.
- "Make this chapter longer with OpenRouter" (Writing model), or copy and
  paste with Claude. The prompt gives the chapter, its brief and the
  readers' ages, and says to keep every existing paragraph word for word,
  match the format and spelling, and add no quotations, facts or claims.
- An answer that drops or changes an existing paragraph, is not longer, or
  is not a chapter is refused. A good one becomes one proposed correction:
  accept it in Corrections and apply it as a new version, then approve
  that version again.

## v0.19.4: UK spelling, long sentences shown, quotations decided together

- Spelling: a UK spelling whose US form is a known word (colour, centre,
  recognise, favourite, colouring) is accepted and listed as "UK spellings,
  accepted", with a note to change them for US readers. Sound words used in
  children's books (boing, zoom, vroom, choo…) are not unknown. Real
  misspellings are still listed.
- Consistency: in a UK-English book "practice" (noun) and "practise" (verb)
  are both right and no longer reported as mixed.
- Grammar: the long sentences are now shown (first words and length), so
  you can find them.
- Quotations: "Mark all N shown as my own wording" decides every undecided
  quotation in the current list at once, after a confirmation tick. For
  activity prompts and instructions you wrote. Decided quotations are
  left alone; the Chapter filter narrows the list.
- Proofreading keeps the book's UK or US spelling.

## v0.19.3: proofreading, and letter names are not mistakes

- Grammar check: a single letter written twice ("z z", "b b") is letter
  practice, not a repeated word; "A is for apple" and "lowercase a is
  round" use the letter a, not the article; "an S", "an F", "a U" and
  "a B" are right (letters take "an" when said with a vowel sound). Real
  mistakes ("a apple", "an dog", "was was", "a S") are still found.
- Quality Control: the "Fix with Claude" tab is now "Fix and proofread".
  Under the writing check, "Proofread grammar and spelling" proofreads one
  chapter at a time, by copy and paste with Claude or with OpenRouter (the
  Editing model). The prompt lists what the grammar and spelling checks
  found in that chapter and tells the model to leave letter names, letter
  rows and tracing lines alone and not to change facts or content.
- Each fix becomes a proposed correction on the approved version: accept or
  reject it in Corrections. A passage not found exactly once is left out
  with a note. The approved text changes only when you accept.

## v0.19.2: OpenRouter in the Book Factory

- Book Factory: "AI provider" offers OpenRouter when it is on. Every stage
  button (concepts, titles, reader profile, table of contents, chapter
  briefs, each chapter) then sends one request when pressed, showing the
  model and whether it is free first; a paid request needs its own tick.
  Stages use the Book planning model, chapters the Writing model.
- Answers go through the same checks as pasted ones; a refused answer or
  an OpenRouter error is stored as a failed request, not a crash.
- A reply that names `openrouter/free` itself as the model is no longer
  flagged as "not shown as free".

## v0.19.1: listing drafts from OpenRouter

- KDP Listing Builder: "Draft the description, keywords and categories with
  OpenRouter" (the Marketing model). It reads the approved text's title,
  reader, chapter titles and the start of each chapter, and fills those
  three fields only. Keywords over the length limit, duplicates and extra
  keywords or categories are left out with a note.
- The owner still reads, edits, ticks that the description is accurate and
  saves; the model's draft never ticks that box, and every listing check
  runs on save. It never adds sales, rankings, reviews or awards, and the
  app cannot check that a category exists on KDP.

## v0.19.0: OpenRouter AI Model Manager

- Optional OpenRouter support through its OpenAI-compatible API, with the
  key read only from the `OPENROUTER_API_KEY` secret. The key is never
  stored, logged, put in a prompt or a backup, or shown, and is sent only to
  openrouter.ai.
- Settings > AI models: turn OpenRouter on, free-only mode (on by default),
  a default model (`openrouter/free`) and a model for each task, the public
  model list with prices, a free connection test, paid-request protection
  and a usage dashboard with the request history.
- Free first: only models listed at exactly $0 count as free; unknown
  pricing is never free. Free requests cap the price at zero and name no
  fallback model.
- Paid requests are off by default with a $0 budget. They need free-only
  mode off, a budget, the app's paid-AI lock open, an estimate within both
  limits and the owner's confirmation for each request. Estimated and
  reported costs are both kept.
- Create a book can plan the book, write the next chapter and rewrite a
  failed chapter with OpenRouter; the writing check can ask OpenRouter for
  the fixes. Answers go through the same checks as pasted answers.
- Chapter text from OpenRouter counts as AI-written for the KDP AI
  disclosure check, which now names the tool from the request record.
- No database change: preferences and the model list are settings rows,
  and the history uses the audit log and the AI usage ledger.

## v0.18.2: fewer false alarms in handwriting books

- "stroke" in a sentence about letters, pencils, tracing or stroke order
  ("Every stroke has a start dot", "letter styles and stroke orders") is a
  pen stroke, not the illness: it is no longer flagged as a health term,
  neither as a claim nor as a possible missed claim. A sentence that also
  speaks of the illness (brain, clot, symptoms, emergency, 999, patient,
  risk ...) is still flagged.
- A span of time ("Keep sessions short: 5–10 minutes is plenty") is no
  longer called a clinical figure. Next to a medical word such a sentence
  is still counted as a claim, as before.
- Possible missed claims show the sentence as the reader sees it (bold
  and lists), not with `**` marks.

## v0.18.1: delete any book

- Every book can be deleted, also one approved, submitted or published on
  KDP. A written book is hidden as before, keeping its status and records.
  A coloring, puzzle or journal book approved for KDP is taken off every
  list with its files and approval history kept (that history can never
  be erased); a never-approved one is still deleted with its files.
- Deleted books on My books lists both kinds, with Restore. The Coloring
  book, Puzzle book and Journal pages delete the same way.

## v0.18.0: Creator Studio

- New look in **light and dark mode**: midnight-navy sidebar, orange
  buttons, gold highlights, rounded cards. Both palettes are full Streamlit
  themes (`.streamlit/config.toml`), so every control, table and chart
  follows them. The **Light / Dark** switch is on Home, in the sidebar and
  in Settings; the choice is saved in the database and in the browser and
  applies on every page. Switching reloads the page once, only where that
  keeps the owner signed in; elsewhere it applies on the next visit.
- **Home is now the Creator Studio**: top bar (search books, alerts from
  the tracker, AI status, theme), hero "Your KDP Success Journey Starts
  Here" with CREATE A BOOK and EXPLORE OPPORTUNITIES, four cards (books in
  progress, ready to publish, research opportunities, quality score),
  Continue your work with covers and progress, Publishing readiness
  (green / amber / red / grey), Research spotlight, AI assistant and Quick
  tools. All from the app's own records (`services/studio.py`); with
  nothing recorded the page says so ("Not checked yet", "No niche scored
  yet"). No figure is estimated or invented, and nothing is published
  without the owner's approval.
- Menu groups: Workspace, Publishing, Research, Production, Trust &
  Quality, Account & help. New **Help** page. The full menu is shown by
  default (Settings can fold it to ten pages).
- Phone and tablet layouts: cards two by two on a phone, top bar and hero
  stacked, no sideways scrolling; larger touch targets.
- No schema change, no new dependency, no network call.

## v0.17.3: My books

- New **My books** page, second in the menu: every book (written,
  coloring, puzzle, journal) with **Open**, **Download (ZIP)** and
  **Delete**, a search box and a kind filter. The ZIP holds a written
  book's text (Markdown) and its book files, or a coloring, puzzle or
  journal book's files; a missing or changed file is left out. It is made
  only when Download is pressed.
- Delete asks for a tick. A written book is hidden and can be restored
  under **Deleted books** on the same page; a coloring, puzzle or journal
  book is deleted with its files. A book approved, submitted or published
  on KDP is kept.
- Home links to My books. Streamlit 1.52 or later is needed (the ZIP is
  made on demand).

## v0.17.2: case studies and exercises in one step

- Claims to verify has **Case studies and exercises: record them
  together**. It lists the open claims under a case-study, exercise,
  question or answers heading (ticked) and those that name a patient
  ("Mr Silva", not ticked). The owner unticks anything taught as fact,
  writes one note and records the rest as teaching material in one step.
  Each goes through the single-verdict rules (never a SOURCE NEEDED
  sentence or research wording) and gets the heading added to its note.
- Bold labels on their own line ("**Case Study 1: Mr Silva**") and
  paragraphs starting with a label ("Case study: …", "Practice 2: …") now
  count as teaching headings, also for the writing check.

## v0.17.1: delete a book

- Create a book has **Delete this book** under each written book (tick to
  confirm). The book leaves every list and page of the app. Its records
  stay, because approved versions and their history can't be removed, so
  **Deleted books** can restore it. A book approved, submitted or published
  on KDP can't be deleted. Both actions are audited. No schema change.

## v0.17.0: the writing check, right after you paste

- The book had many claims to fix because the clinical writing prompt told
  Claude to add [SOURCE NEEDED] after every clinical statement. The prompts
  now say: state a clinical figure only when one of the author's sources
  supports it, cited in brackets; otherwise teach the principle and point to
  the organisation's chart, policy or national guideline; never write the
  marker; put case studies, exercises, questions and answers under their own
  headings. Every chapter prompt lists the sources in the Reference library
  as the only ones Claude may cite (or says there are none yet).
- **Writing check** in Create a book: right after Claude's chapters are
  pasted, every sentence Quality Control would block is listed with its
  reason and a fix. A ready-made fix prompt asks Claude for one
  "FIX n: new sentence | KEEP | DELETE" line per sentence; the answer is put
  in as a new revision. A replacement that still has a marker is refused.
  The next prompt waits until the flags are fixed or the owner chooses to
  fix them later.
- Approving the text needs the flags fixed, or a tick that the remaining
  ones are kept on purpose and will be verified in Quality Control.
- Quality Control has a **Fix with Claude** tab for an approved version:
  the same flow, but each fix becomes a proposed correction to accept or
  reject. The approved text never changes by itself, and no claim is
  marked verified by a fix.

## v0.16.3: teaching material

- Case-study readings ("RR 25, SpO2 94% on air"), practice prescriptions,
  exercises, tables of case data and answer guides may be recorded as
  **teaching material (case study or exercise)**, with a note of at least
  10 characters saying what each is. Refused for a sentence marked SOURCE
  NEEDED, one tracked after such a marker was replaced, and one with
  research wording. The owner decides each one; it is audited, listed in
  the findings report with its note, counted in the passing claims check,
  and can be reopened. A changed sentence is a new claim and needs a new
  verdict.
- No schema change: stored as "not a factual claim" with a fixed note
  prefix that the owner can't type, and read back as its own verdict.

## v0.16.2: calculation exercises can be dismissed

- A worked calculation ("0.5 × 1000 = 500 mg", "30 ÷ 5 = 6 tablets") or a
  calculation exercise ("Calculate: ...", "Convert 75 mg to g.") may be
  recorded as "not a factual claim" with a note: it is arithmetic practice,
  which no source can verify. Not when the sentence also gives dosing
  guidance ("every 4 hours", "maximum", "never", "should"), has research
  wording or a SOURCE NEEDED marker. The owner decides each one, and the
  claim card says why the option is offered.

## v0.16.1: claim screen tuned on a real manuscript

Changes from reading the claim screen's findings for a real nursing workbook.
No schema change.

- **Questions and clock times are not claims.** Exercise and revision
  questions no longer count; one with a claim word or figure is listed as a
  possible missed claim instead ("check it if it states a fact"), and the
  citation check no longer asks for a citation for it. A time of day
  (07:30 to 19:30) is no longer read as a clinical range.
- **More clinical vocabulary and hedged statements of fact.** Urine output,
  body temperature, capillary refill, heart failure, malnutrition, bacteria
  and spores, C. difficile, saturations, NEWS2, delirium, pneumonia, blood
  clots, continence, constipation, hydration and oedema are now health terms;
  kg, ml/kg and °C figures count. A clinical term in hedged wording
  ("usually", "often", "commonly", "typically", "is common") is a claim; a
  word for a person alone ("nurses often ...") is not. A percentage followed
  by a space or full stop ("94 to 98% for most adults") now counts as a
  figure; it was missed before.
- **SOURCE NEEDED markers.** A sentence marked [SOURCE NEEDED] is always a
  claim that must be verified (kind "Marked as needing a source"), including
  a marker written after the full stop, which now marks the sentence before
  it. When an applied correction replaces the marker, the closest new
  sentence is tracked automatically as a claim, audited as added by the
  system with the correction number: a citation is not proof, so it still
  needs a checked source. Deleting the sentence outright tracks nothing.
- **Claims found only by "nurse" or "patient".** A claim picked up only by a
  word for a person, with no clinical term, figure or research wording, may
  be recorded as "not a factual claim" with a note. The owner decides each
  one; it is recorded and audited, and can be reopened. Every other health,
  medical, research or science claim still can't be dismissed.

## v0.16.0: quality control and originality workspaces

Tools to work through real manuscript problems systematically, without the app
ever deciding for the owner. Schemas v17 and v18 (new tables, one empty column,
and added REOPENED verdicts; the database is backed up first and v0.15.1 can
open that backup).

- **Claims verification workspace.** Every claim found (no longer the first
  40), with search and chapter, claim-type and status filters, the exact
  sentence, the reason it was found and its severity. Sources are recorded as
  "supplied" or "checked" (the owner opened the source and confirmed it
  supports this exact sentence, at a page or section). Health, medical,
  research and science claims, and every figure in clinical material, are
  verified only on a checked source; they can't be dismissed, and an older
  "not a claim" verdict no longer counts for them. Withdrawing the checked
  source a verdict rests on reopens the claim. Nursing, first-aid and
  clinical-skills vocabulary added to the screen; possible false positives and
  possible missed claims are shown as hints only.
- **Reference library.** Reusable sources (author or organisation, title,
  publication date, URL or DOI, type, passage or page, last checked). Typed by
  the owner; nothing is looked up or filled in, and missing details are named.
  One source can support several claims, confirmed claim by claim. Entries are
  corrected (audited) or retired, never deleted; each link keeps a snapshot of
  the citation that was checked.
- **Citation integrity.** APA/Harvard, institutional authors and acronyms
  ("WHO"), Vancouver numbers, footnotes, links, DOIs and SOURCE NEEDED
  markers: citations with no entry, entries never cited, entries missing
  details, duplicates, malformed DOIs and must-verify claims with no citation
  nearby, each with its exact passage and a repair form.
- **Quotations.** Every quotation classified (dialogue, terminology, emphasis,
  block, attributed, possibly external) with its word count and reason. The
  owner records what it is; "needs rewriting" or "needs further review" fails
  the new "Quotations reviewed" check, undecided long or external quotations
  warn. Decisions never dismiss originality findings, and serious findings
  still block approval.
- **Chapter corrections.** Findings grouped by chapter; proposed corrections
  side by side with the original; accept, edit or reject (audited, protected by
  triggers); accepted ones applied together as new revisions and a new version.
  Approved versions and their hashes never change.
- **Reports and CSV.** Findings CSV and six reports, each with the manuscript
  version and content hash.
- **Publishing gate.** Quality reports go out of date when quotation decisions
  or the clinical setting change. Unverified clinical claims block approval
  whatever the owner's general review says.
- **Old clinical verdicts reopened (schema v18).** Health, medical, research
  and science claims, and figures in clinical material, that were verified
  with a typed source (no checked library source) get a new REOPENED verdict
  from "system (v0.16 upgrade)", with one audit entry. The old verdicts, their
  timestamps and source text stay unchanged in the history and are shown on
  the claim. A typed-source verdict never settles such a claim at run time
  either (for example after restoring an older backup).
- **Manual claims.** Add a claim from an exact passage of a chapter, or track a
  possible miss as a claim. It follows the same evidence and approval rules
  as a found claim; it can be withdrawn only with a reason (append-only
  history, audited), and the quality report goes out of date when one is
  added or withdrawn.
- **Single-quoted passages.** Quotations in single quotes are screened, while
  apostrophes, contractions, possessives (including plural "nurses' notes"),
  elisions ('90s, rock 'n' roll), single-quoted terms under four words and
  quotes nested inside double quotes are left alone. Dialogue and attributed
  passages are classified as such.
- **Vancouver citations in the quality report.** The citation check now uses
  the full citation matcher instead of author-year only: numbered citations,
  ranges, groups and superscripts are matched to the numbered list, and
  missing, unused, duplicated, skipped and malformed entries are reported. A
  properly cited numbered reference is no longer reported as unused.
- **Optional source checks.** Off by default. When switched on, a button per
  library source checks its https address or DOI and records the outcome as
  reachable, unreachable or not verified (each shown separately). A
  reachable address does not show the source supports a claim; a check never
  changes a source or approves anything. Public https only, never Amazon.
- **Rehearsal tool.** `python -m kdp_autopilot.rehearsal` runs the screens on a
  temporary copy of a backup or database, finds the version by number and
  hash, compares counts with expected ones and with an older findings CSV,
  and confirms the given file is unchanged.
- **Rehearsal benchmark.** The owner chose not to share a backup, so the real
  manuscript was not rehearsed. Instead a synthetic clinical-nursing
  manuscript with known answers is run through the screens (and kept as a
  regression test). Against the first v0.16.0 commit: external quotations
  found 3/3 (was 1/3, single quotes missed); numbered references cited as
  [1], [2,3], [4-6] and [7] no longer reported as never cited (7 false
  positives removed); a missing entry, duplicate number, numbering gap,
  unused and malformed entry all reported. It also found, and this version
  fixes: a clinical figure written in words ("within two hours") missed; a
  hedged "don't always" taken as a directive; plain first-aid instructions
  not even offered as possible misses (now hints, one click from a claim).
- **Fix: Citations tab crash.** A problem that repeated word for word (a
  SOURCE NEEDED marker twice in a sentence, a repeated link, entry or
  sentence) gave two repair forms the same key and stopped the page with
  StreamlitDuplicateElementKey. Identical problems are now listed once.
- Tests: 1,189 (all passed, including the real-EPUBCheck test); a real
  v0.15.1 database upgraded with every row kept, and v0.15.1 opens the pre-v17
  backup.

## v0.15.1: claim verdicts locked, Sales Analytics guidance

The two small findings of the v0.15.0 pre-deployment audit.

- **Claim verdicts are append-only in the database.** Schema v16 adds two
  triggers to `claim_reviews` that refuse changing or deleting a recorded
  verdict, like the other append-only records (sales lines, approvals,
  declarations). The app only ever adds verdicts (a withdrawn one is a new
  "reopened" row), so nothing it does changes. The upgrade keeps every
  existing verdict and backs up the database first; v0.15.0 can still open
  that backup.
- **Sales Analytics guidance.** The page no longer says to save each sheet
  as CSV: import KDP's Excel (.xlsx) file as it is and choose the sheet, or
  import a CSV. The "not a KDP report" message no longer assumes a CSV.
- Tests: 1,061 (all passed, including the real-EPUBCheck test).

## v0.15.0: intelligence and production upgrade

Started from a gap audit of the whole app against the upgrade brief
(`docs/UPGRADE_AUDIT.md`): what already existed was kept and reused, and
only the missing parts were added.

- **Excel sales reports.** Sales Analytics imports KDP's .xlsx reports
  directly (pick the sheet; the kind of report is shown for each). The
  workbook is read by the app's own reader with size, entry and XML-entity
  limits; the same sheet is never counted twice.
- **Claims to verify.** Quality Control has a new tab listing every factual
  claim in the approved text (medical, scientific, statistics, absolutes).
  Record each as verified with its source, or as not a claim with a reason.
  Unverified medical and scientific claims fail the quality check and block
  approval; they can never be dismissed. A "clinical material" switch makes
  every figure need verifying too. The app never marks a claim as verified
  itself. Schema v15 adds the `claim_reviews` table (append-only verdicts).
- **Contradictions and references.** The quality report warns when two
  chapters give different figures for the same thing, and when a citation
  has no reference entry or an entry is never cited.
- **The whole way to Amazon.** Each written book on Create a book shows its
  sixteen stages (research to the KDP status), worked out from what the
  other pages already record, with problems named (for example an edit
  after approval) and a link to the next stage. Home cards name the next
  stage once files are made.
- **Book templates.** The plan step offers templates: educational workbook,
  nursing clinical skills manual, practice exercises, case studies and
  assessment checklists. Each gives every chapter the same sections and an
  answer key at the end. The clinical template tells Claude never to invent
  doses or values and turns on the strict claim check.
- **KDP rules last checked.** Record the day you compared the listing rules
  and the print spec with KDP's help pages. No date, or one older than 180
  days, shows as a warning; it never counts as a pass.
- **Opportunity trend.** The score history on Opportunities says whether a
  niche is improving, declining or steady between your scoring runs, or
  that there is not enough data. It compares your own evidence, never
  Amazon sales.
- **Official EPUBCheck.** Cover Studio shows the command to run W3C
  EPUBCheck on your computer and reads the report you upload, after
  checking it belongs to this exact EPUB. Without a report the result is
  Not evaluable, never a pass. EPUBCheck 5.1.0 found that the EPUB's cover
  page was marked non-linear with no link to it; that is fixed, and it now
  accepts the app's EPUB.
- Tests: 1,056 (1,055 run here; the real-EPUBCheck test runs when EPUBCHECK_JAR is set, and passed with EPUBCheck 5.1.0).

## v0.14.6: book page header and numbered sections

- **Book header.** The Coloring book, Puzzle book and Journal pages open
  with a header for the chosen book: its cover, title, author, stage, the
  book's facts, and a journey bar (Pages, Files, Listing, Approve, Submit
  on KDP, Published) with the done steps ticked. Under it is the next step
  and, when that step is on another page, a button that opens it with the
  book already chosen. It uses the same facts as the book's card on Home,
  so the two always agree.
- **Numbered sections.** Book details, the pages, the cover and the files
  have matching numbered headings. Book details is now a heading with a
  "Change the title, author…" panel under it, like the other sections.
- On a phone the cover stays beside the title, and the journey wraps.
- Styling and layout only; no database change.
- Tests: 996.

## v0.14.5: a more premium look

- **Brand.** The "KDP Autopilot AI" wordmark is drawn as outlines from the
  app's own font, so it no longer falls back to a serif font on computers
  without Source Sans. The sign-in card shows the app icon, not an emoji.
- **Home.** A richer banner, a colored icon tile on each "make a book" card,
  metric cards with an accent line, and the version line moved to a quiet
  footer at the bottom.
- **Everywhere.** A soft colored wash behind the pages, a deeper sidebar with
  a gold marker on the open page, layered card shadows with a slight lift on
  hover (computers only), gradient main buttons, a focus glow on inputs,
  framed copy boxes, and page previews that look like sheets of paper.
- **Motion.** A short fade-in on the banner and sign-in card, switched off
  when the device asks for reduced motion.
- Styling only: no change to what any page does, no new downloads (no web
  fonts or CDN), and no database change.
- Tests: 993.

## v0.14.4: copy boxes for KDP and "make another like this"

- **Enter on KDP.** After you approve a book (coloring, puzzle or journal),
  Publishing Manager lists each box of KDP's paperback form in KDP's order,
  in three groups like KDP's own pages: language, title, subtitle, author
  first and last name, the description (plain text, and with its formatting
  tags), each keyword, each category, reading age, the low-content answer,
  ISBN, ink and paper, trim size, bleed, the two files, the AI answers, the
  marketplace and the price. Each value has a copy button. On a phone, tap a
  box to show it. The earlier step-by-step text is under **Guided KDP steps**.
- **Make another like this.** A new panel on the Coloring book, Puzzle book
  and Journal pages makes the next book of a series: the same styles, level,
  author, paper, word lists or page types, cover style, cover colors and
  back text, with every design new. The title is filled in as "..., Volume
  2" (or the next number), and the size, level and count can be changed. The
  new book opens straight away.
- **The next book's listing.** Its first draft takes the earlier book's
  keywords, categories, reading age and price, says so in a note, and raises
  the price to KDP's minimum for the new page count if needed. The
  description is drafted fresh for the new book, and the rights and AI boxes
  start unticked. Deleting a book forgets its series link.
- No database change.
- Tests: 989.

## v0.14.3: keep me signed in on this device

- **Keep me signed in.** The sign-in page has a box, off by default: **Keep
  me signed in on this device for 7 days**. With it ticked, a reload, Safari
  reloading a tab in the background, or a page link opened in a new tab signs
  straight back in. The sign-in ends 7 days after you last use the app on
  that device, when you sign out there, on **Sign out everywhere**, or when
  the password changes. Approving a book still asks for the password.
- **How it works.** The random sign-in token is also kept in a cookie on that
  device (SameSite=Strict, HTTPS-only online, 7 days); the database keeps
  only its SHA-256. The token is replaced at most once a day when the app is
  opened, so an old copy stops working. The cookie is written by a page
  script (Streamlit cannot send cookie headers), so it cannot be HttpOnly;
  SECURITY.md lists this risk.
- **Devices in Settings.** Settings > Security lists the devices kept signed
  in (device, when signed in, last used) and has **Sign out everywhere**.
- **Fewer online saves.** Using the app used to write the sign-in's "last
  seen" time on every click, which counted as a change and saved the online
  copy about every 30 seconds while you worked. It is now written at most
  once a minute and is not a reason to save on its own; it goes with the
  next real change.
- **Database v14.** Sign-ins gain three columns (remembered, device, when the
  token last changed). The app updates the database by itself at the next
  start, after a backup as usual.

Tests: 969.

## v0.14.2: a shorter path from a made book to KDP

- **Next buttons.** After the files of a coloring book, puzzle book or
  journal are made and pass their checks, a **Next: write the KDP listing**
  button opens the KDP Listing Builder on that book. After the listing is
  saved and ready, **Next: approve it in Publishing Manager** opens the
  approval for that book. No menu, and no "Which book?" choice to make.
- **Menu in working order.** KDP Listing Builder, Publishing Manager and
  Sales Analytics now come right after the book makers, so the pages used
  for every book are no longer behind "View more". Settings has a new
  switch, **Always show every page in the menu**, kept in the database
  (the same on the phone and the computer).
- **Two previews per row on phones.** Coloring designs, puzzles and journal
  pages show two per row on a phone instead of one long column (a 30-design
  coloring page is about a third as long). Computers keep four per row.
- **Price says what you earn.** The listing draft now reads "Suggested
  paperback price: $6.99 · KDP minimum about $4.60 · you earn about $1.20
  per sale", and the price box says what one sale earns at the price
  shown (estimates from the saved listing rules; KDP shows the real
  figures).
- **Token check.** Spaces or a new line pasted around `KDP_SYNC_TOKEN` are
  removed. When GitHub refuses the token, the message includes GitHub's own
  reason (for example "Bad credentials"), never the token.

Tests: 936.

## v0.14.1: drafts, faster online saves and fixes from the code audit

- **Drafts kept automatically.** Claude's answers in Create a book and the
  Book Factory, and edits in the Manuscript Editor, are saved as a draft each
  time the box loses focus and put back after a reload, a new sign-in or on
  another device, with a **Discard the draft** button. Saving the text for
  real removes the draft. The editor notices when the chapter was saved
  elsewhere: untouched text is refreshed, edits are kept with a warning.
  The Book Factory answer box and the chapter editor are no longer forms, so
  their text can be kept. The best-seller paste box is not kept, as promised.
- **Faster online saves.** In cloud mode the copy is saved 15 seconds after a
  change and at most every 30 seconds (was 2 minutes). Approving a book or
  signing out asks for a save at once. The sidebar of every page says when
  the online copy was last saved.
- **Gentle on GitHub.** When only drafts changed, the online copy is saved at
  most every 90 seconds, which keeps a long writing session well inside
  GitHub's write limits. GitHub's rate-limit answers (429, or 403 about a
  rate limit) are recognised instead of being reported as a token problem:
  the app waits as long as GitHub asks (Retry-After or the limit's reset
  time) and the sidebar says so. Every failed save backs off 1, 2, 4 ...
  minutes, at most an hour; Save now is held while the rate limit lasts. A
  save never runs beside another one, and changes made during a save stay
  marked for the next one.
- **No change left behind after a restart.** When the app restarts on the
  same disk (after a crash or running out of memory) it now checks its data
  against the online copy at the next save, so a change made just before the
  stop is uploaded instead of waiting for the next change. If nothing
  changed, nothing is sent. A start stopped by GitHub's rate limit changes
  nothing and a reload tries again.
- **Drafts need a live sign-in.** Streamlit runs a box's callback before the
  page's sign-in check, so the draft callbacks check the session themselves:
  an expired or signed-out tab neither keeps nor discards a draft, and says so.
- **Pasted text shown safely.** Titles, notes and plans from pasted best-seller
  lists, CSV files and Claude's answers are shown exactly as typed. A title
  with `*`, `#` or `:red[...]` no longer changes the formatting, and Markdown
  pictures in pasted text, chapters or reports are never loaded from the
  internet (`theme.md`, `theme.no_images`).
- **Setup code tries are limited.** Five wrong setup codes cancel the code;
  restart the app for a new one, or set the password with
  `python -m kdp_autopilot.owner_cli`.
- **`.env` file.** A ` #` after a plain value starts a comment, quoted values
  are kept exactly, and `export KEY=value` lines work.
- **Marketplace wording.** The Settings page and footer say that
  `KDP_MARKETPLACE` is the store for listings and prices; research picks its
  own store per niche.
- **Code tidy-up.** Unused imports and loop variables removed, every `zip()`
  states whether lengths must match, and the PDF checker logs the font errors
  it skips instead of ignoring them silently.
- **SECURITY.md** checked again for this version.

Tests: 914.

## v0.14.0: run it online from an iPhone

- **Online copy of your data.** In cloud mode (`KDP_CLOUD_MODE=true`) the app
  saves its database and files to a second, private GitHub repository about
  15 seconds after each change and loads them back when it starts, because
  free hosts such as Streamlit Community Cloud wipe local files on restart.
  Only changed files are uploaded; each save replaces the last, so the
  repository stays small, and the day's first save is kept as one of seven
  daily restore points. It refuses a public repository, never saves over the
  online copy after a failed load, and stops if another copy of the app saved
  first. Uses only the Python standard library.
- **Owner password from a secret.** `KDP_OWNER_PASSWORD` sets the owner
  password at start when new or changed, so no setup code is needed online.
  Changing the secret resets a forgotten password.
- **Restore in the app.** Settings > Backups can restore an uploaded backup
  file, and (online) load a restore point, after the owner password and the
  word RESTORE. No command window needed, on a PC or online.
- **Cloud-ready settings.** `.streamlit/config.toml` no longer sets the
  listening address (the PC start scripts still choose this computer only);
  uploads up to 200 MB are accepted only by the restore box, every other
  upload box keeps 25 MB. Settings > Security shows the online copy's state.
- New guide: [docs/STREAMLIT_CLOUD.md](docs/STREAMLIT_CLOUD.md). The PC
  version works as before and never touches the online copy.

## v0.13.0: smarter best-seller research

Built in seven phases, each tested before the next.

- **A. Fixes and a free port.** Pasting the same list again no longer wipes
  Best Sellers Ranks and notes you typed. The list position (#1, #2 ...) is
  kept apart from Amazon's Best Sellers Rank, with the store each rank comes
  from and the date it was seen. `start.bat` and `start-home-wifi.bat` pick a
  free port when 8501 is busy (schema v11).
- **B. Amazon store and category.** A niche is researched on one of eight
  Amazon stores (.com, .co.uk, .ca, .com.au, .de, .fr, .es, .it) with its
  currency; pasted lists, CSV files, links and reports follow that store, and
  prices are never converted (schema v12).
- **C. Competitor classes.** Describe the book you plan (kind of book,
  subject, audience, extra words) and every competitor is sorted into direct,
  related, indirect or unrelated, with the reason shown. You can change any
  class; your choice is kept. Unrelated books are kept, never discarded
  (schema v13).
- **D. Scoring engine 3.0.** Direct competitors count fully, related ones half,
  indirect and unrelated ones not at all. Kindle and print ranks are never
  mixed. New: competition level (low, medium, high), demand indicators (never
  sales figures), lower confidence when most of a list does not compete, and
  hints about what the app's own makers can produce. No eighth score factor
  was added: market relevance feeds the existing factors. INSUFFICIENT DATA
  is still shown whenever there is too little to score.
- **E. Research Dashboard and history.** Plotly charts of one niche (classes,
  stars against ratings, best ranks, prices, progress) and a History tab that
  compares two research sessions: what moved, what is new, what dropped off.
  A Research card on Home.
- **F. Research a niche.** A guided page in 8 steps (objective, store and
  category, import, review, sort, fill missing ranks and prices, analysis,
  report), with progress saved per niche. Reports add the category, planned
  book, classes, list positions, rank stores, demand indicators and changes
  since the last session; the CSV adds `bsr_store`, `list_position` and
  `competitor_class`.
- **G. Polish.** The README is now a shorter guide, with this file for the
  history.

Tests: 779 at v0.12.0, then 786, 803, 823, 837, 845 and 855 after phases A to
F, and 856 after G. Not tried on a Windows computer or a real iPhone.

## v0.12.0: puzzle books, journals and made-book sales

Puzzle book maker (word search, sudoku, mazes), journal and planner maker, and
sales of coloring, puzzle and journal books in Sales Analytics and on Home.
The README's "Puzzle books, journals and planners" section describes them.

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

## v0.8 to v0.10

v0.8.1 added the Create a book page; v0.9.0 the pattern coloring book maker;
v0.10.0 coloring books in the KDP Listing Builder and Publishing Manager.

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

## Test results up to v0.12.0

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
