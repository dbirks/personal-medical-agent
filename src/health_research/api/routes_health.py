from __future__ import annotations

from fastapi import APIRouter, Request

from health_research.safe_mode import SafeMode, safe_mode_payload

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
def ready(request: Request) -> dict[str, object]:
    services = request.app.state.services
    blockers = services.settings.validate_runtime()
    model_mode = services.settings.model_mode
    checks: dict[str, object] = {
        "sqlite": "ok",
        "model": {
            "mode": model_mode,
            "ready": model_mode == "fake" or bool(services.settings.model_base_url),
        },
    }
    if model_mode == "fake":
        blockers = [*blockers, "Model not connected: running with the scripted fake model (development mode)"]
    payload: dict[str, object] = {
        "ready": not [b for b in blockers if "fake" not in b],
        "blockers": blockers,
        "checks": checks,
    }
    safe_mode = services.extras.get("safe_mode")
    if isinstance(safe_mode, SafeMode):
        payload["safe_mode"] = safe_mode_payload(safe_mode)
    analysis = services.extras.get("analysis")
    runner = getattr(analysis, "runner", None)
    if runner is not None:
        status = runner.status()
        payload["analysis_runner"] = {"enabled": status.enabled, "reason": status.reason}
    return payload
