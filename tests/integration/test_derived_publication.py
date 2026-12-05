from __future__ import annotations

from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from health_research.api.routes_investigations import router
from health_research.domain.knowledge import KnowledgeChangeset
from health_research.domain.research import ResearchObjective
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.knowledge.graph_db import GraphDB
from health_research.knowledge.service import KnowledgeService
from health_research.operational.executions import ExecutionLog
from health_research.operational.investigations import InvestigationRepo


def test_catalog_analysis_lineage_and_repeated_publication(db, tmp_path):
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id, name, kind) VALUES ('ws', 'Fixture', 'synthetic')")
    catalog, vault = Catalog(db), Vault(tmp_path / "vault", db)

    def version(key, kind, parents=()):
        source = catalog.upsert_source("ws", kind, "fixture", key)
        blob = vault.put(key.encode(), "text/plain")
        return catalog.add_version(
            workspace_id="ws",
            source_id=source,
            kind=kind,
            raw_blob_sha256=blob,
            media_type="text/plain",
            parent_source_version_ids=parents,
        )[0]

    notes = [version("note1", "clinical_document"), version("note2", "clinical_document")]
    analyses = [
        version("analysis1", "analysis_result", notes),
        version("analysis2", "analysis_result", notes),
    ]
    graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
    graph.migrate()

    class Citations:
        def verify(self, citation, *, workspace_id, investigation_id):
            return []

    service = KnowledgeService(graph, Citations(), catalog)
    citations = [
        {
            "handle": "fixture",
            "source_version_id": v,
            "artifact_hash": "hash",
            "locator": {"format": "text_span", "start": 0, "end": 1},
            "excerpt": "x",
        }
        for v in analyses
    ]
    changes = KnowledgeChangeset(
        operation_id="op",
        investigation_id="inv",
        workspace_id="ws",
        expected_patient_generation=1,
        payload={
            "rationale": "fixture",
            "create_assertions": [
                {
                    "local_id": "a",
                    "statement": "Fictional finding",
                    "subject": "patient",
                    "experiencer": "patient",
                    "polarity": "affirmed",
                    "temporal_status": "current",
                    "citations": citations,
                    "attributed_to": "Testy McFixture",
                }
            ],
            "create_claims": [
                {
                    "local_id": "c",
                    "statement": "Fictional claim",
                    "kind": "documented_fact",
                    "subject": "patient",
                    "scope": "personal",
                    "polarity": "affirmed",
                    "experiencer": "patient",
                    "temporal_status": "current",
                    "assessment": "unexamined",
                    "assessment_reason": "fixture",
                    "supporting_assertion_refs": ["a"],
                }
            ],
        },
    )
    try:
        result = service.commit(changes, current_generation=1, author="fixture")
        assert result.status == "accepted"
        assert service.commit(changes, current_generation=1, author="fixture") == result
        cv = service.get_claim(result.id_map["c"]).current.id
        roots = service.root_evidence(cv)
        assert {r["evidence_version_id"] for r in roots} == set(notes)
        assert all(r["repeated_analysis"] for r in roots)
        groups = service.independent_roots(cv)
        assert len(groups["groups"]) == 1
        assert len(groups["repeated_analysis"]) == 1
    finally:
        graph.close()


def test_execution_endpoint_pages_one_parent(db):
    with db.tx() as conn:
        conn.execute("INSERT INTO workspaces (id, name, kind) VALUES ('ws', 'Fixture', 'synthetic')")
    inv = InvestigationRepo(db).create(
        "ws",
        ResearchObjective(
            question="Fictional question?",
            motivation="",
            expected_contribution="",
            mode="directed",
            context_policy="informed",
        ),
        "user",
        1,
        1,
    )
    log = ExecutionLog(db)
    root = log.start("agent_run", "root", investigation_id=inv.id)
    children = [
        log.start("tool_call", f"child{i}", investigation_id=inv.id, parent_execution_id=root)
        for i in range(3)
    ]
    app = FastAPI()
    app.state.services = SimpleNamespace(db=db)
    app.include_router(router, prefix="/api/v1")
    with TestClient(app) as client:
        url = f"/api/v1/investigations/{inv.id}/executions"
        page = client.get(url, params={"parent": "root"}).json()
        assert [item["id"] for item in page["items"]] == [root]
        assert page["items"][0]["child_count"] == 3
        first = client.get(url, params={"parent": root, "limit": 2}).json()
        second = client.get(url, params={"parent": root, "limit": 2, "cursor": first["next_cursor"]}).json()
        assert {item["id"] for item in first["items"] + second["items"]} == set(children)
        assert second["next_cursor"] is None
