# Audit of v0.38.0 before evidence and author approval (v0.39.0)

Made on the code of v0.38.0 (`bc8e9de`), before any change.

## 1. What is there already, and stays

| Part | Where | What it does |
|---|---|---|
| The gate | `services/gate.py` | One answer to "Is it ready?" for every page and for the Publishing Manager |
| Evidence | `services/verification.py`, `verify/` | Answers worked out again, statements to look up, people and dates, files opened |
| Ten scores | `bookcraft/score.py` | Ceilings that depend on what was checked |
| Second reading | `services/second_opinion.py` | A cold reading by copy and paste that lists problems only |
| Quality Control | `services/quality.py`, `services/claims.py`, `services/evidence.py` | An older set of checks with its own verdicts on statements and its own library of sources |
| Opening an address | `services/source_check.py` | Off until you switch it on. Only https, only public addresses, never Amazon, five redirects, limited size |
| Approval | `services/publishing.py` | Password, and a record of every id and file hash |

Nothing of this is replaced. The new parts are built on it.

## 2. What is missing, and where

| # | Found in v0.38.0 | What follows from it |
|---|---|---|
| 1 | Facts are kept in **two places**: the verdicts of Quality Control (tables) and the rows of the v0.38 check (settings) | You may have to confirm the same sentence twice, and the two can disagree |
| 2 | One box "Where did you look?" serves **all ticked statements at once** | Nobody can say later which source belongs to which sentence |
| 3 | A fact is either "looked up" or not. There is no step between "Claude named a source" and "right" | A source that nobody opened can turn into a confirmed fact with one tap |
| 4 | No page is ever read. `source_check` only asks whether an address answers | A page that says the opposite counts as much as one that agrees |
| 5 | No difference between a statement about a poison and one about a plant's color | High-risk advice gets the same single tick |
| 6 | A wrong statement is corrected in the chapter by hand. Old words, source and reason are not kept together | No trail from the mistake to its correction |
| 7 | The story checks compare ages, hands, family and years. They **don't follow days or places** | The contradiction of the sample novella (Mrs. Abernathy) was found by a reading, never by the app |
| 8 | An issue is open, fixed or explained. "I corrected it" and "a new check found it gone" look the same | A finding of a reader could close without anybody reading again |
| 9 | 15 letters are enough to keep even a serious problem | No confirmation, no proof, no version, no person on record |
| 10 | "Publication-ready" can appear before you have approved anything | Readiness of the book and your approval are mixed |
| 11 | A downloaded report carries no mark of the text and files it was made for | An old report can pass for a new one |
| 12 | A file check proves that the words are in the PDF, not that a page shows them | A blank picture on a page can pass |
| 13 | Figures and tables of a course book aren't compared with the text | A dot plot can show other numbers than the list beside it |

## 3. Plan

1. **One record for each statement.** Two new tables: `claim_records` (the statement, its number, chapter, kind and risk) and
   `claim_events` (every step, in order, never changed or deleted). The state is worked out from the events. Older
   verdicts and v0.38's rows are read as older events of the same record, and nothing of them is copied or removed.
2. **Steps that can't be skipped:** not checked, source suggested, source accessed, evidence insufficient, supported by source,
   contradicted by source, human verified, corrected, recheck required. Only a person can reach "human verified".
3. **Read the page, not only its address:** title, organization, date, the passages that speak of the statement, and whether a
   quotation is really there. Claude compares by copy and paste. Its answer must quote words that are on the page.
4. **Risk** for health, medicine, food, children, law, money and the like: a person, a strong source and a few words.
5. **Correction in place**, with the old words, the new words, the source, the person, the day and the result.
6. **A day tracker for stories,** and a reading prompt that asks for days, places, promises and things that are meant on purpose.
7. **Seven states for an issue** and real conditions for an exception.
8. **Six separate questions,** ending in "technically ready", "awaiting author approval", "author approved" and "publication-ready".
9. **A report with a code** for exactly one text, one set of files and one set of records.

## 4. Risks that were weighed

* **Data.** The change only adds two tables. An older version of the app refuses a database with a newer number, so going back needs
  the backup that the app makes before the change.
* **Older approvals** must stand. Their stamp is compared by text and files only.
* **Web pages are foreign text.** They are shown as plain words, never followed, and never given to Claude without a note that
  they are quotations.
* **No new package and no cost.** Everything needed is there: reading HTML (Python's own), PDF (pypdf), drawing pages (pypdfium2).
