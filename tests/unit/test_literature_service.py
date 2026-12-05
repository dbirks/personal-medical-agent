from __future__ import annotations

import pytest

from health_research.literature.models import (
    ExternalIds,
    ProviderError,
    PublicationMetadata,
    SearchHit,
    SearchResult,
)
from health_research.literature.service import FixtureProvider, LiteratureService


class StubProvider:
    def __init__(self, ids):
        self.ids = ids

    async def search(self, query):
        metadata = PublicationMetadata(
            provider="fixture",
            ids=self.ids,
            title="Fictional paper",
            authors=[],
            journal=None,
            year=None,
            publication_types=[],
            abstract=None,
            is_open_access=None,
            full_text_available=False,
            license=None,
        )
        return SearchResult(
            query=query,
            provider="fixture",
            hits=[SearchHit(handle="fixture:1", metadata=metadata, rank=1)],
            total=1,
            next_cursor=None,
            searched_at="2020-01-01",
            limitations=[],
        )


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (ExternalIds(doi="10.1234/Example"), ExternalIds(doi="10.1234/example")),
        (ExternalIds(pmid="12345678"), ExternalIds(pmid="12345678")),
    ],
)
async def test_dedupe_across_providers(first, second):
    service = LiteratureService({"one": StubProvider(first), "two": StubProvider(second)}, True)
    assert len((await service.search("fictional")).hits) == 1


async def test_disabled_service():
    with pytest.raises(ProviderError, match="external literature disabled") as exc:
        await LiteratureService({}, False).search("fictional")
    assert exc.value.kind == "unavailable"


async def test_fixture_search_returns_three_fictional_papers():
    result = await FixtureProvider("fixtures/literature/fictional").search("Fictionalol")
    assert result.total == 3
    assert len(result.hits) == 3
    assert all(hit.metadata.title.startswith("[FICTIONAL TEST ARTIFACT]") for hit in result.hits)


async def test_fixture_retraction_status():
    provider = FixtureProvider("fixtures/literature/fictional")
    result = await provider.search("Fictionalol")
    statuses = [await provider.status(hit.metadata.ids.doi) for hit in result.hits]
    assert any(
        status.outcome == "known_update" and any(update["type"] == "retraction" for update in status.updates)
        for status in statuses
    )
