"""Offline FHIR brand directory: builder script, local search, and the directory route."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_fhir_directory import router
from health_research.config import Settings
from health_research.connectors.fhir import directory as directory_module
from health_research.connectors.fhir.directory import Directory, DirectoryItem, load_directory
from health_research.services import Services

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_BUNDLE = REPO_ROOT / "fixtures" / "directory" / "sample-brands-bundle.json"


def _load_builder() -> Any:
    spec = importlib.util.spec_from_file_location(
        "build_fhir_directory", REPO_ROOT / "scripts" / "build_fhir_directory.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def builder() -> Any:
    return _load_builder()


@pytest.fixture
def built(builder: Any, tmp_path: Path) -> dict[str, Any]:
    out = tmp_path / "epic-brands.json"
    assert builder.main([str(SAMPLE_BUNDLE), "-o", str(out)]) == 0
    return json.loads(out.read_text(encoding="utf-8"))


def _write_directory(settings: Settings, payload: dict[str, Any]) -> Path:
    path = settings.data_dir / "directory" / "epic-brands.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _client(settings: Settings) -> TestClient:
    app = FastAPI()
    app.state.services = Services(settings, db=None)  # the directory route never touches the db
    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


def test_build_script_emits_brands_and_partof_facilities(built: dict[str, Any]) -> None:
    assert built["source"] == "https://open.epic.com/Endpoints/Brands"
    assert built["vendor"] == "epic"
    assert built["generated_at"]
    items = {item["name"]: item for item in built["items"]}
    assert set(items) == {"Fictional Valley Health", "Fictional Valley East", "Harbor Bay Systems"}
    assert items["Fictional Valley Health"]["fhir_base_url"] == (
        "https://fhir.fictional-valley.example/api/FHIR/R4"
    )
    assert items["Fictional Valley Health"]["aliases"] == ["Fictional Valley", "FVH Medical Group"]
    assert (items["Fictional Valley Health"]["city"], items["Fictional Valley Health"]["state"]) == (
        "Fictionton",
        "CA",
    )
    # facility has no own endpoint: resolved through partOf -> brand
    assert (
        items["Fictional Valley East"]["fhir_base_url"] == "https://fhir.fictional-valley.example/api/FHIR/R4"
    )
    assert items["Fictional Valley East"]["aliases"] == []


def test_build_script_excludes_inactive_endpoint(built: dict[str, Any]) -> None:
    names = {item["name"] for item in built["items"]}
    assert "Dormant Clinic" not in names
    assert "Landfill Health (no published endpoint)" not in names


def test_build_script_dedupes_facility_named_like_brand(built: dict[str, Any]) -> None:
    harbor = [item for item in built["items"] if item["name"] == "Harbor Bay Systems"]
    assert len(harbor) == 1


def test_build_script_strips_trailing_slash_and_sorts(built: dict[str, Any]) -> None:
    names = [item["name"] for item in built["items"]]
    assert names == sorted(names, key=str.casefold)
    assert built["items"][names.index("Harbor Bay Systems")]["fhir_base_url"] == (
        "https://fhir.harbor-bay.example/api/FHIR/R4"
    )


def _directory() -> Directory:
    return Directory(
        [
            DirectoryItem(
                name="Fictional Valley Health",
                aliases=["Fictional Valley"],
                city="Fictionton",
                state="CA",
                fhir_base_url="https://fhir.fictional-valley.example/api/FHIR/R4",
            ),
            DirectoryItem(
                name="Valley Medical",
                city="Valdosta",
                state="GA",
                fhir_base_url="https://fhir.valley-medical.example/api/FHIR/R4",
            ),
            DirectoryItem(
                name="Harbor Bay Systems",
                city="Brookfield",
                state="MI",
                fhir_base_url="https://fhir.harbor-bay.example/api/FHIR/R4",
            ),
        ],
        generated_at="2026-01-01T00:00:00+00:00",
        source="https://open.epic.com/Endpoints/Brands",
    )


def test_search_and_matches_tokens_across_fields_case_insensitive() -> None:
    directory = _directory()
    assert [item.name for item in directory.search("FICTIONAL ca")] == ["Fictional Valley Health"]
    assert [item.name for item in directory.search("valley ga")] == ["Valley Medical"]
    assert [item.name for item in directory.search("fictional brookfield")] == []
    assert [item.name for item in directory.search("harbor mi systems")] == ["Harbor Bay Systems"]


def test_search_ranks_name_prefix_before_substring() -> None:
    directory = _directory()
    assert [item.name for item in directory.search("valley")] == ["Valley Medical", "Fictional Valley Health"]


def test_search_empty_query_and_limit() -> None:
    directory = _directory()
    assert directory.search("") == []
    assert directory.search("   ") == []
    assert len(directory.search("a", limit=2)) == 2
    assert [item.name for item in directory.search("a", limit=1)] == ["Fictional Valley Health"]


def test_load_directory_prefers_data_dir_over_repo_fixture(tmp_settings: Settings) -> None:
    directory_module.clear_cache()
    fake_repo_fixture = tmp_settings.data_dir.parent / "repo-fixture.json"
    fake_repo_fixture.write_text(
        json.dumps(
            {
                "source": "file://repo-fixture",
                "generated_at": "2026-01-01T00:00:00+00:00",
                "vendor": "epic",
                "items": [
                    {
                        "name": "Repo Fixture Clinic",
                        "aliases": [],
                        "city": "Rx",
                        "state": "ZZ",
                        "fhir_base_url": "https://repo-fixture.example/fhir",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    _write_directory(
        tmp_settings,
        {
            "source": "file://override",
            "generated_at": "2026-02-02T00:00:00+00:00",
            "vendor": "epic",
            "items": [
                {
                    "name": "Override Clinic",
                    "aliases": [],
                    "city": "Ov",
                    "state": "ZZ",
                    "fhir_base_url": "https://override.example/fhir",
                }
            ],
        },
    )
    original = directory_module.REPO_FIXTURE
    directory_module.REPO_FIXTURE = fake_repo_fixture
    try:
        directory = load_directory(tmp_settings)
    finally:
        directory_module.REPO_FIXTURE = original
        directory_module.clear_cache()
    assert len(directory) == 1
    assert directory.items[0].name == "Override Clinic"
    assert directory.source == "file://override"


def test_missing_directory_files_load_empty(tmp_settings: Settings) -> None:
    directory_module.clear_cache()
    missing_fixture = tmp_settings.data_dir.parent / "no-such-repo-fixture.json"
    original = directory_module.REPO_FIXTURE
    directory_module.REPO_FIXTURE = missing_fixture
    try:
        directory = load_directory(tmp_settings)
        client = _client(tmp_settings)
        response = client.get("/api/v1/connections/fhir/directory", params={"q": "anything"})
    finally:
        directory_module.REPO_FIXTURE = original
        directory_module.clear_cache()
    assert len(directory) == 0
    assert response.status_code == 200
    assert response.json() == {"items": [], "generated_at": None, "source": None, "count": 0}


def test_route_contract_shape_and_limit_validation(tmp_settings: Settings) -> None:
    directory_module.clear_cache()
    _write_directory(
        tmp_settings,
        {
            "source": "https://open.epic.com/Endpoints/Brands",
            "generated_at": "2026-03-03T00:00:00+00:00",
            "vendor": "epic",
            "items": [
                {
                    "name": "Alpha Health",
                    "aliases": ["AH"],
                    "city": "Auburn",
                    "state": "NY",
                    "fhir_base_url": "https://a.example/fhir",
                },
                {
                    "name": "Alpine Clinic",
                    "aliases": [],
                    "city": "Aspen",
                    "state": "CO",
                    "fhir_base_url": "https://b.example/fhir",
                },
            ],
        },
    )
    client = _client(tmp_settings)
    try:
        response = client.get("/api/v1/connections/fhir/directory", params={"q": "a", "limit": 1})
        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"items", "generated_at", "source", "count"}
        assert body["count"] == 2
        assert body["generated_at"] == "2026-03-03T00:00:00+00:00"
        assert body["source"] == "https://open.epic.com/Endpoints/Brands"
        assert set(body["items"][0]) == {"name", "aliases", "city", "state", "fhir_base_url"}
        assert [item["name"] for item in body["items"]] == ["Alpha Health"]
        over = client.get("/api/v1/connections/fhir/directory", params={"limit": 51})
        assert over.status_code == 422
    finally:
        directory_module.clear_cache()


def test_gzip_output_round_trips_and_urn_uuid_references_resolve(builder: Any, tmp_path: Path) -> None:
    # Epic's published bundle links resources with bundle-local urn:uuid references.
    bundle = {
        "resourceType": "Bundle",
        "entry": [
            {
                "resource": {
                    "resourceType": "Endpoint",
                    "id": "e1",
                    "status": "active",
                    "address": "https://fhir.fictional-urn.example/api/FHIR/R4/",
                }
            },
            {
                "resource": {
                    "resourceType": "Organization",
                    "id": "b1",
                    "name": "Fictional Urn Health",
                    "address": [{"state": "IN"}],
                    "endpoint": [{"reference": "urn:uuid:e1"}],
                }
            },
            {
                "resource": {
                    "resourceType": "Organization",
                    "id": "f1",
                    "name": "Fictional Urn Clinic",
                    "address": [{"city": "Testville", "state": "IN"}],
                    "partOf": {"reference": "urn:uuid:b1"},
                }
            },
        ],
    }
    src = tmp_path / "bundle.json"
    src.write_text(json.dumps(bundle), encoding="utf-8")
    out = tmp_path / "data" / "directory" / "epic-brands.json.gz"
    assert builder.main([str(src), "-o", str(out)]) == 0
    directory_module.clear_cache()
    directory = load_directory(Settings(data_dir=tmp_path / "data"))
    assert [item.name for item in directory.search("fictional urn")] == [
        "Fictional Urn Clinic",
        "Fictional Urn Health",
    ]
    assert directory.search("clinic")[0].fhir_base_url == "https://fhir.fictional-urn.example/api/FHIR/R4"


def test_shipped_epic_directory_loads() -> None:
    assert directory_module.REPO_FIXTURE.exists()
    directory_module.clear_cache()
    directory = load_directory(Settings(data_dir=Path("/nonexistent-health-research-dir")))
    assert len(directory) > 1000
    assert all(item.fhir_base_url.startswith("https://") for item in directory.search("health", limit=50))
