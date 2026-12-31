"""Independent checks of a finished book (v0.38).

``bookcraft.checks`` looks at how a text is written. The modules here look at whether what it says holds, and whether
the files a buyer gets are the book the owner approved:

* ``model``: what a problem is, the statuses, and how sure a score can be;
* ``exercises``: works out the exercises of a course book again and compares the answer key;
* ``facts``: the statements a reader could look up, and which of them somebody did look up;
* ``story``: people, ages, families, marks and years that change;
* ``manuscript``: the text against the approved outline, the edits that were agreed, and what came in with them;
* ``second_read``: an optional cold reading by copy and paste, without the scores or edits of the first;
* ``contents``, ``pdf_file``, ``epub_file``, ``docx_file``: the real files against the approved text;
* ``puzzle_file``: a puzzle book's printed pages, solved again from the PDF.

Nothing here writes to the database or calls an AI. ``services.gate`` puts the answers together.
"""
