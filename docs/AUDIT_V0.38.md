# Audit of v0.37.0 before the publication gate (v0.38.0)

Made on the code of v0.37.0 (`d5f4643`), before any change. The numbers under "Proof" come from breaking finished sample
books on purpose and reading what v0.37.0 then reported.

## 1. How it is built

| Part | Where | What it does |
|---|---|---|
| Text checks | `bookcraft/checks/` | 70 small functions that read the newest text of a written book |
| Scores | `bookcraft/score.py` | Ten categories from those checks, an editor's rating and a few fixed caps |
| Stages and report | `services/editorial.py` | Eight stages, the editing round by copy and paste, the readiness report |
| Quality Control | `quality/checks.py`, `services/quality.py` | A second, older set of checks on the approved version, with the owner's review |
| Originality | `quality/originality.py`, `services/originality.py` | Compares with the owner's other books and saved texts |
| File checks | `production/validate.py`, `quality/page_check.py` | Ten checks of the PDF, cover and EPUB; leftover notes and empty boxes on printed pages |
| Approval | `services/publishing.py` | Password, a record of every id and file hash, cancelled when any of them changes |
| Storage | `db/models.py` (schema v19) | Revisions and versions that never change; v0.37's own data in `user_settings` rows |

The approval itself is sound: it is tied to exact files and is cancelled when they change. The weak part is what comes before
it: the report that tells the owner the book is ready.

## 2. What is really checked, and what is only said

**Worked out by the app:** sums written as `a + b = c`, a number for every question and answer, repeated sentences and
paragraphs, spelling and simple grammar, reading level, chapter endings, planned points, eyes, hair and age of characters,
page size, margins, page numbers, fonts, image sharpness, EPUB structure.

**Only somebody's word:**

| Shown as | What it rests on |
|---|---|
| Editor's rating | An AI's number. In practice the same assistant that wrote the text |
| "Every chapter had its edit" | That an answer was pasted, or one tick |
| "The facts it rests on are checked" | A tick. A note on where it was looked up is optional and not used |
| "The editor's questions are answered" | A tick |
| "Weak parts are written again" | Also closed by *It is good as it is*, with no reason |
| Rights and AI use | The owner's declaration (rightly so) |

## 3. Where a book scores high with problems open

| # | What was done to a finished sample | v0.37.0 said |
|---|---|---|
| 1 | Rights and AI use never declared | "Ready for the shop" 97 |
| 2 | Wrong median in the answer key of the course book | **Publication-ready**, 94, accuracy 95 |
| 3 | Wrong mode in the answer key | **Publication-ready**, 94, accuracy 95 |
| 4 | Three invented facts in the herb guide | **Publication-ready**, 94, accuracy 95 |
| 5 | A chapter changed by hand after its edit | Its edit still counts as done |
| 6 | PDF, EPUB and Word file overwritten with rubbish | **Publication-ready**, 94, all file checks "pass" |
| 7 | A fact ticked with no word on where it was looked up | **Publication-ready**, 94 |
| 8 | Novella: missing finger on the other hand, other ages | **Publication-ready**, 93 |
| 9 | The assistant gives itself 10 out of 10 | Total rises from 94 to 98 |
| 10 | No edit at all, one tick "I edited it myself" | **Publication-ready**, 92, editing 99 |

(In case 6 the older approval step would still have refused the files. The report said "Publication-ready" all the same.)

Causes: a check that finds nothing scores 100; the caps on accuracy and originality are 95; "all chapters written" and
"edited" earn points; the answer check only compares question numbers; the file checks are remembered, not repeated.

## 4. Who writes, edits and approves

The same assistant writes the chapters, edits them and rates them, and its rating could lift a score by 15 points and remove the
cap of 85. Nothing looked at the finished text afterwards without knowing about those edits. The only independent parts were the app's
own checks and the owner's reading.

## 5. Other gaps

- Nothing compares the words in the PDF, EPUB or Word file with the approved text. The Word file is never checked at all.
- In a picture book the report calls the picture pages "intentionally blank".
- EPUBCheck's result (when the owner uploads one) is shown once and forgotten.
- Problems are listed anew each time. There is no history, so nobody can see what was fixed and whether that was verified.
- After a change, the whole approval lapses without saying which chapter must be read again.
- Puzzle books have no report. Their answer pages are drawn from the same data as the puzzles and never read back.
- Two gates speak side by side: the readiness report and Quality Control. "Publication-ready" in the first ignores the second.

## 6. Plan

1. One engine (`services/gate.py`) that keeps quality score, verification, editorial approval, shop rules and final readiness apart.
2. Independent checks in `verify/`: exercises worked out again, statements to look up, story facts, outline, whether edits went in, and
   the real PDF, EPUB and Word files against the approved text.
3. Scores with evidence, a confidence label, limits and what is still open. No points for ticks, stages or an AI's praise.
4. A list of issues with a history. Technical problems close only when a new check no longer finds them.
5. Everything tied to one version of the text and one set of files. A change opens again only what it touches.
6. No database change, no new package, no extra copying needed. Books approved earlier stay approved.

Changed while building: point 6 promised no extra copying. A second reading of the sample novella then found a woman who leaves the
island until Sunday and sits in a meeting there on Thursday, which no check of the app can see. So the second reading (one copy and
paste for most books) became a step that a new book needs, or a word on who read the finished text instead.
