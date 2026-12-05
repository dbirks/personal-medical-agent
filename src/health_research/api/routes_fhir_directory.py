"""FHIR directory routes: offline search over the published brand/endpoint index (no network at runtime)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from health_research.api.deps import get_services
from health_research.connectors.fhir.directory import load_directory
from health_research.services import Services

router = APIRouter(tags=["fhir-directory"])


@router.get("/connections/fhir/directory")
def fhir_directory_search(
    services: Annotated[Services, Depends(get_services)],
    q: Annotated[str, Query(description="Free text over brand name, aliases, city, state")] = "",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> dict[str, Any]:
    directory = load_directory(services.settings)
    return {
        "items": [item.model_dump() for item in directory.search(q, limit=limit)],
        "generated_at": directory.generated_at,
        "source": directory.source,
        "count": len(directory),
    }
