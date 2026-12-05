"""API router registry. Each feature module exposes ``router``; the orchestrator lists it here."""

from fastapi import APIRouter

from health_research.api import routes_health

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(routes_health.router)

# Feature routers are appended below by the orchestrator as they land.
