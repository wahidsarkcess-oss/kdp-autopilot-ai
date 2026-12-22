"""The OpenRouter button used inside a task (v0.19): shows which model will answer, whether it is free, the cost
estimate, asks for confirmation before a paid request, then makes the request when the owner presses the button.

The answer goes back into the same checks as a pasted Claude answer (plan checks, writing check, originality
guard, claim review). OpenRouter cannot approve, verify, publish or upload anything.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.ai.base import GenerationRequest, ProviderError
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme


def is_ready(ctx: AppContext) -> bool:
    """OpenRouter is turned on and its key is set (nothing is contacted)."""
    with session_scope(ctx.session_factory) as session:
        return orr.available(ctx.settings, orr.load_prefs(session)) is None


def render_run(ctx: AppContext, task: orr.Task, request: GenerationRequest, *, key: str,
               label: str) -> orr.Outcome | None:
    """Show the request's plan and a button. Returns the outcome on the run the button was pressed, else None."""
    warn_key = f"or_warnings_{task.value}"
    for warning in st.session_state.pop(warn_key, []):  # from the request made on the run before
        st.warning(theme.no_images(warning))
    with session_scope(ctx.session_factory) as session:
        planned = orr.plan(session, ctx.settings, task, request)
    price = "free" if planned.free else (f"paid, up to ${orr.money(planned.estimated_usd)}"
                                         if planned.estimated_usd is not None else "price unknown")
    st.caption(f"{orr.TASK_LABELS[task]} model: **{theme.md(planned.model)}** ({price}). Change it in "
               "Settings > AI models.")
    if not planned.allowed:
        st.warning(theme.no_images(planned.blocked or "OpenRouter cannot be used."), icon=":material/block:")
        return None
    for note in planned.notes:
        st.info(note, icon=":material/payments:")
    confirmed = False
    if planned.needs_confirmation:
        confirmed = st.checkbox(f"I confirm this one paid request (up to ${orr.money(planned.estimated_usd)})",
                                key=f"{key}_confirm")
    if not st.button(label, type="primary", key=key, disabled=planned.needs_confirmation and not confirmed):
        return None
    try:
        with st.spinner(f"Waiting for {planned.model}…"):
            outcome = orr.generate(ctx.session_factory, ctx.settings, task, request, confirmed=confirmed)
    except ProviderError as exc:
        st.error(theme.no_images(str(exc)))
        return None
    if outcome.warnings:  # kept for the next run: the caller usually reruns the page after saving the answer
        st.session_state[warn_key] = list(outcome.warnings)
    return outcome
