"""Settings routes (spec §16.4, §4.3): safe runtime-adjustable settings over the `app_settings` table.

Never expose model API keys or the base URL itself — only whether a base URL is configured.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from health_research.api.deps import get_services
from health_research.config import ReasoningEffort, Settings
from health_research.ids import utcnow_iso
from health_research.operational.db import Database
from health_research.services import Services

router = APIRouter(tags=["settings"])

EDITABLE_KEYS = (
    "inference_concurrency",
    "research_workers",
    "auto_discovery",
    "external_literature_enabled",
    "analysis_execution_enabled",
    "model_reasoning_effort",
)


class SettingsPatch(BaseModel):
    """Validated PATCH body: any subset of the editable keys, nothing else."""

    model_config = ConfigDict(extra="forbid")

    inference_concurrency: int | None = Field(default=None, ge=1, le=64)
    research_workers: int | None = Field(default=None, ge=1, le=64)
    auto_discovery: bool | None = None
    external_literature_enabled: bool | None = None
    analysis_execution_enabled: bool | None = None
    model_reasoning_effort: ReasoningEffort | None = None


class SettingsStore:
    """Stored overrides over Settings defaults for the editable keys."""

    def __init__(self, db: Database, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def effective(self) -> dict[str, Any]:
        rows = self.db.query("SELECT key, value_json FROM app_settings")
        stored: dict[str, Any] = {}
        for row in rows:
            if row["key"] in EDITABLE_KEYS:
                try:
                    stored[row["key"]] = json.loads(row["value_json"])
                except json.JSONDecodeError:
                    pass
        return {key: stored.get(key, getattr(self.settings, key)) for key in EDITABLE_KEYS}

    def update(self, patch: dict[str, Any] | SettingsPatch) -> dict[str, Any]:
        """Store validated overrides (gate-checked by the caller) and return the effective values."""
        model = patch if isinstance(patch, SettingsPatch) else SettingsPatch.model_validate(patch)
        values = model.model_dump(exclude_unset=True)
        with self.db.tx() as conn:
            for key, value in values.items():
                conn.execute(
                    "INSERT INTO app_settings (key, value_json, updated_at) VALUES (?, ?, ?)"
                    " ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,"
                    " updated_at = excluded.updated_at",
                    (key, json.dumps(value), utcnow_iso()),
                )
        return self.effective()


def _check_analysis_gate(services: Services) -> None:
    """Reject enabling analysis execution unless the configured runner reports isolation available."""
    runner = services.extras.get("analysis_runner")
    if runner is None:
        analysis = services.extras.get("analysis")
        runner = getattr(analysis, "runner", None)
    if runner is None:
        raise HTTPException(status_code=409, detail="analysis runner not configured")
    raw_status = getattr(runner, "status", None)
    status = raw_status() if callable(raw_status) else raw_status
    if not getattr(status, "enabled", False):
        reason = getattr(status, "reason", None) or "unknown"
        raise HTTPException(status_code=409, detail=f"analysis runner isolation unavailable: {reason}")


@router.get("/settings")
def read_settings(services: Services = Depends(get_services)) -> dict[str, Any]:
    store = SettingsStore(services.db, services.settings)
    settings = services.settings
    return {
        "model": {
            "mode": settings.model_mode,
            "name": settings.model_name,
            "base_url_configured": bool(settings.model_base_url),
            "context_limit": settings.model_context_limit,
        },
        "data_dir": str(settings.data_dir),
        "listen_host": settings.listen_host,
        "editable": store.effective(),
    }


@router.patch("/settings")
def patch_settings(body: SettingsPatch, services: Services = Depends(get_services)) -> dict[str, Any]:
    values = body.model_dump(exclude_unset=True)
    if values.get("analysis_execution_enabled") is True:
        _check_analysis_gate(services)
    store = SettingsStore(services.db, services.settings)
    try:
        effective = store.update(body)
    except ValidationError as e:
        raise HTTPException(status_code=422, detail=e.errors()) from None
    broker = services.extras.get("broker")
    set_concurrency = getattr(broker, "set_concurrency", None)
    if callable(set_concurrency):
        set_concurrency(effective["inference_concurrency"])
    return read_settings(services=services)
