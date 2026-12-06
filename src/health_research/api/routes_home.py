"""Home ("For you") summary API (docs/design/aide-architecture.md, "Backend: home summary")."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from health_research.domain.common import Strict
from health_research.research.home import HomeService, HomeSummary
from health_research.services import Services

router = APIRouter(tags=["home"])


class HomeSeen(Strict):
    last_seen_at: str


def _services(request: Request) -> Services:
    return request.app.state.services


def _home(request: Request, workspace_id: str) -> HomeService:
    services = _services(request)
    if services.db.query_one("SELECT 1 FROM workspaces WHERE id = ?", (workspace_id,)) is None:
        raise HTTPException(status_code=404, detail=f"workspace not found: {workspace_id}")
    return HomeService(services.db)


@router.get("/workspaces/{workspace_id}/home", response_model=HomeSummary)
def get_home(workspace_id: str, request: Request) -> HomeSummary:
    return _home(request, workspace_id).summary(workspace_id)


@router.post("/workspaces/{workspace_id}/home/seen", response_model=HomeSeen)
def mark_home_seen(workspace_id: str, request: Request) -> HomeSeen:
    return HomeSeen(last_seen_at=_home(request, workspace_id).mark_seen(workspace_id))
