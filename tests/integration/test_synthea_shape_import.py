from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_records import router
from health_research.connectors.fhir.importer import FhirImporter
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.operational.jobs import JobQueue
from health_research.services import Services

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "fhir" / "synthea-shape" / "bundle.json"

UNSUPPORTED_TYPES = (
    "CareTeam",
    "Claim",
    "Device",
    "ExplanationOfBenefit",
    "ImagingStudy",
    "Medication",
    "MedicationAdministration",
    "Provenance",
    "SupplyDelivery",
)


@pytest.fixture
def importer(db, tmp_path):
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id, name, kind) VALUES ('w', 'Synthea McFixture', 'synthetic')")
    return FhirImporter(db, Vault(tmp_path / "vault", db), Catalog(db), JobQueue(db))


def test_synthea_shape_imports_cleanly_and_is_idempotent(importer, db):
    assert FIXTURE.stat().st_size < 50_000
    first = importer.import_path("w", FIXTURE, "synthea")
    assert first.status == "completed"
    assert first.new_versions == 17
    assert first.reused_versions == 0

    second = importer.import_path("w", FIXTURE, "synthea")
    assert second.status == "completed"
    assert second.new_versions == 0
    assert second.reused_versions == 17
    assert not second.generation_bumped
    assert db.query_one("SELECT count(*) AS n FROM resource_versions")["n"] == 17


def test_synthea_shape_unsupported_resources_archived(importer, db):
    report = importer.import_path("w", FIXTURE, "synthea")
    for typ in UNSUPPORTED_TYPES:
        assert report.coverage[typ]["status"] == "unsupported"
        row = db.query_one(
            "SELECT s.raw_blob_sha256 FROM resource_index r "
            "JOIN source_versions s ON s.id = r.latest_version_id WHERE r.resource_type = ?",
            (typ,),
        )
        assert row is not None
        assert typ.encode("utf-8") in importer.vault.get(row["raw_blob_sha256"])


def test_synthea_shape_blood_pressure_components_normalized(importer, db):
    importer.import_path("w", FIXTURE, "synthea")
    rows = db.query(
        "SELECT o.code, o.display, o.value_type, o.value_num, o.unit, o.component_index, "
        "o.panel_resource_index_id, o.resource_index_id "
        "FROM normalized_observations o JOIN resource_index r ON r.id = o.resource_index_id "
        "WHERE r.resource_id = 'obs-bp-synthea' ORDER BY o.component_index"
    )
    assert len(rows) == 2
    assert [(r["code"], r["value_num"], r["unit"], r["component_index"]) for r in rows] == [
        ("8462-4", 78.0, "mm[Hg]", 0),
        ("8480-6", 122.0, "mm[Hg]", 1),
    ]
    assert all(r["panel_resource_index_id"] == r["resource_index_id"] for r in rows)


def test_synthea_shape_value_codeable_concept_and_string_components(importer, db):
    importer.import_path("w", FIXTURE, "synthea")
    cc = db.query_one(
        "SELECT o.code, o.value_type, o.value_text FROM normalized_observations o "
        "JOIN resource_index r ON r.id = o.resource_index_id WHERE r.resource_id = 'obs-smoking-cc'"
    )
    assert (cc["code"], cc["value_type"], cc["value_text"]) == (
        "72166-2",
        "codeableconcept",
        "Ex-smoker (finding)",
    )

    survey = db.query(
        "SELECT o.code, o.value_type, o.value_text, o.component_index FROM normalized_observations o "
        "JOIN resource_index r ON r.id = o.resource_index_id WHERE r.resource_id = 'obs-survey-comp' "
        "ORDER BY o.component_index"
    )
    assert [(r["code"], r["value_type"], r["value_text"], r["component_index"]) for r in survey] == [
        ("71802-3", "codeableconcept", "I have housing", 0),
        ("56799-0", "string", "100 Fixture Lane, Fictionville", 1),
    ]


def test_synthea_shape_document_reference_charset_stores_text(importer, db):
    importer.import_path("w", FIXTURE, "synthea")
    doc = db.query_one(
        "SELECT extraction_status, content_type, text_blob_sha256, title, encounter_ref "
        "FROM documents WHERE content_type = 'text/plain; charset=utf-8'"
    )
    assert doc is not None
    assert doc["extraction_status"] == "ok"
    assert doc["title"] == "History and physical note"
    assert doc["encounter_ref"] == "urn:uuid:11111111-1111-4111-8111-000000000002"
    assert (
        importer.vault.get(doc["text_blob_sha256"]) == b"SYNTHETIC NOTE: Patient in good health (fictional)."
    )


def test_synthea_shape_encounter_careplan_and_medref_events(importer, db):
    importer.import_path("w", FIXTURE, "synthea")
    rows = {
        r["kind"]: (r["code"], r["display"], r["effective_start"])
        for r in db.query("SELECT kind, code, display, effective_start FROM clinical_events")
    }
    assert rows["encounter"] == (
        "185345009",
        "Encounter for symptom (procedure)",
        "2024-03-10T09:00:00+00:00",
    )
    assert rows["care_plan"] == (
        "735985000",
        "Diabetes self management plan (record artifact)",
        "2024-03-10T09:00:00+00:00",
    )
    assert rows["medication_request"] == (
        "1535362",
        "sodium fluoride 0.0272 MG/MG Oral Gel",
        None,
    )
    assert rows["document"] == (
        "34117-2",
        "History and physical note",
        "2024-03-10T09:00:00+00:00",
    )


def test_synthea_shape_timeline_api_pagination(db, tmp_settings):
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id, name, kind) VALUES ('w', 'Synthea McFixture', 'synthetic')")
    tmp_settings.data_dir.mkdir(parents=True)
    app = FastAPI()
    app.state.services = Services(settings=tmp_settings, db=db)
    app.include_router(router)
    importer = FhirImporter(db, Vault(tmp_settings.vault_dir, db), Catalog(db), JobQueue(db))
    importer.import_path("w", FIXTURE, "synthea")

    with TestClient(app) as client:
        page1 = client.get("/workspaces/w/timeline", params={"limit": 2}).json()
        assert len(page1["observations"]["items"]) == 2
        assert page1["observations"]["next_cursor"] is not None
        assert len(page1["events"]["items"]) == 2
        assert page1["events"]["next_cursor"] is not None

        page2 = client.get(
            "/workspaces/w/timeline",
            params={
                "limit": 2,
                "obs_cursor": page1["observations"]["next_cursor"],
                "event_cursor": page1["events"]["next_cursor"],
            },
        ).json()
        assert len(page2["observations"]["items"]) == 2
        assert len(page2["events"]["items"]) == 2
        assert {r["id"] for r in page1["observations"]["items"]}.isdisjoint(
            r["id"] for r in page2["observations"]["items"]
        )
        assert {r["id"] for r in page1["events"]["items"]}.isdisjoint(
            r["id"] for r in page2["events"]["items"]
        )
