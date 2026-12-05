"""API router registry. Each feature module exposes ``router``; the orchestrator lists it here."""

from fastapi import APIRouter

from health_research.api import (
    routes_events,
    routes_evidence,
    routes_health,
    routes_investigations,
    routes_operations,
    routes_questions,
    routes_settings,
    routes_workspaces,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(routes_health.router)
api_router.include_router(routes_investigations.router)
api_router.include_router(routes_operations.router)
api_router.include_router(routes_events.router)
api_router.include_router(routes_workspaces.router)
api_router.include_router(routes_settings.router)
api_router.include_router(routes_evidence.router)
api_router.include_router(routes_questions.router)
