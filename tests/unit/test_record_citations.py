from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from health_research.domain.knowledge import ChangesetStatus
from health_research.domain.research import ResearchObjective
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.vault import Vault
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.queries import KnowledgeQueries
from health_research.knowledge.service import KnowledgeService
from health_research.operational.executions import ExecutionLog
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.tool_effects import ToolEffectLedger
from health_research.operational.workspaces import WorkspaceRepo
from health_research.research.deps import ResearchDeps
from health_research.research.tools import build_toolset
from health_research.research.tools.knowledge import FindingInput
from health_research.research.tools.records import RecordQuery


@pytest.fixture
def env(db, tmp_settings, tmp_path):
    tmp_settings.data_dir.mkdir(parents=True, exist_ok=True)
    workspace = WorkspaceRepo(db).create("Testy McFixture Workspace", "synthetic")
    vault = Vault(tmp_settings.vault_dir, db)
    catalog = Catalog(db)
    registry = CitationRegistry(db, vault, catalog)
    blob = vault.put(b'{"resourceType":"Observation","valueString":"Testy LDL 168"}', "application/fhir+json")
    source = catalog.upsert_source(workspace.id, "fhir", "test", "observation")
    version, _ = catalog.add_version(
        workspace_id=workspace.id,
        source_id=source,
        kind="fhir",
        raw_blob_sha256=blob,
        media_type="application/fhir+json",
        access_level="record",
    )
    objective = ResearchObjective(
        question="Review fictional LDL",
        motivation="Review",
        expected_contribution="Finding",
        mode="directed",
        context_policy="informed",
    )
    investigations = InvestigationRepo(db)
    investigation = investigations.create(workspace.id, objective, origin="user", priority=1, generation=1)
    graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
    graph.migrate()
    records = SimpleNamespace(items=[])

    def observations(_workspace, **kwargs):
        selected = [
            item for item in records.items if kwargs["include_superseded"] or not item.get("superseded")
        ]
        return SimpleNamespace(items=selected[: kwargs["limit"]], limitations=[], next_cursor=None)

    records.observations = observations
    deps = ResearchDeps(
        workspace_id=workspace.id,
        investigation_id=investigation.id,
        job_id="job_test",
        run_id="run_test",
        generation=1,
        objective=objective,
        db=db,
        investigations=investigations,
        jobs=JobQueue(db),
        executions=ExecutionLog(db),
        effects=ToolEffectLedger(db),
        citations=registry,
        catalog=catalog,
        vault=vault,
        records=records,
        knowledge=KnowledgeQueries(graph),
        publisher=KnowledgeService(graph, citations=registry, catalog=catalog),
        literature=None,
        known_identifiers=[],
        cancel_requested=lambda: False,
    )
    try:
        yield SimpleNamespace(deps=deps, records=records, version=version, registry=registry, db=db)
    finally:
        graph.close()


async def search(env, query=None):
    tool = build_toolset("informed").tools["search_records"].function
    async with asyncio.timeout(10):
        return await tool(
            SimpleNamespace(deps=env.deps, tool_call_id="search"),
            query or RecordQuery(record_type="observation"),
        )


async def test_handles_are_verifiable_and_recorded_in_span(env):
    env.records.items = [
        {"id": "one", "source_version_id": env.version, "pointer": "/valueString"},
        {"id": "two", "source_version_id": env.version, "pointer": ""},
        {"id": "three", "source_version_id": env.version, "pointer": None},
    ]
    page = await search(env)
    handles = [item.citation_handle for item in page.items]
    assert all(handles) and len(set(handles)) == 3
    for handle, pointer in zip(handles, ["/valueString", "", ""], strict=True):
        ref = env.registry.get(handle)
        assert ref.locator.json_pointer == pointer
        assert (
            env.registry.verify(
                ref, workspace_id=env.deps.workspace_id, investigation_id=env.deps.investigation_id
            )
            == []
        )
    row = env.db.query_one("SELECT output_refs_json FROM executions WHERE name = ?", ("search_records",))
    assert json.loads(row["output_refs_json"])["citation_handles"] == handles


async def test_search_handle_is_accepted_by_publish_finding(env):
    env.records.items = [{"source_version_id": env.version, "pointer": "/valueString"}]
    page = await search(env)
    tool = build_toolset("informed").tools["publish_finding"].function
    finding = FindingInput(
        statement="Testy LDL 168",
        kind="documented_fact",
        citation_handles=[page.items[0].citation_handle],
        assessment_reason="Recorded observation",
    )
    async with asyncio.timeout(10):
        result = await tool(
            SimpleNamespace(deps=env.deps, tool_call_id="publish"), [finding], "Publish finding"
        )
    assert result.status == ChangesetStatus.ACCEPTED
    assert not result.errors


async def test_issuance_failures_do_not_fail_search(env):
    env.records.items = [
        {"source_version_id": env.version, "pointer": "/missing"},
        {"source_version_id": "sver_missing", "pointer": ""},
        {"source_version_id": env.version, "pointer": "/valueString"},
        {"id": "without-source"},
    ]
    page = await search(env)
    assert [bool(item.citation_handle) for item in page.items] == [
        True,
        False,
        True,
        False,
    ]  # bad pointer falls back to the whole resource
    assert "Some records could not be cited: 1" in page.coverage_limitations


async def test_issuance_is_limited_to_returned_items(env):
    env.records.items = [{"id": str(i), "source_version_id": env.version, "pointer": ""} for i in range(4)]
    page = await search(env, RecordQuery(record_type="observation", limit=2))
    assert len(page.items) == 2
    assert len(env.registry.handles_for_investigation(env.deps.investigation_id)) == 2


@pytest.mark.parametrize("include_superseded, expected", [(False, 1), (True, 2)])
async def test_superseded_records_follow_query(env, include_superseded, expected):
    env.records.items = [
        {"id": "current", "source_version_id": env.version, "pointer": ""},
        {"id": "old", "source_version_id": env.version, "pointer": "", "superseded": True},
    ]
    page = await search(env, RecordQuery(record_type="observation", include_superseded=include_superseded))
    assert len(page.items) == expected
    assert len(env.registry.handles_for_investigation(env.deps.investigation_id)) == expected


def test_display_name_passed_as_code_falls_back_to_text():
    from health_research.research.tools.records import RecordQuery

    q = RecordQuery(code="Glucose [Mass/volume] in Serum or Plasma")
    assert not q.code.replace(".", "").replace("-", "").isalnum()
    assert RecordQuery(code="2345-7").code.replace(".", "").replace("-", "").isalnum()
