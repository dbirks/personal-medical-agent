"""Branch view API: one read-only call that returns the Research focus pane ready to render."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from health_research.research.branch import BranchNotFound, BranchService, BranchView
from health_research.services import Services

router = APIRouter(tags=["research"])


def _services(request: Request) -> Services:
    return request.app.state.services


@router.get("/investigations/{investigation_id}/branch", response_model=BranchView)
def get_branch(investigation_id: str, request: Request) -> BranchView:
    try:
        return BranchService(_services(request)).branch(investigation_id)
    except BranchNotFound:
        raise HTTPException(status_code=404, detail=f"investigation not found: {investigation_id}") from None
