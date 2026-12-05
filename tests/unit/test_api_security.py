from __future__ import annotations

import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_evidence import router as evidence_router
from health_research.api.routes_records import router as records_router
from health_research.api.security import install_security
from health_research.app import FRONTEND_DIST, _mount_frontend
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.services import Services


@pytest.fixture
def client(db, tmp_settings):
    tmp_settings.data_dir.mkdir(parents=True)
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id,name,kind) VALUES ('w','Testy McFixture','synthetic')")
    app = FastAPI()
    app.state.services = Services(tmp_settings, db)
    app.include_router(records_router, prefix="/api/v1")
    app.include_router(evidence_router, prefix="/api/v1")
    _mount_frontend(app)
    install_security(app, tmp_settings)
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client


def test_host_allowlist(client):
    for host in ("127.0.0.1:8765", "localhost", "[::1]"):
        assert client.get("/", headers={"host": host}).status_code == 200
    assert client.get("/", headers={"host": "evil.example"}).status_code == 421


def test_origin(client):
    url = "/api/v1/workspaces/w/imports"
    assert (
        client.post(url, json={"fixture": "base"}, headers={"origin": "http://evil.example"}).status_code
        == 403
    )
    assert (
        client.post(url, json={"fixture": "base"}, headers={"origin": "http://localhost"}).status_code == 202
    )
    assert client.post(url, json={}, headers={"origin": "http://localhost:9999"}).status_code == 403


def test_form_content_rejected(client):
    assert client.post("/api/v1/workspaces/w/imports", data={"fixture": "base"}).status_code == 415


def test_response_headers(client):
    for path in ("/", "/api/v1/workspaces/w/timeline"):
        response = client.get(path)
        assert "script-src 'self'" in response.headers["content-security-policy"]
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"
        if path.startswith("/api/"):
            assert response.headers["cache-control"] == "no-store"


def test_import_paths(client, tmp_settings, tmp_path):
    imports = tmp_settings.data_dir / "imports"
    imports.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    (imports / "escape").symlink_to(outside)
    url = "/api/v1/workspaces/w/imports"
    for path in (outside, imports / ".." / ".." / "outside.json", imports / "escape"):
        assert client.post(url, json={"path": str(path)}).status_code == 403
    (imports / "nested.json").symlink_to(outside)
    assert client.post(url, json={"path": str(imports)}).status_code == 403
    assert client.post(url, json={"path": "fixtures/fhir/base"}).status_code == 202


def test_html_source_is_safe(client, db, tmp_settings):
    catalog = Catalog(db)
    vault = Vault(tmp_settings.vault_dir, db)
    source = catalog.upsert_source("w", "user_observation", "test", "html", {"title": "Fixture"})
    blob = vault.put(b"<script>alert('fictional')</script>", "text/html")
    version, _ = catalog.add_version(
        workspace_id="w",
        source_id=source,
        kind="user_observation",
        raw_blob_sha256=blob,
        media_type="text/html",
    )
    response = client.get(f"/api/v1/evidence/{version}/content", params={"workspace_id": "w"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")


@pytest.mark.skipif(
    not (FRONTEND_DIST / "index.html").exists(),
    reason="frontend not built (CI frontend job checks dist/index.html for inline scripts)",
)
def test_built_spa_has_no_inline_scripts(client):
    response = client.get("/")
    assert response.status_code == 200
    scripts = re.findall(r"<script\b([^>]*)>", response.text, flags=re.IGNORECASE)
    assert scripts and all(re.search(r"\bsrc\s*=", script, flags=re.IGNORECASE) for script in scripts)
    assert "script-src 'self'" in response.headers["content-security-policy"]
