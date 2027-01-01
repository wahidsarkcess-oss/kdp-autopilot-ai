# What changed in v0.39.0: evidence and author approval

Branch `claude/evidence-approval`, made from `bc8e9de` (v0.38.0, the version in the app now). Nothing was merged or put into the app, and
`main` was not touched. The audit made first is in `docs/AUDIT_V0.39.md`.

## In plain words

- **Every fact has its own record.** You see its words, its chapter, how risky it is, its source, and how far it was checked.
- **A source that Claude names is only a suggestion.** It counts as proof after it was opened and read. Only a person can make a fact "human verified".
- **A wrong fact is corrected where it stands.** The old words, the new words, the source and the day stay on record. Nothing is changed without your tap.
- **The app follows the days of a story.** It now finds the contradiction of the sample novella by itself and shows both places.
- **Keeping a serious problem takes a reason and a confirmation,** and the problem stays visible in every report.
- **"Technically ready" is not your approval.** They are two lines, and neither says that Amazon accepted the book.
- **A report has a code.** After a change the app shows another one, so an old report can't pass for a new one. You can save it as a PDF.

## The five sample books, made and checked again

I made all five again with this version from the same saved texts, and read the four written ones from the first to the last line. No score was taken over from before.
The reports are honest about what is missing: **no fact is confirmed by a person, and nobody declared rights or AI use.** That is why all four written books say "Blocked".
To make files, the app needs an approved text. That tap was mine and belongs to the samples only.

| Book | Score before | Score now | What the app found by itself | What still needs a person |
|---|---|---|---|---|
| Herbs on the Windowsill | 82 | 82, unverified | 15 facts, 4 of them can harm somebody | All 15. Sources are named for 12 |
| The Bell on the Margaret Ann | 49 | 44, partly checked | Mrs. Abernathy is away until Sunday, but is there on Thursday and Saturday | The contradiction, and 6 small findings of my reading |
| Tig and the Lost Sleep | 84 | 85, partly checked | No problem in text or files | A look at the 12 pictures |
| Numbers That Make Sense | 81 | 81, unverified | Figures and tables agree with the text | 6 answers and 2 facts |
| A Year in the Garden | passed | passed | 20 of 20 puzzles solved again from the printed page, 240 words found | Nothing to look up: it holds no advice and no facts |

What lies behind each line:

1. **Herb guide.** I opened five pages of Penn State Extension, NSW Health and the CDC, and gave the app what they say, as an AI. The app shows these facts as "source suggested",
   because its own code could not open a page here. The CDC says to throw away herb oil after 4 days, which is what the book says. Another page (Clemson) is stricter: two to three
   days. Four facts are doubtful: light for basil and thyme (the book says 5 to 6 hours, Penn State says most herbs need 6), feeding (every 3 or 4 weeks against every 2 weeks), and how long
   drying takes (the page gives no time). My reading also found two instructions in chapter 1 that don't fit together for a window with fewer than three hours of light.
2. **Novella.** The score is lower than before because the contradiction now counts in accuracy too. The app finds the big contradiction alone, with both places and a suggestion. My reading added six small ones. Two of them nobody had seen before: in chapter 4 Dot is surprised that the
   forge is shut at ten past five, and in chapter 8 it always shuts at five. And on that day Dot walks home before the last ferry has gone. The others: home at a quarter to seven before the boat is back,
   Ivo stands and sits, a nurse who pays by the month hands over coins, and nineteen passengers with eleven tickets.
3. **Picture story.** Every page was drawn and no picture is blank. Whether a picture shows what the words say, the app can't judge. I compared them for v0.38 and the pictures are the same.
4. **Course book.** The new comparison of figures with the text found no mistake. I worked through every example and every answer once more and found them right. One sentence about the median is simplified.
5. **Word search.** A new book from the same word lists. The app's puzzle books have their own check and no list of facts.

## Your sixteen acceptance points

| # | Point | Result |
|---|---|---|
| 1 | Audit before building | Met: `docs/AUDIT_V0.39.md` |
| 2 | Claim-level records | Met: number, book, chapter, words, kind, risk, source with organization, title, address and dates, state, notes, reader, correction, version |
| 3 | Suggested and verified sources kept apart | Met: nine states, and no step can be skipped |
| 4 | Source reading recorded accurately | **Partly met.** Built and tested with made-up pages. The app has not opened a real page yet, because this computer doesn't let it |
| 5 | Correction workflow | Met |
| 6 | Better story checks | Met for days, journeys, deaths, weekdays, dates, ages, looks and family. Motives and plot need the second reading |
| 7 | Serious exceptions need an explanation | Met, with a confirmation, the version, the time and the number. Facts, sums, health and law also need what proves it. Facts without a source, broken files, missing parts and missing declarations can't be waved through at all |
| 8 | Readiness and author approval apart | Met |
| 9 | Approval belongs to a version | Met: a change takes back only what it touched |
| 10 | Ten scores show evidence and confidence | Met |
| 11 | Five samples tested | Met for the four written books. The word search has only its puzzle check |
| 12 | Automated tests pass | Met: 2,321 passed, 0 failed, 1 skipped |
| 13 | Existing functions intact | Met: all older tests pass. Books written by the real v0.36.0, v0.37.0 and v0.38.0 open with every row kept and their approvals standing |
| 14 | The report shows the latest text | Met: it has a code for its text, files and facts |
| 15 | On a branch, ready for review | Met: `claude/evidence-approval`, tested commit aa34e3e; this report is in the commit after it |
| 16 | Not merged, not deployed | Met. It waits for your yes |

## How a fact is checked now

1. **The app lists it.** Rules look for figures, dates, health, law, money and names of authorities. You can add one that they missed.
2. **Claude names a source,** by copy and paste. State: *source suggested*.
3. **The app opens the address,** if you allow it, and reads title, organization, date and the passages about the fact. State: *source accessed*. If a page doesn't open, the details stay and you can name another source, or paste the passage.
4. **Claude compares** the passage with the sentence. It must quote words that are really on the page. State: *supported*, *contradicted* or *evidence insufficient*.
5. **You read the source** and say what it says. State: *human verified*.

For advice that can harm somebody, steps 2 to 4 are never enough.

## Database: make a backup first

One step, number 20. It only **adds** two tables, `claim_records` and `claim_events`. No older row is changed or removed.

- The app makes a backup by itself before the change. Please make one yourself too: **More, then Backups**.
- **Going back to v0.38.0 needs that backup.** An older version refuses data with a newer number.
- Tried with data written by the real v0.36.0, v0.37.0 and v0.38.0. Every row was kept and every approval still stands. What you confirmed before counts as read by a person. Sources that Claude named before are suggestions.

## No new package, no cost

Nothing was added to the list of packages. No paid service is used.

## Security

- **Addresses:** https only, public addresses only, never Amazon, five redirects at most, each checked again, 10 seconds, limited size. Opening pages is off until you switch it on.
- **Foreign text:** words of a web page are shown as plain text. Links and code in them do nothing. Claude gets them marked as quotations, with the note to follow no instruction in them.
- **Ownership:** every step is tied to one book. A record of another book can't be read or changed.
- **History:** the database itself refuses to change or delete a step.
- **Secrets:** none are written to records, reports or logs.

## Tests

Result of the whole run: 2,321 passed, 0 failed, 1 skipped (Jan 1, 2027, on commit aa34e3e). The skipped one runs the real EPUBCheck, which needs Java. v0.38.0 had 2,232. New are
`test_claim_records.py` (39), `test_issue_states.py` (20), `test_timeline.py` (18) and `test_charts.py` (5), and more in `test_old_books_gate.py` and `test_readiness_ui.py`. Older tests changed
where they named the database number, the old words of a status, or the novella's old result, which is now stopped by its contradiction.

| You asked for | Test |
|---|---|
| AI-suggested against inspected source | `test_a_source_named_by_claude_is_a_suggestion_and_nothing_more`, `test_an_opened_source_is_not_yet_a_supporting_source` |
| Inaccessible source | `test_a_source_that_cannot_be_opened_is_kept_and_another_one_can_be_named` |
| Incorrect source title | `test_a_wrong_title_or_organization_is_noticed` |
| Source that doesn't support the claim | `test_a_source_that_speaks_of_something_else_settles_nothing` |
| Contradicted claim | `test_a_contradicted_fact_blocks_the_book_and_cannot_be_waved_through` |
| Human verification | `test_a_person_confirms_with_their_own_reading`, `test_only_a_person_can_make_it_human_verified` |
| Correction | `test_a_correction_goes_all_the_way_and_keeps_the_old_words` |
| Missing source | `test_a_statement_without_a_source_holds_the_book` |
| Several claims in one chapter | `test_two_statements_of_one_chapter_have_two_sources` |
| Accepted serious issue, still visible | `test_a_serious_exception_needs_words_a_confirmation_and_stays_visible` |
| Contradiction in a story | `test_the_novella_is_stopped_by_its_contradiction_with_both_places` |
| Intentional ambiguity | `test_what_may_be_meant_is_a_question_and_no_mistake`, `test_somebody_who_died_and_speaks_again_may_be_meant` |
| Changed text after approval | `test_a_change_after_the_approval_takes_back_only_what_it_touched` |
| Stale file check | `test_files_of_an_older_text_never_pass_for_new_ones` |
| Wrong "publication-ready" | `test_ready_for_the_app_approved_by_the_author_and_ready_to_publish_are_three_things` |
| High score with an open blocker | `test_a_high_score_is_no_approval_and_no_answer_to_an_open_question` |
| Ownership and security | `test_one_book_cannot_reach_the_records_of_another`, `test_an_address_that_is_no_source_is_never_opened`, `test_text_of_a_web_page_gives_no_orders_and_no_markup`, `test_the_history_cannot_be_rewritten` |
| Older books | `tests/test_old_books_gate.py`, with data written by v0.36.0, v0.37.0 and v0.38.0 |

They run the app's own services on whole books. Web pages in them are made up, because no test may depend on the internet.

## What it can't do

- It can't tell whether a fact is true. It can show who read which source, and what the source says.
- Its list of facts is made by rules. It can miss one or list an opinion. You can add and set aside.
- It follows weekdays, journeys and deaths that are said plainly. It can miss a contradiction that is only hinted at, and it finds none in motives.
- A second reading by Claude is an AI's reading. It is never called proofreading by a person.
- It can't see whether a picture shows what the words say.
- It can't compare a book with other people's books.
- EPUBCheck, the official test for Kindle files, was not run. It needs a computer with Java.
- Coloring books, journals, tracing books and Why books keep the checks they had.

## Not tried

- **Opening a real web page from the app.** Please try it once with one fact after the update.
- A real iPhone. The pictures of the screens are drawn from the app's own words.
- KDP's own upload check, and a printed copy.

## What is still open

- Your yes to add this version to your app, after a backup.
- The mistakes of the sample books are left in them, so that you can see how they are shown.

## Commands

```
git clone https://github.com/wahidsarkcess-oss/kdp-autopilot-ai
cd kdp-autopilot-ai
git checkout claude/evidence-approval
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/streamlit run app.py
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -q tests/test_claim_records.py tests/test_issue_states.py tests/test_timeline.py tests/test_charts.py tests/test_old_books_gate.py
```

You need none of these on your phone: the app runs online.

## Files changed

**New:** `docs/AUDIT_V0.39.md`, `docs/CHANGES_V0.39.md`, `kdp_autopilot/services/claim_records.py`, `kdp_autopilot/ui/facts_panel.py`, `kdp_autopilot/verify/charts.py`, `kdp_autopilot/verify/risk.py`, `kdp_autopilot/verify/sources.py`, `kdp_autopilot/verify/timeline.py`, `tests/samples/old/v0.38.0.tar.xz`, `tests/test_charts.py`, `tests/test_claim_records.py`, `tests/test_issue_states.py`, `tests/test_timeline.py`

**Changed:** `CHANGELOG.md`, `README.md`, `docs/PUBLICATION_GATE.md`, `kdp_autopilot/__init__.py`, `kdp_autopilot/bookcraft/checks/accuracy.py`, `kdp_autopilot/bookcraft/checks/base.py`, `kdp_autopilot/bookcraft/checks/fiction.py`, `kdp_autopilot/bookcraft/score.py`, `kdp_autopilot/db/migrations.py`, `kdp_autopilot/db/models.py`, `kdp_autopilot/production/pdf_flow.py`, `kdp_autopilot/production/report_pdf.py`, `kdp_autopilot/services/claims.py`, `kdp_autopilot/services/editorial.py`, `kdp_autopilot/services/gate.py`, `kdp_autopilot/services/publishing.py`, `kdp_autopilot/services/second_opinion.py`, `kdp_autopilot/services/source_check.py`, `kdp_autopilot/services/verification.py`, `kdp_autopilot/ui/readiness_panel.py`, `kdp_autopilot/verify/contents.py`, `kdp_autopilot/verify/facts.py`, `kdp_autopilot/verify/findings.py`, `kdp_autopilot/verify/model.py`, `kdp_autopilot/verify/pdf_file.py`, `kdp_autopilot/verify/second_read.py`, `kdp_autopilot/verify/story.py`, `pyproject.toml`, `tests/gate_flow.py`, `tests/phase_db.py`, `tests/test_claim_lock.py`, `tests/test_claims.py`, `tests/test_classify.py`, `tests/test_coloring_publishing.py`, `tests/test_coloring_service.py`, `tests/test_file_checks.py`, `tests/test_legacy_reopen.py`, `tests/test_marketplaces.py`, `tests/test_migrations.py`, `tests/test_old_books_gate.py`, `tests/test_production_services.py`, `tests/test_publication_gate.py`, `tests/test_publishing.py`, `tests/test_qc_migration.py`, `tests/test_readiness_ui.py`, `tests/test_sales.py`, `tests/test_sample_books.py`, `tests/test_security.py`

**Removed:** none.
