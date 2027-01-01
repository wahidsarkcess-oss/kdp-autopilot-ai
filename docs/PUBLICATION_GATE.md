# The publication gate (v0.38, evidence and approval v0.39)

`services/gate.py` answers one question for a written book: may it be put forward for approval, and if not, why not?
Every page asks it (`ui/readiness_panel.py`), and so do Quality Control (`quality.readiness`) and the Publishing Manager
(`publishing.current_items`, `approve`). No page decides anything by itself.

| Part | Where | What it does |
|---|---|---|
| Words | `verify/model.py` | Severities, statuses, confidence labels, the list of requirements, `Problem`, `Basis` |
| Checks on the text | `verify/exercises.py`, `facts.py`, `story.py`, `manuscript.py` | Answers worked out again, statements to look up, people and dates, outline, edits, leftovers |
| Second reading | `verify/second_read.py`, `services/second_opinion.py` | The prompt for a new chat, and its answer read as problems only |
| Checks on the files | `verify/contents.py`, `pdf_file.py`, `epub_file.py`, `docx_file.py`, `puzzle_file.py` | The finished file opened and compared with the approved text |
| Evidence | `services/verification.py` | Runs all of these and keeps what the owner said |
| Scores | `bookcraft/score.py` | Ten categories under ceilings that depend on the evidence |
| Facts | `services/claim_records.py`, `verify/risk.py`, `verify/sources.py` | One record for each statement, its steps, and the reading of a web page |
| Stories and figures | `verify/timeline.py`, `verify/charts.py` | Days, journeys and deaths followed; figures and tables compared with the text |
| The gate | `services/gate.py` | Numbers the problems, follows them from check to check, decides the status, writes the report |

## Six questions, never one for another

| Question | Passed means |
|---|---|
| Content quality | No serious problem in the text, and the finished text was read again |
| Facts and evidence | Every statement and every answer is settled |
| Book files | The files were opened and hold the approved text |
| Shop rules and rights | Rights and AI use declared by the owner, a listing that follows the rules |
| Your approval | The owner approved this text, these files and this listing |
| Ready to publish | All of them |

The card ends in one status: not assessed, in progress, needs attention, awaiting verification, blocked, **technically ready** (the app finds
nothing open), **awaiting author approval**, **author approved** (and something is open again), or **publication-ready**. None of them speaks for KDP.

## How sure a fact is

| State | Who did what |
|---|---|
| Not checked | Nobody did anything |
| Source suggested | Somebody named a source. Nobody opened it |
| Source accessed | The page was opened, or its words were pasted. Nobody compared them |
| Evidence insufficient | Compared, and the source doesn't settle it |
| Supported by source | Claude compared and quoted words that are on the page |
| Contradicted by source | The source says something else. This stops the book |
| Human verified | A person read the source and said so |
| Corrected | The sentence was changed after a finding |
| Recheck required | The sentence changed, or a newer source disagrees |

A statement about health, medicine, food safety, children, law, money or danger is settled only by a person, with a strong source and a few words.
The state is worked out from `claim_events`, which the database lets nobody change or delete. It is never stored.

## States of an issue

Open, in progress, corrected, awaiting verification, verified resolved, accepted exception, reopened. A finding of the app is resolved when the same check
no longer finds it. A finding of a reader is resolved when somebody reads the changed place again.

An exception for a serious problem needs a reason, a confirmation and, for facts and sums, what proves it. It records the time, the text version
and the number, ends when the words around it change, and is shown in every report. Broken files, missing parts, contradicted facts and declarations have none.

## Severities

* **Must fix** (BLOCKER) and **still to do** (STEP) stop the book. **Look at** (WARNING) and **good to know** (NOTE) don't.
* A problem closes only when the same check runs again and no longer finds it. "I looked at it" closes nothing.
* The owner may keep a problem with an explanation of 15 letters or more only where a check can be wrong (`Problem.keeps`).
  The explanation holds as long as the words around it stay the same.

## What belongs to which text

| Kept | Belongs to | Lapses when |
|---|---|---|
| Your approval of the text | the hash of all chapters | any word changes |
| An editing round | a chapter | more than 150 words and 12% of it, or more than 40 words and 30% of it, changed by hand |
| A second reading | a chapter | more than 40 words and 5% of it changed |
| A pasted answer (second reading, look-up, comparison) | the chapters or statements named on its first line, as the prompt listed them | a chapter changed as above, or a statement was set aside or corrected, after the prompt was copied |
| A looked-up statement, a worked-out answer | the statement, the question with its answer | its own words change |
| A file check, an EPUBCheck report | the file's SHA-256 | the file changes |
| The approval to publish | text, files, listing, declarations and the check behind it | one of them changes |

## Where it is kept

Rows of `user_settings` named `gate-...:<project>`, and since v0.39 the tables `claim_records` and `claim_events` (schema 20). Older verdicts
(`claim_reviews`, `evidence_sources`, and the v0.38 rows `gate-facts:`) are read as older events of the same record and never rewritten.
An older version of the app can't open data with schema 20.

## Books from before

A book without a kind (before v0.37) gets problems with `old_books=False` as advice. An approval that was given by an older
version stays valid as long as its text, files and listing stay the same.

## What it can't do

* It can't tell whether a statement is true. It shows who read which source, and what the source says.
* It follows days, journeys and deaths that a story says plainly. Motives and plot need the second reading.
* It can't see whether a picture shows what the words say, or whether a page looks good.
* It can't compare a book with other people's books.
* It doesn't run EPUBCheck, which needs Java on a computer. It takes in a report of EPUBCheck when there is one.
* Word may break pages differently from the PDF. KDP's own review can still find more.
* Nothing here says that a book will sell.

## Add a check

Return `Problem(...)` from a function in `verify/` and call it in `verification.collect`. Give it a `mark` when its title can
change from one check to the next, and `old_books=False` when it would be unfair to a book from before v0.37. Test it with a
book that has the fault and one that hasn't, in `tests/test_publication_gate.py` or `tests/test_file_checks.py`.
