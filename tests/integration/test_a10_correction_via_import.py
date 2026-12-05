from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from health_research.domain.common import Locator
from health_research.domain.knowledge import KnowledgeChangeset, KnowledgeChangesetPayload
from health_research.ids import new_id
from health_research.operational.jobs import JobQueue
from health_research.operational.worker_pool import WorkerPool
from health_research.operational.workspaces import WorkspaceRepo
from health_research.research.runner import ResearchRunner
from health_research.services import build_services

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "fhir"


@pytest.fixture
def case(tmp_settings):
    svc = build_services(tmp_settings)
    try:
        ws = WorkspaceRepo(svc.db).create("Testy McFixture", "synthetic").id
        importer = svc.extras["importer"]
        importer.import_path(ws, FIXTURES / "base" / "bundle.json", namespace="fixture")
        versions = {}
        refs = {}
        for key in ("obs-glucose-1", "obs-glucose-2"):
            row = svc.db.query_one(
                "SELECT latest_version_id FROM resource_index WHERE workspace_id=? AND resource_id=?",
                (ws, key),
            )
            versions[key] = row["latest_version_id"]
            refs[key] = svc.extras["citations"].issue(
                workspace_id=ws,
                investigation_id="inv_setup",
                execution_id="exec_setup",
                source_version_id=versions[key],
                locator=Locator(format="json_pointer", json_pointer="/valueQuantity/value"),
            )
        claims = []
        assertions = []
        arguments = []
        for i, key in enumerate(versions):
            assertions.append(
                {
                    "local_id": f"local:a{i}",
                    "statement": f"Glucose fixture {i}",
                    "subject": "Testy McFixture",
                    "experiencer": "patient",
                    "polarity": "affirmed",
                    "temporal_status": "current",
                    "citations": [refs[key]],
                    "attributed_to": "Fixture Lab",
                }
            )
            claims.append(
                {
                    "local_id": f"local:c{i}",
                    "statement": f"Glucose measurement fixture {i}",
                    "kind": "personal_observation",
                    "subject": "Testy McFixture",
                    "scope": "personal",
                    "polarity": "affirmed",
                    "experiencer": "patient",
                    "temporal_status": "current",
                    "assessment": "provisionally_supported",
                    "assessment_reason": "Fixture lab",
                    "supporting_assertion_refs": [f"local:a{i}"],
                }
            )
            arguments.append(
                {
                    "local_id": f"local:arg{i}",
                    "conclusion_ref": f"local:c{i}",
                    "premise_refs": [f"local:a{i}"],
                    "backing_citations": [refs[key]],
                    "warrant": "Fixture measurement",
                    "relation": "supports",
                    "applicability": "Patient",
                }
            )
        gen = WorkspaceRepo(svc.db).generation(ws)
        cs = KnowledgeChangeset(
            operation_id=new_id("op"),
            investigation_id="inv_setup",
            workspace_id=ws,
            expected_patient_generation=gen,
            payload=KnowledgeChangesetPayload(
                rationale="Fixture",
                create_assertions=assertions,
                create_claims=claims,
                create_arguments=arguments,
            ),
        )
        result = svc.extras["publisher"].commit(cs, current_generation=gen, author="fixture")
        assert result.status == "accepted", result.errors
        yield svc, ws, versions, result.id_map
    finally:
        svc.close()


def correct(case):
    svc, ws, _, _ = case
    return svc.extras["importer"].import_path(
        ws, FIXTURES / "corrections" / "bundle-v2.json", namespace="fixture"
    )


def reviews(svc, ws):
    return svc.db.query(
        "SELECT * FROM investigations WHERE workspace_id=? AND dedupe_key LIKE 'review:%'", (ws,)
    )


def test_a10_dependent_argument_and_claim_stale(case):
    svc, _, _, ids = case
    correct(case)
    knowledge = svc.extras["knowledge"]
    assert knowledge.get_claim(ids["local:c0"]).staleness == "stale"
    assert knowledge.get_argument(ids["local:arg0"]).staleness == "stale"


def test_a10_one_review_after_repeat_import(case):
    svc, ws, _, _ = case
    correct(case)
    assert len(reviews(svc, ws)) == 1
    correct(case)
    assert len(reviews(svc, ws)) == 1


def test_a10_observation_history_preserved(case):
    svc, ws, versions, _ = case
    correct(case)
    rows = svc.db.query(
        "SELECT source_version_id, value_num, superseded FROM normalized_observations WHERE resource_index_id=(SELECT id FROM resource_index WHERE workspace_id=? AND resource_id='obs-glucose-1') ORDER BY value_num",
        (ws,),
    )
    assert [(r["value_num"], r["superseded"]) for r in rows] == [(96, 0), (98, 1)]
    assert rows[1]["source_version_id"] == versions["obs-glucose-1"]
    assert (
        len(
            svc.db.query(
                "SELECT * FROM resource_versions WHERE resource_index_id=(SELECT id FROM resource_index WHERE workspace_id=? AND resource_id='obs-glucose-1')",
                (ws,),
            )
        )
        == 2
    )


def test_a10_unrelated_claim_unchanged(case):
    svc, _, _, ids = case
    correct(case)
    assert svc.extras["knowledge"].get_claim(ids["local:c1"]).staleness == "current"
    assert svc.extras["knowledge"].get_argument(ids["local:arg1"]).staleness == "current"


async def test_a10_review_job_records_revision(case):
    async with asyncio.timeout(10):
        svc, ws, _, ids = case
        correct(case)
        inv = reviews(svc, ws)[0]
        jobs = JobQueue(svc.db)
        job_id = svc.db.query_one("SELECT id FROM jobs WHERE investigation_id=?", (inv["id"],))["id"]
        pool = WorkerPool(
            jobs,
            {"research.run": ResearchRunner(svc, model_alias=svc.settings.model_name).handle},
            size=1,
            poll_s=0.02,
        )
        await pool.start()
        try:
            for _ in range(300):
                job = jobs.get(job_id)
                if job.status in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.02)
            assert job.status == "succeeded", job

            rec_inv = svc.db.query_one(
                "SELECT id FROM investigations WHERE workspace_id=? AND dedupe_key=?",
                (ws, f"reconcile:{inv['id']}"),
            )
            assert rec_inv is not None
            rec_job_id = svc.db.query_one("SELECT id FROM jobs WHERE investigation_id=?", (rec_inv["id"],))[
                "id"
            ]
            for _ in range(300):
                rec_job = jobs.get(rec_job_id)
                if rec_job.status in ("succeeded", "failed", "cancelled"):
                    break
                await asyncio.sleep(0.02)
            assert rec_job.status == "succeeded", rec_job
            assert len(svc.extras["knowledge"].claim_history(ids["local:c0"])) > 1
        finally:
            await pool.stop()
