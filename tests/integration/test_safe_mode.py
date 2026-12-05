"""Integration tests: read-only safe mode + /ready readiness fields (spec §18.2)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.app import create_app
from health_research.safe_mode import SafeMode, install_safe_mode


def _fake_app() -> tuple[FastAPI, SafeMode]:
    """Small app with fake /api/v1 routes, safe-mode installed, no full service wiring."""
    app = FastAPI()
    safe_mode = SafeMode()
    install_safe_mode(app, safe_mode)

    @app.get("/api/v1/items")
    def get_items() -> dict[str, Any]:
        return {"items": []}

    @app.post("/api/v1/items")
    def post_items() -> dict[str, Any]:
        return {"id": "new"}

    @app.patch("/api/v1/items/1")
    def patch_item() -> dict[str, Any]:
        return {"ok": True}

    @app.delete("/api/v1/items/1")
    def delete_item() -> dict[str, Any]:
        return {"deleted": True}

    return app, safe_mode


@pytest.mark.parametrize(
    ("method", "url"),
    [("POST", "/api/v1/items"), ("PATCH", "/api/v1/items/1"), ("DELETE", "/api/v1/items/1")],
)
def test_blocked_writes_get_503_with_recovery_and_get_still_works(method: str, url: str) -> None:
    app, safe_mode = _fake_app()
    safe_mode.enter("database disk image is malformed", ["restore from backup", "restart"])
    with TestClient(app) as client:
        resp = client.request(method, url)
        assert resp.status_code == 503
        body = resp.json()
        assert body["error"] == "safe_mode"
        assert body["reason"] == "database disk image is malformed"
        assert body["recovery"] == ["restore from backup", "restart"]
        assert client.get("/api/v1/items").status_code == 200


def test_db_error_enters_safe_mode_and_blocks_writes() -> None:
    app, safe_mode = _fake_app()

    @app.get("/api/v1/broken")
    def broken() -> None:
        raise sqlite3.DatabaseError("database disk image is malformed")

    with TestClient(app) as client:
        resp = client.get("/api/v1/broken")
        assert resp.status_code == 503
        body = resp.json()
        assert body["error"] == "safe_mode"
        assert "malformed" in body["reason"]
        assert body["recovery"]
        assert safe_mode.active
        assert safe_mode.reason is not None
        assert safe_mode.recovery
        assert safe_mode.entered_at
        # now writes are rejected by the middleware
        assert client.post("/api/v1/items").status_code == 503
        assert client.get("/api/v1/items").status_code == 200


def test_locked_error_does_not_enter_safe_mode() -> None:
    app, safe_mode = _fake_app()

    @app.get("/api/v1/locked")
    def locked() -> None:
        raise sqlite3.OperationalError("database is locked")

    with TestClient(app) as client:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            client.get("/api/v1/locked")
        assert not safe_mode.active
        # safe mode was never entered, so writes are still allowed
        assert client.post("/api/v1/items").status_code == 200


def test_non_db_exceptions_are_not_swallowed() -> None:
    app, safe_mode = _fake_app()

    @app.get("/api/v1/boom")
    def boom() -> None:
        raise ValueError("not a database problem")

    with TestClient(app) as client:
        with pytest.raises(ValueError, match="not a database problem"):
            client.get("/api/v1/boom")
        assert not safe_mode.active


@pytest.fixture
def ready_app(tmp_settings) -> Iterator[tuple[TestClient, SafeMode]]:
    """Full app (lifespan) with a SafeMode wired into services.extras."""
    app = create_app(tmp_settings)
    safe_mode = SafeMode()
    install_safe_mode(app, safe_mode)  # before the first request: middleware stack is frozen at start-up
    with TestClient(app) as client:
        client.app.state.services.extras["safe_mode"] = safe_mode
        yield client, safe_mode


def test_ready_shows_safe_mode_inactive_then_active(ready_app: tuple[TestClient, SafeMode]) -> None:
    client, safe_mode = ready_app
    payload = client.get("/api/v1/ready").json()
    assert payload["safe_mode"] == {"active": False, "reason": None, "recovery": [], "entered_at": None}
    safe_mode.enter("corruption detected at startup", ["restore from backup"])
    payload = client.get("/api/v1/ready").json()
    assert payload["safe_mode"]["active"] is True
    assert payload["safe_mode"]["reason"] == "corruption detected at startup"
    assert payload["safe_mode"]["recovery"] == ["restore from backup"]
    assert payload["safe_mode"]["entered_at"]
    # pre-existing /ready fields are untouched
    assert "ready" in payload and "blockers" in payload and "checks" in payload
    assert payload["checks"]["sqlite"] == "ok"


def test_ready_shows_analysis_runner(ready_app: tuple[TestClient, SafeMode]) -> None:
    client, _ = ready_app
    payload = client.get("/api/v1/ready").json()
    analysis_runner = payload["analysis_runner"]
    # tmp_settings keeps analysis_execution_enabled at its default (False)
    assert analysis_runner == {"enabled": False, "reason": "disabled by configuration"}
