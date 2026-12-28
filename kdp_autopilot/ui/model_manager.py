"""Settings > AI models (v0.19): the OpenRouter AI Model Manager.

Turn OpenRouter on, keep it free-first, pick a model for each task, protect paid requests with a budget, refresh
the public model list, test the connection and see the usage and request history. The key itself is never shown,
asked for or stored here: it lives in the app's secrets as OPENROUTER_API_KEY.
"""

from __future__ import annotations

from decimal import Decimal

import streamlit as st
from pydantic import ValidationError

from kdp_autopilot.ai.base import GenerationRequest, ProviderError
from kdp_autopilot.ai.openrouter import FREE_ROUTER, valid_model_id
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme

def key_help(online: bool) -> str:
    where = ("on share.streamlit.io open the app's Settings > Secrets and add a line "
             "`OPENROUTER_API_KEY = \"your key\"`, then reboot the app" if online else
             "put `OPENROUTER_API_KEY=your key` in the .env file, then restart the app")
    return (f"Add the key in the app's own settings, never on a page: {where}. The key is used only for requests "
            "to OpenRouter and is never stored in the database, a backup, a log or a prompt.")
TEST_PROMPT = GenerationRequest("connection_test", "Answer with one word.", "Reply with the word: ready")


def _flash() -> None:
    for kind, text in st.session_state.pop("mm_msgs", []):
        getattr(st, kind)(text)


def _say(kind: str, text: str) -> None:
    st.session_state.setdefault("mm_msgs", []).append((kind, text))


def render_model_manager(ctx: AppContext) -> None:
    _flash()
    with session_scope(ctx.session_factory) as session:
        prefs = orr.load_prefs(session)
        catalogue = orr.load_catalogue(session)
        use = orr.usage(session, prefs)
        rows = orr.history(session, limit=50)
    st.subheader("OpenRouter AI models")
    st.caption("Optional. OpenRouter gives one key for many AI models, several of them free. Copy and paste with "
               "Claude keeps working whether or not you use it. AI answers go through the same checks as pasted "
               "answers: AI never approves, verifies, publishes or uploads anything.")
    _status(ctx, prefs, catalogue)
    _switches(ctx, prefs)
    _models(ctx, prefs, catalogue)
    _paid(ctx, prefs)
    _usage(use, rows)


def _status(ctx: AppContext, prefs: orr.OpenRouterPrefs, catalogue: orr.Catalogue) -> None:
    has_key = ctx.settings.openrouter_api_key is not None
    cols = st.columns(3)
    cols[0].metric("Key (OPENROUTER_API_KEY)", "Set" if has_key else "Not set")
    cols[1].metric("OpenRouter", "On" if prefs.enabled else "Off")
    cols[2].metric("Mode", "Free only" if prefs.free_only else ("Paid allowed" if prefs.paid_enabled else
                                                                 "Free + paid off"))
    if not has_key:
        st.info(key_help(ctx.settings.cloud_mode), icon=":material/key:")


def _save(ctx: AppContext, prefs: orr.OpenRouterPrefs, message: str) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            orr.save_prefs(session, prefs)
    except ValidationError as exc:
        st.error("Not saved: " + "; ".join(e["msg"] for e in exc.errors(include_input=False)))
        return
    _say("success", message)
    st.rerun()


def _switches(ctx: AppContext, prefs: orr.OpenRouterPrefs) -> None:
    st.markdown("**Use OpenRouter**")
    enabled = st.toggle("Turn OpenRouter on", value=prefs.enabled, key="mm_enabled",
                        help="When on, the 'Who writes the text?' choice in Create a book offers OpenRouter. Nothing "
                             "is sent until you press a button.")
    free_only = st.toggle("Free models only (recommended)", value=prefs.free_only, key="mm_free_only",
                          help="Only models whose listed price is exactly $0 can be used. A model whose price is "
                               "unknown is never treated as free.")
    if (enabled, free_only) != (prefs.enabled, prefs.free_only):
        if st.button("Save", key="mm_save_switches", type="primary"):
            update = {"enabled": enabled, "free_only": free_only}
            if free_only:
                update["paid_enabled"] = False
            _save(ctx, prefs.model_copy(update=update), "OpenRouter settings saved.")


def _model_label(model_id: str, catalogue: orr.Catalogue) -> str:
    if model_id == FREE_ROUTER:
        return f"{FREE_ROUTER} (OpenRouter picks a free model)"
    info = catalogue.get(model_id)
    if info is None:
        return f"{model_id} (not in the model list: price unknown)"
    if info.is_free:
        return f"{model_id} (free)"
    if not info.pricing_known:
        return f"{model_id} (price unknown)"
    per_m = lambda p: f"${p * 1_000_000:.2f}"  # noqa: E731
    return f"{model_id} (paid: {per_m(info.prompt_price)} in / {per_m(info.completion_price)} out per 1M tokens)"


def _models(ctx: AppContext, prefs: orr.OpenRouterPrefs, catalogue: orr.Catalogue) -> None:
    st.markdown("**Models for each task**")
    when = f"{catalogue.fetched_at:%Y-%m-%d %H:%M} UTC" if catalogue.fetched_at else "never"
    st.caption(f"Model list: {len(catalogue.models)} models, {len(catalogue.free)} free. Last refreshed: {when}. "
               "The list is public; refreshing it does not use your key.")
    cols = st.columns(2)
    if cols[0].button("Refresh the model list", key="mm_refresh", icon=":material/refresh:"):
        try:
            with st.spinner("Asking OpenRouter for its model list…"):
                models = orr.fetch_models()
            with session_scope(ctx.session_factory) as session:
                saved = orr.save_catalogue(session, models)
        except ProviderError as exc:
            st.error(theme.no_images(str(exc)))
        else:
            _say("success", f"Model list refreshed: {len(saved.models)} models, {len(saved.free)} free.")
            st.rerun()
    if cols[1].button("Test the connection", key="mm_test", icon=":material/network_check:",
                      disabled=orr.available(ctx.settings, prefs) is not None,
                      help="Sends one tiny request to the free router. Free."):
        _test(ctx)

    choices = [FREE_ROUTER] + [m.id for m in (catalogue.free if prefs.free_only else catalogue.models)
                               if m.id != FREE_ROUTER]
    for current in [prefs.default_model, *prefs.task_models.values()]:
        if current not in choices:
            choices.append(current)  # keep a saved choice visible even if the list changed
    default = st.selectbox("Default model", choices, index=choices.index(prefs.default_model), key="mm_default",
                           format_func=lambda m: _model_label(m, catalogue))
    picks: dict[orr.Task, str] = {}
    same = "Same as the default"
    for task, label in orr.TASK_LABELS.items():
        options = [same, *choices]
        current = prefs.task_models.get(task, same)
        pick = st.selectbox(label, options, index=options.index(current), key=f"mm_task_{task.value}",
                            format_func=lambda m: m if m == same else _model_label(m, catalogue),
                            help=f"Used in: {orr.TASK_USED_IN[task]}." if task in orr.TASK_USED_IN else
                            "No OpenRouter button for this task yet; it keeps using copy and paste.")
        if pick != same:
            picks[task] = pick
    custom = st.text_input("Or type a model id for the default (for example vendor/model:free)", key="mm_custom",
                           max_chars=200)
    if st.button("Save the models", key="mm_save_models", type="primary"):
        chosen = custom.strip() or default
        if not valid_model_id(chosen):
            st.error("That is not an OpenRouter model id (it looks like vendor/model).")
            return
        _save(ctx, prefs.model_copy(update={"default_model": chosen, "task_models": picks}), "Models saved.")


def _test(ctx: AppContext) -> None:
    try:
        with st.spinner("Testing…"):
            outcome = _test_request(ctx)
    except ProviderError as exc:
        st.error(theme.no_images(str(exc)))
        return
    st.success(f"OpenRouter answered with {theme.md(outcome.result.model or FREE_ROUTER)}. The connection works.")


def _test_request(ctx: AppContext) -> orr.Outcome:
    """One tiny request to the free router, whatever model the tasks use, so a test never costs anything."""
    with session_scope(ctx.session_factory) as session:
        prefs = orr.load_prefs(session)
    test_prefs = prefs.model_copy(update={"default_model": FREE_ROUTER, "task_models": {}, "max_output_tokens": 256})
    return orr.generate(ctx.session_factory, ctx.settings, orr.Task.EDITING, TEST_PROMPT, prefs=test_prefs)


def _paid(ctx: AppContext, prefs: orr.OpenRouterPrefs) -> None:
    with st.expander("Paid requests (off by default)", icon=":material/payments:"):
        st.caption("Paid models cost money on your OpenRouter account. They stay off unless every one of these is "
                   "true: free-only mode is off; paid requests are on here with a budget above $0; the app's paid "
                   "AI lock is open (KDP_EXTERNAL_AI_ENABLED = \"true\" and KDP_MAX_EXTERNAL_API_SPEND_USD above 0 "
                   "in the app's secrets); the request's estimate fits both limits; and you tick the confirmation "
                   "for that one request. There is never an automatic paid request or a silent switch to a paid "
                   "model.")
        lock = ctx.settings.external_ai_enabled and ctx.settings.max_external_api_spend_usd > 0
        st.caption(f"App paid-AI lock: {'open' if lock else 'closed'} "
                   f"(spending cap ${ctx.settings.max_external_api_spend_usd}).")
        if prefs.free_only:
            st.info("Free-only mode is on, so paid requests cannot be turned on. Turn free-only mode off first.")
            return
        paid = st.toggle("Allow paid requests", value=prefs.paid_enabled, key="mm_paid")
        budget = st.number_input("OpenRouter budget (USD, total)", min_value=0.0, max_value=1000.0, step=1.0,
                                 value=float(prefs.budget_usd), key="mm_budget")
        if st.button("Save paid settings", key="mm_save_paid"):
            _save(ctx, prefs.model_copy(update={"paid_enabled": paid,
                                                "budget_usd": Decimal(str(budget)).quantize(Decimal("0.01"))}),
                  "Paid settings saved.")


def _usage(use: orr.Usage, rows: list[orr.HistoryRow]) -> None:
    st.markdown("**Usage**")
    cols = st.columns(4)
    cols[0].metric("Requests", use.requests)
    cols[1].metric("Free / paid", f"{use.free_requests} / {use.paid_requests}")
    cols[2].metric("Spent (USD)", orr.money(use.spent_usd))
    cols[3].metric("Budget left (USD)", orr.money(use.remaining_usd))
    if use.unconfirmed_requests:
        st.caption(f"{use.unconfirmed_requests} paid request(s) had no cost reported by OpenRouter; their estimate "
                   "(the most they could cost) is counted instead.")
    if use.failed:
        st.caption(f"{use.failed} request(s) failed; failed requests are not charged.")
    if not rows:
        st.caption("No OpenRouter requests yet.")
        return
    st.dataframe([{"When (UTC)": f"{r.when:%Y-%m-%d %H:%M}", "Task": r.task, "Model asked": r.requested_model,
                   "Model used": r.used_model or "", "Free": "yes" if r.free else "no", "Result": r.status,
                   "Estimate (USD)": r.estimated_usd or "", "Reported cost (USD)": r.confirmed_usd or "",
                   "Counted (USD)": r.recorded_usd or "", "Note": r.note} for r in rows],
                 hide_index=True, width="stretch")
