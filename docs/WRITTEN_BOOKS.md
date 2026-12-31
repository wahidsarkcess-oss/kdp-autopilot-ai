# Written books: how the parts fit together (v0.37)

| Part | Where | What it does |
|---|---|---|
| Kinds | `bookcraft/kinds.py` | One entry for each kind: lengths, planning rules, writing rules, editing questions, design, weights |
| Plan | `bookcraft/plan.py` | The craft record (promise, people, terms, facts, threads) and the checks of an outline |
| Prompts | `bookcraft/prompts.py`, `services/quick_book.py` | Plan, chapters, the rest of a cut-off chapter, one part again |
| Notes | `bookcraft/notes.py` | What each chapter said, so later chapters keep to it |
| Edits | `bookcraft/edits.py`, `services/editorial.py` | Reads an editor's answer, checks each change can be placed, applies the ticked ones |
| Checks | `bookcraft/checks/*.py` | Small functions, each for the kinds it names |
| Score | `bookcraft/score.py` | Ten categories, caps, status, what to do first |
| Pages | `production/layouts.py`, `pages.py`, `rich.py`, `figures.py`, `svg_art.py`, `docx_rich.py` | Designs, blocks, figures, drawings; PDF, Word and Kindle |
| Storage | `services/craft.py`, `services/book_pictures.py` | Rows in `user_settings` (`craft:<project>` and others) and files in `pictures/`; no database change |

## Rules the score keeps

* A failed critical check caps its category at 35 and the total at 49, 5 less for each one more.
* A failed major check caps its category at 70. Content stays at 70 or lower until every chapter had its edit.
* An editor's rating counts only with words that are really in the book, and lifts a category by 15 at most;
  a rating below what the app measured becomes the score. Without a rating, the four categories that need a reader stay at 85 or lower.
* Accuracy and originality stop at 95, because the app can't check the world outside the book.
* *Publication-ready* needs 80 in total, 65 in each category and all eight stages, the last of which needs the
  files to pass and the rights and AI use to be declared.
* Books without a kind (made before v0.37) get the report as advice only.

## Add a check

```python
@check("towels", "Speaks of towels", kinds.CONTENT, MINOR, kinds=("guide",))
def towels(book: BookText) -> Outcome | None:   # None: nothing to judge
    ...
```

Put it in a module of `bookcraft/checks/` and import that module in `checks/__init__.py`. It then runs, counts and
shows by itself. Add a bad and a good text to `tests/test_bookcraft_checks.py`.

## Add a kind

Add a `WrittenKind` to `_kinds()` in `bookcraft/kinds.py`. `base` must be one of the six stored book types, so older
versions still open the book. Name a design from `production/layouts.py`.

## What it can't do

It can't search the web or other books for likeness, can't tell whether a statement is true, and can't judge a story as
a reader does. Drawings by Claude are flat shapes, not painted art.
