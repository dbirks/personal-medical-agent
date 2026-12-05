from __future__ import annotations

from test_a10_correction_via_import import FIXTURES, correct
from test_a10_correction_via_import import case as correction_case

from health_research.domain.knowledge import KnowledgeChangeset, KnowledgeChangesetPayload
from health_research.domain.research import ResearchObjective
from health_research.ids import new_id
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.workspaces import WorkspaceRepo

case = correction_case


def changeset(svc, ws, generation, payload=None):
    return KnowledgeChangeset(
        operation_id=new_id("op"),
        investigation_id="inv_setup",
        workspace_id=ws,
        expected_patient_generation=generation,
        payload=payload or KnowledgeChangesetPayload(rationale="Fixture"),
    )


def commit(svc, cs):
    return svc.extras["publisher"].commit(
        cs, current_generation=cs.expected_patient_generation, author="fixture"
    )


def test_a15_generation_change_rejects_stale_changeset(case):
    svc, ws, _, _ = case
    gen = WorkspaceRepo(svc.db).generation(ws)
    cs = changeset(svc, ws, gen)
    correct(case)
    result = commit(svc, cs)
    assert WorkspaceRepo(svc.db).generation(ws) == gen + 1
    assert result.status == "stale_input"
    assert result.errors[0].code == "stale_input"


def test_a15_corrected_read_version_flagged(case):
    svc, ws, versions, _ = case
    from health_research.domain.common import Locator

    ref = svc.extras["citations"].issue(
        workspace_id=ws,
        investigation_id="inv_setup",
        execution_id="exec_setup",
        source_version_id=versions["obs-glucose-1"],
        locator=Locator(format="json_pointer", json_pointer="/valueQuantity/value"),
    )
    correct(case)
    gen = WorkspaceRepo(svc.db).generation(ws)
    payload = KnowledgeChangesetPayload(
        rationale="Read before correction",
        create_claims=[
            {
                "local_id": "local:old",
                "statement": "Old glucose value",
                "kind": "personal_observation",
                "subject": "Testy McFixture",
                "scope": "personal",
                "polarity": "affirmed",
                "experiencer": "patient",
                "temporal_status": "current",
                "assessment": "provisionally_supported",
                "assessment_reason": "Old reading",
                "evidence_citations": [ref],
            }
        ],
    )
    result = commit(svc, changeset(svc, ws, gen, payload))
    assert result.status != "accepted" or any(
        "supersed" in e.code or "correct" in e.code for e in result.errors
    )


def test_a15_stale_job_restarted_on_current_inputs(case):
    svc, ws, _, _ = case
    gen = WorkspaceRepo(svc.db).generation(ws)
    jobs = JobQueue(svc.db)
    inv = InvestigationRepo(svc.db).create(
        workspace_id=ws,
        objective=ResearchObjective(
            question="Review glucose",
            motivation="Fixture",
            expected_contribution="Review",
            mode="directed",
            context_policy="informed",
        ),
        origin="user",
        priority=2,
        generation=gen,
    )
    job_id = jobs.enqueue(
        kind="research.run",
        workspace_id=ws,
        payload={"patient_scoped": True, "investigation_id": inv.id},
        generation=gen,
        investigation_id=inv.id,
    )
    cs = changeset(svc, ws, gen)
    correct(case)
    assert commit(svc, cs).status == "stale_input"
    assert jobs.get(job_id).status == "cancelled"
    replacements = svc.db.query(
        "SELECT * FROM jobs WHERE investigation_id=? AND status='queued' AND generation=?",
        (inv.id, gen + 1),
    )
    assert len(replacements) == 1


def test_a15_identical_import_preserves_inflight_generation(case):
    svc, ws, _, _ = case
    gen = WorkspaceRepo(svc.db).generation(ws)
    cs = changeset(svc, ws, gen)
    result = svc.extras["importer"].import_path(ws, FIXTURES / "base" / "bundle.json", namespace="fixture")
    assert not result.generation_bumped
    assert WorkspaceRepo(svc.db).generation(ws) == gen
    assert commit(svc, cs).status == "accepted"
