"""Records drawers: what the file cabinet holds per filing drawer (brief §5.5)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from health_research.domain.common import Strict

router = APIRouter(tags=["records"])


class Drawer(Strict):
    """One filing drawer in the Records view."""

    key: str
    label: str
    count: int
    last_added_at: str | None = None
    last_sync_at: str | None = None
    kinds: list[str]


class DrawersOut(Strict):
    drawers: list[Drawer]


# Display order is part of the contract: every drawer is always returned, count 0 allowed.
_DRAWERS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("mychart", "MyChart", ("fhir", "clinical_document")),
    ("uploads", "Uploads", ("manual_import",)),
    ("papers", "Papers", ("publication",)),
    ("answers", "Your answers", ("user_observation",)),
    ("analyses", "Analyses", ("analysis_result",)),
)


def _counts(db, workspace_id: str) -> dict[str, tuple[int, str | None]]:
    """Sources per version kind (a source with several versions counts once) and its latest acquisition."""
    rows = db.query(
        "SELECT kind, COUNT(DISTINCT source_id) AS sources, MAX(acquired_at) AS last_added"
        " FROM source_versions WHERE workspace_id = ? GROUP BY kind",
        (workspace_id,),
    )
    return {row["kind"]: (row["sources"], row["last_added"]) for row in rows}


@router.get("/workspaces/{workspace_id}/records/drawers", response_model=DrawersOut)
def get_drawers(workspace_id: str, request: Request) -> DrawersOut:
    db = request.app.state.services.db
    if db.query_one("SELECT 1 FROM workspaces WHERE id = ?", (workspace_id,)) is None:
        raise HTTPException(404, "workspace not found")
    counts = _counts(db, workspace_id)
    sync_row = db.query_one(
        "SELECT MAX(last_sync_at) AS last_sync_at FROM connections WHERE workspace_id = ?",
        (workspace_id,),
    )
    last_sync_at = sync_row["last_sync_at"] if sync_row is not None else None
    drawers = []
    for key, label, kinds in _DRAWERS:
        total = 0
        last_added: str | None = None
        for kind in kinds:
            kind_count, kind_last_added = counts.get(kind, (0, None))
            total += kind_count
            if kind_last_added is not None and (last_added is None or kind_last_added > last_added):
                last_added = kind_last_added
        drawers.append(
            Drawer(
                key=key,
                label=label,
                count=total,
                last_added_at=last_added,
                last_sync_at=last_sync_at if key == "mychart" else None,
                kinds=list(kinds),
            )
        )
    return DrawersOut(drawers=drawers)
