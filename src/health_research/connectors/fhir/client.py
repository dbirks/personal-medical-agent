"""Read-only FHIR R4 HTTP client with trusted-host checks, safe pagination, and retry handling."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import httpx

from health_research.connectors.fhir.secrets import TokenSet
from health_research.connectors.fhir.smart import validate_fhir_url
from health_research.domain.common import Strict
from health_research.ids import utcnow

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_PATH_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_MAX_BINARY_BYTES = 50 * 1024 * 1024  # 50 MB
_MAX_RETRIES = 3
_MAX_RETRY_AFTER_S = 60.0
_MAX_REDIRECTS = 3

_SENSITIVE_EXACT_KEYS = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "code",
        "state",
        "client_secret",
        "secret",
        "password",
        "passwd",
        "pwd",
        "apikey",
        "api_key",
        "key",
        "auth",
        "authorization",
        "sig",
        "signature",
        "credential",
        "session",
        "session_id",
        "x-amz-signature",
        "x-amz-credential",
        "x-amz-security-token",
    }
)
_SENSITIVE_SUBSTRINGS = (
    "token",
    "secret",
    "password",
    "apikey",
    "api_key",
    "signature",
    "credential",
    "authorization",
)


def _is_sensitive_param(name: str) -> bool:
    lowered = name.lower()
    if lowered in _SENSITIVE_EXACT_KEYS:
        return True
    return any(part in lowered for part in _SENSITIVE_SUBSTRINGS)


def redact_url(url: str) -> str:
    """Strip userinfo and redact sensitive query parameter values."""
    parsed = urlparse(url)
    netloc = parsed.netloc
    if parsed.username is not None or parsed.password is not None:
        host = parsed.hostname or ""
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        netloc = f"{host}:{parsed.port}" if parsed.port else host

    if parsed.query:
        pairs = parse_qsl(parsed.query, keep_blank_values=True)
        redacted_pairs = [(k, "REDACTED" if _is_sensitive_param(k) else v) for k, v in pairs]
        query = urlencode(redacted_pairs)
    else:
        query = ""

    return urlunparse(parsed._replace(netloc=netloc, query=query))


def _parse_retry_after(header_value: str | None) -> float:
    if not header_value:
        return 1.0
    text = header_value.strip()
    try:
        delay = float(text)
    except ValueError:
        try:
            target = parsedate_to_datetime(text)
        except TypeError, ValueError:
            return 1.0
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        delay = (target - utcnow()).total_seconds()
    return max(0.0, min(delay, _MAX_RETRY_AFTER_S))


def _media_type(resp: httpx.Response) -> str | None:
    raw = resp.headers.get("content-type")
    if not raw:
        return None
    return raw.split(";", 1)[0].strip().lower() or None


def _extract_next_url(raw_bytes: bytes, current_url: str) -> tuple[str | None, str | None]:
    """Return ``(next_url, parse_error)`` from a FHIR Bundle JSON payload."""
    try:
        payload = json.loads(raw_bytes)
    except ValueError:
        return None, "Invalid JSON in FHIR response"
    if not isinstance(payload, dict):
        return None, "FHIR response is not a JSON object"
    links = payload.get("link")
    if not isinstance(links, list):
        return None, None
    for link in links:
        if not isinstance(link, dict):
            continue
        if link.get("relation") == "next":
            raw_next = link.get("url")
            if isinstance(raw_next, str) and raw_next.strip():
                return urljoin(current_url, raw_next.strip()), None
    return None, None


class FetchedPage(Strict):
    url_redacted: str
    status: int
    raw_bytes: bytes
    media_type: str | None = None
    next_url: str | None = None
    error: str | None = None


class FhirClient:
    """Read-only FHIR R4 client enforcing host allowlisting, safe pagination, and token hygiene."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        fhir_base: str,
        tokens: TokenSet,
        *,
        trusted_hosts: set[str] | None = None,
        max_pages: int = 1000,
    ) -> None:
        if max_pages < 1:
            raise ValueError("max_pages must be >= 1")
        validated_base = validate_fhir_url(fhir_base, label="fhir_base").rstrip("/")
        base_host = urlparse(validated_base).hostname
        assert base_host is not None
        self.http = http
        self.fhir_base = validated_base
        self.tokens = tokens
        self.trusted_hosts = (
            {h.lower() for h in trusted_hosts} if trusted_hosts is not None else {base_host.lower()}
        )
        self.max_pages = max_pages

    def token_expired(self, *, skew_seconds: int = 0) -> bool:
        """Return True if the current access token is expired (within ``skew_seconds``)."""
        try:
            expires_at = datetime.fromisoformat(self.tokens.expires_at)
        except ValueError:
            return True
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        return utcnow() + timedelta(seconds=skew_seconds) >= expires_at

    def _sanitize_error(self, message: str) -> str:
        secret = self.tokens.access_token.get_secret_value()
        sanitized = message.replace(secret, "[REDACTED]") if secret else message
        if self.tokens.refresh_token is not None:
            rt = self.tokens.refresh_token.get_secret_value()
            if rt:
                sanitized = sanitized.replace(rt, "[REDACTED]")
        return sanitized

    def _check_trusted_url(self, url: str) -> str | None:
        """Return an error string if ``url`` uses an unsafe scheme or untrusted host."""
        parsed = urlparse(url)
        host = parsed.hostname.lower() if parsed.hostname else None
        if not host or parsed.username is not None or parsed.password is not None:
            return f"Invalid URL host or credentials: {redact_url(url)}"
        if not (parsed.scheme == "https" or (parsed.scheme == "http" and host in _LOOPBACK_HOSTS)):
            return f"Untrusted scheme {parsed.scheme!r} for URL: {redact_url(url)}"
        if host not in self.trusted_hosts:
            return f"Untrusted host {host!r} for URL: {redact_url(url)}"
        return None

    async def _fetch_url(
        self,
        url: str,
        *,
        accept: str,
        max_bytes: int | None = None,
    ) -> tuple[int, bytes, str | None, str | None]:
        """Execute a GET with trusted-host checks, 429/503 Retry-After, and optional size limit.

        Returns ``(status, raw_bytes, media_type, error)``.
        """
        current_url = url
        redirects = 0
        retries = 0

        while True:
            trust_err = self._check_trusted_url(current_url)
            if trust_err is not None:
                return 0, b"", None, trust_err

            headers = {
                "Authorization": f"Bearer {self.tokens.access_token.get_secret_value()}",
                "Accept": accept,
            }

            try:
                if max_bytes is None:
                    resp = await self.http.get(current_url, headers=headers, follow_redirects=False)
                    raw_bytes = resp.content
                    status = resp.status_code
                    mtype = _media_type(resp)
                    resp_headers = resp.headers
                else:
                    async with self.http.stream(
                        "GET", current_url, headers=headers, follow_redirects=False
                    ) as resp:
                        status = resp.status_code
                        mtype = _media_type(resp)
                        resp_headers = resp.headers

                        if status in (301, 302, 303, 307, 308):
                            raw_bytes = b""
                        elif status in (429, 503):
                            await resp.aread()
                            raw_bytes = resp.content
                        else:
                            content_length = resp_headers.get("content-length")
                            if content_length is not None:
                                try:
                                    if int(content_length) > max_bytes:
                                        return (
                                            status,
                                            b"",
                                            mtype,
                                            f"Binary response exceeds {max_bytes // (1024 * 1024)} MB size limit",
                                        )
                                except ValueError:
                                    pass
                            buf = bytearray()
                            async for chunk in resp.aiter_bytes():
                                buf.extend(chunk)
                                if len(buf) > max_bytes:
                                    return (
                                        status,
                                        b"",
                                        mtype,
                                        f"Binary response exceeds {max_bytes // (1024 * 1024)} MB size limit",
                                    )
                            raw_bytes = bytes(buf)
            except httpx.TimeoutException:
                return 0, b"", None, f"Request timeout fetching {redact_url(current_url)}"
            except httpx.RequestError as exc:
                return 0, b"", None, self._sanitize_error(f"Request error: {exc}")

            if status in (301, 302, 303, 307, 308):
                location = resp_headers.get("location")
                if not location:
                    return status, raw_bytes, mtype, f"HTTP {status} redirect missing Location"
                if redirects >= _MAX_REDIRECTS:
                    return status, raw_bytes, mtype, "Too many redirects"
                current_url = urljoin(current_url, location)
                redirects += 1
                continue

            if status in (429, 503):
                if retries < _MAX_RETRIES:
                    delay = _parse_retry_after(resp_headers.get("retry-after"))
                    retries += 1
                    await asyncio.sleep(delay)
                    continue
                return (
                    status,
                    raw_bytes,
                    mtype,
                    f"HTTP {status} from {redact_url(current_url)} after {_MAX_RETRIES} retries",
                )

            if status < 200 or status >= 300:
                return status, raw_bytes, mtype, f"HTTP {status} fetching {redact_url(current_url)}"

            return status, raw_bytes, mtype, None

    async def search(
        self,
        resource_type: str,
        params: Mapping[str, Any] | Sequence[tuple[str, str]] | None = None,
    ) -> AsyncIterator[FetchedPage]:
        """Search a FHIR resource type and yield pages following ``Bundle.link[next]`` only."""
        if not _PATH_SEGMENT_RE.match(resource_type) or resource_type in {".", ".."}:
            raise ValueError(f"invalid resource_type: {resource_type!r}")

        base_url = f"{self.fhir_base}/{resource_type}"
        current_url: str | None = str(httpx.URL(base_url, params=params)) if params else base_url
        seen_urls: set[str] = set()
        page_count = 0

        while current_url is not None:
            if current_url in seen_urls:
                yield FetchedPage(
                    url_redacted=redact_url(current_url),
                    status=0,
                    raw_bytes=b"",
                    media_type=None,
                    next_url=None,
                    error="pagination loop",
                )
                return

            if page_count >= self.max_pages:
                yield FetchedPage(
                    url_redacted=redact_url(current_url),
                    status=0,
                    raw_bytes=b"",
                    media_type=None,
                    next_url=None,
                    error=f"max_pages limit ({self.max_pages}) exceeded",
                )
                return

            seen_urls.add(current_url)
            page_count += 1

            status, raw_bytes, mtype, error = await self._fetch_url(
                current_url,
                accept="application/fhir+json, application/json",
            )
            if error is not None:
                yield FetchedPage(
                    url_redacted=redact_url(current_url),
                    status=status,
                    raw_bytes=raw_bytes,
                    media_type=mtype,
                    next_url=None,
                    error=error,
                )
                return

            next_url, parse_err = _extract_next_url(raw_bytes, current_url)
            if parse_err is not None:
                yield FetchedPage(
                    url_redacted=redact_url(current_url),
                    status=status,
                    raw_bytes=raw_bytes,
                    media_type=mtype,
                    next_url=None,
                    error=parse_err,
                )
                return

            yield FetchedPage(
                url_redacted=redact_url(current_url),
                status=status,
                raw_bytes=raw_bytes,
                media_type=mtype,
                next_url=redact_url(next_url) if next_url else None,
                error=None,
            )
            current_url = next_url

    async def read(self, resource_type: str, id: str) -> FetchedPage:
        """Read a single FHIR resource by type and id."""
        if not _PATH_SEGMENT_RE.match(resource_type) or resource_type in {".", ".."}:
            raise ValueError(f"invalid resource_type: {resource_type!r}")
        if not _PATH_SEGMENT_RE.match(id) or id in {".", ".."}:
            raise ValueError(f"invalid resource id: {id!r}")

        url = f"{self.fhir_base}/{resource_type}/{id}"
        status, raw_bytes, mtype, error = await self._fetch_url(
            url,
            accept="application/fhir+json, application/json",
        )
        return FetchedPage(
            url_redacted=redact_url(url),
            status=status,
            raw_bytes=raw_bytes,
            media_type=mtype,
            next_url=None,
            error=error,
        )

    async def fetch_binary(
        self,
        url: str,
        *,
        accept: str = "application/octet-stream, */*",
    ) -> FetchedPage:
        """Fetch an attachment/Binary URL within ``trusted_hosts`` up to 50 MB."""
        status, raw_bytes, mtype, error = await self._fetch_url(
            url,
            accept=accept,
            max_bytes=_MAX_BINARY_BYTES,
        )
        return FetchedPage(
            url_redacted=redact_url(url),
            status=status,
            raw_bytes=raw_bytes,
            media_type=mtype,
            next_url=None,
            error=error,
        )


__all__ = ["FetchedPage", "FhirClient", "redact_url"]
