"""Keeps the listing form's boxes while the owner types, and puts them back (v0.33).

Until v0.32 the listing boxes stood in a Streamlit form, and a form sends nothing to the app before its button is
pressed: typing did not count as using the app (so it signed the owner out after 30 minutes), and a reload, another
page or the sign-in page threw the text away. The boxes now stand on their own. Each one is sent when the owner
leaves it, and the whole form is then kept as one draft (``services/listing_drafts.py``).

* A signed-in tab keeps the draft in the owner's data.
* A tab that was signed out writes nothing there. It holds the text in this browser session's memory only, and
  ``keep_held`` stores it after the owner signs in again in that tab.
* The kept text is only put back into the form. It never becomes a listing by itself and never changes a saved one.
"""

from __future__ import annotations

from datetime import datetime

import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.logging_setup import get_logger
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import coloring as cs
from kdp_autopilot.services import drafts
from kdp_autopilot.services import listing_drafts as ld
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.drafts import _signed_in

log = get_logger("ui.listing_draft")

HELD_KEY = "listing_form_held"
SAVE_LABEL = "Check and save listing"
_SHORT = {"rights": "r", "keywords": "kw"}  # as the boxes were named before v0.33
NOT_KEPT = "Your text could not be kept just now. Copy it somewhere safe before you leave this page."
HINT = ("What you type is kept as you go, but it is not saved to your listing until you press the button. Tap outside "
        "a box before you leave this page or switch to another app, so its last words are kept too.")


def _slot_key(book_id: str) -> str:
    return f"listing_form:{book_id}"


def _discards_key(book_id: str) -> str:
    return f"listing_form_discards:{book_id}"


def discards(book_id: str) -> int:
    """Part of the form's name, so the boxes are drawn anew after the unsaved text was thrown away."""
    return st.session_state.get(_discards_key(book_id), 0)


def _when(moment: datetime) -> str:
    return f"{moment.day} {moment:%B %Y at %H:%M} UTC"


class Form:
    """One book's listing form in this browser session. ``values`` is what the boxes start with."""

    def __init__(self, ctx: AppContext, book_id: str, slot: dict):
        self.ctx, self.book_id, self.slot = ctx, book_id, slot

    @property
    def values(self) -> ld.Values:
        return self.slot["fill"]

    @property
    def put_back(self) -> bool:
        return self.slot["restored"] is not None

    def key(self, name: str) -> str:
        return f"{self.slot['prefix']}_{name}_{self.slot['seed']}"

    def box(self, name: str, *parts: str) -> dict:
        """The arguments that tie a widget to this form. ``parts`` name one box of several (a keyword, a tick)."""
        key = self.key("_".join((_SHORT.get(name, name), *parts)))
        if parts:
            self.slot["keys"].setdefault(name, {})[parts[0]] = key
        else:
            self.slot["keys"][name] = key
        return {"key": key, "on_change": _changed, "args": (self.ctx, self.book_id)}

    def notice(self) -> None:
        """Above the boxes: says when unsaved text was put back."""
        if not self.put_back:
            return
        saved, typed_on = self.slot["saved_no"], ld.base_listing(self.slot["draft_base"])
        with st.container(border=True, key=f"{self.slot['prefix']}_put_back"):
            st.markdown(":material/restore: **Not saved yet: the text you typed is back**")
            unchanged = (f"Your saved listing {saved} is as you left it until you press *{SAVE_LABEL}*." if saved else
                         f"It is only in this form until you press *{SAVE_LABEL}*.")
            st.caption(f"Typed on {_when(self.slot['restored'])}. {unchanged}")
            if self.slot["stale"]:
                if saved and typed_on is not None and saved != typed_on:
                    why = f"You saved listing {saved} after you typed this text."
                else:
                    why = "The book changed after you typed this text, so numbers in it may be wrong."
                st.warning(f"{why} Read it before you save it, and tick the checklists again.")
            st.button("Throw away the unsaved text", key=f"{self.slot['prefix']}_throw_top", icon=":material/delete:",
                      on_click=_discard, args=(self.ctx, self.book_id))

    def status(self) -> None:
        """Under the button, where a new line can't move the button away from the finger."""
        _keep(self.ctx, self.book_id, self.slot)  # also text a reconnected browser brought with it
        if problem := self.slot["error"]:
            st.warning(problem)
        if self.slot["kept_at"] is None:
            st.caption(HINT)
            return
        st.caption(f":material/edit_note: **Not saved yet.** What you typed is kept (last at "
                   f"{self.slot['kept_at']:%H:%M} UTC) and comes back if you are signed out or leave this page. "
                   "Tap outside a box to keep its last words.")
        if not self.put_back:
            st.button("Throw away the unsaved text", key=f"{self.slot['prefix']}_throw", icon=":material/delete:",
                      on_click=_discard, args=(self.ctx, self.book_id))


def common_values(start, rules) -> ld.Values:
    """The boxes every kind of book has, as a listing fills them."""
    low, high = rules.reading_age_min, rules.reading_age_max
    slots = rules.keyword_slots
    return {
        "author": start.author, "description": start.description,
        "keywords": (list(start.keywords) + [""] * slots)[:slots], "categories": "\n".join(start.categories),
        "set_age": start.reading_age_min is not None,
        "age_min": start.reading_age_min if start.reading_age_min is not None else low,
        "age_max": start.reading_age_max if start.reading_age_max is not None else high,
        "rights": dict(start.rights_checklist), "ai": dict(start.ai_checklist),
    }


def open_form(ctx: AppContext, book_id: str, *, prefix: str, seed: str, baseline: ld.Values, facts,
              saved_no: int | None, choices: dict[str, list] | None = None,
              limits: dict[str, tuple[float, float]] | None = None) -> Form:
    """The form for this book: the unsaved text when there is some, otherwise ``baseline`` (the saved listing or
    the app's draft). While the boxes are on the screen their starting values stay the same."""
    slot = st.session_state.get(_slot_key(book_id))
    if slot is not None and slot["seed"] == seed and slot["keys"].get("author", "-") in st.session_state:
        return Form(ctx, book_id, slot)
    base = ld.make_base(saved_no, facts)
    slot = {"seed": seed, "prefix": prefix, "baseline": baseline, "fill": dict(baseline), "saved_no": saved_no,
            "draft_base": base, "restored": None, "stale": False, "keys": {}, "kept_at": None, "error": None,
            "last": ld.encode(baseline)}
    with session_scope(ctx.session_factory) as session:
        draft = drafts.load_draft(session, ld.scope(book_id))
    values = None if draft is None else ld.decode(draft.text, baseline, choices=choices, limits=limits)
    if values is not None and values != baseline:
        stale = draft.base != base
        answers = [n for n in ("ai_text", "ai_images") if n in baseline]
        if stale:
            values.update({name: {} for name in ld.TICKS})
        elif any(values[n] != baseline[n] for n in answers):
            values["ai"] = {}  # its lines are worded for the answers, which were changed and not saved
        slot.update(fill=values, restored=draft.saved_at, stale=stale, draft_base=draft.base or base,
                    kept_at=draft.saved_at, last=ld.encode(values))
    st.session_state[_slot_key(book_id)] = slot
    return Form(ctx, book_id, slot)


def _read(slot: dict) -> ld.Values:
    """What the boxes hold now. A box that isn't drawn yet (the owner was faster than the page) counts with its
    starting value, so it is never kept as empty."""
    out = dict(slot["fill"])
    for name, key in slot["keys"].items():
        if isinstance(key, str):
            out[name] = st.session_state.get(key, out[name])
        elif isinstance(out[name], list):
            out[name] = [st.session_state.get(key.get(str(i), "-"), text) or "" for i, text in enumerate(out[name])]
        else:
            out[name] = {**out[name], **{part: bool(st.session_state.get(k, out[name].get(part, False)))
                                         for part, k in key.items()}}
    return out


def _same(values: ld.Values, baseline: ld.Values) -> bool:
    """True when nothing was changed. A tick the baseline doesn't mention counts as not ticked."""
    def plain(v: ld.Values) -> ld.Values:
        return {**v, **{t: sorted(k for k, on in v[t].items() if on) for t in ld.TICKS}}
    return plain(values) == plain(baseline)


def _keep(ctx: AppContext, book_id: str, slot: dict) -> None:
    values = _read(slot)
    text = ld.encode(values)
    if text == slot["last"]:
        return
    try:
        with session_scope(ctx.session_factory) as session:
            if _same(values, slot["baseline"]):
                drafts.clear_draft(session, ld.scope(book_id))
                kept = None
            else:
                kept = drafts.save_draft(session, ld.scope(book_id), text, base=slot["draft_base"])
    except drafts.DraftError as exc:
        slot["error"] = str(exc)
        return
    except SQLAlchemyError as exc:
        log.error("Could not keep the unsaved listing of %s: %s", book_id, exc)
        slot["error"] = NOT_KEPT
        return
    slot.update(last=text, error=None, kept_at=kept.saved_at if kept else None)


def _changed(ctx: AppContext, book_id: str) -> None:
    """A box was left with new text. Streamlit runs this before the page and before the sign-in check."""
    slot = st.session_state.get(_slot_key(book_id))
    if slot is None:
        return
    if _signed_in(ctx):
        _keep(ctx, book_id, slot)
        return
    values = _read(slot)
    if not _same(values, slot["baseline"]):
        st.session_state.setdefault(HELD_KEY, {})[book_id] = (ld.encode(values), slot["draft_base"])


def keep_held(ctx: AppContext) -> None:
    """After the owner signed in: keep what this tab still held from when it was signed out."""
    held = st.session_state.pop(HELD_KEY, None)
    if not held:
        return
    try:
        with session_scope(ctx.session_factory) as session:
            for book_id, (text, base) in held.items():
                drafts.save_draft(session, ld.scope(book_id), text, base=base)
    except (drafts.DraftError, SQLAlchemyError) as exc:
        log.error("Could not keep listing text from a signed-out tab: %s", exc)
        st.session_state[HELD_KEY] = held  # tried again on the next page


def _forget_slot(book_id: str) -> None:
    st.session_state.pop(_slot_key(book_id), None)
    st.session_state[_discards_key(book_id)] = discards(book_id) + 1


def _discard(ctx: AppContext, book_id: str) -> None:
    if not _signed_in(ctx):
        return  # the sign-in page comes next; the text is still there afterwards
    throw_away(ctx, book_id)


def throw_away(ctx: AppContext, book_id: str) -> None:
    """Drop the unsaved text and draw the form anew from the saved listing or the app's draft."""
    with session_scope(ctx.session_factory) as session:
        drafts.clear_draft(session, ld.scope(book_id))
    _forget_slot(book_id)


def saved(session, book_id: str) -> None:
    """The listing was saved, in the same transaction: its unsaved text is no longer needed."""
    drafts.clear_draft(session, ld.scope(book_id))


def closed(book_id: str) -> None:
    st.session_state.pop(_slot_key(book_id), None)


def put_in(form: Form, changes: ld.Values) -> ld.Values:
    """Fill some boxes with a drafted text before they are drawn; returns what stood in them. The form keeps it as
    unsaved text like anything typed."""
    before = {name: form.values[name] for name in changes}
    form.slot["fill"] = {**form.values, **changes}
    form.slot["restored"] = None  # the page already says what is in the form
    return before


def take_out(ctx: AppContext, book_id: str, before: ld.Values) -> None:
    """Undo ``put_in``: those boxes go back to what they held, every other box stays as typed."""
    slot = st.session_state.get(_slot_key(book_id))
    if slot is not None:
        values = {**_read(slot), **before}
        with session_scope(ctx.session_factory) as session:
            if _same(values, slot["baseline"]):
                drafts.clear_draft(session, ld.scope(book_id))
            else:
                drafts.save_draft(session, ld.scope(book_id), ld.encode(values), base=slot["draft_base"])
    _forget_slot(book_id)


# --- text waiting for a book that isn't open -----------------------------------------------------------------

def _open(kind: str, book_id: str) -> None:
    from kdp_autopilot.ui.open_items import aim

    st.session_state.update(aim("kdp-listing-builder", kind, book_id))


def others_waiting(ctx: AppContext, current: str | None) -> None:
    """After signing in again the page may open on another book: say which books have unsaved text."""
    from kdp_autopilot.ui.coloring_kdp_pages import WRITTEN

    with session_scope(ctx.session_factory) as session:
        kept = ld.waiting(session)
        kept.pop(current, None)
        if not kept:
            return
        books = [(WRITTEN, p.id, bf.book_title(p)) for p in bf.list_projects(session) if p.id in kept]
        books += [(cs.kind_of(b).key, b.id, b.title) for b in cs.list_books(session) if b.id in kept]
    for kind, book_id, title in books:
        with st.container(border=True, key=f"listing_waiting_{book_id}"):
            st.markdown(f":material/edit_note: Unsaved listing text is waiting for **{theme.md(title)}**.")
            st.button("Open that book", key=f"listing_waiting_open_{book_id}", on_click=_open, args=(kind, book_id))


def waits_for_the_form(ctx: AppContext, book_id: str) -> None:
    """The form can't be shown yet (files or an approval are missing): say that the unsaved text isn't lost."""
    with session_scope(ctx.session_factory) as session:
        if drafts.load_draft(session, ld.scope(book_id)) is not None:
            st.info("The listing text you typed and didn't save is kept. It comes back when the form does.")
