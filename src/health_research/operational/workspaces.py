"""Workspace repository: personal/synthetic workspace metadata (spec §10.1, §16.4)."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from health_research.ids import new_id, utcnow_iso
from health_research.operational.db import Database

WorkspaceKind = Literal["synthetic", "personal"]

DEMO_WORKSPACE_NAME = "Synthetic demo (Testy McFixture)"


class Workspace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    kind: WorkspaceKind
    patient_generation: int = Field(ge=0)
    config: dict = Field(default_factory=dict)
    created_at: str


class WorkspaceRepo:
    def __init__(self, db: Database) -> None:
        self.db = db

    def create(self, name: str, kind: WorkspaceKind) -> Workspace:
        ws_id = new_id("ws")
        created_at = utcnow_iso()
        with self.db.tx() as conn:
            conn.execute(
                "INSERT INTO workspaces (id, name, kind, patient_generation, config_json, created_at)"
                " VALUES (?, ?, ?, 0, '{}', ?)",
                (ws_id, name, kind, created_at),
            )
        return Workspace(id=ws_id, name=name, kind=kind, patient_generation=0, config={}, created_at=created_at)

    def get(self, workspace_id: str) -> Workspace:
        row = self.db.query_one("SELECT * FROM workspaces WHERE id = ?", (workspace_id,))
        if row is None:
            raise KeyError(workspace_id)
        return self._from_row(row)

    def list(self) -> list[Workspace]:
        rows = self.db.query("SELECT * FROM workspaces ORDER BY created_at, id")
        return [self._from_row(row) for row in rows]

    def ensure_demo(self) -> Workspace:
        """Idempotently create the synthetic demo workspace."""
        row = self.db.query_one(
            "SELECT * FROM workspaces WHERE name = ? AND kind = 'synthetic' ORDER BY created_at, id LIMIT 1",
            (DEMO_WORKSPACE_NAME,),
        )
        if row is not None:
            return self._from_row(row)
        ws_id = new_id("ws")
        created_at = utcnow_iso()
        config = json.dumps({"demo": True})
        with self.db.tx() as conn:
            conn.execute(
                "INSERT INTO workspaces (id, name, kind, patient_generation, config_json, created_at)"
                " VALUES (?, ?, 'synthetic', 0, ?, ?)",
                (ws_id, DEMO_WORKSPACE_NAME, config, created_at),
            )
        return Workspace(
            id=ws_id,
            name=DEMO_WORKSPACE_NAME,
            kind="synthetic",
            patient_generation=0,
            config={"demo": True},
            created_at=created_at,
        )

    def generation(self, workspace_id: str) -> int:
        row = self.db.query_one("SELECT patient_generation FROM workspaces WHERE id = ?", (workspace_id,))
        if row is None:
            raise KeyError(workspace_id)
        return int(row["patient_generation"])

    @staticmethod
    def _from_row(row) -> Workspace:
        return Workspace(
            id=row["id"],
            name=row["name"],
            kind=row["kind"],
            patient_generation=row["patient_generation"],
            config=json.loads(row["config_json"]),
            created_at=row["created_at"],
        )
