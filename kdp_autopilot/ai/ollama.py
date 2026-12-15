"""Optional local Ollama provider.

* Talks only to an Ollama server on this computer or a private network
  (localhost, 127.0.0.0/8, ::1, 10/8, 172.16/12, 192.168/16, fc00::/7). Any
  other host is refused, so this can never become a route to a paid cloud
  service. System proxies are bypassed for the same reason.
* Uses Python's standard library only (no extra dependency).
* Every failure (not installed, not running, model missing, timeout, bad
  reply) becomes ``ProviderUnavailable`` / ``ProviderError`` with a plain
  message, so the app degrades gracefully when Ollama is absent.

The network call goes through ``transport`` so tests use a fake and never
need a running Ollama.
"""

from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from kdp_autopilot.ai.base import (
    AIProvider,
    GenerationRequest,
    GenerationResult,
    ProviderError,
    ProviderKind,
    ProviderUnavailable,
)

MAX_RESPONSE_BYTES = 8 * 1024 * 1024

# transport(method, url, json_body_or_None, timeout_seconds) -> (http_status, body_bytes)
Transport = Callable[[str, str, dict | None, float], tuple[int, bytes]]


class OllamaOptions(BaseModel):
    """Model and generation settings the owner can change (stored in user_settings)."""

    model_config = ConfigDict(extra="forbid")

    model: str = Field(default="", max_length=200)
    context_length: int = Field(default=8192, ge=512, le=262_144)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    top_p: float = Field(default=0.9, gt=0.0, le=1.0)
    max_output_tokens: int = Field(default=4096, ge=64, le=32_768)
    timeout_seconds: int = Field(default=600, ge=5, le=3600)

    @field_validator("model")
    @classmethod
    def _clean_model(cls, value: str) -> str:
        value = value.strip()
        if value and not all(ch.isalnum() or ch in "._:-/" for ch in value):
            raise ValueError("model name may contain only letters, digits and . _ : - /")
        return value


def validate_base_url(url: str) -> str:
    """Return a clean base URL, or raise ProviderUnavailable if it is not a local/private address."""
    parts = urlsplit((url or "").strip())
    if parts.scheme not in ("http", "https"):
        raise ProviderUnavailable("The Ollama address must start with http:// or https://.")
    if parts.username or parts.password:
        raise ProviderUnavailable("The Ollama address must not contain a user name or password.")
    if parts.query or parts.fragment or parts.path.strip("/"):
        raise ProviderUnavailable("The Ollama address must be just the server, like http://localhost:11434.")
    host = (parts.hostname or "").lower()
    if not host:
        raise ProviderUnavailable("The Ollama address has no host.")
    if host != "localhost":
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            raise ProviderUnavailable(
                "Ollama must run on this computer or your private network. Use localhost or a private IP address."
            ) from None
        if not (ip.is_loopback or ip.is_private) or ip.is_unspecified or ip.is_link_local:
            raise ProviderUnavailable("Ollama must run on this computer or your private network.")
    try:
        port = parts.port
    except ValueError:
        raise ProviderUnavailable("The Ollama address has an invalid port.") from None
    netloc = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{netloc}{f':{port}' if port else ''}"


def urllib_transport(method: str, url: str, body: dict | None, timeout: float) -> tuple[int, bytes]:
    """Default transport: direct connection (no proxy), bounded response size."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as resp:  # noqa: S310 - host validated by validate_base_url
            return resp.status, resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(64_000) if exc.fp else b""


@dataclass(frozen=True)
class ConnectionReport:
    reachable: bool
    message: str
    version: str | None = None
    models: tuple[str, ...] = ()
    configured_model_available: bool | None = None


class OllamaProvider(AIProvider):
    kind = ProviderKind.OLLAMA
    is_external = False

    def __init__(self, base_url: str, options: OllamaOptions, transport: Transport | None = None) -> None:
        self.base_url = validate_base_url(base_url)
        self.options = options
        self._transport = transport or urllib_transport

    # -- low level -------------------------------------------------------------------
    def _call(self, method: str, path: str, body: dict | None, timeout: float) -> dict:
        url = self.base_url + path
        try:
            status, raw = self._transport(method, url, body, timeout)
        except TimeoutError:
            raise ProviderUnavailable(f"Ollama did not answer within {int(timeout)} seconds.") from None
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ProviderUnavailable(
                f"Ollama is not reachable at {self.base_url} ({reason}). Is Ollama installed and running?"
            ) from None
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderError("Ollama sent a reply larger than 8 MB; it was refused.")
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ProviderError(f"Ollama sent a reply that is not valid JSON (HTTP {status}).") from None
        if status == 404 and isinstance(payload, dict) and "model" in str(payload.get("error", "")):
            raise ProviderUnavailable(
                f"The model '{self.options.model}' is not installed in Ollama. "
                f"Run: ollama pull {self.options.model}"
            )
        if status >= 400:
            detail = payload.get("error") if isinstance(payload, dict) else None
            raise ProviderError(f"Ollama returned HTTP {status}{f': {detail}' if detail else ''}.")
        if not isinstance(payload, dict):
            raise ProviderError("Ollama sent an unexpected reply.")
        return payload

    # -- public ----------------------------------------------------------------------
    def list_models(self) -> list[str]:
        payload = self._call("GET", "/api/tags", None, 10)
        models = payload.get("models") or []
        names = [m.get("name") for m in models if isinstance(m, dict) and isinstance(m.get("name"), str)]
        return sorted(names)

    def test_connection(self) -> ConnectionReport:
        try:
            version = self._call("GET", "/api/version", None, 5).get("version")
            models = tuple(self.list_models())
        except ProviderError as exc:
            return ConnectionReport(False, str(exc))
        available = None
        if self.options.model:
            wanted = self.options.model
            available = any(m == wanted or m == f"{wanted}:latest" or m.split(":")[0] == wanted for m in models)
        if not models:
            message = "Ollama is running but has no models installed. Run: ollama pull <model>"
        elif self.options.model and not available:
            message = f"Ollama is running, but '{self.options.model}' is not installed."
        elif not self.options.model:
            message = "Ollama is running. Choose a model to use."
        else:
            message = f"Ollama is running and '{self.options.model}' is installed."
        return ConnectionReport(True, message, str(version) if version else None, models, available)

    def embed(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        """Embedding vectors from a local Ollama embedding model (used by the optional originality check)."""
        name = (model or self.options.model or "").strip()
        if not name:
            raise ProviderUnavailable("Choose an Ollama embedding model first.")
        if not texts:
            return []
        payload = self._call("POST", "/api/embed", {"model": name, "input": list(texts)}, self.options.timeout_seconds)
        vectors = payload.get("embeddings")
        if (not isinstance(vectors, list) or len(vectors) != len(texts)
                or not all(isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v) for v in vectors)):
            raise ProviderError("Ollama returned embeddings in an unexpected shape.")
        return [[float(x) for x in v] for v in vectors]

    def generate(self, request: GenerationRequest) -> GenerationResult:
        if not self.options.model:
            raise ProviderUnavailable("Choose an Ollama model in the AI provider settings first.")
        max_tokens = min(request.max_output_tokens or self.options.max_output_tokens, self.options.max_output_tokens)
        body = {
            "model": self.options.model,
            "system": request.system,
            "prompt": request.prompt,
            "stream": False,
            "options": {
                "num_ctx": self.options.context_length,
                "temperature": self.options.temperature,
                "top_p": self.options.top_p,
                "num_predict": max_tokens,
            },
        }
        payload = self._call("POST", "/api/generate", body, self.options.timeout_seconds)
        text = payload.get("response")
        if not isinstance(text, str) or not text.strip():
            raise ProviderError("Ollama returned an empty answer.")
        details: dict[str, object] = {}
        if payload.get("done_reason"):
            details["done_reason"] = payload.get("done_reason")
        if payload.get("done_reason") == "length":
            details["truncated"] = True

        def _count(key: str) -> int | None:
            value = payload.get(key)
            return value if isinstance(value, int) and value >= 0 else None

        return GenerationResult(
            text=text.strip(),
            provider=ProviderKind.OLLAMA,
            model=str(payload.get("model") or self.options.model),
            input_tokens=_count("prompt_eval_count"),
            output_tokens=_count("eval_count"),
            details=details,
        )
