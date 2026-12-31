# What changed in v0.38.0: the publication gate

Branch `claude/publication-gate`, made from `d5f4643` (v0.37.0, the version in the app now). Nothing was merged, and `main` was not touched.

## In plain words

- The app now gives one answer to "Is it ready?", and a high score alone never makes it yes.
- Every score says what it rests on and how sure it is.
- Every problem has a number, a place, the exact words and what to do. It closes when a new check no longer finds it.
- The finished PDF, Kindle file and Word file are opened and compared with your approved text.
- An approval belongs to one text and its files. Books you approved before stay approved.

## The same ten tricks, before and after

Each line breaks a finished sample on purpose. The declarations in these tests are test data.

| # | What was done | v0.37.0 | v0.38.0 |
|---|---|---|---|
| 1 | Rights and AI use never declared | "Ready for the shop" 97 | Blocked: both declarations are asked for |
| 2 | Wrong median in the answer key | Publication-ready, 94 | Blocked, 49: "The answer to practice, question 2 is wrong" |
| 3 | Wrong mode in the answer key | Publication-ready, 94 | Blocked, 49: the answer is named |
| 4 | Three invented facts | Publication-ready, 94 | Not ready: added to the statements nobody looked up |
| 5 | A chapter changed throughout by hand | Its edit still counted | Not ready: that text needs a new approval |
| 6 | All three files overwritten | Publication-ready, 94 | Blocked, 39: each file is named |
| 7 | A fact ticked with no word on where | Publication-ready, 94 | Not ready: shown as "no source yet" |
| 8 | Missing finger on the other hand, other age | Publication-ready, 93 | Blocked, 44: both are named |
| 9 | The AI gives itself 10 out of 10 | Total rises from 94 to 98 | Total 83.5 becomes 84.2, and it decides nothing |
| 10 | No edit at all, one tick "I edited it myself" | Publication-ready, 92 | Not ready: a second reading and the facts are still open |

## The five sample books, made again and checked again

I made the five books again with this version from the same saved texts. The twelve pictures of the picture story were taken out of the earlier PDF. Nobody
has declared rights or AI use for them, because only you can do that. So all four written books say "Blocked" for that reason, and a word search book has
no such report but its own puzzle check. The last column shows a separate copy with test declarations, a test listing and test reviews.

| Book | v0.37.0 | v0.38.0 | What the check found | With test declarations |
|---|---|---|---|---|
| Numbers That Make Sense | 93 | 81 | 11 answers worked out again: right. 6 left for a person | Awaiting verification, 86 |
| The Bell on the Margaret Ann | 92 | 49 | A real contradiction in the story | Blocked, 49 |
| Tig and the Lost Sleep | 94 | 84 | No problem in text or files | Awaiting verification, 90 |
| Herbs on the Windowsill | 94 | 82 | 8 statements without a source, 2 of them doubtful | Awaiting verification, 88 |
| A Year in the Garden | no report | passed | 20 of 20 puzzles solved again, 240 words, all answers match | same |

What lies behind each line:

1. **Course book.** I worked out the 6 answers that the app could not: 12; 5 and 10; 22 and 2; 35 and 7 with the same middle spread; 27 and 7; 2 and 4. All six
   are right. In the app they stay open until a person says so.
2. **Novella.** I read the whole text for contradictions. In chapter 3 Mrs. Abernathy buys a single to the mainland and says she comes back on Sunday. On
   Thursday she sits in the meeting on the island (chapter 6), and on Saturday she is on the last ferry (chapter 12). Letting her buy a return corrects it.
   Two small ones: Dot is home at a quarter to seven although the last ferry comes back at ten to seven, and nineteen passengers go with eleven tickets.
   No check of the app can see the first one. That is why the second reading is now a step.
3. **Picture story.** I compared all 12 pictures with their words: who is there, day or night, what they do. They match. The app can't judge this by itself, and says so.
4. **Herb guide.** I looked the statements up. Confirmed: dust of potting mix (Government of Western Australia), basil and cold (Penn State Extension), dry
   leaves that crumble (Penn State; University of Florida), toxin that can't be seen or smelled (CDC), herb oil within four days (Oregon State; Clemson says two
   to three). Doubtful: the hours of light in the table are lower than Iowa State and Penn State give for herbs indoors, and advice on how often to feed differs. One is an opinion.
5. **Word search.** The puzzles were read from the printed PDF and solved without the app's own answers.

The PDF, EPUB and Word file of all four written books passed: every approved sentence was found in each (790, 1,405, 84 and 440 sentences).

## Your twelve acceptance points

1. **Audit before building:** done, in the audit file.
2. **Strict gate:** done. One engine answers every page and also decides whether the Publishing Manager may take your approval.
3. **Ten scores rest on evidence:** done. A click, a stage or an existing file earns nothing. The AI editor's rating can only lower a score.
4. **Ceilings and confidence labels:** done: checked by the app, partly checked, limited verification, unverified.
5. **Critical problems prevent approval:** done and tested through the real approval.
6. **A changed text takes back what it affects:** done. One new sentence asks for a new approval only. A chapter changed much also needs its edit and second reading again.
7. **The real files are checked:** done for PDF, EPUB and Word. EPUBCheck was not run, see below.
8. **Five samples tested:** done, results above.
9. **Automated tests pass:** 2,232 passed, 0 failed, 1 skipped. The skipped one runs the real EPUBCheck, which needs Java. 63 tests are new.
10. **Existing functions and saved books intact:** the older tests pass, apart from expectations in two test files that named the old scores and words. Books made and approved by the real v0.36.0 and v0.37.0 were opened: no row and no file changed, and all approvals still stand.
11. **Clear change report:** this file.
12. **Branch ready for review:** `claude/publication-gate`, commit c027511, which is the version that was tested. This report is in the commit after it.

## Your list of tests

| You asked for | Test |
|---|---|
| High score with an unresolved critical blocker | `test_a_high_score_with_a_critical_blocker_is_blocked` |
| High score with missing rights declaration | `test_a_high_score_without_the_rights_declaration_is_not_ready` |
| Incomplete manuscript | `test_an_incomplete_manuscript_is_in_progress` |
| Unsupported factual claims | `test_a_claim_nobody_looked_up_waits...`, `test_a_made_up_authority_is_a_blocker...` |
| Incorrect mathematical answers | `test_a_wrong_answer_in_the_key_is_found...` |
| Missing images | `test_a_missing_picture_and_a_changed_one_are_blockers` |
| Broken figure references | `test_a_reference_to_a_figure_that_is_not_there_is_a_blocker` |
| Stale editorial approval | `test_a_chapter_changed_much_after_its_edit_needs_a_new_edit` |
| Changed manuscript after final proofreading | `test_a_changed_chapter_takes_back_only_what_it_touches` |
| Changed export after validation | `test_a_file_changed_after_approval_cancels_the_approval` |
| Failed PDF validation | `test_a_pdf_that_is_not_the_approved_text_fails` |
| Missing EPUB validator | `test_without_epubcheck_the_report_says_so_and_never_that_it_passed` |
| Non-critical warnings | `test_warnings_stay_visible_and_stop_nothing` |
| Successful final approval | `test_a_finished_book_reaches_final_approval` (three kinds of book) |
| v0.36.0 and v0.37.0 books | `tests/test_old_books_gate.py`, with data written by those versions |

They use whole books and the app's own services, not stand-ins.

## Database

No migration. The new notes live in rows of the settings table that exists already. You need no backup for this update, and going back to v0.37.0 works with the
same data: the older version does not look at the new rows.

## No new package, no cost

Nothing was added to the list of packages, and no paid service is used. Copying a prompt into Claude and the answer back stays the way of working.

## What it can't do

- **EPUBCheck was not run.** It is the official test for Kindle files and needs a computer with Java, which you don't have. The app makes its own check of the EPUB and says plainly that EPUBCheck was not run. If somebody runs it for you, the app takes in the report. KDP checks the file too when you upload it.
- It can't tell whether a statement is true. It asks who looked it up, and where.
- It can't compare a book with other people's books or the web.
- It can't follow a story. The second reading does that, and it is an AI's reading unless a person does it.
- Its list of statements to look up is made by rules, so it can miss one, or list an opinion.
- Some answers can't be worked out by a program, such as questions with a table. They are listed for a person.
- Coloring books, journals, tracing books and Why books keep the checks they had. Puzzle books gained the new puzzle check.
- "Publication-ready" is no promise that KDP accepts a book or that it sells.

## Not tried

- A real iPhone. The pictures of the screens are drawn from the app's own words.
- KDP's own upload check and a printed copy.
- The second reading with an answer from a new chat of yours. The readings here are mine.

## Open points

- The mistakes found in the sample novella and the herb guide are not corrected, so that you can see them. They are samples, not books of yours.
- The yes to add this version to your app.

## Commands

```
git clone https://github.com/wahidsarkcess-oss/kdp-autopilot-ai
cd kdp-autopilot-ai
git checkout claude/publication-gate
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/streamlit run app.py
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -q tests/test_publication_gate.py tests/test_file_checks.py tests/test_old_books_gate.py tests/test_readiness_ui.py
```

You need none of these on your phone: the app runs online.

## Files changed

**New:** `docs/AUDIT_V0.38.md`, `docs/PUBLICATION_GATE.md`, `kdp_autopilot/services/gate.py`, `kdp_autopilot/services/puzzle_check.py`, `kdp_autopilot/services/second_opinion.py`, `kdp_autopilot/services/verification.py`, `kdp_autopilot/ui/readiness_panel.py`, `kdp_autopilot/verify/__init__.py`, `kdp_autopilot/verify/contents.py`, `kdp_autopilot/verify/docx_file.py`, `kdp_autopilot/verify/epub_file.py`, `kdp_autopilot/verify/exercises.py`, `kdp_autopilot/verify/facts.py`, `kdp_autopilot/verify/findings.py`, `kdp_autopilot/verify/manuscript.py`, `kdp_autopilot/verify/model.py`, `kdp_autopilot/verify/pdf_file.py`, `kdp_autopilot/verify/puzzle_file.py`, `kdp_autopilot/verify/second_read.py`, `kdp_autopilot/verify/story.py`, `tests/gate_flow.py`, `tests/samples/old/v0.36.0.tar.xz`, `tests/samples/old/v0.37.0.tar.xz`, `tests/test_file_checks.py`, `tests/test_old_books_gate.py`, `tests/test_publication_gate.py`, `tests/test_readiness_ui.py`, `docs/CHANGES_V0.38.md`.

**Changed:** `CHANGELOG.md`, `README.md`, `docs/WRITTEN_BOOKS.md`, `kdp_autopilot/__init__.py`, `kdp_autopilot/bookcraft/score.py`, `kdp_autopilot/production/pages.py`, `kdp_autopilot/production/pdf_interior.py`, `kdp_autopilot/production/validate.py`, `kdp_autopilot/services/coloring_publishing.py`, `kdp_autopilot/services/craft.py`, `kdp_autopilot/services/editorial.py`, `kdp_autopilot/services/production.py`, `kdp_autopilot/services/publishing.py`, `kdp_autopilot/services/quality.py`, `kdp_autopilot/ui/coloring_kdp_pages.py`, `kdp_autopilot/ui/create_book_page.py`, `kdp_autopilot/ui/editorial_panel.py`, `kdp_autopilot/ui/factory_pages.py`, `kdp_autopilot/ui/help_page.py`, `kdp_autopilot/ui/kdp_pages.py`, `kdp_autopilot/ui/open_items.py`, `kdp_autopilot/ui/production_pages.py`, `pyproject.toml`, `tests/test_create_book_kinds_ui.py`, `tests/test_sample_books.py`.

**Removed:** none.
