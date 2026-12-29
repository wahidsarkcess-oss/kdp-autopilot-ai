"""Provider-neutral keyword mining from owner-supplied or licensed metrics.

Search volume is never guessed. The bundled CSV adapter accepts metrics the
owner exported from a provider; a licensed API can implement the same small
interface. Title density is measured against the titles captured for a niche.

Deterministic score (0..100):
  demand = min(log10(1 + monthly searches) / log10(10_001), 1) * 100
  scarcity = 100 / (1 + titles containing the phrase)
  opportunity = sqrt(demand * scarcity)

The 10,000-search scale is a documented normalization point, not a promise of
sales. The score is withheld when no competitor-title sample is available.
"""

from __future__ import annotations

import csv
import io
import math
import threading
import time
from collections import deque
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterable

import requests

from kdp_autopilot.files import UploadError, check_text_upload
from kdp_autopilot.quality.text import word_tokens

MAX_KEYWORD_BYTES = 2 * 1024 * 1024
MAX_KEYWORD_ROWS = 20_000
VOLUME_NORMALIZATION = 10_000
DATAFORSEO_MAX_CALLS_PER_MINUTE = 12
_DATAFORSEO_RECENT_CALLS: deque[float] = deque()
_DATAFORSEO_RATE_LOCK = threading.Lock()
KEYWORD_VOLUME_CAVEAT = "Volume is Google Ads data, not Amazon search volume. Use as directional signal only."


class KeywordDataError(ValueError):
    """Keyword source data is missing, malformed, or outside supported limits."""


class DataForSEOProviderError(KeywordDataError):
    """A safe, user-facing provider failure with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class KeywordMetric:
    phrase: str
    monthly_searches: int


@dataclass(frozen=True)
class KeywordOpportunity:
    phrase: str
    monthly_searches: int
    title_density: int | None
    title_density_percent: float | None
    competitor_title_count: int
    opportunity_score: float | None


class KeywordMetricsProvider(ABC):
    """A pluggable source of actual keyword metrics; implementations must not invent volume."""

    name = "provider"

    @abstractmethod
    def suggestions(self, seed: str) -> list[KeywordMetric]:
        """Return keyword phrases and the source's monthly search-volume observations."""


class CsvKeywordMetricsProvider(KeywordMetricsProvider):
    """Read an owner-exported keyword CSV with phrase and volume columns."""

    name = "owner_csv"

    def __init__(self, filename: str, data: bytes) -> None:
        try:
            checked = check_text_upload(filename, data, allowed_extensions={"csv"}, max_bytes=MAX_KEYWORD_BYTES)
        except UploadError as exc:
            raise KeywordDataError(str(exc)) from None
        self.filename = checked.filename
        self._rows = self._parse(checked.text)

    @staticmethod
    def _parse(text: str) -> list[KeywordMetric]:
        try:
            reader = csv.DictReader(io.StringIO(text, newline=""))
            fields = {str(name or "").strip().lower().replace(" ", "_"): name for name in (reader.fieldnames or [])}
            phrase_key = next((fields[k] for k in ("keyword", "phrase", "query", "search_term") if k in fields), None)
            volume_key = next((fields[k] for k in ("monthly_searches", "search_volume", "volume", "searches")
                               if k in fields), None)
            if phrase_key is None or volume_key is None:
                raise KeywordDataError("CSV needs a keyword/phrase column and a monthly_searches/search_volume column")
            out: list[KeywordMetric] = []
            seen: set[str] = set()
            for line, row in enumerate(reader, start=2):
                if line > MAX_KEYWORD_ROWS + 1:
                    raise KeywordDataError(f"CSV has more than {MAX_KEYWORD_ROWS:,} rows")
                phrase = " ".join((row.get(phrase_key) or "").split())
                raw_volume = (row.get(volume_key) or "").strip().replace(",", "")
                if not phrase and not raw_volume:
                    continue
                if not phrase:
                    raise KeywordDataError(f"Row {line}: keyword phrase is blank")
                if len(phrase) > 200:
                    raise KeywordDataError(f"Row {line}: keyword phrase is longer than 200 characters")
                if not raw_volume.isdigit():
                    raise KeywordDataError(f"Row {line}: monthly search volume must be a whole number")
                volume = int(raw_volume)
                key = " ".join(word_tokens(phrase))
                if not key:
                    raise KeywordDataError(f"Row {line}: keyword phrase has no searchable words")
                if key in seen:
                    raise KeywordDataError(f"Row {line}: duplicate keyword phrase '{phrase}'")
                seen.add(key)
                out.append(KeywordMetric(phrase=phrase, monthly_searches=volume))
            if not out:
                raise KeywordDataError("CSV has no keyword rows")
            return out
        except csv.Error as exc:
            raise KeywordDataError(f"CSV could not be read: {exc}") from None

    def suggestions(self, seed: str) -> list[KeywordMetric]:
        seed_tokens = tuple(word_tokens(seed))
        if not seed_tokens:
            raise KeywordDataError("Enter a seed keyword")
        return [row for row in self._rows if _contains_phrase(tuple(word_tokens(row.phrase)), seed_tokens)
                and len(word_tokens(row.phrase)) > len(seed_tokens)]


class DataForSEOKeywordProvider(KeywordMetricsProvider):
    """Live Google Ads keyword ideas via DataForSEO; credentials come from settings.

    Google Ads Live currently allows 12 requests/minute. Search volumes are
    Google estimates, not Amazon searches.
    """

    name = "dataforseo_google_ads"
    ENDPOINT = "https://api.dataforseo.com/v3/keywords_data/google_ads/keywords_for_keywords/live"

    def __init__(self, login: str | None, password: str | None, *, location_code: int = 2840,
                 language_code: str = "en", post=None) -> None:
        self.login = login.strip() if login else ""
        self.password = password if password else ""
        self.location_code = location_code
        self.language_code = language_code
        self._post = post or requests.post

    def suggestions(self, seed: str) -> list[KeywordMetric]:
        normalized = " ".join((seed or "").split())
        if not self.login or not self.password:
            raise DataForSEOProviderError("missing_credentials", "DataForSEO credentials are missing. Set "
                                          "KDP_DATAFORSEO_LOGIN and KDP_DATAFORSEO_PASSWORD, or use a provider CSV.")
        if not normalized:
            raise KeywordDataError("Enter a seed keyword")
        if len(normalized) > 80:
            raise KeywordDataError("DataForSEO seed keywords must be 80 characters or fewer")
        if any(ord(ch) > 127 for ch in normalized):
            raise KeywordDataError("DataForSEO Google Ads keywords must use supported ASCII characters")
        self._reserve_request_slot()
        payload = [{"keywords": [normalized], "location_code": self.location_code,
                    "language_code": self.language_code, "sort_by": "search_volume"}]
        try:
            response = self._post(self.ENDPOINT, json=payload, auth=(self.login, self.password), timeout=20)
            response.raise_for_status()
            data = response.json()
        except requests.Timeout:
            raise DataForSEOProviderError("timeout", "DataForSEO timed out after 20 seconds. The provider is "
                                          "unavailable right now; try again later.") from None
        except requests.HTTPError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in (401, 403):
                raise DataForSEOProviderError("invalid_credentials", f"DataForSEO rejected the configured "
                                              f"credentials (HTTP {status}). Check the provider login and password.") from None
            status_text = f"HTTP {status}" if isinstance(status, int) else "an HTTP error"
            raise DataForSEOProviderError("provider_unavailable", f"DataForSEO returned {status_text}. Try "
                                          "again later or use a provider CSV.") from None
        except requests.RequestException as exc:
            raise DataForSEOProviderError("provider_unavailable", f"DataForSEO request failed "
                                          f"({exc.__class__.__name__}). Check connectivity and try again.") from None
        except (ValueError, TypeError) as exc:
            raise DataForSEOProviderError("invalid_response", f"DataForSEO returned invalid JSON "
                                          f"({exc.__class__.__name__}).") from None

        if not isinstance(data, dict) or data.get("status_code") != 20000:
            raise DataForSEOProviderError("provider_error", "DataForSEO rejected the keyword request. Check "
                                          "the seed and provider account, then try again.")
        tasks = data.get("tasks")
        if not isinstance(tasks, list) or not tasks or not isinstance(tasks[0], dict):
            raise DataForSEOProviderError("invalid_response", "DataForSEO returned no keyword task results.")
        task = tasks[0]
        if task.get("status_code", 20000) != 20000:
            raise DataForSEOProviderError("provider_error", "DataForSEO keyword task failed. Check the seed "
                                          "and provider account, then try again.")
        results = task.get("result")
        if not isinstance(results, list):
            raise DataForSEOProviderError("invalid_response", "DataForSEO returned no keyword suggestions for "
                                          "this seed.")
        seed_tokens = tuple(word_tokens(normalized))
        metrics = []
        for row in results:
            if not isinstance(row, dict):
                continue
            phrase = " ".join(str(row.get("keyword") or "").split())
            volume = row.get("search_volume")
            if (not phrase or isinstance(volume, bool) or not isinstance(volume, int) or volume < 0
                    or len(word_tokens(phrase)) <= len(seed_tokens)
                    or not _contains_phrase(tuple(word_tokens(phrase)), seed_tokens)):
                continue
            metrics.append(KeywordMetric(phrase, volume))
        return metrics

    @staticmethod
    def _reserve_request_slot() -> None:
        now = time.monotonic()
        with _DATAFORSEO_RATE_LOCK:
            while _DATAFORSEO_RECENT_CALLS and now - _DATAFORSEO_RECENT_CALLS[0] >= 60:
                _DATAFORSEO_RECENT_CALLS.popleft()
            if len(_DATAFORSEO_RECENT_CALLS) >= DATAFORSEO_MAX_CALLS_PER_MINUTE:
                raise DataForSEOProviderError("rate_limited", "DataForSEO rate limit reached (12 requests per "
                                              "minute). Wait before retrying.")
            _DATAFORSEO_RECENT_CALLS.append(now)


def _contains_phrase(haystack: tuple[str, ...], needle: tuple[str, ...]) -> bool:
    return bool(needle) and any(haystack[i:i + len(needle)] == needle for i in range(len(haystack) - len(needle) + 1))


def mine_keywords(seed: str, provider: KeywordMetricsProvider,
                  competitor_titles: Iterable[str]) -> list[KeywordOpportunity]:
    """Score provider-supplied long-tail phrases against captured competitor titles."""
    seed = " ".join((seed or "").split())
    if not word_tokens(seed):
        raise KeywordDataError("Enter a seed keyword")
    titles = [tuple(word_tokens(title)) for title in competitor_titles if word_tokens(title)]
    rows = provider.suggestions(seed)
    opportunities: list[KeywordOpportunity] = []
    seen: set[str] = set()
    for metric in rows:
        tokens = tuple(word_tokens(metric.phrase))
        if len(tokens) <= len(word_tokens(seed)):
            continue
        key = " ".join(tokens)
        if key in seen:
            continue
        seen.add(key)
        density = sum(_contains_phrase(title, tokens) for title in titles) if titles else None
        density_percent = round(100 * density / len(titles), 1) if density is not None else None
        if density is None:
            score = None
        else:
            demand = min(math.log10(1 + metric.monthly_searches) / math.log10(VOLUME_NORMALIZATION + 1), 1.0)
            scarcity = 1 / (1 + density)
            score = round(100 * math.sqrt(demand * scarcity), 1)
        opportunities.append(KeywordOpportunity(metric.phrase, metric.monthly_searches, density, density_percent,
                                                len(titles), score))
    return sorted(opportunities, key=lambda x: (x.opportunity_score is None, -(x.opportunity_score or 0),
                                                -x.monthly_searches, x.title_density or 0, x.phrase.casefold()))
