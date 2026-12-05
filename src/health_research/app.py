"""FastAPI application: lifespan, API routes, and same-origin static frontend (spec §3.2, §4.2)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from health_research.api import api_router
from health_research.api.security import install_security
from health_research.config import Settings, load_settings
from health_research.safe_mode import SafeMode, install_safe_mode
from health_research.services import Services, build_services, start_worker_pool

FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        svc = services or build_services(settings, safe_mode=safe_mode)
        svc.extras.setdefault("safe_mode", safe_mode)
        app.state.services = svc
        pool = None
        if services is None and settings.run_workers and not safe_mode.active:
            pool = await start_worker_pool(svc)
        try:
            yield
        finally:
            if pool is not None:
                await pool.stop(5.0)
            if services is None:
                svc.close()

    safe_mode = (services.extras.get("safe_mode") if services else None) or SafeMode()
    app = FastAPI(title="Health Research", version="0.1.0", lifespan=lifespan)
    install_security(app, settings)
    install_safe_mode(app, safe_mode)
    app.include_router(api_router)
    _mount_frontend(app)
    return app


def _mount_frontend(app: FastAPI) -> None:
    dist = FRONTEND_DIST
    if not (dist / "index.html").exists():

        @app.get("/", include_in_schema=False)
        def no_frontend() -> dict[str, str]:
            return {"detail": "Frontend not built. Run `uv run health-research serve --build`."}

        return

    if (dist / "assets").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and dist.resolve() in candidate.parents:
            return FileResponse(candidate)
        # The entry document must revalidate so a rebuilt UI is picked up; hashed /assets stay cacheable.
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})
