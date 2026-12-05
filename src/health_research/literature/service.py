from __future__ import annotations

import json
from pathlib import Path

from health_research.ids import utcnow_iso
from health_research.literature.models import (
    ExternalIds,
    FullText,
    ProviderError,
    PublicationMetadata,
    SearchHit,
    SearchResult,
    StatusCheck,
    extract_trial_ids,
)
from health_research.literature.privacy import check_outbound_query


class LiteratureService:
    def __init__(self, providers, enabled: bool):
        self.providers = providers
        self.enabled = enabled

    async def search(self, query, providers=None):
        if not self.enabled:
            raise ProviderError("unavailable", "external literature disabled")
        selected = providers if providers is not None else self.providers.keys()
        results = []
        hits = []
        seen = set()
        for name in selected:
            provider = self.providers[name] if isinstance(name, str) else name
            result = await provider.search(query)
            results.append(result)
            for hit in result.hits:
                ids = hit.metadata.ids
                keys = {
                    f"{kind}:{value.lower().strip()}"
                    for kind, value in [("doi", ids.doi), ("pmid", ids.pmid), ("pmcid", ids.pmcid)]
                    if value
                }
                if keys & seen:
                    seen.update(keys)
                    continue
                seen.update(keys)
                hits.append(hit)
        return SearchResult(
            query=results[0].query if results else query,
            provider="combined",
            hits=hits,
            total=None,
            next_cursor=None,
            searched_at=utcnow_iso(),
            limitations=[x for result in results for x in result.limitations],
        )


class FixtureProvider:
    def __init__(self, directory: Path | str):
        self.directory = Path(directory)

    def _records(self):
        for path in sorted(self.directory.glob("*.json")):
            data = json.loads(path.read_text())
            yield path.stem, data

    @staticmethod
    def _metadata(data):
        meta = PublicationMetadata.model_validate(
            {k: v for k, v in data.items() if k not in ("body", "status")}
        )
        meta.ids.trial_registrations = extract_trial_ids(
            *meta.ids.trial_registrations, meta.title, meta.abstract
        )
        return meta

    async def search(self, query, *, cursor=None, limit=20, filters=None):
        decision = check_outbound_query(query)
        if not decision.allowed:
            raise ProviderError("blocked", "; ".join(decision.reasons))
        records = [
            (key, data)
            for key, data in self._records()
            if any(
                word.lower() in (data["title"] + " " + (data.get("abstract") or "")).lower()
                for word in decision.sanitized.split()
            )
        ]
        start = int(cursor or 0)
        hits = [
            SearchHit(
                handle="fixture:" + key,
                metadata=self._metadata(data),
                rank=i,
            )
            for i, (key, data) in enumerate(records[start : start + limit], start + 1)
        ]
        return SearchResult(
            query=decision.sanitized,
            provider="fixture",
            hits=hits,
            total=len(records),
            next_cursor=str(start + limit) if start + limit < len(records) else None,
            searched_at=utcnow_iso(),
            limitations=["Fictional test artifacts."],
        )

    async def metadata(self, ids_or_handle):
        for key, data in self._records():
            if (
                ids_or_handle == "fixture:" + key
                or isinstance(ids_or_handle, ExternalIds)
                and any(
                    v and v == data["ids"].get(k)
                    for k, v in ids_or_handle.model_dump().items()
                    if isinstance(v, str)
                )
            ):
                return self._metadata(data)
        raise ProviderError("not_found")

    async def full_text(self, ids):
        metadata = await self.metadata(ids)
        for _, data in self._records():
            if self._metadata(data).ids == metadata.ids:
                return FullText(
                    provider="fixture",
                    ids=ids,
                    media_type="text/plain",
                    data=data["body"].encode(),
                    access_level="full_text",
                )
        return None

    async def status(self, doi: str) -> StatusCheck:
        for _, data in self._records():
            if data["ids"].get("doi") == doi:
                status = data.get("status")
                updates = [{"type": status, "doi": None, "date": None, "source": "fixture"}] if status else []
                return StatusCheck(
                    checked_at=utcnow_iso(),
                    provider="fixture",
                    outcome="known_update" if updates else "no_update_reported",
                    updates=updates,
                )
        raise ProviderError("not_found")
