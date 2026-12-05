"""Shared FastAPI dependencies: services container and workspace resolution (spec §16.4)."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request

from health_research.operational.workspaces import Workspace, WorkspaceRepo
from health_research.services import Services


def get_services(request: Request) -> Services:
    return request.app.state.services


def get_workspace(workspace_id: str, services: Annotated[Services, Depends(get_services)]) -> Workspace:
    try:
        return WorkspaceRepo(services.db).get(workspace_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="workspace not found") from None
