"""The book craft engine (v0.37): one place that knows how each kind of book is planned, written, edited, checked,
laid out and scored.

* ``kinds``     what each kind of book is: its plan, its writing and editing rules, its checks, its page design.
* ``plan``      the parts of a plan that go beyond the table of contents (characters, terms, positioning...).
* ``prompts``   the prompts, built from the kind, the plan and what earlier chapters already said.
* ``notes``     the short notes Claude adds after a chapter, so later chapters stay consistent.
* ``edits``     reading and applying an editor's answer (passages to replace, sections to rewrite).
* ``tidy``      small corrections the app can make safely without an AI.
* ``checks``    the checks, one module for each family of books, found through a registry.
* ``score``     ten scores, what stops the book, and whether it is ready.

Nothing in this package reads the database: the services (``services.craft``, ``services.editorial``) do.
A new kind of book is a new entry in ``kinds.KINDS``; a new check is a function with the ``@check`` decorator.
"""
