import json
from pathlib import Path

import httpx
import pytest
import respx

from health_research.literature.crossref import CrossrefProvider
from health_research.literature.europepmc import EuropePMCProvider
from health_research.literature.models import ExternalIds, ProviderError
from health_research.literature.pubmed import PubMedProvider
from health_research.literature.service import FixtureProvider, LiteratureService

RECORDINGS = Path("fixtures/literature/recorded")


def data(name):
    return (RECORDINGS / name).read_bytes()


@respx.mock
async def test_europepmc_search_and_full_text():
    respx.get("https://epmc/search").mock(
        return_value=httpx.Response(200, content=data("europepmc_search.json"))
    )
    search = json.loads(data("europepmc_search.json"))
    item = next(x for x in search["resultList"]["result"] if x.get("pmcid") and x.get("isOpenAccess") == "Y")
    respx.get(f"https://epmc/{item['pmcid']}/fullTextXML").mock(
        return_value=httpx.Response(200, content=data("europepmc_fulltext.xml"))
    )
    async with httpx.AsyncClient() as client:
        provider = EuropePMCProvider(client, "https://epmc", interval=0)
        result = await provider.search("seasonal allergic rhinitis cough")
        assert len(result.hits) == 5 and result.next_cursor
        # Metadata resolution is separately replayed with the selected OA item.
        respx.get("https://epmc/search").mock(
            return_value=httpx.Response(200, json={"resultList": {"result": [item]}})
        )
        text = await provider.full_text(ExternalIds(pmcid=item["pmcid"]))
        assert text and text.access_level == "full_text" and b"<article" in text.data


@respx.mock
async def test_pubmed_search_and_abstract():
    respx.get("https://ncbi/esearch.fcgi").mock(
        return_value=httpx.Response(200, content=data("pubmed_search.json"))
    )
    respx.get("https://ncbi/esummary.fcgi").mock(
        return_value=httpx.Response(200, content=data("pubmed_summary.json"))
    )
    respx.get("https://ncbi/efetch.fcgi").mock(
        return_value=httpx.Response(200, content=data("pubmed_fetch.xml"))
    )
    async with httpx.AsyncClient() as client:
        provider = PubMedProvider(client, "https://ncbi", interval=0)
        result = await provider.search("metformin vitamin b12 deficiency", limit=3)
        assert len(result.hits) == 3 and result.next_cursor == "3"
        text = await provider.full_text(result.hits[0].metadata.ids)
        assert text and text.access_level == "abstract"


@respx.mock
async def test_crossref_status_and_retry():
    route = respx.get(url__regex=r"https://cross/works/.*").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, content=data("crossref_retracted.json")),
            httpx.Response(200, content=data("crossref_normal.json")),
        ]
    )
    async with httpx.AsyncClient() as client:
        provider = CrossrefProvider(client, "https://cross", interval=0)
        result = await provider.status("10.1016/S0140-6736(97)11096-0")
        assert result.outcome == "known_update" and any(x["type"] == "retraction" for x in result.updates)
        assert (await provider.status("10.1038/nature12373")).outcome == "no_update_reported"
        assert route.call_count == 3


async def test_service_fixture_and_disabled():
    fixture = FixtureProvider("fixtures/literature/fictional")
    service = LiteratureService({"one": fixture, "two": fixture}, True)
    result = await service.search("Fictionalol")
    assert len(result.hits) == 3
    text = await fixture.full_text(result.hits[0].metadata.ids)
    assert text and b"fictional" in text.data.lower()
    with pytest.raises(ProviderError, match="external literature disabled"):
        await LiteratureService({}, False).search("anything")


@pytest.mark.parametrize(
    ("provider_type", "method", "argument"),
    [
        (EuropePMCProvider, "search", "Testy McFixture"),
        (EuropePMCProvider, "metadata", "Testy McFixture"),
        (EuropePMCProvider, "full_text", ExternalIds(pmcid="Testy McFixture")),
        (PubMedProvider, "search", "Testy McFixture"),
        (PubMedProvider, "metadata", "Testy McFixture"),
        (PubMedProvider, "full_text", ExternalIds(pmid="Testy McFixture")),
        (CrossrefProvider, "search", "Testy McFixture"),
        (CrossrefProvider, "metadata", "Testy McFixture"),
        (CrossrefProvider, "full_text", ExternalIds(doi="Testy McFixture")),
        (CrossrefProvider, "status", "Testy McFixture"),
    ],
)
@respx.mock
async def test_provider_methods_block_before_http(provider_type, method, argument):
    route = respx.get(url__regex=r"https://provider/.*").mock(return_value=httpx.Response(200, json={}))
    async with httpx.AsyncClient() as client:
        provider = provider_type(
            client, "https://provider", interval=0, known_identifiers=["Testy McFixture"]
        )
        with pytest.raises(ProviderError) as exc:
            await getattr(provider, method)(argument)
    assert exc.value.kind == "blocked"
    assert "contains a known identifier" in str(exc.value)
    assert not route.called


@respx.mock
async def test_europepmc_cursor_round_trip():
    route = respx.get("https://epmc/search").mock(
        side_effect=[
            httpx.Response(200, json={"nextCursorMark": "AoII", "resultList": {"result": []}}),
            httpx.Response(200, json={"nextCursorMark": "AoIJ", "resultList": {"result": []}}),
        ]
    )
    async with httpx.AsyncClient() as client:
        provider = EuropePMCProvider(client, "https://epmc", interval=0)
        first = await provider.search("cough")
        second = await provider.search("cough", cursor=first.next_cursor)
    assert first.next_cursor == "AoII"
    assert route.calls[1].request.url.params["cursorMark"] == "AoII"
    assert second.next_cursor == "AoIJ"


@respx.mock
async def test_europepmc_non_open_access_has_no_full_text():
    route = respx.get("https://epmc/search").mock(
        return_value=httpx.Response(
            200, json={"resultList": {"result": [{"id": "42", "pmcid": "PMC1234567", "isOpenAccess": "N"}]}}
        )
    )
    async with httpx.AsyncClient() as client:
        provider = EuropePMCProvider(client, "https://epmc", interval=0)
        ids = ExternalIds(pmcid="PMC1234567")
        metadata = await provider.metadata(ids)
        text = await provider.full_text(ids)
    assert metadata.is_open_access is False
    assert not metadata.full_text_available
    assert text is None
    assert route.call_count == 2


@respx.mock
async def test_retry_after_then_success(monkeypatch):
    waits = []

    async def sleep(delay):
        waits.append(delay)

    monkeypatch.setattr("health_research.literature.models.asyncio.sleep", sleep)
    route = respx.get("https://cross/works/10.1234/example").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, json={"message": {}}),
        ]
    )
    async with httpx.AsyncClient() as client:
        result = await CrossrefProvider(client, "https://cross", interval=0).status("10.1234/example")
    assert result.outcome == "no_update_reported"
    assert 7 in waits
    assert route.call_count == 2


@pytest.mark.parametrize(
    ("status", "kind", "calls"), [(429, "rate_limited", 2), (503, "unavailable", 2), (404, "not_found", 1)]
)
@respx.mock
async def test_http_errors(status, kind, calls):
    route = respx.get("https://cross/works/10.1234/example").mock(return_value=httpx.Response(status))
    async with httpx.AsyncClient() as client:
        with pytest.raises(ProviderError) as exc:
            await CrossrefProvider(client, "https://cross", interval=0).status("10.1234/example")
    assert exc.value.kind == kind
    assert route.call_count == calls


@respx.mock
async def test_malformed_json_is_bad_response():
    respx.get("https://cross/works/10.1234/example").mock(return_value=httpx.Response(200, text="{invalid"))
    async with httpx.AsyncClient() as client:
        with pytest.raises(ProviderError) as exc:
            await CrossrefProvider(client, "https://cross", interval=0).status("10.1234/example")
    assert exc.value.kind == "bad_response"
