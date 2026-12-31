"""OpenRouter AI Model Manager (v0.19): which model each task uses, free-first rules, paid-request protection,
the cached model list and the request history.

Nothing here makes a request by itself: every request starts from an owner's button press.

Rules
* OpenRouter is off until the owner turns it on and the ``OPENROUTER_API_KEY`` secret is set.
* Free-only mode is on by default. In it, only models whose listed price is exactly zero can be used (plus
  OpenRouter's own free router, ``openrouter/free``), and each request asks OpenRouter for zero-price endpoints.
* A model with unknown pricing is never treated as free, and cannot be used for a paid request either (no
  estimate can be made).
* Paid requests stay off unless all of these hold: free-only mode is off, paid requests are turned on here with a
  budget above $0, the app's existing paid-AI lock allows it (``KDP_EXTERNAL_AI_ENABLED`` with a spending cap
  above $0), the estimate fits both limits, and the owner confirms that one request.
* No fallback to another model, so no silent switch to a paid model. A reply from a different model than the one
  asked for is shown as a warning and kept in the history.
* The key is never stored here. Preferences, the model list and the history hold no secret.

The request history is the audit log (action ``openrouter_request``) plus the ``ai_usage`` ledger, so no database
change was needed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.ai import cost
from kdp_autopilot.ai.base import CostLimitExceeded, GenerationRequest, GenerationResult, ProviderError, \
    ProviderKind, ProviderUnavailable
from kdp_autopilot.ai.openrouter import FREE_ROUTER, MICRO, ChatOptions, ModelInfo, OpenRouterProvider, \
    Transport, estimate_tokens, valid_model_id
from kdp_autopilot.config import Settings
from kdp_autopilot.db.models import AIUsage, AuditLog, UserSetting
from kdp_autopilot.logging_setup import get_logger
from kdp_autopilot.services.audit import record_audit

PREFS_KEY = "ai.openrouter"
CATALOGUE_KEY = "ai.openrouter_models"
HISTORY_ACTION = "openrouter_request"
log = get_logger("services.openrouter")


class Task(str, Enum):
    MARKET_RESEARCH = "market_research"
    BOOK_PLANNING = "book_planning"
    WRITING = "writing"
    EDITING = "editing"
    MARKETING = "marketing"
    QUALITY_CONTROL = "quality_control"
    CLAIMS_ASSISTANCE = "claims_assistance"


TASK_LABELS = {
    Task.MARKET_RESEARCH: "Market research",
    Task.BOOK_PLANNING: "Book planning",
    Task.WRITING: "Writing",
    Task.EDITING: "Editing",
    Task.MARKETING: "Marketing",
    Task.QUALITY_CONTROL: "Quality control",
    Task.CLAIMS_ASSISTANCE: "Claims assistance",
}
# Where each task has an OpenRouter button in this version. Tasks not listed keep using copy and paste.
TASK_USED_IN = {
    Task.BOOK_PLANNING: "Create a book, step 2 (plan the book); Book Factory (concepts, titles, reader, table of "
                        "contents, chapter briefs)",
    Task.WRITING: "Create a book, steps 3 and 4 (write chapters, write failed chapters again); Book Factory "
                  "(chapters)",
    Task.EDITING: "Editing round and one part written again (Create a book step 4, Edit and score a book); Writing check (fix "
                  "flagged sentences), in Create a book and Quality Control",
    Task.MARKETING: "KDP Listing Builder (draft the description, keywords and categories)",
}


class OpenRouterPrefs(BaseModel):
    """Owner choices, stored in user_settings. No secret is ever stored here."""

    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    free_only: bool = True
    paid_enabled: bool = False
    budget_usd: Decimal = Field(default=Decimal("0"), ge=0, le=1000)
    default_model: str = FREE_ROUTER
    task_models: dict[Task, str] = Field(default_factory=dict)
    max_output_tokens: int = Field(default=8192, ge=256, le=32_768)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    timeout_seconds: int = Field(default=180, ge=10, le=900)

    @field_validator("default_model")
    @classmethod
    def _valid_default(cls, value: str) -> str:
        value = value.strip()
        if not valid_model_id(value):
            raise ValueError("not an OpenRouter model id")
        return value

    @field_validator("task_models")
    @classmethod
    def _valid_tasks(cls, value: dict[Task, str]) -> dict[Task, str]:
        cleaned = {task: model.strip() for task, model in value.items() if model and model.strip()}
        for model in cleaned.values():
            if not valid_model_id(model):
                raise ValueError(f"not an OpenRouter model id: {model[:60]}")
        return cleaned

    @model_validator(mode="after")
    def _paid_needs_free_only_off(self) -> OpenRouterPrefs:
        if self.free_only and self.paid_enabled:
            raise ValueError("Turn free-only mode off before you turn paid requests on.")
        return self

    def model_for(self, task: Task) -> str:
        return self.task_models.get(task) or self.default_model


def load_prefs(session: Session) -> OpenRouterPrefs:
    row = session.scalar(select(UserSetting).where(UserSetting.key == PREFS_KEY))
    if row is None:
        return OpenRouterPrefs()
    try:
        return OpenRouterPrefs.model_validate(json.loads(row.value))
    except (ValueError, ValidationError):
        log.warning("Stored OpenRouter preferences are invalid; using the safe defaults")
        return OpenRouterPrefs()


def save_prefs(session: Session, prefs: OpenRouterPrefs, *, actor: str = "owner") -> OpenRouterPrefs:
    prefs = OpenRouterPrefs.model_validate(prefs.model_dump())
    value = prefs.model_dump_json()
    row = session.scalar(select(UserSetting).where(UserSetting.key == PREFS_KEY))
    if row is None:
        session.add(UserSetting(key=PREFS_KEY, value=value))
    else:
        row.value = value
    session.flush()
    record_audit(session, "openrouter_settings_saved", actor=actor, entity_type="user_setting", entity_id=PREFS_KEY,
                 details=json.loads(value))
    return prefs


# --- the model list --------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Catalogue:
    models: tuple[ModelInfo, ...]
    fetched_at: datetime | None

    def get(self, model_id: str) -> ModelInfo | None:
        return next((m for m in self.models if m.id == model_id), None)

    @property
    def free(self) -> tuple[ModelInfo, ...]:
        return tuple(m for m in self.models if m.is_free)


def load_catalogue(session: Session) -> Catalogue:
    row = session.scalar(select(UserSetting).where(UserSetting.key == CATALOGUE_KEY))
    if row is None:
        return Catalogue((), None)
    try:
        data = json.loads(row.value)
        models = tuple(m for m in (ModelInfo.from_dict(d) for d in data.get("models", [])) if m is not None)
        fetched = datetime.fromisoformat(data["fetched_at"]) if data.get("fetched_at") else None
    except (ValueError, TypeError, KeyError, AttributeError):
        return Catalogue((), None)
    return Catalogue(models, fetched)


def save_catalogue(session: Session, models: list[ModelInfo], *, now: datetime | None = None,
                   actor: str = "owner") -> Catalogue:
    fetched = now or datetime.now(timezone.utc)
    value = json.dumps({"fetched_at": fetched.isoformat(), "models": [m.to_dict() for m in models]})
    row = session.scalar(select(UserSetting).where(UserSetting.key == CATALOGUE_KEY))
    if row is None:
        session.add(UserSetting(key=CATALOGUE_KEY, value=value))
    else:
        row.value = value
    session.flush()
    record_audit(session, "openrouter_models_refreshed", actor=actor, entity_type="user_setting",
                 entity_id=CATALOGUE_KEY, details={"models": len(models), "free": sum(m.is_free for m in models)})
    return Catalogue(tuple(models), fetched)


def fetch_models(transport: Transport | None = None) -> list[ModelInfo]:
    """Ask OpenRouter for its public model list. Network: call only from an owner's button press."""
    return OpenRouterProvider(None, ChatOptions(FREE_ROUTER, True), transport).list_models()


# --- planning one request --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Plan:
    """What a request would do, before it is made. ``blocked`` holds the reason it cannot run."""

    task: Task
    model: str
    free: bool
    estimated_usd: Decimal | None
    blocked: str | None = None
    needs_confirmation: bool = False
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def allowed(self) -> bool:
        return self.blocked is None


def available(settings: Settings, prefs: OpenRouterPrefs) -> str | None:
    """None when OpenRouter can be used at all; otherwise the reason it cannot."""
    if not settings.openrouter_api_key:
        return "No OpenRouter key is set. Add OPENROUTER_API_KEY to the app's secrets (see Settings > AI models)."
    if not prefs.enabled:
        return "OpenRouter is turned off. Turn it on in Settings > AI models."
    return None


def openrouter_spend_usd(session: Session) -> Decimal:
    micro = session.scalar(select(func.coalesce(func.sum(AIUsage.cost_microusd), 0)).where(
        AIUsage.provider == ProviderKind.OPENROUTER.value))
    return Decimal(int(micro or 0)) / MICRO


def is_free_model(model_id: str, catalogue: Catalogue) -> bool:
    if model_id == FREE_ROUTER:
        return True  # OpenRouter's free router only picks free models; each request also caps the price at zero
    info = catalogue.get(model_id)
    return bool(info and info.is_free)


def plan(session: Session, settings: Settings, task: Task, request: GenerationRequest,
         prefs: OpenRouterPrefs | None = None) -> Plan:
    prefs = prefs or load_prefs(session)
    model = prefs.model_for(task)
    catalogue = load_catalogue(session)
    free = is_free_model(model, catalogue)
    reason = available(settings, prefs)
    if reason:
        return Plan(task, model, free, Decimal(0) if free else None, blocked=reason)
    if free:
        return Plan(task, model, True, Decimal(0))
    info = catalogue.get(model)
    out_tokens = min(request.max_output_tokens or prefs.max_output_tokens, prefs.max_output_tokens)
    estimate = info.estimate_usd(estimate_tokens(request.system + request.prompt), out_tokens) if info else None
    if prefs.free_only:
        why = ("its price is not known (refresh the model list)" if estimate is None else "it is a paid model")
        return Plan(task, model, False, estimate,
                    blocked=f"Free-only mode is on and '{model}' cannot be used because {why}. Choose a free model "
                            "or turn free-only mode off in Settings > AI models.")
    if estimate is None:
        return Plan(task, model, False, None,
                    blocked=f"The price of '{model}' is not known, so no paid request can be made with it. Refresh "
                            "the model list or choose another model.")
    if not prefs.paid_enabled or prefs.budget_usd <= 0:
        return Plan(task, model, False, estimate,
                    blocked="Paid requests are off (budget $0). Turn them on with a budget in Settings > AI models.")
    spent = openrouter_spend_usd(session)
    if spent + estimate > prefs.budget_usd:
        return Plan(task, model, False, estimate,
                    blocked=f"This request (up to ${money(estimate)}) would go over your OpenRouter budget of "
                            f"${money(prefs.budget_usd)} (${money(spent)} already spent).")
    try:  # the app-wide paid-AI lock: KDP_EXTERNAL_AI_ENABLED and KDP_MAX_EXTERNAL_API_SPEND_USD
        cost.authorize(session, settings, is_external=True, estimated_cost_usd=estimate, owner_confirmed=True)
    except CostLimitExceeded as exc:
        return Plan(task, model, False, estimate, blocked=f"{exc} Paid requests need it (see Settings > AI models).")
    return Plan(task, model, False, estimate, needs_confirmation=True,
                notes=(f"Paid request: up to ${money(estimate)} at the listed prices. The real cost is recorded "
                       "when OpenRouter reports it.",))


def money(value: Decimal) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".") if value < Decimal("0.01") else f"{value:.2f}"


# --- making the request ----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Outcome:
    result: GenerationResult
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class Prepared:
    """A checked request, ready to send. Holds the provider (with the key) only in memory."""

    task: Task
    planned: Plan
    provider: OpenRouterProvider
    base: dict[str, object]


def prepare(session: Session, settings: Settings, task: Task, request: GenerationRequest, *,
            confirmed: bool = False, transport: Transport | None = None,
            prefs: OpenRouterPrefs | None = None) -> Prepared:
    """Check every rule for one request. Raises ProviderError with a plain reason when it may not run.

    ``prefs`` overrides the saved preferences for this one request (the connection test uses the free router)."""
    prefs = prefs or load_prefs(session)
    planned = plan(session, settings, task, request, prefs)
    if not planned.allowed:
        raise ProviderUnavailable(planned.blocked or "OpenRouter cannot be used.")
    if planned.needs_confirmation and not confirmed:
        raise CostLimitExceeded("Every paid request needs your confirmation first.")
    key = settings.openrouter_api_key.get_secret_value() if settings.openrouter_api_key else None
    provider = OpenRouterProvider(key, ChatOptions(planned.model, planned.free, prefs.max_output_tokens,
                                                   prefs.temperature, prefs.timeout_seconds), transport)
    base = {"task": task.value, "requested_model": planned.model, "free_mode": planned.free,
            "estimated_usd": None if planned.estimated_usd is None else format(planned.estimated_usd, "f"),
            "owner_confirmed": bool(confirmed and planned.needs_confirmation)}
    return Prepared(task, planned, provider, base)


def record_failure(session: Session, prepared: Prepared, error: Exception, *, actor: str = "owner") -> None:
    record_audit(session, HISTORY_ACTION, actor=actor, entity_type="ai_request", entity_id=prepared.task.value,
                 details={**prepared.base, "status": "failed", "error": str(error)[:300]})


def record_success(session: Session, prepared: Prepared, result: GenerationResult, *,
                   actor: str = "owner") -> Outcome:
    planned = prepared.planned
    warnings = _check_result(result, planned, load_catalogue(session))
    cost_micro = result.cost_microusd
    confirmed_cost = bool(result.details.get("cost_confirmed"))
    if not confirmed_cost and not planned.free and planned.estimated_usd is not None:
        # The real cost was not reported: count the estimate (the most it could cost) against the budgets.
        cost_micro = int((planned.estimated_usd * MICRO).to_integral_value(rounding="ROUND_CEILING"))
    recorded = GenerationResult(result.text, result.provider, result.model, result.input_tokens,
                                result.output_tokens, cost_micro, result.details)
    cost.record_usage(session, recorded, f"openrouter.{prepared.task.value}")
    record_audit(session, HISTORY_ACTION, actor=actor, entity_type="ai_request", entity_id=prepared.task.value,
                 details={**prepared.base, "status": "ok", "used_model": result.model,
                          "input_tokens": result.input_tokens, "output_tokens": result.output_tokens,
                          "cost_confirmed": confirmed_cost,
                          "confirmed_usd": result.details.get("confirmed_cost_usd"),
                          "recorded_usd": format(Decimal(cost_micro) / MICRO, "f"),
                          "warnings": list(warnings)})
    session.flush()
    return Outcome(recorded, warnings)


def generate(session_factory, settings: Settings, task: Task, request: GenerationRequest, *,
             confirmed: bool = False, transport: Transport | None = None, actor: str = "owner",
             prefs: OpenRouterPrefs | None = None) -> Outcome:
    """Make one request for ``task`` after checking every rule; record it in the history either way.

    The network call runs outside any database transaction. A paid request needs ``confirmed``.
    Raises ProviderError with a plain reason.
    """
    from kdp_autopilot.db.session import session_scope

    with session_scope(session_factory) as session:
        prepared = prepare(session, settings, task, request, confirmed=confirmed, transport=transport, prefs=prefs)
    try:
        result = prepared.provider.generate(request)
    except ProviderError as exc:
        with session_scope(session_factory) as session:
            record_failure(session, prepared, exc, actor=actor)
        raise
    with session_scope(session_factory) as session:
        return record_success(session, prepared, result, actor=actor)


def _check_result(result: GenerationResult, planned: Plan, catalogue: Catalogue) -> tuple[str, ...]:
    warnings: list[str] = []
    used = result.model or ""
    if planned.model != FREE_ROUTER and used and used.split(":")[0] != planned.model.split(":")[0]:
        warnings.append(f"OpenRouter answered with '{used}' instead of '{planned.model}'.")
    if planned.free and result.cost_microusd > 0:
        warnings.append(f"OpenRouter reported a cost of ${money(Decimal(result.cost_microusd) / MICRO)} for a "
                        "request sent as free. It is recorded; check your OpenRouter account.")
    if planned.free and planned.model == FREE_ROUTER and used and used != FREE_ROUTER and not used.endswith(":free") \
            and not (catalogue.get(used) and catalogue.get(used).is_free):  # type: ignore[union-attr]
        warnings.append(f"The free router used '{used}', which the model list does not show as free.")
    if result.details.get("truncated"):
        warnings.append("The model stopped at its length limit, so the answer may be cut off.")
    return tuple(warnings)


# --- history and usage -----------------------------------------------------------------------------------------

@dataclass(frozen=True)
class HistoryRow:
    when: datetime
    task: str
    requested_model: str
    used_model: str | None
    free: bool
    status: str
    estimated_usd: str | None
    confirmed_usd: str | None
    recorded_usd: str | None
    note: str


def history(session: Session, limit: int = 100) -> list[HistoryRow]:
    rows = session.scalars(select(AuditLog).where(AuditLog.action == HISTORY_ACTION)
                           .order_by(AuditLog.id.desc()).limit(limit))
    out = []
    for row in rows:
        try:
            d = json.loads(row.details or "{}")
        except ValueError:
            continue
        note = d.get("error") or "; ".join(d.get("warnings") or [])
        out.append(HistoryRow(row.occurred_at, TASK_LABELS.get(_task(d.get("task")), str(d.get("task"))),
                              str(d.get("requested_model")), d.get("used_model"), bool(d.get("free_mode")),
                              str(d.get("status")), d.get("estimated_usd"), d.get("confirmed_usd"),
                              d.get("recorded_usd"), str(note or "")))
    return out


def _task(value: object) -> Task | None:
    try:
        return Task(value)
    except ValueError:
        return None


@dataclass(frozen=True)
class Usage:
    requests: int
    failed: int
    free_requests: int
    paid_requests: int
    spent_usd: Decimal
    unconfirmed_requests: int
    budget_usd: Decimal

    @property
    def remaining_usd(self) -> Decimal:
        return max(Decimal(0), self.budget_usd - self.spent_usd)


def usage(session: Session, prefs: OpenRouterPrefs | None = None) -> Usage:
    prefs = prefs or load_prefs(session)
    rows = history(session, limit=100_000)
    ok = [r for r in rows if r.status == "ok"]
    unconfirmed = 0
    for row in session.scalars(select(AuditLog.details).where(AuditLog.action == HISTORY_ACTION)):
        try:
            d = json.loads(row or "{}")
        except ValueError:
            continue
        if d.get("status") == "ok" and not d.get("free_mode") and not d.get("cost_confirmed"):
            unconfirmed += 1
    return Usage(len(ok), len(rows) - len(ok), sum(r.free for r in ok), sum(not r.free for r in ok),
                 openrouter_spend_usd(session), unconfirmed, prefs.budget_usd)
