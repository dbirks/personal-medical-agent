"""Questions inbox and user observations API."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from health_research.domain.common import Strict
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.operational.jobs import JobQueue
from health_research.operational.questions import QuestionInbox

router = APIRouter(tags=["questions"])


class Answer(Strict):
    text: str = Field(min_length=1)


class Observation(Answer):
    effective_time: str | None = None


def _inbox(request):
    s = request.app.state.services
    return QuestionInbox(
        s.db, JobQueue(s.db), Catalog(s.db), Vault(s.settings.vault_dir, s.db), s.extras.get("events")
    )


@router.get("/workspaces/{workspace_id}/questions")
def questions(workspace_id: str, request: Request, status: str = "open"):
    inbox = _inbox(request)
    if not inbox.db.query_one("SELECT 1 FROM workspaces WHERE id = ?", (workspace_id,)):
        raise HTTPException(404, "workspace not found")
    return inbox.list(workspace_id, status)


@router.post("/questions/{id}/answer")
def answer(id: str, body: Answer, request: Request):
    try:
        item, version, resumed = _inbox(request).answer(id, body.text)
        return {"request": item, "source_version_id": version, "resumed_job_ids": resumed}
    except KeyError:
        raise HTTPException(404, "question not found") from None
    except ValueError:
        raise HTTPException(409, "question is not open") from None


@router.post("/questions/{id}/{action}")
def change(id: str, action: str, request: Request):
    if action not in ("skip", "defer"):
        raise HTTPException(404, "action not found")
    try:
        return getattr(_inbox(request), action)(id)
    except KeyError:
        raise HTTPException(404, "question not found") from None
    except ValueError:
        raise HTTPException(409, "question is not open") from None


@router.post("/workspaces/{workspace_id}/observations", status_code=201)
def observation(workspace_id: str, body: Observation, request: Request):
    try:
        return {
            "source_version_id": _inbox(request).add_observation(
                workspace_id, body.text, effective_time=body.effective_time
            )
        }
    except KeyError:
        raise HTTPException(404, "workspace not found") from None
