from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_evidence import router
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.services import Services


@pytest.fixture
def env(db, tmp_settings):
    tmp_settings.data_dir.mkdir(parents=True)
    with db.tx() as c:
        c.execute(
            "INSERT INTO workspaces(id,name,kind) VALUES ('w','Fixture','synthetic'),('other','Other','synthetic')"
        )
    app = FastAPI()
    app.state.services = Services(tmp_settings, db)
    app.include_router(router, prefix="/api/v1")
    catalog, vault = Catalog(db), Vault(tmp_settings.vault_dir, db)

    def add(data=b"hello world", media="text/plain", parents=(), kind="user_observation"):
        source = catalog.upsert_source(
            "w", kind, "test", str(len(db.query("SELECT id FROM sources"))), {"title": "Fixture"}
        )
        blob = vault.put(data, media)
        return catalog.add_version(
            workspace_id="w",
            source_id=source,
            kind=kind,
            raw_blob_sha256=blob,
            media_type=media,
            parent_source_version_ids=parents,
        )[0]

    return TestClient(app), catalog, add


def test_evidence_list_filter_paging(env):
    client, catalog, add = env
    a, b = add(), add()
    catalog.add_status_event(a, "retracted", "user")
    page = client.get("/api/v1/workspaces/w/evidence", params={"limit": 1}).json()
    assert len(page["items"]) == 1 and page["next_cursor"]
    second = client.get(
        "/api/v1/workspaces/w/evidence", params={"limit": 1, "cursor": page["next_cursor"]}
    ).json()
    assert second["items"][0]["version_id"] != page["items"][0]["version_id"]
    filtered = client.get(
        "/api/v1/workspaces/w/evidence", params={"kind": "user_observation", "status": "retracted"}
    ).json()
    assert [i["version_id"] for i in filtered["items"]] == [a]
    assert b != a


def test_detail_lineage_status(env):
    client, catalog, add = env
    a = add()
    b = add(parents=(a,))
    catalog.add_status_event(a, "retracted", "user")
    detail = client.get(f"/api/v1/evidence/{a}", params={"workspace_id": "w"}).json()
    assert len(detail["status_history"]) == 2 and detail["children"][0]["id"] == b and detail["acquisitions"]
    assert client.get(f"/api/v1/evidence/{b}", params={"workspace_id": "w"}).json()["parents"][0]["id"] == a


@pytest.mark.parametrize(
    ("data", "media", "expected", "attachment"),
    [
        (b'{"resourceType":"Patient"}', "application/fhir+json", '  "resourceType": "Patient"', False),
        (b"plain", "text/plain", "plain", False),
        (b"<p>&lt;script&gt;</p>", "text/html", "&lt;script&gt;", False),
        (b"\x00\xff", "application/pdf", None, True),
    ],
)
def test_content(env, data, media, expected, attachment):
    client, _, add = env
    version = add(data, media)
    response = client.get(f"/api/v1/evidence/{version}/content", params={"workspace_id": "w"})
    assert response.headers["x-content-type-options"] == "nosniff"
    assert ("attachment" in response.headers.get("content-disposition", "")) == attachment
    if expected is not None:
        assert expected in response.text
    else:
        assert response.content == data


def test_workspace_mismatch(env):
    client, _, add = env
    v = add()
    for suffix in ("", "/content", "/passage", "/summary"):
        assert (
            client.get(
                f"/api/v1/evidence/{v}{suffix}", params={"workspace_id": "other", "q": "hello"}
            ).status_code
            == 404
        )


def test_passage_spans(env):
    client, _, add = env
    v = add()
    url = f"/api/v1/evidence/{v}/passage"
    result = client.get(url, params={"workspace_id": "w", "start": 0, "end": 5}).json()
    assert result == {"text": "hello world", "spans": [{"start": 0, "end": 5}]}
    assert client.get(url, params={"workspace_id": "w", "q": "world"}).json()["spans"]


def test_summary_reads_fhir_as_plain_language(env):
    client, _, add = env
    observation = {
        "resourceType": "Observation",
        "status": "final",
        "code": {"coding": [{"code": "2345-7", "display": "Glucose [Mass/volume] in Serum or Plasma"}]},
        "valueQuantity": {"value": 104, "unit": "mg/dL"},
    }
    version = add(json.dumps(observation).encode(), "application/fhir+json", kind="fhir")
    result = client.get(f"/api/v1/evidence/{version}/summary", params={"workspace_id": "w"}).json()
    assert result == {
        "summary": "Glucose [Mass/volume] in Serum or Plasma 104 mg/dL",
        "resource_type": "Observation",
    }
    # Patient is never summarized, but its type is still reported.
    patient = add(json.dumps({"resourceType": "Patient"}).encode(), "application/fhir+json", kind="fhir")
    assert client.get(f"/api/v1/evidence/{patient}/summary", params={"workspace_id": "w"}).json() == {
        "summary": None,
        "resource_type": "Patient",
    }


def test_summary_is_null_for_non_fhir(env):
    client, _, add = env
    for data, media in ((b"plain fixture text", "text/plain"), (b"[1, 2, 3]", "application/json")):
        version = add(data, media)
        assert client.get(f"/api/v1/evidence/{version}/summary", params={"workspace_id": "w"}).json() == {
            "summary": None,
            "resource_type": None,
        }
