from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from health_research.domain.common import Locator
from health_research.domain.knowledge import ChangesetStatus, ClaimKind, Experiencer, Scope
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


@pytest.fixture
def publish_env(db, tmp_settings, tmp_path):
    tmp_settings.data_dir.mkdir(parents=True, exist_ok=True)
    ws = WorkspaceRepo(db).create("Testy McFixture Workspace", "synthetic")
    vault = Vault(tmp_settings.vault_dir, db)
    catalog = Catalog(db)
    registry = CitationRegistry(db, vault, catalog)
    graph = GraphDB(tmp_path / "graph", buffer_pool_mb=64)
    graph.migrate()
    knowledge_svc = KnowledgeService(graph, citations=registry, catalog=catalog)
    queries = KnowledgeQueries(graph)

    blob1 = vault.put(
        b'{"resourceType":"Observation","valueString":"Testy McFixture LDL cholesterol 168 mg/dL"}',
        "application/fhir+json",
    )
    src1 = catalog.upsert_source(ws.id, "fhir", "lab-sim", "obs-1")
    sv1, _ = catalog.add_version(
        workspace_id=ws.id,
        source_id=src1,
        kind="fhir",
        raw_blob_sha256=blob1,
        media_type="application/fhir+json",
        access_level="record",
    )

    blob2 = vault.put(
        b"Fictional clinical guideline excerpt: statin therapy lowers LDL cholesterol in adults.",
        "text/plain",
    )
    src2 = catalog.upsert_source(ws.id, "publication", "lit-sim", "pub-1")
    sv2, _ = catalog.add_version(
        workspace_id=ws.id,
        source_id=src2,
        kind="publication",
        raw_blob_sha256=blob2,
        media_type="text/plain",
        access_level="full_text",
    )

    objective = ResearchObjective(
        question="Review Testy McFixture lipid records",
        motivation="Assess LDL elevation",
        expected_contribution="Documented findings",
        mode="directed",
        context_policy="informed",
    )
    inv_repo = InvestigationRepo(db)
    inv = inv_repo.create(ws.id, objective, origin="user", priority=1, generation=1)
    other_inv = inv_repo.create(ws.id, objective, origin="user", priority=1, generation=1)

    deps = ResearchDeps(
        workspace_id=ws.id,
        investigation_id=inv.id,
        job_id="job_test_1",
        run_id="run_test_1",
        generation=1,
        objective=objective,
        db=db,
        investigations=inv_repo,
        jobs=JobQueue(db),
        executions=ExecutionLog(db),
        effects=ToolEffectLedger(db),
        citations=registry,
        catalog=catalog,
        vault=vault,
        records=SimpleNamespace(),
        knowledge=queries,
        publisher=knowledge_svc,
        literature=None,
        known_identifiers=["Testy McFixture"],
        cancel_requested=lambda: False,
    )

    try:
        yield SimpleNamespace(
            deps=deps,
            registry=registry,
            queries=queries,
            graph=graph,
            sv1=sv1,
            sv2=sv2,
            ws_id=ws.id,
            inv_id=inv.id,
            other_inv_id=other_inv.id,
        )
    finally:
        graph.close()


async def _call_publish_finding(deps: ResearchDeps, findings: list[FindingInput], rationale: str):
    tool = build_toolset(deps.objective.context_policy).tools["publish_finding"].function
    ctx = SimpleNamespace(deps=deps, tool_call_id="tc_1")
    async with asyncio.timeout(10):
        return await tool(ctx, findings, rationale)


async def test_publish_finding_happy_path(publish_env) -> None:
    env = publish_env
    ref1 = env.registry.issue(
        workspace_id=env.ws_id,
        investigation_id=env.inv_id,
        execution_id="exec_1",
        source_version_id=env.sv1,
        locator=Locator(format="json_pointer", json_pointer="/valueString"),
    )
    ref2 = env.registry.issue(
        workspace_id=env.ws_id,
        investigation_id=env.inv_id,
        execution_id="exec_2",
        source_version_id=env.sv2,
        locator=Locator(format="text_span", start=36, end=85),
    )
    assert env.registry.get(ref1.handle) == ref1
    assert env.registry.get("cit_nonexistent") is None

    findings = [
        FindingInput(
            statement="Testy McFixture had LDL cholesterol 168 mg/dL.",
            kind="documented_fact",
            citation_handles=[ref1.handle],
            assessment="provisionally_supported",
            assessment_reason="Directly recorded in lab observation.",
            limitations=["Single measurement"],
        ),
        FindingInput(
            statement="Statin therapy lowers LDL cholesterol in adults.",
            kind="general_medical",
            citation_handles=[ref2.handle],
            assessment="provisionally_supported",
            assessment_reason="Supported by clinical guideline excerpt.",
        ),
    ]

    result = await _call_publish_finding(env.deps, findings, "Publish lipid findings")

    assert result.status == ChangesetStatus.ACCEPTED
    assert result.errors == []
    assert len(result.accepted_version_ids) == 2
    assert set(result.accepted_version_ids) <= env.deps.accepted_claim_version_ids

    cv1 = env.queries.get_claim_version(result.accepted_version_ids[0])
    cv2 = env.queries.get_claim_version(result.accepted_version_ids[1])

    assert cv1.scope == Scope.PERSONAL
    assert cv1.experiencer == Experiencer.PATIENT
    assert cv1.subject == "patient"
    assert cv1.qualifiers == ["Single measurement"]
    assert cv1.evidence_citations == [env.registry.get(ref1.handle)]

    assert cv2.kind == ClaimKind.GENERAL_MEDICAL
    assert cv2.scope == Scope.GENERAL
    assert cv2.experiencer == Experiencer.UNKNOWN
    assert cv2.subject == "general population"
    assert cv2.evidence_citations == [env.registry.get(ref2.handle)]


async def test_publish_finding_unknown_handle_invalid_and_lists_available(publish_env) -> None:
    env = publish_env
    for i in range(25):
        env.registry.issue(
            workspace_id=env.ws_id,
            investigation_id=env.inv_id,
            execution_id=f"exec_{i}",
            source_version_id=env.sv2,
            locator=Locator(format="text_span", start=i, end=i + 20),
        )
    ordered_handles = env.registry.handles_for_investigation(env.inv_id)

    result = await _call_publish_finding(
        env.deps,
        [
            FindingInput(
                statement="Testy McFixture has an unverified finding.",
                kind="documented_fact",
                citation_handles=["cit_unknown_123"],
                assessment_reason="Testing unknown handle rejection.",
            )
        ],
        "Should fail before commit",
    )

    assert result.status == ChangesetStatus.INVALID
    assert result.accepted_version_ids == []
    assert env.deps.accepted_claim_version_ids == set()
    assert any("cit_unknown_123" in err for err in result.errors)
    assert len(result.available_handles) == 20
    newest_handles = {ref.handle for ref in ordered_handles[-20:]}
    oldest_handles = {ref.handle for ref in ordered_handles[:5]}
    returned_handles = {entry.split(":", 1)[0] for entry in result.available_handles}
    assert returned_handles == newest_handles
    assert returned_handles.isdisjoint(oldest_handles)
    for entry in result.available_handles:
        handle = entry.split(":", 1)[0]
        ref = env.registry.get(handle)
        assert ref is not None
        assert entry == f"{handle}: {ref.excerpt[:80]}"
    assert env.queries.search(env.ws_id).items == []


async def test_publish_finding_handle_from_other_investigation_invalid(publish_env) -> None:
    env = publish_env
    own_ref = env.registry.issue(
        workspace_id=env.ws_id,
        investigation_id=env.inv_id,
        execution_id="exec_own",
        source_version_id=env.sv1,
        locator=Locator(format="json_pointer", json_pointer="/valueString"),
    )
    other_ref = env.registry.issue(
        workspace_id=env.ws_id,
        investigation_id=env.other_inv_id,
        execution_id="exec_other",
        source_version_id=env.sv2,
        locator=Locator(format="text_span", start=0, end=20),
    )

    result = await _call_publish_finding(
        env.deps,
        [
            FindingInput(
                statement="Finding citing another investigation's handle.",
                kind="documented_fact",
                citation_handles=[other_ref.handle],
                assessment_reason="Should be rejected across investigations.",
            )
        ],
        "Cross-investigation check",
    )

    assert result.status == ChangesetStatus.INVALID
    assert result.accepted_version_ids == []
    assert env.deps.accepted_claim_version_ids == set()
    assert any(other_ref.handle in err for err in result.errors)
    assert any(entry.startswith(f"{own_ref.handle}: ") for entry in result.available_handles)
    assert env.queries.search(env.ws_id).items == []


async def test_publish_finding_hypothesis_defaults_motivation(publish_env) -> None:
    env = publish_env
    ref = env.registry.issue(
        workspace_id=env.ws_id,
        investigation_id=env.inv_id,
        execution_id="exec_hyp",
        source_version_id=env.sv1,
        locator=Locator(format="json_pointer", json_pointer="/valueString"),
    )

    result = await _call_publish_finding(
        env.deps,
        [
            FindingInput(
                statement="Elevated LDL cholesterol may warrant repeat lipid testing.",
                kind="hypothesis",
                citation_handles=[ref.handle],
                assessment="provisionally_supported",
                assessment_reason="Single elevated LDL result observed.",
                motivation=None,
            )
        ],
        "Publish hypothesis without explicit motivation",
    )

    assert result.status == ChangesetStatus.ACCEPTED
    assert len(result.accepted_version_ids) == 1
    cv = env.queries.get_claim_version(result.accepted_version_ids[0])
    assert cv.kind == ClaimKind.HYPOTHESIS
    assert cv.motivation == "Single elevated LDL result observed."


async def test_publish_finding_validation_error_returns_invalid(publish_env) -> None:
    env = publish_env
    ref = env.registry.issue(
        workspace_id=env.ws_id,
        investigation_id=env.inv_id,
        execution_id="exec_val",
        source_version_id=env.sv1,
        locator=Locator(format="json_pointer", json_pointer="/valueString"),
    )
    bad_finding = FindingInput.model_construct(
        statement="",
        kind="documented_fact",
        citation_handles=[ref.handle],
        assessment="provisionally_supported",
        assessment_reason="Empty statement should fail domain validation cleanly.",
        polarity="affirmed",
        temporal_status="historical",
        limitations=[],
        motivation=None,
    )

    result = await _call_publish_finding(env.deps, [bad_finding], "Invalid finding payload")

    assert result.status == ChangesetStatus.INVALID
    assert result.errors
    assert result.accepted_version_ids == []
    assert env.queries.search(env.ws_id).items == []


def test_publish_finding_registered_in_default_toolset() -> None:
    default_tools = build_toolset("informed").tools
    assert "publish_finding" in default_tools
    assert "propose_knowledge_changes" in default_tools
    assert "publish_finding" in build_toolset("targeted_challenge").tools
    assert "publish_finding" not in build_toolset("fresh_evidence").tools


async def test_publish_finding_repairs_miscopied_handle(publish_env) -> None:
    env = publish_env
    ref1 = env.registry.issue(
        workspace_id=env.ws_id,
        investigation_id=env.inv_id,
        execution_id="exec_repair_1",
        source_version_id=env.sv1,
        locator=Locator(format="json_pointer", json_pointer="/valueString"),
    )
    ref2 = env.registry.issue(
        workspace_id=env.ws_id,
        investigation_id=env.inv_id,
        execution_id="exec_repair_2",
        source_version_id=env.sv2,
        locator=Locator(format="text_span", start=36, end=85),
    )
    assert ref1.handle is not None and ref2.handle is not None
    miscopied = ref1.handle[:9] + ref1.handle[10:]  # dropped character

    result = await _call_publish_finding(
        env.deps,
        [
            FindingInput(
                statement="Testy McFixture had LDL cholesterol 168 mg/dL.",
                kind="documented_fact",
                citation_handles=[miscopied, ref2.handle],
                assessment_reason="Directly recorded in lab observation.",
            )
        ],
        "Publish finding with a miscopied handle",
    )

    assert result.status == ChangesetStatus.ACCEPTED
    assert result.errors == []
    assert result.repaired == {miscopied: ref1.handle}
    assert len(result.accepted_version_ids) == 1
    claim = env.queries.get_claim_version(result.accepted_version_ids[0])
    assert {citation.handle for citation in claim.evidence_citations} == {ref1.handle, ref2.handle}


async def test_publish_finding_distant_handle_is_not_repaired(publish_env) -> None:
    env = publish_env
    env.registry.issue(
        workspace_id=env.ws_id,
        investigation_id=env.inv_id,
        execution_id="exec_repair_far",
        source_version_id=env.sv1,
        locator=Locator(format="json_pointer", json_pointer="/valueString"),
    )
    given = "cit_" + "F" * 26

    result = await _call_publish_finding(
        env.deps,
        [
            FindingInput(
                statement="Testy McFixture has an unverifiable citation.",
                kind="documented_fact",
                citation_handles=[given],
                assessment_reason="Far from any issued handle.",
            )
        ],
        "Should reject a handle that is not a unique near miss",
    )

    assert result.status == ChangesetStatus.INVALID
    assert result.repaired == {}
    assert any(given in err for err in result.errors)


def test_finding_input_accepts_common_aliases_but_still_requires_kind():
    import pytest
    from pydantic import ValidationError

    from health_research.research.tools.knowledge import FindingInput

    f = FindingInput.model_validate(
        {"content": "Glucose rose.", "citation_handle": "cit_1", "kind": "derived_result", "reason": "values"}
    )
    assert (f.statement, f.citation_handles, f.assessment_reason) == ("Glucose rose.", ["cit_1"], "values")
    with pytest.raises(ValidationError):
        FindingInput.model_validate(
            {"statement": "x", "citation_handles": ["cit_1"], "assessment_reason": "y"}
        )
