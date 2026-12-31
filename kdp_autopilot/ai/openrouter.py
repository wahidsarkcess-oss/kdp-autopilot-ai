"""Optional OpenRouter provider (v0.19), through OpenRouter's OpenAI-compatible API.

* Talks only to ``https://openrouter.ai/api/v1``. The address is fixed in this file and cannot be changed by a
  setting, so the API key can never be sent anywhere else.
* The key comes from the ``OPENROUTER_API_KEY`` secret (Settings). It is put in the Authorization header of
  ``POST /chat/completions`` and nowhere else: never in a URL, a prompt, a log line, an error message, the
  database or a backup. The model list (``GET /models``) is public, so it is fetched without the key.
* Free first: a request marked free asks OpenRouter for endpoints that cost nothing (``max_price`` of zero) and
  never names fallback models, so OpenRouter cannot quietly move it to a paid model.
* A model counts as free only when the model list shows a price of exactly zero for every part of a request.
  A missing, unreadable or variable price is unknown, and unknown is never free.
* Python's standard library only (no extra dependency). The network call goes through ``transport`` so tests
  use a fake and never contact OpenRouter.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from kdp_autopilot.ai.base import (
    AIProvider,
    GenerationRequest,
    GenerationResult,
    ProviderError,
    ProviderKind,
    ProviderUnavailable,
)
from kdp_autopilot.logging_setup import redact

API = "https://openrouter.ai/api/v1"
FREE_ROUTER = "openrouter/free"  # OpenRouter's router that picks among free models only
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_MODELS = 2000
MICRO = Decimal(1_000_000)
# The parts of a price that a text request can be charged for. Each must be exactly zero for "free".
PRICE_PARTS = ("prompt", "completion", "request")

# transport(method, url, headers, json_body_or_None, timeout_seconds) -> (http_status, body_bytes)
Transport = Callable[[str, str, Mapping[str, str], dict | None, float], tuple[int, bytes]]


def urllib_transport(method: str, url: str, headers: Mapping[str, str], body: dict | None,
                     timeout: float) -> tuple[int, bytes]:
    """Default transport: one HTTPS request to OpenRouter, bounded response size."""
    if not url.startswith(API + "/"):
        raise ProviderError("The app talks only to OpenRouter's API.")
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers=dict(headers))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https host above
            return resp.status, resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(64_000) if exc.fp else b""


def _price(value: object) -> Decimal | None:
    """A price per token as OpenRouter writes it ("0", "0.000002"). None when missing, unreadable or negative
    (OpenRouter uses -1 for prices it cannot state in advance)."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not price.is_finite() or price < 0:
        return None
    return price


@dataclass(frozen=True)
class ModelInfo:
    """One model from OpenRouter's public model list. Prices are USD per token; None means unknown."""

    id: str
    name: str
    context_length: int | None
    prompt_price: Decimal | None
    completion_price: Decimal | None
    request_price: Decimal | None

    @property
    def pricing_known(self) -> bool:
        return None not in (self.prompt_price, self.completion_price, self.request_price)

    @property
    def is_free(self) -> bool:
        """Free only when every price part is known and exactly zero. Unknown pricing is never free."""
        if not self.pricing_known:
            return False
        return self.prompt_price == 0 and self.completion_price == 0 and self.request_price == 0

    def estimate_usd(self, input_tokens: int, output_tokens: int) -> Decimal | None:
        """Most this request can cost at the listed prices, or None when a price is unknown."""
        if not self.pricing_known:
            return None
        return (self.prompt_price * input_tokens + self.completion_price * output_tokens  # type: ignore[operator]
                + self.request_price)

    def to_dict(self) -> dict[str, object]:
        def text(value: Decimal | None) -> str | None:
            return None if value is None else format(value, "f")

        return {"id": self.id, "name": self.name, "context_length": self.context_length,
                "prompt": text(self.prompt_price), "completion": text(self.completion_price),
                "request": text(self.request_price)}

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> ModelInfo | None:
        model_id = data.get("id")
        if not isinstance(model_id, str) or not valid_model_id(model_id):
            return None
        name = data.get("name") if isinstance(data.get("name"), str) else model_id
        ctx = data.get("context_length")
        return cls(model_id, str(name)[:200], ctx if isinstance(ctx, int) and ctx > 0 else None,
                   _price(data.get("prompt")), _price(data.get("completion")),
                   _price(data.get("request")))


def valid_model_id(model_id: str) -> bool:
    """OpenRouter model ids look like ``vendor/model`` or ``vendor/model:free``."""
    return (0 < len(model_id) <= 200 and "/" in model_id
            and all(ch.isalnum() or ch in "._:-/" for ch in model_id) and ".." not in model_id)


def parse_models(payload: object) -> list[ModelInfo]:
    """The model list from ``GET /models``. Entries that cannot be read are skipped."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ProviderError("OpenRouter sent a model list in an unexpected shape.")
    models: dict[str, ModelInfo] = {}
    for entry in payload["data"][:MAX_MODELS]:
        if not isinstance(entry, dict):
            continue
        pricing = entry.get("pricing") if isinstance(entry.get("pricing"), dict) else {}
        info = ModelInfo.from_dict({"id": entry.get("id"), "name": entry.get("name"),
                                    "context_length": entry.get("context_length"),
                                    "prompt": pricing.get("prompt"), "completion": pricing.get("completion"),
                                    "request": pricing.get("request")})
        if info is not None:
            models[info.id] = info
    return sorted(models.values(), key=lambda m: m.id)


def estimate_tokens(text: str) -> int:
    """A deliberately high token count for a text (about 3 characters per token), for cost estimates."""
    return len(text) // 3 + 1


@dataclass(frozen=True)
class ChatOptions:
    model: str
    free_only: bool
    max_output_tokens: int = 4096
    temperature: float = 0.7
    timeout_seconds: int = 180


RETRY_SECONDS = 5.0  # the pause before a free request is sent a second time
TRANSIENT = {429, 500, 502, 503, 504}


class _Transient(ProviderError):
    """A failure that a second try may cure (busy model, short outage, empty answer)."""


class OpenRouterProvider(AIProvider):
    kind = ProviderKind.OPENROUTER
    is_external = True

    def __init__(self, api_key: str | None, options: ChatOptions, transport: Transport | None = None) -> None:
        if not valid_model_id(options.model):
            raise ProviderUnavailable("Choose an OpenRouter model first.")
        self._key = (api_key or "").strip()
        self.options = options
        self._transport = transport or urllib_transport

    def __repr__(self) -> str:  # never show the key
        return f"OpenRouterProvider(model={self.options.model!r}, free_only={self.options.free_only})"

    def _call(self, method: str, path: str, body: dict | None, timeout: float, *, with_key: bool) -> dict:
        headers = {"Content-Type": "application/json", "X-Title": "KDP Autopilot AI"}
        if with_key:
            if not self._key:
                raise ProviderUnavailable("No OpenRouter key is set. Add OPENROUTER_API_KEY to the app's secrets.")
            headers["Authorization"] = f"Bearer {self._key}"
        try:
            status, raw = self._transport(method, API + path, headers, body, timeout)
        except TimeoutError:
            raise ProviderUnavailable(f"OpenRouter did not answer within {int(timeout)} seconds.") from None
        except (urllib.error.URLError, OSError) as exc:
            reason = redact(str(getattr(exc, "reason", exc)))[:200]
            raise ProviderUnavailable(f"OpenRouter could not be reached ({reason}).") from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderError("OpenRouter sent a reply larger than 16 MB; it was refused.")
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ProviderError(f"OpenRouter sent a reply that is not valid JSON (HTTP {status}).") from None
        if status >= 400 or (isinstance(payload, dict) and isinstance(payload.get("error"), dict)):
            raise (_Transient if status in TRANSIENT else ProviderError)(self._error_text(status, payload))
        if not isinstance(payload, dict):
            raise ProviderError("OpenRouter sent an unexpected reply.")
        return payload

    def _error_text(self, status: int, payload: object) -> str:
        detail = ""
        if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
            detail = str(payload["error"].get("message") or "")
        detail = redact(detail.replace(self._key, "***") if self._key else detail)[:300]
        plain = {401: "OpenRouter refused the key (HTTP 401). Check OPENROUTER_API_KEY in the app's secrets.",
                 402: "OpenRouter says the account has no credit for this request (HTTP 402). Nothing was charged.",
                 404: f"OpenRouter has no model '{self.options.model}' that fits this request (HTTP 404).",
                 429: "OpenRouter's rate limit was reached (HTTP 429). Free models allow only a few requests a "
                      "minute: wait a minute and try again."}
        text = plain.get(status, f"OpenRouter returned HTTP {status}.")
        return f"{text} {detail}".strip() if detail else text

    # -- public ----------------------------------------------------------------------------------------------
    def list_models(self) -> list[ModelInfo]:
        """The public model list (sent without the key)."""
        return parse_models(self._call("GET", "/models", None, 30, with_key=False))

    def generate(self, request: GenerationRequest) -> GenerationResult:
        """One answer. A free request that failed for a passing reason is sent once more; a paid one never is, because a
        failed answer may still have been charged."""
        try:
            return self._generate(request)
        except _Transient:
            if not self.options.free_only:
                raise
            time.sleep(RETRY_SECONDS)
            return self._generate(request)

    def _generate(self, request: GenerationRequest) -> GenerationResult:
        max_tokens = min(request.max_output_tokens or self.options.max_output_tokens, self.options.max_output_tokens)
        body: dict[str, object] = {
            "model": self.options.model,
            "messages": [{"role": "system", "content": request.system},
                         {"role": "user", "content": request.prompt}],
            "max_tokens": max_tokens,
            "temperature": self.options.temperature,
            "stream": False,
            "usage": {"include": True},  # ask OpenRouter to report the real cost
        }
        if self.options.free_only:
            # Only endpoints that cost nothing; no fallback models, so no paid model can be used instead.
            body["provider"] = {"max_price": {"prompt": 0, "completion": 0, "request": 0}}
        payload = self._call("POST", "/chat/completions", body, self.options.timeout_seconds, with_key=True)
        choices = payload.get("choices")
        message = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(
            choices[0], dict) else None
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise _Transient("OpenRouter returned an empty answer.")
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}

        def _count(key: str) -> int | None:
            value = usage.get(key)
            return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

        cost = _price(usage.get("cost"))
        details: dict[str, object] = {"requested_model": self.options.model, "cost_confirmed": cost is not None,
                                      "confirmed_cost_usd": None if cost is None else format(cost, "f")}
        finish = choices[0].get("finish_reason")
        if finish:
            details["finish_reason"] = str(finish)[:50]
        if finish == "length":
            details["truncated"] = True
        used = payload.get("model") if isinstance(payload.get("model"), str) else self.options.model
        return GenerationResult(
            text=text.strip(), provider=ProviderKind.OPENROUTER, model=used[:200],
            input_tokens=_count("prompt_tokens"), output_tokens=_count("completion_tokens"),
            cost_microusd=0 if cost is None else int((cost * MICRO).to_integral_value(rounding="ROUND_CEILING")),
            details=details,
        )
