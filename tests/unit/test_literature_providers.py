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
