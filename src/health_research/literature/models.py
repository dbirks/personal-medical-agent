from __future__ import annotations

import asyncio
import re
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Literal

import httpx
from pydantic import Field

from health_research.domain.common import AccessLevel, Strict


def extract_trial_ids(*texts: str | None) -> list[str]:
    pattern = r"\b(?:NCT\d{8}|ISRCTN\d{8}|ACTRN\d{14}|\d{4}-\d{6}-\d{2})\b"
    return sorted(
        {match.upper() for text in texts if text for match in re.findall(pattern, text, re.IGNORECASE)}
    )


class ExternalIds(Strict):
    doi: str | None = None
    pmid: str | None = None
    pmcid: str | None = None
    trial_registrations: list[str] = Field(default_factory=list)


class PublicationMetadata(Strict):
    provider: Literal["europepmc", "pubmed", "crossref", "fixture"]
    ids: ExternalIds
    title: str
    authors: list[str]
    journal: str | None
    year: int | None
    publication_types: list[str]
    abstract: str | None
    is_open_access: bool | None
    full_text_available: bool
    license: str | None


class SearchHit(Strict):
    handle: str
    metadata: PublicationMetadata
    rank: int


class SearchResult(Strict):
    query: str
    provider: str
    hits: list[SearchHit]
    total: int | None
    next_cursor: str | None
    searched_at: str
    limitations: list[str]


class StatusCheck(Strict):
    checked_at: str
    provider: str
    outcome: Literal["known_update", "no_update_reported", "unknown"]
    updates: list[dict]


class FullText(Strict):
    provider: str
    ids: ExternalIds
    media_type: str
    data: bytes
    access_level: AccessLevel


class ProviderError(Exception):
    def __init__(
        self,
        kind: Literal["rate_limited", "unavailable", "not_found", "bad_response", "blocked"],
        message: str = "",
    ):
        self.kind = kind
        super().__init__(message or kind)


class HTTPProvider:
    def __init__(
        self, client: httpx.AsyncClient, base_url: str, *, interval: float = 0.34, known_identifiers=()
    ):
        self.client, self.base_url = client, base_url.rstrip("/")
        self.interval, self.known_identifiers = interval, tuple(known_identifiers)
        self._lock = asyncio.Semaphore(1)
        self._last = 0.0

    def guard(self, value: str) -> str:
        from health_research.literature.privacy import check_outbound_query

        decision = check_outbound_query(value, known_identifiers=self.known_identifiers)
        if not decision.allowed:
            raise ProviderError("blocked", "; ".join(decision.reasons))
        return decision.sanitized

    async def request(self, path: str, params: dict | None = None) -> httpx.Response:
        async with self._lock:
            for attempt in range(2):
                await asyncio.sleep(max(0, self.interval - (time.monotonic() - self._last)))
                try:
                    response = await self.client.get(f"{self.base_url}/{path.lstrip('/')}", params=params)
                except httpx.RequestError as exc:
                    raise ProviderError("unavailable", "provider request failed") from exc
                finally:
                    self._last = time.monotonic()
                if response.status_code in (429, 503):
                    if attempt == 0:
                        value = response.headers.get("Retry-After", "0")
                        try:
                            delay = float(value)
                        except ValueError:
                            try:
                                delay = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
                            except ValueError, TypeError, OverflowError:
                                delay = 0
                        await asyncio.sleep(max(0, min(30, delay)))
                        continue
                    raise ProviderError("rate_limited" if response.status_code == 429 else "unavailable")
                if response.status_code == 404:
                    raise ProviderError("not_found")
                if response.is_error:
                    raise ProviderError("unavailable")
                return response
        raise ProviderError("unavailable")


def json_response(response: httpx.Response) -> dict:
    try:
        value = response.json()
        if not isinstance(value, dict):
            raise ProviderError("bad_response")
        return value
    except ValueError as exc:
        raise ProviderError("bad_response") from exc
