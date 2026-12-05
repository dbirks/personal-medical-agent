"""Workspace-scoped knowledge exploration and attributed challenges."""

from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field, field_validator

from health_research.api.routes_investigations import (
    _enqueue_research_job,
    _event_bus,
    _publish_created,
    _require_workspace_generation,
)
from health_research.domain.common import Strict
from health_research.domain.research import PriorityClass, ResearchObjective
from health_research.knowledge.queries import node
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.questions import QuestionInbox

router = APIRouter(tags=["knowledge"])


def _object(request: Request, ident: str, workspace_id: str):
    knowledge = request.app.state.services.extras["knowledge"]
    label, value = node(knowledge.graph, ident)
    if value is None or value.get("workspace_id") != workspace_id:
        raise HTTPException(status_code=404, detail="Knowledge object not found")
    return knowledge, label, value


@router.get("/workspaces/{workspace_id}/knowledge/search")
def search(
    request: Request,
    workspace_id: str,
    text: str = "",
    kinds: str = "",
    scope: str | None = None,
    current_only: bool = True,
    cursor: str | None = None,
    limit: int = Query(20, ge=1, le=100),
):
    _require_workspace_generation(request.app.state.services, workspace_id)
    return request.app.state.services.extras["knowledge"].search(
        workspace_id,
        text=text,
        kinds=kinds.split(",") if kinds else None,
        scope=scope,
        current_only=current_only,
        cursor=cursor,
        limit=limit,
    )


@router.get("/knowledge/{ident}")
def detail(request: Request, ident: str, workspace_id: str):
    knowledge, label, value = _object(request, ident, workspace_id)
    if label == "Claim":
        return {
            "type": "claim",
            "claim": knowledge.get_claim(ident),
            "versions": knowledge.claim_history(ident),
        }
    if label == "Argument":
        return {"type": "argument", "argument": knowledge.get_argument(ident)}
    if label == "Assertion":
        return {
            "type": "assertion",
            "assertion": {
                **json.loads(value["payload_json"]),
                "id": ident,
                "extraction_execution_id": value["extraction_execution_id"],
            },
        }
    raise HTTPException(status_code=404, detail="Knowledge object not found")


@router.get("/knowledge/{ident}/neighbors")
def neighbors(
    request: Request,
    ident: str,
    workspace_id: str,
    mode: Literal["association", "provenance", "dependency", "argument"] = "association",
    depth: int = Query(1, ge=1, le=3),
):
    knowledge, _, _ = _object(request, ident, workspace_id)
    return knowledge.neighbors(ident, mode, depth=depth, limit=49)


@router.get("/knowledge/{ident}/provenance")
def provenance(request: Request, ident: str, workspace_id: str):
    knowledge, label, value = _object(request, ident, workspace_id)
    version = value["current_version_id"] if label == "Claim" else ident
    roots = knowledge.root_evidence(version)
    return {
        "roots": roots,
        "truncated": roots.truncated,
        "independent_roots": knowledge.independent_roots(version),
    }


@router.get("/knowledge/{ident}/revisions")
def revisions(request: Request, ident: str, workspace_id: str):
    knowledge, label, _ = _object(request, ident, workspace_id)
    versions = knowledge.claim_history(ident) if label == "Claim" else []
    result = knowledge.revisions(ident)
    for version in versions:
        result.extend(knowledge.revisions(version.id))
    return {"revisions": list({item.id: item for item in result}.values()), "versions": versions}


class Challenge(Strict):
    objection: str = Field(min_length=1, max_length=2000)
    evidence_version_ids: list[str] = Field(default_factory=list)

    @field_validator("objection")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("objection must not be blank")
        return value


@router.post("/knowledge/{ident}/challenge", status_code=202)
def challenge(request: Request, ident: str, workspace_id: str, body: Challenge):
    _, label, _ = _object(request, ident, workspace_id)
    if label != "Claim":
        raise HTTPException(status_code=404, detail="Claim not found")
    services = request.app.state.services
    generation = _require_workspace_generation(services, workspace_id)
    catalog = services.extras["catalog"]
    for version_id in body.evidence_version_ids:
        try:
            version = catalog.get_version(version_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Evidence not found") from None
        if version.workspace_id != workspace_id:
            raise HTTPException(status_code=404, detail="Evidence not found")
    jobs = JobQueue(services.db)
    source_id = QuestionInbox(services.db, jobs, catalog, services.extras["vault"]).add_observation(
        workspace_id, body.objection
    )
    objective = ResearchObjective(
        question=f"Challenge: {body.objection}",
        motivation="",
        expected_contribution="",
        mode="falsification",
        context_policy="targeted_challenge",
        relevant_claim_ids=[ident],
        relevant_source_ids=[source_id, *body.evidence_version_ids],
    )
    inv = InvestigationRepo(services.db).create(
        workspace_id=workspace_id,
        objective=objective,
        origin="user",
        priority=PriorityClass.USER_DIRECTED,
        generation=generation,
    )
    job_id = _enqueue_research_job(jobs, inv)
    _publish_created(_event_bus(services), inv, job_id)
    return {"investigation_id": inv.id, "source_version_id": source_id}
