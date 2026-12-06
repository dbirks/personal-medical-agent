"""GET /workspaces/{w}/records/drawers — the Aide Records file cabinet counts (brief §5.5)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_records_drawers import router as drawers_router
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.services import Services

WS = "ws_records"

DRAWER_ORDER = ["mychart", "uploads", "papers", "answers", "analyses"]
DRAWER_LABELS = ["MyChart", "Uploads", "Papers", "Your answers", "Analyses"]
DRAWER_KINDS = [
    ["fhir", "clinical_document"],
    ["manual_import"],
    ["publication"],
    ["user_observation"],
    ["analysis_result"],
]


@pytest.fixture
def env(db, tmp_settings):
    """Test client for the drawers route plus an ``add`` helper that files one source."""
    tmp_settings.data_dir.mkdir(parents=True, exist_ok=True)
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, name, kind) VALUES (?, 'Testy McFixture', 'synthetic')", (WS,)
        )
    app = FastAPI()
    app.state.services = Services(tmp_settings, db)
    app.include_router(drawers_router, prefix="/api/v1")
    catalog, vault = Catalog(db), Vault(tmp_settings.vault_dir, db)
    counter = {"sources": 0, "versions": 0}

    def add(kind: str, *, acquired_at: str | None = None, same_source: str | None = None) -> str:
        """File one version; ``same_source`` is an existing version id whose source is reused."""
        if same_source is None:
            counter["sources"] += 1
            source_id = catalog.upsert_source(WS, kind, "test", f"fixture-{counter['sources']}")
        else:
            row = db.query_one("SELECT source_id FROM source_versions WHERE id = ?", (same_source,))
            assert row is not None
            source_id = row["source_id"]
        counter["versions"] += 1
        blob = vault.put(f"fixture bytes {counter['versions']} {kind}".encode(), "text/plain")
        version_id = catalog.add_version(
            workspace_id=WS,
            source_id=source_id,
            kind=kind,
            raw_blob_sha256=blob,
            media_type="text/plain",
        )[0]
        if acquired_at is not None:
            with db.tx() as conn:
                conn.execute(
                    "UPDATE source_versions SET acquired_at = ? WHERE id = ?", (acquired_at, version_id)
                )
        return version_id

    client = TestClient(app)

    def drawers() -> list[dict]:
        response = client.get(f"/api/v1/workspaces/{WS}/records/drawers")
        assert response.status_code == 200, response.text
        return response.json()["drawers"]

    return client, add, drawers


def by_key(rows: list[dict]) -> dict[str, dict]:
    return {row["key"]: row for row in rows}


def test_drawers_come_back_in_contract_order_with_labels(env):
    _, _, drawers = env
    rows = drawers()
    assert [row["key"] for row in rows] == DRAWER_ORDER
    assert [row["label"] for row in rows] == DRAWER_LABELS
    assert [row["kinds"] for row in rows] == DRAWER_KINDS
    assert [row["count"] for row in rows] == [0, 0, 0, 0, 0]


@pytest.mark.parametrize(
    ("kind", "drawer_key"),
    [
        ("fhir", "mychart"),
        ("clinical_document", "mychart"),
        ("manual_import", "uploads"),
        ("publication", "papers"),
        ("user_observation", "answers"),
        ("analysis_result", "analyses"),
    ],
)
def test_version_kind_maps_to_its_drawer(env, kind, drawer_key):
    _, add, drawers = env
    add(kind)
    rows = by_key(drawers())
    assert rows[drawer_key]["count"] == 1
    assert sum(row["count"] for row in rows.values()) == 1


def test_count_is_sources_not_versions(env, db):
    _, add, drawers = env
    first = add("publication")
    second = add("publication", same_source=first)
    third = add("publication", same_source=second)
    versions = db.query_one(
        "SELECT COUNT(*) AS versions, COUNT(DISTINCT source_id) AS sources FROM source_versions"
        " WHERE id IN (?, ?, ?)",
        (first, second, third),
    )
    assert (versions["sources"], versions["versions"]) == (1, 3)
    rows = by_key(drawers())
    assert rows["papers"]["count"] == 1
    assert rows["papers"]["last_added_at"] is not None


def test_mychart_merges_both_kinds_and_keeps_the_latest_added(env):
    _, add, drawers = env
    add("fhir", acquired_at="2026-01-02T00:00:00+00:00")
    add("clinical_document", acquired_at="2026-01-09T00:00:00+00:00")
    rows = by_key(drawers())
    assert rows["mychart"]["count"] == 2
    assert rows["mychart"]["last_added_at"] == "2026-01-09T00:00:00+00:00"
    assert rows["papers"]["count"] == 0 and rows["answers"]["count"] == 0
    assert rows["papers"]["last_added_at"] is None


def test_mychart_last_sync_at_comes_from_connections(env, db):
    _, add, drawers = env
    add("fhir")
    assert by_key(drawers())["mychart"]["last_sync_at"] is None

    def connection(ident: str, last_sync_at: str | None) -> None:
        with db.tx() as conn:
            conn.execute(
                "INSERT INTO connections (id, workspace_id, provider_base, status, created_at, last_sync_at)"
                " VALUES (?, ?, 'https://sandbox.example/fhir', 'connected', '2026-01-01T00:00:00+00:00', ?)",
                (ident, WS, last_sync_at),
            )

    connection("conn-1", "2026-02-01T10:00:00+00:00")
    connection("conn-2", "2026-02-09T10:00:00+00:00")
    connection("conn-3", None)
    rows = by_key(drawers())
    assert rows["mychart"]["last_sync_at"] == "2026-02-09T10:00:00+00:00"
    assert all(row["last_sync_at"] is None for key, row in rows.items() if key != "mychart")


def test_other_workspaces_do_not_leak_into_the_counts(env, db):
    client, add, _ = env
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, name, kind) VALUES ('ws_other', 'Other Fixture', 'synthetic')"
        )
    add("publication")
    other = client.get("/api/v1/workspaces/ws_other/records/drawers")
    assert other.status_code == 200
    assert by_key(other.json()["drawers"])["papers"]["count"] == 0


def test_unknown_workspace_is_404(env):
    client, _, _ = env
    response = client.get("/api/v1/workspaces/ws_missing/records/drawers")
    assert response.status_code == 404
