from __future__ import annotations

from urllib.parse import quote

import httpx

from health_research.ids import utcnow_iso
from health_research.literature.models import (
    ExternalIds,
    HTTPProvider,
    ProviderError,
    PublicationMetadata,
    SearchHit,
    SearchResult,
    StatusCheck,
    extract_trial_ids,
    json_response,
)


def parse(item: dict) -> PublicationMetadata:
    parts = item.get("published", item.get("issued", {})).get("date-parts", [[]])
    year = parts[0][0] if parts and parts[0] else None
    trials = item.get("clinical-trial-number") or []
    if isinstance(trials, str):
        trials = [trials]
    trial_text = " ".join(
        str(x.get("clinical-trial-number", "")) if isinstance(x, dict) else str(x) for x in trials
    )
    return PublicationMetadata(
        provider="crossref",
        ids=ExternalIds(
            doi=item.get("DOI"), trial_registrations=extract_trial_ids(trial_text, item.get("abstract"))
        ),
        title=(item.get("title") or [""])[0],
        authors=[" ".join(filter(None, (a.get("given"), a.get("family")))) for a in item.get("author", [])],
        journal=(item.get("container-title") or [None])[0],
        year=year,
        publication_types=[item["type"]] if item.get("type") else [],
        abstract=item.get("abstract"),
        is_open_access=None,
        full_text_available=False,
        license=(item.get("license") or [{}])[0].get("URL"),
    )


class CrossrefProvider(HTTPProvider):
    def __init__(self, client: httpx.AsyncClient, base_url: str = "https://api.crossref.org", **kwargs):
        super().__init__(client, base_url, **kwargs)

    async def _work(self, doi: str) -> dict:
        doi = self.guard("DOI:" + doi).removeprefix("DOI:")
        return json_response(await self.request("works/" + quote(doi, safe="/"))).get("message", {})

    async def search(self, query: str, *, cursor=None, limit=20, filters=None) -> SearchResult:
        query = self.guard(query)
        params = {"query": query, "rows": limit}
        if cursor:
            params["cursor"] = self.guard(cursor)
        if filters:
            for k, v in filters.items():
                params[self.guard(str(k))] = self.guard(str(v))
        msg = json_response(await self.request("works", params)).get("message", {})
        hits = [
            SearchHit(handle="crossref:" + item.get("DOI", ""), metadata=parse(item), rank=n)
            for n, item in enumerate(msg.get("items", []), 1)
        ]
        return SearchResult(
            query=query,
            provider="crossref",
            hits=hits,
            total=msg.get("total-results"),
            next_cursor=msg.get("next-cursor"),
            searched_at=utcnow_iso(),
            limitations=["Crossref metadata coverage varies."],
        )

    async def metadata(self, ids_or_handle: ExternalIds | str) -> PublicationMetadata:
        doi = (
            ids_or_handle.doi
            if isinstance(ids_or_handle, ExternalIds)
            else ids_or_handle.removeprefix("crossref:")
        )
        if not doi:
            raise ProviderError("not_found")
        return parse(await self._work(doi))

    async def full_text(self, ids: ExternalIds):
        if ids.doi:
            self.guard("DOI:" + ids.doi)

    async def status(self, doi: str) -> StatusCheck:
        item = await self._work(doi)
        updates = []
        for field in ("update-to", "updated-by"):
            for update in item.get(field, []):
                date = update.get("updated", {})
                updates.append(
                    {
                        "type": update.get("type", "unknown"),
                        "doi": update.get("DOI"),
                        "date": date.get("date-time") if isinstance(date, dict) else date,
                        "source": update.get("source", "crossref"),
                    }
                )
        for relation, entries in item.get("relation", {}).items():
            for entry in entries:
                if any(word in relation.lower() for word in ("retract", "correct", "concern", "update")):
                    updates.append(
                        {"type": relation, "doi": entry.get("id"), "date": None, "source": "crossref"}
                    )
        return StatusCheck(
            checked_at=utcnow_iso(),
            provider="crossref",
            outcome="known_update" if updates else "no_update_reported",
            updates=updates,
        )
