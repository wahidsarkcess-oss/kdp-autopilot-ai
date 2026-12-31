# The publication gate (v0.38)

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
| The gate | `services/gate.py` | Numbers the problems, follows them from check to check, decides the status, writes the report |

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
| A looked-up statement, a worked-out answer | the statement, the question with its answer | its own words change |
| A file check, an EPUBCheck report | the file's SHA-256 | the file changes |
| The approval to publish | text, files, listing, declarations and the check behind it | one of them changes |

## Where it is kept

Rows of `user_settings` named `gate-...:<project>`. There is no database change, and an older version of the app ignores them.

## Books from before

A book without a kind (before v0.37) gets problems with `old_books=False` as advice. An approval that was given by an older
version stays valid as long as its text, files and listing stay the same.

## What it can't do

* It can't tell whether a statement is true. It can only ask who looked it up, and where.
* It can't follow a story or an argument. The second reading is there for that.
* It can't see whether a picture shows what the words say, or whether a page looks good.
* It can't compare a book with other people's books.
* It doesn't run EPUBCheck, which needs Java on a computer. It takes in a report of EPUBCheck when there is one.
* Word may break pages differently from the PDF. KDP's own review can still find more.
* Nothing here says that a book will sell.

## Add a check

Return `Problem(...)` from a function in `verify/` and call it in `verification.collect`. Give it a `mark` when its title can
change from one check to the next, and `old_books=False` when it would be unfair to a book from before v0.37. Test it with a
book that has the fault and one that hasn't, in `tests/test_publication_gate.py` or `tests/test_file_checks.py`.
