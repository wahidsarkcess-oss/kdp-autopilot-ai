"""Turn a model's raw answer into validated data, or refuse it with a clear reason."""

from __future__ import annotations

import json
import re

from pydantic import BaseModel, ValidationError

MAX_JSON_CHARS = 300_000
_FENCE = re.compile(r"^```[a-zA-Z0-9_-]*\s*\n(.*?)\n?```\s*$", re.S)


class ParseError(ValueError):
    """The answer could not be used. The message says why, for the owner."""


def extract_json(text: str) -> object:
    """Read the JSON object in an answer. Accepts a bare object or one ```json fenced block."""
    if not text or not text.strip():
        raise ParseError("The answer is empty.")
    text = text.strip()
    if len(text) > MAX_JSON_CHARS:
        raise ParseError("The answer is too long to be a structured reply.")
    fenced = _FENCE.match(text)
    if fenced:
        text = fenced.group(1).strip()
    if not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ParseError("The answer does not contain a JSON object. Ask for the reply in the JSON format shown.")
        text = text[start : end + 1]
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ParseError(
            f"The JSON in the answer is not valid (line {exc.lineno}, column {exc.colno}: {exc.msg}). "
            "It may have been cut off; ask again or paste the full answer."
        ) from None


def describe_validation_error(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors()[:8]:
        loc = " > ".join(str(x) for x in err["loc"])
        msg = err["msg"].removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc else msg)
    more = len(exc.errors()) - 8
    return "; ".join(parts) + (f"; and {more} more" if more > 0 else "")


def parse_model(text: str, schema: type[BaseModel]) -> BaseModel:
    data = extract_json(text)
    if not isinstance(data, dict):
        raise ParseError("The answer's JSON must be an object.")
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        raise ParseError(f"The answer does not match the required format: {describe_validation_error(exc)}") from None
