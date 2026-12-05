from __future__ import annotations

import re
import xml.etree.ElementTree as ET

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
    extract_trial_ids,
    json_response,
)


def parse(item: dict) -> PublicationMetadata:
    ids = {x.get("idtype"): x.get("value") for x in item.get("articleids", [])}
    date = item.get("pubdate", "")
    year = re.search(r"\b\d{4}\b", date)
    return PublicationMetadata(
        provider="pubmed",
        ids=ExternalIds(
            pmid=str(item.get("uid", "")) or None,
            doi=ids.get("doi"),
            pmcid=ids.get("pmc"),
            trial_registrations=extract_trial_ids(item.get("title"), item.get("abstract")),
        ),
        title=item.get("title", ""),
        authors=[a["name"] for a in item.get("authors", []) if a.get("name")],
        journal=item.get("fulljournalname") or item.get("source"),
        year=int(year.group()) if year else None,
        publication_types=item.get("pubtype", []),
        abstract=item.get("abstract"),
        is_open_access=None,
        full_text_available=False,
        license=None,
    )


class PubMedProvider(HTTPProvider):
    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils",
        *,
        api_key: str | None = None,
        email: str | None = None,
        **kwargs,
    ):
        super().__init__(client, base_url, **kwargs)
        self.api_key, self.email = api_key, email

    async def _get(self, endpoint: str, params: dict):
        params.update(db="pubmed", tool="health-research-local")
        if self.api_key:
            params["api_key"] = self.api_key
        if self.email:
            params["email"] = self.email
        return await self.request(endpoint + ".fcgi", params)

    async def search(self, query: str, *, cursor=None, limit=20, filters=None) -> SearchResult:
        query = self.guard(query)
        params = {"term": query, "retmode": "json", "retmax": limit, "retstart": int(cursor or 0)}
        if filters:
            for k, v in filters.items():
                params[self.guard(str(k))] = self.guard(str(v))
        data = json_response(await self._get("esearch", params)).get("esearchresult", {})
        ids = data.get("idlist", [])
        items = []
        if ids:
            result = json_response(await self._get("esummary", {"id": ",".join(ids), "retmode": "json"})).get(
                "result", {}
            )
            items = [
                SearchHit(handle="pubmed:" + i, metadata=parse(result[i]), rank=n)
                for n, i in enumerate(ids, int(cursor or 0) + 1)
                if i in result
            ]
        total = int(data.get("count", 0))
        offset = int(cursor or 0) + len(ids)
        return SearchResult(
            query=query,
            provider="pubmed",
            hits=items,
            total=total,
            next_cursor=str(offset) if ids and offset < total else None,
            searched_at=utcnow_iso(),
            limitations=["PubMed records may provide only an abstract."],
        )

    async def metadata(self, ids_or_handle: ExternalIds | str) -> PublicationMetadata:
        value = (
            ids_or_handle.pmid
            if isinstance(ids_or_handle, ExternalIds)
            else ids_or_handle.removeprefix("pubmed:")
        )
        if not value:
            raise ProviderError("not_found")
        value = self.guard("PMID:" + value)
        pmid = value.removeprefix("PMID:")
        result = json_response(await self._get("esummary", {"id": pmid, "retmode": "json"})).get("result", {})
        if pmid not in result:
            raise ProviderError("not_found")
        metadata = parse(result[pmid])
        response = await self._get("efetch", {"id": pmid, "retmode": "xml"})
        try:
            root = ET.fromstring(response.content)
            parts = ["".join(x.itertext()).strip() for x in root.findall(".//Abstract/AbstractText")]
            accessions = [
                x.text or ""
                for x in root.findall(".//DataBankList/DataBank/AccessionNumberList/AccessionNumber")
            ]
        except ET.ParseError as exc:
            raise ProviderError("bad_response") from exc
        metadata.abstract = "\n".join(parts) or metadata.abstract
        metadata.ids.trial_registrations = extract_trial_ids(metadata.title, metadata.abstract, *accessions)
        return metadata

    async def full_text(self, ids: ExternalIds) -> FullText | None:
        if not ids.pmid:
            return None
        pmid = self.guard("PMID:" + ids.pmid).removeprefix("PMID:")
        response = await self._get("efetch", {"id": pmid, "retmode": "xml"})
        try:
            root = ET.fromstring(response.content)
            parts = ["".join(x.itertext()).strip() for x in root.findall(".//Abstract/AbstractText")]
        except ET.ParseError as exc:
            raise ProviderError("bad_response") from exc
        if not parts:
            return None
        return FullText(
            provider="pubmed",
            ids=ids,
            media_type="text/plain",
            data="\n".join(parts).encode(),
            access_level="abstract",
        )
