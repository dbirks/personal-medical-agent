"""API router registry. Each feature module exposes ``router``; the orchestrator lists it here."""

from fastapi import APIRouter

from health_research.api import (
    routes_admin,
    routes_branch,
    routes_connections,
    routes_events,
    routes_evidence,
    routes_fhir_directory,
    routes_health,
    routes_home,
    routes_investigations,
    routes_knowledge,
    routes_operations,
    routes_profile,
    routes_questions,
    routes_records,
    routes_records_drawers,
    routes_settings,
    routes_workspaces,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(routes_admin.router)
api_router.include_router(routes_health.router)
api_router.include_router(routes_home.router)
api_router.include_router(routes_branch.router)
api_router.include_router(routes_investigations.router)
api_router.include_router(routes_operations.router)
api_router.include_router(routes_events.router)
api_router.include_router(routes_workspaces.router)
api_router.include_router(routes_settings.router)
api_router.include_router(routes_evidence.router)
api_router.include_router(routes_questions.router)
api_router.include_router(routes_knowledge.router)
api_router.include_router(routes_profile.router)
api_router.include_router(routes_records.router)
api_router.include_router(routes_records_drawers.router)
api_router.include_router(routes_connections.router)
api_router.include_router(routes_fhir_directory.router)
