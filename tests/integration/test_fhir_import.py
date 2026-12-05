from __future__ import annotations

from pathlib import Path

import pytest

from health_research.connectors.fhir.importer import FhirImporter
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.operational.jobs import JobQueue

FIX = Path("fixtures/fhir")


@pytest.fixture
def importer(db, tmp_path):
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id,name,kind) VALUES ('w','Testy McFixture','synthetic')")
    return FhirImporter(db, Vault(tmp_path / "vault", db), Catalog(db), JobQueue(db))


def test_a02_exact_import_identity(importer, db):
    first = importer.import_path("w", FIX / "base", "provider")
    second = importer.import_path("w", FIX / "base", "provider")
    assert first.new_versions == sum(first.counts.values())
    assert second.reused_versions == sum(second.counts.values())
    assert second.new_versions == 0 and not second.generation_bumped
    assert db.query_one("SELECT count(*) AS n FROM resource_versions")["n"] == first.new_versions


def test_a03_provider_scope(importer, db):
    for provider in ("a", "b"):
        importer.import_path("w", FIX / "two-providers" / f"provider-{provider}.json", provider)
    assert (
        db.query_one(
            "SELECT count(*) AS n FROM resource_index WHERE resource_type='Observation' AND resource_id='obs-1'"
        )["n"]
        == 2
    )


def test_a04_pagination_coverage(importer):
    page1 = (FIX / "paged/page1.json").read_bytes()
    page2 = (FIX / "paged/page2.json").read_bytes()
    first = importer.import_documents(
        "w",
        "provider",
        [("page1", page1, "application/json"), ("page2", b"", "error:failed")],
        source_label="pages",
        requested_types=["Observation"],
    )
    assert first.coverage["Observation"]["status"] == "partial"
    assert first.coverage["Observation"]["errors"]
    second = importer.import_documents(
        "w",
        "provider",
        [("page1", page1, "application/json"), ("page2", page2, "application/json")],
        source_label="pages",
        requested_types=["Observation"],
    )
    assert second.coverage["Observation"]["status"] == "complete"
    assert second.reused_versions > 0


def test_a11_new_event_vs_correction(importer, db):
    base = importer.import_path("w", FIX / "base", "provider")
    assert base.coverage["Basic"]["status"] == "unsupported"
    assert db.query_one("SELECT id FROM normalized_observations WHERE effective_precision='month'")
    doc = db.query_one("SELECT text_blob_sha256 FROM documents WHERE extraction_status='ok' ORDER BY rowid")
    assert importer.vault.get(doc["text_blob_sha256"]) == (FIX / "base/notes/note-a.txt").read_bytes()
    result = importer.import_path("w", FIX / "corrections/bundle-v2.json", "provider")
    assert result.generation_bumped
    assert db.query_one("SELECT count(*) AS n FROM normalized_observations WHERE superseded=1")["n"] > 0
    assert db.query_one("SELECT id FROM normalized_observations WHERE effective_start LIKE '2022-06-01%'")
    assert db.query_one("SELECT id FROM source_status_events WHERE status='entered_in_error'")
    assert db.query_one("SELECT id FROM source_status_events WHERE status='corrected'")
    assert db.query_one("SELECT count(*) AS n FROM generation_events WHERE workspace_id='w'")["n"] == 2


def test_fixture_api(db, tmp_settings):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from health_research.api.routes_records import router
    from health_research.services import Services

    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id,name,kind) VALUES ('w','Testy McFixture','synthetic')")
    tmp_settings.data_dir.mkdir(parents=True)
    app = FastAPI()
    app.state.services = Services(settings=tmp_settings, db=db)
    app.include_router(router)
    with TestClient(app) as client:
        response = client.post("/workspaces/w/imports", json={"fixture": "base"})
        assert response.status_code == 202
        timeline = client.get("/workspaces/w/timeline").json()
        assert any(row["unit"] for row in timeline["observations"]["items"])


@pytest.fixture
def base_import(importer):
    return importer.import_path("w", FIX / "base", "provider")


@pytest.fixture
def corrected(importer, base_import):
    return importer.import_path("w", FIX / "corrections/bundle-v2.json", "provider")


def test_a02_counts_unchanged(importer, db, base_import):
    tables = ("resource_index", "resource_versions", "normalized_observations")
    before = [db.query_one(f"SELECT count(*) n FROM {t}")["n"] for t in tables]
    importer.import_path("w", FIX / "base", "provider")
    assert before == [db.query_one(f"SELECT count(*) n FROM {t}")["n"] for t in tables]


def test_a02_reused_acquisition_receipts(importer, db, base_import):
    importer.import_path("w", FIX / "base", "provider")
    n = db.query_one(
        "SELECT count(*) n FROM acquisitions a JOIN source_versions s ON s.id=a.source_version_id WHERE s.kind='fhir' AND a.outcome='reused'"
    )["n"]
    assert n == sum(base_import.counts.values())


def test_a04_page_resources_kept(importer, db):
    importer.import_documents(
        "w",
        "p",
        [
            ("page1", (FIX / "paged/page1.json").read_bytes(), "application/json"),
            ("page2", b"", "error:failed"),
        ],
        source_label="p",
        requested_types=["Observation"],
    )
    assert db.query_one("SELECT count(*) n FROM resource_index WHERE resource_type='Observation'")["n"] > 0


def test_a04_page_errors_scoped_to_type(importer):
    page = (FIX / "paged/page1.json").read_bytes()
    report = importer.import_documents(
        "w",
        "p",
        [
            ("page1", page, "application/json"),
            ("https://example.test/Observation?page=2", b"", "error:failed"),
        ],
        source_label="p",
        requested_types=["Observation", "Condition"],
    )
    assert report.coverage["Observation"]["status"] == "partial"
    assert report.coverage["Observation"]["errors"]
    assert report.coverage["Condition"]["status"] == "complete"
    assert not report.coverage["Condition"]["errors"]


def test_a04_success_after_failure_no_duplicates_or_deletions(importer, db):
    page1 = (FIX / "paged/page1.json").read_bytes()
    page2 = (FIX / "paged/page2.json").read_bytes()
    importer.import_documents(
        "w",
        "p",
        [("page1", page1, "application/json"), ("page2", b"", "error:failed")],
        source_label="p",
        requested_types=["Observation"],
    )
    old_ids = {r["id"] for r in db.query("SELECT id FROM resource_index")}
    report = importer.import_documents(
        "w",
        "p",
        [("page1", page1, "application/json"), ("page2", page2, "application/json")],
        source_label="p",
        requested_types=["Observation"],
    )
    assert report.coverage["Observation"]["status"] == "complete"
    assert old_ids <= {r["id"] for r in db.query("SELECT id FROM resource_index")}
    assert (
        db.query_one("SELECT count(*) n FROM resource_versions")["n"]
        == report.new_versions + report.reused_versions
    )


def test_a11_corrected_value_retains_old_row(db, corrected):
    rows = db.query(
        "SELECT o.value_num, o.superseded FROM normalized_observations o JOIN resource_index r ON r.id=o.resource_index_id WHERE r.resource_id='obs-glucose-1' ORDER BY o.created_at, o.rowid"
    )
    assert [(r["value_num"], r["superseded"]) for r in rows] == [(98, 1), (96, 0)]


def test_a11_new_observation_is_separate_event(db, corrected):
    assert db.query_one(
        "SELECT o.id FROM normalized_observations o JOIN resource_index r ON r.id=o.resource_index_id WHERE r.resource_id='obs-glucose-6' AND o.effective_start='2022-06-01' AND o.superseded=0"
    )


def test_a11_entered_in_error_status(importer, db, corrected):
    row = db.query_one("SELECT source_version_id FROM source_status_events WHERE status='entered_in_error'")
    assert str(importer.catalog.current_status(row["source_version_id"])) == "entered_in_error"


def test_a11_replaced_document_status(importer, db, corrected):
    row = db.query_one(
        "SELECT v.source_version_id FROM resource_versions v JOIN resource_index r ON r.id=v.resource_index_id WHERE r.resource_id='docref-note-b' ORDER BY v.created_at, v.rowid LIMIT 1"
    )
    assert str(importer.catalog.current_status(row["source_version_id"])) == "corrected"


def test_a11_generation_once_per_changed_import(db, corrected):
    assert db.query_one("SELECT count(*) n FROM generation_events WHERE workspace_id='w'")["n"] == 2


def test_a11_identical_import_does_not_bump(importer, db, base_import):
    result = importer.import_path("w", FIX / "base", "provider")
    assert not result.generation_bumped
    assert db.query_one("SELECT count(*) n FROM generation_events WHERE workspace_id='w'")["n"] == 1


def test_a11_month_precision_preserved(db, base_import):
    row = db.query_one(
        "SELECT effective_start, effective_precision FROM normalized_observations WHERE effective_precision='month'"
    )
    assert (row["effective_start"], row["effective_precision"]) == ("2021-03", "month")


def test_a11_unsupported_archived(importer, db, base_import):
    assert base_import.coverage["Basic"]["status"] == "unsupported"
    row = db.query_one(
        "SELECT s.raw_blob_sha256 FROM resource_index r JOIN source_versions s ON s.id=r.latest_version_id WHERE r.resource_type='Basic'"
    )
    assert b'"resourceType":"Basic"' in importer.vault.get(row["raw_blob_sha256"])


def test_a11_inline_attachment_text(importer, db, base_import):
    rows = db.query("SELECT text_blob_sha256 FROM documents WHERE extraction_status='ok'")
    assert (FIX / "base/notes/note-a.txt").read_bytes() in [
        importer.vault.get(r["text_blob_sha256"]) for r in rows
    ]


def test_a02_unexpected_failure_marks_run_failed(importer, db, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("synthetic failure")

    monkeypatch.setattr(importer.vault, "put", fail)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        importer.import_path("w", FIX / "base", "provider")
    row = db.query_one("SELECT status, finished_at, error FROM import_runs")
    assert row["status"] == "failed" and row["finished_at"] and "synthetic failure" in row["error"]


def test_a11_api_fixture_import_accepted(db, tmp_settings):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from health_research.api.routes_records import router
    from health_research.services import Services

    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id,name,kind) VALUES ('w','Testy McFixture','synthetic')")
    tmp_settings.data_dir.mkdir(parents=True)
    app = FastAPI()
    app.state.services = Services(settings=tmp_settings, db=db)
    app.include_router(router)
    with TestClient(app) as client:
        result = client.post("/workspaces/w/imports", json={"fixture": "base"})
        assert result.status_code == 202 and result.json()["import_run_id"]


def test_a11_api_timeline_original_units(db, tmp_settings):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from health_research.api.routes_records import router
    from health_research.services import Services

    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id,name,kind) VALUES ('w','Testy McFixture','synthetic')")
    tmp_settings.data_dir.mkdir(parents=True)
    app = FastAPI()
    app.state.services = Services(settings=tmp_settings, db=db)
    app.include_router(router)
    with TestClient(app) as client:
        client.post("/workspaces/w/imports", json={"fixture": "base"})
        rows = client.get("/workspaces/w/timeline").json()["observations"]["items"]
        assert any(row["code"] == "2345-7" and row["unit"] == "mg/dL" for row in rows)
