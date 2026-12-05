"""Home/profile API: patient profile projection (spec §15.2, §16.2 Home)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from health_research.operational.events import EventBus
from health_research.operational.investigations import InvestigationRepo
from health_research.research.profile import Profile, ProfileProjection
from health_research.services import Services

router = APIRouter(tags=["profile"])


def _services(request: Request) -> Services:
    return request.app.state.services


class CatalogLookup:
    """Resolves FHIR resource types for source versions via the catalog (profile sectioning)."""

    def __init__(self, catalog) -> None:
        self._catalog = catalog
        self._cache: dict[str, str | None] = {}

    def resource_type(self, source_version_id: str) -> str | None:
        if source_version_id not in self._cache:
            try:
                external = self._catalog.get_version(source_version_id).external_identifiers
            except KeyError:
                external = {}
            self._cache[source_version_id] = external.get("resource_type")
        return self._cache[source_version_id]


def _timeline(services: Services):
    """Timeline coverage comes from an in-progress module; degrade to ``coverage: null`` when missing."""
    try:
        from health_research.connectors.fhir.timeline import Timeline
    except ImportError:
        return None
    return Timeline(services.db)


@router.get("/workspaces/{workspace_id}/profile", response_model=Profile)
def get_profile(workspace_id: str, request: Request) -> Profile:
    services = _services(request)
    row = services.db.query_one("SELECT id FROM workspaces WHERE id = ?", (workspace_id,))
    if row is None:
        raise HTTPException(status_code=404, detail=f"workspace not found: {workspace_id}")
    knowledge = services.extras.get("knowledge")
    if knowledge is None:
        raise HTTPException(status_code=503, detail="knowledge service unavailable")
    bus = services.extras.get("events")
    if bus is None:
        bus = EventBus(services.db)
    catalog = services.extras.get("catalog")
    projection = ProfileProjection(
        knowledge,
        InvestigationRepo(services.db),
        bus,
        timeline=_timeline(services),
        sources=CatalogLookup(catalog) if catalog is not None else None,
    )
    return projection.build(workspace_id)
