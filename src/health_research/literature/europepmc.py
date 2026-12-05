from __future__ import annotations

import re

import httpx

from health_research.ids import utcnow_iso
from health_research.literature.models import (
    ExternalIds,
    FullText,
    HTTPProvider,
    ProviderError,
    PublicationMetadata,
    SearchHit,
    SearchResult,
    json_response,
)


def parse(item: dict) -> PublicationMetadata:
    authors = [
        a.get("fullName", "") for a in item.get("authorList", {}).get("author", []) if a.get("fullName")
    ]
    text = " ".join(str(item.get(k, "")) for k in ("title", "abstractText"))
    return PublicationMetadata(
        provider="europepmc",
        ids=ExternalIds(
            doi=item.get("doi"),
            pmid=item.get("pmid"),
            pmcid=item.get("pmcid"),
            trial_registrations=list(dict.fromkeys(re.findall(r"\bNCT\d{8}\b", text, re.IGNORECASE))),
        ),
        title=item.get("title") or "",
        authors=authors or ([item["authorString"]] if item.get("authorString") else []),
        journal=item.get("journalTitle") or item.get("journalInfo", {}).get("journal", {}).get("title"),
        year=int(item["pubYear"]) if str(item.get("pubYear", "")).isdigit() else None,
        publication_types=item.get("pubTypeList", {}).get("pubType", []),
        abstract=item.get("abstractText"),
        is_open_access={"Y": True, "N": False}.get(item.get("isOpenAccess")),
        full_text_available=item.get("isOpenAccess") == "Y" and bool(item.get("pmcid")),
        license=item.get("license"),
    )


class EuropePMCProvider(HTTPProvider):
    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str = "https://www.ebi.ac.uk/europepmc/webservices/rest",
        **kwargs,
    ):
        super().__init__(client, base_url, **kwargs)

    async def search(self, query: str, *, cursor=None, limit=20, filters=None) -> SearchResult:
        query = self.guard(query)
        params = {"query": query, "format": "json", "resultType": "core", "pageSize": limit}
        if cursor:
            params["cursorMark"] = self.guard(cursor)
        if filters:
            for k, v in filters.items():
                params[self.guard(str(k))] = self.guard(str(v))
        data = json_response(await self.request("search", params))
        hits = [
            SearchHit(handle=f"europepmc:{i.get('source', 'MED')}:{i['id']}", metadata=parse(i), rank=n)
            for n, i in enumerate(data.get("resultList", {}).get("result", []), 1)
        ]
        return SearchResult(
            query=query,
            provider="europepmc",
            hits=hits,
            total=data.get("hitCount"),
            next_cursor=data.get("nextCursorMark"),
            searched_at=utcnow_iso(),
            limitations=["Search results may be incomplete."],
        )

    async def metadata(self, ids_or_handle: ExternalIds | str) -> PublicationMetadata:
        if isinstance(ids_or_handle, ExternalIds):
            value = (
                f"PMID:{ids_or_handle.pmid}"
                if ids_or_handle.pmid
                else f"DOI:{ids_or_handle.doi}"
                if ids_or_handle.doi
                else f"PMCID:{ids_or_handle.pmcid}"
            )
        else:
            parts = ids_or_handle.split(":")
            value = (
                f"{'PMCID' if parts[-2] == 'PMC' else 'PMID'}:{parts[-1]}"
                if len(parts) >= 3
                else ids_or_handle
            )
        result = await self.search(value, limit=1)
        if not result.hits:
            raise ProviderError("not_found")
        return result.hits[0].metadata

    async def full_text(self, ids: ExternalIds) -> FullText | None:
        if not ids.pmcid:
            return None
        pmcid = self.guard(ids.pmcid)
        meta = await self.metadata(ids)
        if not meta.full_text_available:
            return None
        response = await self.request(f"{pmcid}/fullTextXML")
        return FullText(
            provider="europepmc",
            ids=ids,
            media_type="application/xml",
            data=response.content,
            access_level="full_text",
        )
