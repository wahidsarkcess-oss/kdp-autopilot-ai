"""Keeps the boxes of a book's own forms while the owner types, and puts them back (v0.34).

The same behavior and words as the listing form (``ui/listing_draft.py``, v0.33), for the forms that hold back cover
text and for the owner's own journal questions. These were Streamlit forms, which send nothing before their button
is pressed, or loose boxes, which Streamlit forgets when another page opens. Now each box is sent when the owner
leaves it, and the changed boxes are kept as one draft per form (``services/kept_forms.py``).

* A tab that was signed out writes nothing. It holds the text in this browser session's memory only, and
  ``keep_held`` stores it after the owner signs in again in that tab.
* The kept text is only put back into the form. The book, its files and its approval change when the owner presses
  the form's button, and not before.
"""

from __future__ import annotations

import hashlib
import json

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.logging_setup import get_logger
from kdp_autopilot.services import drafts
from kdp_autopilot.services import kept_forms as kf
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.drafts import _signed_in
from kdp_autopilot.ui.listing_draft import NOT_KEPT, _when

log = get_logger("ui.kept_form")

HELD_KEY = "book_form_held"


def _slot_key(scope: str) -> str:
    return f"kept_form:{scope}"


def _round_key(scope: str) -> str:
    """Counts up when the boxes must be drawn anew from the saved book."""
    return f"kept_form_round:{scope}"


class Form:
    """One form in this browser session. ``form["title"]`` is what a box starts with."""

    def __init__(self, ctx: AppContext, scope: str, slot: dict, save_label: str):
        self.ctx, self.scope, self.slot, self.save_label = ctx, scope, slot, save_label

    def __getitem__(self, name: str):
        return self.slot["fill"][name]

    @property
    def put_back(self) -> bool:
        """Unsaved text was put back. Stays the same while the form is on the screen, so a panel can open on it."""
        return self.slot["restored"] is not None

    def key(self, name: str) -> str:
        return f"{self.slot['prefix']}_{name}_{self.slot['seed']}"

    def box(self, name: str) -> dict:
        """The arguments that tie a widget to this form."""
        self.slot["keys"][name] = key = self.key(name)
        return {"key": key, "on_change": _changed, "args": (self.ctx, self.scope)}

    def pick(self, name: str, options: list) -> dict:
        """``box`` for a choice from ``options``, with where it starts."""
        return {"index": options.index(self[name]) if self[name] in options else 0, **self.box(name)}

    def notice(self) -> None:
        """Above the boxes: says when unsaved text was put back."""
        if not self.put_back:
            return
        with st.container(border=True, key=f"{self.slot['prefix']}_put_back"):
            st.markdown(":material/restore: **Not saved yet: the text you typed is back**")
            st.caption(f"Typed on {_when(self.slot['restored'])}. Your book is as you left it until you press "
                       f"*{self.save_label}*.")
            if self.slot["stale"]:
                st.warning("This part of the book was changed after you typed this text. Read it before you save it.")
            self._throw_button("throw_top")

    def status(self) -> None:
        """Under the button, where a new line can't move the button away from the finger."""
        _keep(self.ctx, self.scope, self.slot)  # also text a reconnected browser brought with it
        if problem := self.slot["error"]:
            st.warning(problem)
        if self.slot["kept_at"] is None:
            st.caption(f"What you type is kept as you go, but your book changes only when you press "
                       f"*{self.save_label}*. Tap outside a box before you leave this page or switch to another app, "
                       "so its last words are kept too.")
            return
        st.caption(f":material/edit_note: **Not saved yet.** What you typed is kept (last at "
                   f"{self.slot['kept_at']:%H:%M} UTC) and comes back if you are signed out or leave this page. "
                   "Tap outside a box to keep its last words.")
        if not self.put_back:
            self._throw_button("throw")

    def _throw_button(self, name: str) -> None:
        st.button("Throw away the unsaved text", key=f"{self.slot['prefix']}_{name}", icon=":material/delete:",
                  on_click=_discard, args=(self.ctx, self.scope))

    def saved(self, session) -> None:
        """Call in the transaction that saves the form: its unsaved text is no longer needed. If that transaction
        fails, the draft is still there and fills the form again."""
        drafts.clear_draft(session, self.scope)
        _redraw(self.scope)


def open_form(ctx: AppContext, scope: str, *, prefix: str, saved: kf.Values, save_label: str,
              choices: dict[str, list] | None = None, limits: dict[str, tuple[float, float]] | None = None) -> Form:
    """The form ``scope`` with the unsaved text on top of ``saved`` (the book as it is). While the boxes are on the
    screen their starting values stay the same."""
    for name, options in (choices or {}).items():  # a choice that isn't offered any more shows the first one
        if name in saved and not isinstance(saved[name], list) and saved[name] not in options:
            saved = {**saved, name: options[0]}
    digest = hashlib.sha256(json.dumps(saved, sort_keys=True).encode()).hexdigest()[:10]
    seed = f"{scope.partition(':')[2]}_{digest}_{st.session_state.get(_round_key(scope), 0)}"
    slot = st.session_state.get(_slot_key(scope))
    if slot is None or slot["seed"] != seed or next(iter(slot["keys"].values()), "-") not in st.session_state:
        slot = {"seed": seed, "prefix": prefix, "saved": saved, "fill": dict(saved), "was": dict(saved), "restored": None,
                "stale": False, "keys": {}, "kept_at": None, "error": None, "last": {}}
        with session_scope(ctx.session_factory) as session:
            draft = drafts.load_draft(session, scope)
            kept = None if draft is None else kf.decode(draft.text, saved, choices=choices, limits=limits)
            if draft is not None and kept is None:
                drafts.clear_draft(session, scope)  # all of it is in the saved book by now
        if kept is not None:
            slot.update(fill={**saved, **kept.changed}, was={**saved, **kept.was}, restored=draft.saved_at,
                        stale=kept.stale(saved), kept_at=draft.saved_at, last=kept.changed)
        st.session_state[_slot_key(scope)] = slot
    return Form(ctx, scope, slot, save_label)


def _changes(slot: dict) -> kf.Values:
    """The boxes that now differ from the saved book. A box that isn't drawn counts with its starting value."""
    values = {name: st.session_state.get(slot["keys"].get(name, "-"), start) for name, start in slot["fill"].items()}
    return kf.changes(values, slot["saved"])


def _keep(ctx: AppContext, scope: str, slot: dict) -> None:
    changed = _changes(slot)
    if changed == slot["last"]:
        return
    try:
        with session_scope(ctx.session_factory) as session:
            if changed:
                kept = drafts.save_draft(session, scope, kf.encode(changed, slot["was"]))
            else:
                drafts.clear_draft(session, scope)
                kept = None
    except drafts.DraftError as exc:
        slot["error"] = str(exc)
        return
    except SQLAlchemyError as exc:
        log.error("Could not keep the unsaved text of %s: %s", scope, exc)
        slot["error"] = NOT_KEPT
        return
    slot.update(last=changed, error=None, kept_at=kept.saved_at if kept else None)


def _changed(ctx: AppContext, scope: str) -> None:
    """A box was left with new text. Streamlit runs this before the page and before the sign-in check."""
    slot = st.session_state.get(_slot_key(scope))
    if slot is None:
        return
    if _signed_in(ctx):
        _keep(ctx, scope, slot)
    elif changed := _changes(slot):
        st.session_state.setdefault(HELD_KEY, {})[scope] = kf.encode(changed, slot["was"])


def keep_held(ctx: AppContext) -> None:
    """After the owner signed in: keep what this tab still held from when it was signed out."""
    held = st.session_state.pop(HELD_KEY, None)
    if not held:
        return
    try:
        with session_scope(ctx.session_factory) as session:
            for scope, text in held.items():
                drafts.save_draft(session, scope, text)
    except (drafts.DraftError, SQLAlchemyError) as exc:
        log.error("Could not keep text from a signed-out tab: %s", exc)
        st.session_state[HELD_KEY] = held  # tried again on the next page


def _redraw(scope: str) -> None:
    st.session_state.pop(_slot_key(scope), None)
    st.session_state[_round_key(scope)] = st.session_state.get(_round_key(scope), 0) + 1


def _discard(ctx: AppContext, scope: str) -> None:
    if not _signed_in(ctx):
        return  # the sign-in page comes next; the text is still there afterwards
    with session_scope(ctx.session_factory) as session:
        drafts.clear_draft(session, scope)
    _redraw(scope)


# --- text waiting for a book that isn't open -----------------------------------------------------------------

def _open(select_key: str, book_id: str) -> None:
    st.session_state[select_key] = book_id


def others_waiting(ctx: AppContext, books: list[tuple[str, str]], current: str | None, select_key: str,
                   *prefixes: str) -> None:
    """After signing in again the page may open on another book: say which books have unsaved text. ``select_key``
    is where the page looks for the book to open."""
    with session_scope(ctx.session_factory) as session:
        kept = kf.waiting(session, *(prefixes or kf.MADE_BOOK))
    for book_id, title in books:
        if book_id in kept and book_id != current:
            with st.container(border=True, key=f"book_waiting_{book_id}"):
                st.markdown(f":material/edit_note: Text you typed and didn't save is waiting for **{theme.md(title)}**.")
                st.button("Open that book", key=f"book_waiting_open_{book_id}", on_click=_open,
                          args=(select_key, book_id))


def is_waiting(ctx: AppContext, scope: str) -> bool:
    with session_scope(ctx.session_factory) as session:
        return drafts.load_draft(session, scope) is not None
