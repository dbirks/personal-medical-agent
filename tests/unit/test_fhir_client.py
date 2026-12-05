"""Offline unit tests for FhirClient pagination, trusted-host checks, Retry-After, and binary cap."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

import httpx
import respx
from pydantic import SecretStr

from health_research.connectors.fhir.client import FhirClient, redact_url
from health_research.connectors.fhir.secrets import TokenSet
from health_research.ids import utcnow

FHIR_BASE = "https://fhir.example.test/interconnect-fhir-oauth/api/FHIR/R4"
ACCESS_SECRET = "BearerSecretAccessTokenValue12345"


def _make_tokens(*, expired: bool = False) -> TokenSet:
    delta = timedelta(minutes=-5) if expired else timedelta(minutes=30)
    return TokenSet(
        access_token=SecretStr(ACCESS_SECRET),
        refresh_token=SecretStr("RefreshSecretTokenValue987"),
        expires_at=(utcnow() + delta).isoformat(timespec="milliseconds"),
        scope="launch/patient patient/Observation.rs",
        patient="pat_testy_mcfixture",
        issuer=FHIR_BASE,
    )


def _bundle(ids: list[str], next_url: str | None = None) -> dict:
    links = [{"relation": "self", "url": f"{FHIR_BASE}/Observation"}]
    if next_url is not None:
        links.append({"relation": "next", "url": next_url})
    return {
        "resourceType": "Bundle",
        "type": "searchset",
        "link": links,
        "entry": [{"resource": {"resourceType": "Observation", "id": rid}} for rid in ids],
    }


async def test_search_follows_next_across_three_pages() -> None:
    p1_url = f"{FHIR_BASE}/Observation?patient=pat_1&_count=2"
    p2_url = f"{FHIR_BASE}/Observation?_getpages=cursor2&_getpagesoffset=2"
    p3_url = f"{FHIR_BASE}/Observation?_getpages=cursor3&_getpagesoffset=4"

    with respx.mock(assert_all_called=True) as mock:
        r1 = mock.get(p1_url).mock(
            return_value=httpx.Response(
                200,
                json=_bundle(["obs-1", "obs-2"], next_url=p2_url),
                headers={"content-type": "application/fhir+json; charset=utf-8"},
            )
        )
        r2 = mock.get(p2_url).mock(
            return_value=httpx.Response(
                200,
                json=_bundle(["obs-3", "obs-4"], next_url=p3_url),
                headers={"content-type": "application/fhir+json"},
            )
        )
        r3 = mock.get(p3_url).mock(
            return_value=httpx.Response(
                200,
                json=_bundle(["obs-5"], next_url=None),
                headers={"content-type": "application/fhir+json"},
            )
        )

        async with httpx.AsyncClient() as http:
            client = FhirClient(http, FHIR_BASE, _make_tokens())
            pages = [page async for page in client.search("Observation", {"patient": "pat_1", "_count": "2"})]

    assert [p.status for p in pages] == [200, 200, 200]
    assert all(p.error is None for p in pages)
    assert pages[0].media_type == "application/fhir+json"
    assert pages[0].next_url == p2_url
    assert pages[2].next_url is None
    assert json.loads(pages[1].raw_bytes)["entry"][0]["resource"]["id"] == "obs-3"
    assert r1.calls[0].request.headers["authorization"] == f"Bearer {ACCESS_SECRET}"
    assert r2.called and r3.called


async def test_search_refuses_untrusted_next_host_without_sending_auth() -> None:
    p1_url = f"{FHIR_BASE}/Observation"
    evil_url = "https://evil.attacker.test/steal?token=abc"

    with respx.mock(assert_all_called=False) as mock:
        p1_route = mock.route(method="GET", url__eq=p1_url).mock(
            return_value=httpx.Response(200, json=_bundle(["obs-1"], next_url=evil_url))
        )
        evil_route = mock.route(method="GET", url__eq=evil_url).mock(
            return_value=httpx.Response(200, json={})
        )

        async with httpx.AsyncClient() as http:
            client = FhirClient(http, FHIR_BASE, _make_tokens())
            pages = [page async for page in client.search("Observation")]

    assert p1_route.called
    assert not evil_route.called
    assert len(pages) == 2
    assert pages[0].status == 200
    assert pages[1].status == 0
    assert pages[1].error is not None and "Untrusted host" in pages[1].error
    assert ACCESS_SECRET not in pages[1].error
    assert "token=REDACTED" in pages[1].url_redacted


async def test_search_detects_repeated_next_pagination_loop() -> None:
    p1_url = f"{FHIR_BASE}/Condition"
    p2_url = f"{FHIR_BASE}/Condition?cursor=same"

    with respx.mock(assert_all_called=True) as mock:
        mock.route(method="GET", url__eq=p1_url).mock(
            return_value=httpx.Response(200, json=_bundle(["cond-1"], next_url=p2_url))
        )
        p2_route = mock.route(method="GET", url__eq=p2_url).mock(
            return_value=httpx.Response(200, json=_bundle(["cond-2"], next_url=p2_url))
        )

        async with httpx.AsyncClient() as http:
            client = FhirClient(http, FHIR_BASE, _make_tokens())
            pages = [page async for page in client.search("Condition")]

    assert p2_route.call_count == 1
    assert len(pages) == 3
    assert pages[0].error is None and pages[1].error is None
    assert pages[2].status == 0
    assert pages[2].error == "pagination loop"


async def test_a04_page2_500_keeps_page1_and_yields_error_page() -> None:
    p1_url = f"{FHIR_BASE}/Observation"
    p2_url = f"{FHIR_BASE}/Observation?page=2"
    p3_url = f"{FHIR_BASE}/Observation?page=3"

    with respx.mock(assert_all_called=False) as mock:
        p1_route = mock.route(method="GET", url__eq=p1_url).mock(
            return_value=httpx.Response(200, json=_bundle(["obs-1"], next_url=p2_url))
        )
        p2_route = mock.route(method="GET", url__eq=p2_url).mock(
            return_value=httpx.Response(500, json={"resourceType": "OperationOutcome"})
        )
        p3_route = mock.route(method="GET", url__eq=p3_url).mock(
            return_value=httpx.Response(200, json=_bundle(["obs-3"]))
        )

        async with httpx.AsyncClient() as http:
            client = FhirClient(http, FHIR_BASE, _make_tokens())
            pages = [page async for page in client.search("Observation")]

    assert p1_route.called and p2_route.called
    assert not p3_route.called
    assert len(pages) == 2
    assert pages[0].status == 200 and pages[0].error is None
    assert json.loads(pages[0].raw_bytes)["entry"][0]["resource"]["id"] == "obs-1"
    assert pages[1].status == 500
    assert pages[1].error is not None and "HTTP 500" in pages[1].error
    assert ACCESS_SECRET not in pages[1].error


async def test_retry_after_honored_and_capped(monkeypatch) -> None:
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    url = f"{FHIR_BASE}/Patient/pat_1"

    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(url).mock(
            side_effect=[
                httpx.Response(429, headers={"Retry-After": "12"}),
                httpx.Response(503, headers={"Retry-After": "180"}),
                httpx.Response(200, json={"resourceType": "Patient", "id": "pat_1"}),
            ]
        )
        async with httpx.AsyncClient() as http:
            client = FhirClient(http, FHIR_BASE, _make_tokens())
            page = await client.read("Patient", "pat_1")

    assert route.call_count == 3
    assert sleeps == [12.0, 60.0]
    assert page.status == 200
    assert page.error is None


async def test_timeout_and_binary_fetch_checks() -> None:
    obs_url = f"{FHIR_BASE}/Observation/obs_timeout"
    bin_url = f"{FHIR_BASE}/Binary/doc_1"
    big_url = f"{FHIR_BASE}/Binary/doc_huge"
    untrusted_bin = "https://cdn.other.test/Binary/doc_1"

    with respx.mock(assert_all_called=False) as mock:
        mock.route(method="GET", url__eq=obs_url).mock(side_effect=httpx.ReadTimeout("timed out"))
        bin_route = mock.route(method="GET", url__eq=bin_url).mock(
            return_value=httpx.Response(
                200,
                content=b"%PDF-1.4 synthetic",
                headers={"content-type": "application/pdf"},
            )
        )
        mock.route(method="GET", url__eq=big_url).mock(
            return_value=httpx.Response(
                200,
                content=b"x",
                headers={"content-type": "application/pdf", "content-length": str(51 * 1024 * 1024)},
            )
        )
        untrusted_route = mock.route(method="GET", url__eq=untrusted_bin).mock(
            return_value=httpx.Response(200, content=b"bad")
        )

        async with httpx.AsyncClient() as http:
            client = FhirClient(http, FHIR_BASE, _make_tokens())
            timeout_page = await client.read("Observation", "obs_timeout")
            bin_page = await client.fetch_binary(bin_url)
            big_page = await client.fetch_binary(big_url)
            bad_host_page = await client.fetch_binary(untrusted_bin)

    assert timeout_page.status == 0
    assert timeout_page.error is not None and "timeout" in timeout_page.error.lower()

    assert bin_page.status == 200
    assert bin_page.raw_bytes == b"%PDF-1.4 synthetic"
    assert bin_page.media_type == "application/pdf"
    assert bin_route.calls[0].request.headers["accept"] == "application/octet-stream, */*"

    assert big_page.error is not None and "50 MB" in big_page.error
    assert big_page.raw_bytes == b""

    assert not untrusted_route.called
    assert bad_host_page.status == 0
    assert bad_host_page.error is not None and "Untrusted host" in bad_host_page.error


def test_url_redaction_and_token_expired() -> None:
    redacted = redact_url(
        "https://user:pw@fhir.example.test/R4/Observation?patient=123&access_token=abc&X-Amz-Signature=sig9&_count=50"
    )
    assert "user:pw" not in redacted
    assert "patient=123" in redacted
    assert "_count=50" in redacted
    assert "access_token=REDACTED" in redacted
    assert "X-Amz-Signature=REDACTED" in redacted
    assert "abc" not in redacted and "sig9" not in redacted

    client_valid = FhirClient(httpx.AsyncClient(), FHIR_BASE, _make_tokens(expired=False))
    client_expired = FhirClient(httpx.AsyncClient(), FHIR_BASE, _make_tokens(expired=True))
    assert client_valid.token_expired() is False
    assert client_expired.token_expired() is True


async def test_binary_stream_size_cap_and_retry_exhaustion(monkeypatch) -> None:
    async def no_sleep(_: float) -> None:
        return None

    async def huge_chunks():
        chunk = b"a" * (1024 * 1024)
        for _ in range(51):
            yield chunk

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    big_stream_url = f"{FHIR_BASE}/Binary/stream_huge"
    throttled_url = f"{FHIR_BASE}/Patient/pat_busy"

    with respx.mock(assert_all_called=True) as mock:
        mock.route(method="GET", url__eq=big_stream_url).mock(
            return_value=httpx.Response(
                200,
                stream=huge_chunks(),
                headers={"content-type": "application/octet-stream"},
            )
        )
        busy_route = mock.route(method="GET", url__eq=throttled_url).mock(
            return_value=httpx.Response(429, headers={"Retry-After": "1"})
        )

        async with httpx.AsyncClient() as http:
            client = FhirClient(http, FHIR_BASE, _make_tokens())
            big_page = await client.fetch_binary(big_stream_url)
            busy_page = await client.read("Patient", "pat_busy")

    assert big_page.error is not None and "50 MB" in big_page.error
    assert big_page.raw_bytes == b""
    assert busy_route.call_count == 4
    assert busy_page.status == 429
    assert busy_page.error is not None and "3 retries" in busy_page.error
