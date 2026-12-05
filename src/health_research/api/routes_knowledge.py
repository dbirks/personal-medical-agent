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
from health_research.domain.common import CitationRef, Strict
from health_research.domain.knowledge import is_provisional
from health_research.domain.research import PriorityClass, ResearchObjective
from health_research.evidence.passages import LocatorError, resolve_locator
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
    page = request.app.state.services.extras["knowledge"].search(
        workspace_id,
        text=text,
        kinds=kinds.split(",") if kinds else None,
        scope=scope,
        current_only=current_only,
        cursor=cursor,
        limit=limit,
    )
    for claim in page.items:
        claim.provisional = is_provisional(claim.kind, claim.current)
    return page


def _citation_item(services, workspace_id: str, citation: CitationRef) -> dict:
    catalog = services.extras["catalog"]
    version = catalog.get_version(citation.source_version_id, workspace_id)
    ids = version.external_identifiers
    kind = ids.get("resource_type") or version.kind
    title = ids.get("title") or ids.get("filename") or ids.get("id") or version.kind
    try:
        raw = services.extras["vault"].get(version.raw_blob_sha256)
        resource = (
            json.loads(raw)
            if version.media_type.split(";")[0] in ("application/json", "application/fhir+json")
            else {}
        )
        if version.kind == "publication":
            title = resource.get("title") or title
        if ids.get("resource_type") == "DocumentReference":
            title = resource.get("description") or title
            date = resource.get("date", "")[:10]
            title = f"{title}, {date}" if date else title
        if citation.artifact_hash and citation.artifact_hash != version.raw_blob_sha256:
            artifact = services.extras["vault"].get(citation.artifact_hash)
            media_type = "text/plain"
        else:
            artifact, media_type = raw, version.media_type
        excerpt = resolve_locator(artifact, media_type, citation.locator)
        if kind == "Observation" and isinstance(resource, dict):
            code = resource.get("code", {})
            name = code.get("text") or next(
                (c.get("display") for c in code.get("coding", []) if c.get("display")), "Observation"
            )
            quantity = resource.get("valueQuantity", {})
            excerpt = " ".join(
                str(x) for x in (name, quantity.get("value"), quantity.get("unit")) if x is not None
            )
            if resource.get("effectiveDateTime"):
                excerpt += ", " + resource["effectiveDateTime"][:10]
        elif version.kind == "fhir" and kind != "DocumentReference" and isinstance(resource, dict):
            concept = resource.get("medicationCodeableConcept") or resource.get("code") or {}
            name = concept.get("text") or next(
                (c.get("display") for c in concept.get("coding", []) if c.get("display")), kind
            )
            date = (
                resource.get("authoredOn")
                or resource.get("effectiveDateTime")
                or resource.get("recordedDate")
            )
            excerpt = f"{name}, {date[:10]}" if isinstance(date, str) else name
    except LocatorError, ValueError, UnicodeError, KeyError:
        excerpt = citation.excerpt
    return {
        **citation.model_dump(mode="json"),
        "source_label": f"{kind} — {title}",
        "status": catalog.current_status(version.id).value,
        "excerpt": excerpt[:240],
    }


def _citations_on_path(knowledge, path):
    citations = []
    for ident in path:
        _, value = node(knowledge.graph, ident)
        if not value:
            continue
        payload = json.loads(value.get("payload_json") or "{}")
        for key in ("evidence_citations", "citations", "backing_citations"):
            citations.extend(CitationRef.model_validate(c) for c in payload.get(key, []))
    return list({(c.source_version_id, c.locator.model_dump_json()): c for c in citations}.values())


@router.get("/knowledge/{ident}")
def detail(request: Request, ident: str, workspace_id: str):
    knowledge, label, value = _object(request, ident, workspace_id)
    if label == "Claim":
        claim = knowledge.get_claim(ident)
        claim.provisional = is_provisional(claim.kind, claim.current)
        return {
            "type": "claim",
            "claim": claim,
            "versions": knowledge.claim_history(ident),
            "citation_details": [
                _citation_item(request.app.state.services, workspace_id, c)
                for c in claim.current.evidence_citations
            ],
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
    # Direct claim citations use DEPENDS_ON and are not returned by the graph's
    # assertion-based root traversal. Preserve them as independently unknown roots.
    direct = _citations_on_path(knowledge, [version])
    known = {root["evidence_version_id"] for root in roots}
    for citation in direct:
        if citation.source_version_id not in known:
            roots.append(
                {
                    "evidence_version_id": citation.source_version_id,
                    "path": [version, citation.source_version_id],
                    "study_group_id": None,
                    "external_ids": {},
                }
            )
            known.add(citation.source_version_id)
    groups = knowledge.independent_roots(version)
    grouped = {item for ids in groups["groups"].values() for item in ids}
    for root in roots:
        if root["evidence_version_id"] not in grouped:
            groups["groups"].setdefault("unknown", []).append(root["evidence_version_id"])
            if groups["unknown"] is not groups["groups"]["unknown"]:
                groups["unknown"].append(root["evidence_version_id"])
    enriched_roots = []
    for root in roots:
        citations = [
            c
            for c in _citations_on_path(knowledge, root["path"])
            if c.source_version_id == root["evidence_version_id"]
        ]
        enriched_roots.append(
            {
                **root,
                "path_labels": [
                    (
                        f"Claim version {path_value.get('revision', '')}".strip()
                        if path_label == "ClaimVersion"
                        else path_label or "Source"
                    )
                    for path_label, path_value in (node(knowledge.graph, item) for item in root["path"])
                ],
                "citations": [_citation_item(request.app.state.services, workspace_id, c) for c in citations],
            }
        )
    return {
        "roots": enriched_roots,
        "truncated": roots.truncated,
        "independent_roots": groups,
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
