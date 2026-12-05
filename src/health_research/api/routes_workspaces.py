"""Workspace routes (spec §16.4): metadata and creation."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from health_research.api.deps import Workspace, get_services, get_workspace
from health_research.operational.workspaces import WorkspaceRepo
from health_research.services import Services

router = APIRouter(tags=["workspaces"])


class WorkspaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    kind: Literal["synthetic", "personal"]


@router.get("/workspaces")
def list_workspaces(services: Services = Depends(get_services)) -> dict[str, list[Workspace]]:
    return {"items": WorkspaceRepo(services.db).list()}


@router.post("/workspaces", status_code=201)
def create_workspace(body: WorkspaceCreate, services: Services = Depends(get_services)) -> Workspace:
    return WorkspaceRepo(services.db).create(body.name, body.kind)


@router.get("/workspaces/{workspace_id}")
def read_workspace(workspace: Workspace = Depends(get_workspace)) -> Workspace:
    return workspace
