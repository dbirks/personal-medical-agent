"""Integration tests for blind independent_review -> informed consolidation reconciliation."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from health_research.config import Settings
from health_research.domain.common import Locator
from health_research.domain.knowledge import (
    Assessment,
    ChangesetStatus,
    ClaimKind,
    ClaimRevisionProposal,
    ClaimVersionInput,
    Experiencer,
    KnowledgeChangeset,
    KnowledgeChangesetPayload,
    Polarity,
    Scope,
    TemporalStatus,
)
from health_research.domain.research import (
    InvestigationStatus,
    JobStatus,
    PriorityClass,
    ResearchObjective,
    ResearchResult,
)
from health_research.ids import new_id
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.worker_pool import WorkerPool
from health_research.operational.workspaces import WorkspaceRepo
from health_research.research.review import ReviewPolicy
from health_research.research.runner import ResearchRunner
from health_research.services import Services, build_services

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "fhir"


@pytest.fixture
def svc(tmp_settings: Settings) -> Services:
    settings = tmp_settings.model_copy(
        update={
            "model_mode": "fake",
            "run_workers": False,
            "auto_discovery": False,
        }
    )
    services = build_services(settings, lock=False)
    try:
        yield services
    finally:
        services.close()


def _seed_claim_and_correction(
    svc: Services,
) -> tuple[str, str, str, str, str]:
    """Create workspace, seed glucose claim, import correction, return (ws_id, claim_id, arg_id, review_inv_id, review_job_id)."""
    ws = WorkspaceRepo(svc.db).create("Testy McFixture", "synthetic")
    importer = svc.extras["importer"]
    importer.import_path(ws.id, FIXTURES_DIR / "base" / "bundle.json", namespace="fixture")

    row = svc.db.query_one(
        "SELECT latest_version_id FROM resource_index WHERE workspace_id = ? AND resource_id = 'obs-glucose-1'",
        (ws.id,),
    )
    assert row is not None
    v1_id = str(row["latest_version_id"])
    ref = svc.extras["citations"].issue(
        workspace_id=ws.id,
        investigation_id="inv_seed",
        execution_id="exec_seed",
        source_version_id=v1_id,
        locator=Locator(format="json_pointer", json_pointer="/valueQuantity/value"),
    )

    gen = WorkspaceRepo(svc.db).generation(ws.id)
    cs = KnowledgeChangeset(
        operation_id=new_id("op"),
        investigation_id="inv_seed",
        workspace_id=ws.id,
        expected_patient_generation=gen,
        payload=KnowledgeChangesetPayload(
            rationale="Seed assessed personal claim for review-reconcile tests",
            create_assertions=[
                {
                    "local_id": "local:a0",
                    "statement": "Testy McFixture fasting glucose 98 mg/dL (synthetic)",
                    "subject": "Testy McFixture",
                    "experiencer": "patient",
                    "polarity": "affirmed",
                    "temporal_status": "current",
                    "citations": [ref],
                    "attributed_to": "Dr. Fiona Fixture (fictional provider)",
                }
            ],
            create_claims=[
                {
                    "local_id": "local:c0",
                    "statement": "Glucose measurement fixture 0",
                    "kind": ClaimKind.PERSONAL_OBSERVATION,
                    "subject": "Testy McFixture",
                    "scope": Scope.PERSONAL,
                    "polarity": Polarity.AFFIRMED,
                    "experiencer": Experiencer.PATIENT,
                    "temporal_status": TemporalStatus.CURRENT,
                    "assessment": Assessment.PROVISIONALLY_SUPPORTED,
                    "assessment_reason": "Initial synthetic lab measurement",
                    "supporting_assertion_refs": ["local:a0"],
                }
            ],
            create_arguments=[
                {
                    "local_id": "local:arg0",
                    "conclusion_ref": "local:c0",
                    "premise_refs": ["local:a0"],
                    "backing_citations": [ref],
                    "warrant": "Synthetic fixture lab measurement",
                    "relation": "supports",
                    "applicability": "personal",
                }
            ],
        ),
    )
    pub = svc.extras["publication"].publish(cs, author="fixture")
    assert pub.status == ChangesetStatus.ACCEPTED, pub.errors
    claim_id = pub.id_map["local:c0"]
    arg_id = pub.id_map["local:arg0"]

    importer.import_path(ws.id, FIXTURES_DIR / "corrections" / "bundle-v2.json", namespace="fixture")

    inv_row = svc.db.query_one(
        "SELECT id FROM investigations WHERE workspace_id = ? AND dedupe_key LIKE ?",
        (ws.id, f"review:{claim_id}:%"),
    )
    assert inv_row is not None
    review_inv_id = str(inv_row["id"])
    job_row = svc.db.query_one(
        "SELECT id FROM jobs WHERE investigation_id = ? ORDER BY created_at DESC LIMIT 1",
        (review_inv_id,),
    )
    assert job_row is not None
    return ws.id, claim_id, arg_id, review_inv_id, str(job_row["id"])


async def _run_single_job_and_stop(svc: Services, job_id: str) -> None:
    """Run one specific job in WorkerPool and stop immediately before subsequent jobs are claimed."""
    jobs = JobQueue(svc.db)
    runner = ResearchRunner(svc, model_alias=svc.settings.model_name)
    pool: WorkerPool | None = None

    async def handle_one(job, ctx):
        try:
            return await runner.handle(job, ctx)
        finally:
            if job.id == job_id and pool is not None:
                pool._stopping.set()

    pool = WorkerPool(jobs, {"research.run": handle_one}, size=1, poll_s=0.01)
    await pool.start()
    try:
        for _ in range(300):
            job = jobs.get(job_id)
            if job is not None and job.status in (
                JobStatus.SUCCEEDED,
                JobStatus.FAILED,
                JobStatus.CANCELLED,
            ):
                return
            await asyncio.sleep(0.02)
        raise TimeoutError(f"job {job_id} did not reach terminal status")
    finally:
        await pool.stop(grace_s=1.0)


async def _wait_for_job(jobs: JobQueue, job_id: str) -> JobStatus:
    for _ in range(300):
        job = jobs.get(job_id)
        if job is not None and job.status in (
            JobStatus.SUCCEEDED,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
        ):
            return job.status
        await asyncio.sleep(0.02)
    raise TimeoutError(f"job {job_id} did not reach terminal status")


async def test_completed_independent_review_enqueues_one_reconciliation_and_dedupes(
    svc: Services,
) -> None:
    async with asyncio.timeout(10):
        ws_id, _, _, review_inv_id, review_job_id = _seed_claim_and_correction(svc)
        await _run_single_job_and_stop(svc, review_job_id)

        inv_repo = InvestigationRepo(svc.db)
        review_inv = inv_repo.get(review_inv_id)
        assert review_inv is not None
        assert review_inv.status == InvestigationStatus.COMPLETED
        assert review_inv.outcome is not None

        dedupe_key = f"reconcile:{review_inv_id}"
        reconcile_invs = [i for i in inv_repo.list(ws_id, limit=50).items if i.dedupe_key == dedupe_key]
        assert len(reconcile_invs) == 1
        rec_jobs = svc.db.query(
            "SELECT id FROM jobs WHERE investigation_id = ?",
            (reconcile_invs[0].id,),
        )
        assert len(rec_jobs) == 1

        # Repeat completion / outcome recording must dedupe and not create another reconciliation.
        ReviewPolicy(svc).record_outcome(review_inv, review_inv.outcome)
        reconcile_invs_after = [i for i in inv_repo.list(ws_id, limit=50).items if i.dedupe_key == dedupe_key]
        assert len(reconcile_invs_after) == 1
        assert reconcile_invs_after[0].id == reconcile_invs[0].id
        rec_jobs_after = svc.db.query(
            "SELECT id FROM jobs WHERE investigation_id = ?",
            (reconcile_invs[0].id,),
        )
        assert len(rec_jobs_after) == 1


async def test_reconciliation_objective_informed_consolidation_claim_sources_parent(
    svc: Services,
) -> None:
    async with asyncio.timeout(10):
        ws_id, claim_id, _, review_inv_id, review_job_id = _seed_claim_and_correction(svc)
        await _run_single_job_and_stop(svc, review_job_id)

        inv_repo = InvestigationRepo(svc.db)
        knowledge = svc.extras["knowledge"]
        citations = svc.extras["citations"]
        review_inv = inv_repo.get(review_inv_id)
        assert review_inv is not None and review_inv.outcome is not None

        rec_invs = [
            i for i in inv_repo.list(ws_id, limit=50).items if i.dedupe_key == f"reconcile:{review_inv_id}"
        ]
        assert len(rec_invs) == 1
        rec_inv = rec_invs[0]

        assert rec_inv.origin == "system_event"
        assert rec_inv.parent_id == review_inv_id
        assert rec_inv.objective.mode == "consolidation"
        assert rec_inv.objective.context_policy == "informed"
        assert rec_inv.objective.relevant_claim_ids == [claim_id]

        by_handle = {
            h.handle: h.source_version_id
            for h in citations.handles_for_investigation(review_inv_id)
            if h.handle
        }
        expected_source_ids = list(dict.fromkeys(by_handle[eid] for eid in review_inv.outcome.evidence_ids))
        assert expected_source_ids
        assert rec_inv.objective.relevant_source_ids == expected_source_ids

        claim = knowledge.get_claim(claim_id)
        assert (
            rec_inv.objective.question
            == f"Reconcile claim '{claim.current.statement}' with independent review {review_inv_id}"
        )
        assert review_inv.outcome.outcome in rec_inv.objective.motivation
        assert review_inv.outcome.summary in rec_inv.objective.motivation
        assert (
            "publish a revised claim/argument (or explicitly confirm the current version) "
            "citing the review's evidence" in rec_inv.objective.completion_criteria
        )


async def test_reconciliation_run_publishes_new_version_preserves_prior_and_records_provenance(
    svc: Services,
) -> None:
    async with asyncio.timeout(10):
        ws_id, claim_id, arg_id, review_inv_id, review_job_id = _seed_claim_and_correction(svc)
        knowledge = svc.extras["knowledge"]
        initial_history = knowledge.claim_history(claim_id)
        assert len(initial_history) == 1
        v1 = initial_history[0]

        jobs = JobQueue(svc.db)
        runner = ResearchRunner(svc, model_alias=svc.settings.model_name)
        pool = WorkerPool(jobs, {"research.run": runner.handle}, size=1, poll_s=0.01)
        await pool.start()
        try:
            assert await _wait_for_job(jobs, review_job_id) == JobStatus.SUCCEEDED
            rec_row = svc.db.query_one(
                "SELECT id FROM investigations WHERE workspace_id = ? AND dedupe_key = ?",
                (ws_id, f"reconcile:{review_inv_id}"),
            )
            assert rec_row is not None
            rec_inv_id = str(rec_row["id"])
            rec_job_row = svc.db.query_one(
                "SELECT id FROM jobs WHERE investigation_id = ? ORDER BY created_at DESC LIMIT 1",
                (rec_inv_id,),
            )
            assert rec_job_row is not None
            assert await _wait_for_job(jobs, str(rec_job_row["id"])) == JobStatus.SUCCEEDED
        finally:
            await pool.stop(grace_s=1.0)

        updated_claim = knowledge.get_claim(claim_id)
        assert updated_claim.staleness == "current"
        assert updated_claim.version_count == 2
        assert knowledge.get_argument(arg_id).staleness == "current"

        history = knowledge.claim_history(claim_id)
        assert len(history) == 2
        assert history[0].id == v1.id
        assert history[0].statement == v1.statement
        assert history[0].assessment == v1.assessment

        v2 = history[1]
        assert v2.id == updated_claim.current.id
        assert v2.prior_version_id == v1.id
        assert v2.revision == 2
        expected_author = f"agent:{rec_inv_id}:run_{rec_inv_id}"
        assert v2.author == expected_author

        revisions = knowledge.revisions(claim_id)
        assert any(rev.author == expected_author and v2.id in rev.changed_ids for rev in revisions)

        rec_inv = InvestigationRepo(svc.db).get(rec_inv_id)
        assert rec_inv is not None and rec_inv.outcome is not None
        assert v2.id in rec_inv.outcome.published_claim_version_ids
        issued_handles = {
            h.handle for h in svc.extras["citations"].handles_for_investigation(rec_inv_id) if h.handle
        }
        assert v2.evidence_citations
        assert {c.handle for c in v2.evidence_citations} <= issued_handles


async def test_stale_generation_between_review_and_reconciliation_restarts_without_stale_publish(
    svc: Services,
) -> None:
    async with asyncio.timeout(10):
        ws_id, claim_id, _, review_inv_id, review_job_id = _seed_claim_and_correction(svc)
        await _run_single_job_and_stop(svc, review_job_id)

        jobs = JobQueue(svc.db)
        inv_repo = InvestigationRepo(svc.db)
        knowledge = svc.extras["knowledge"]
        ws_repo = WorkspaceRepo(svc.db)

        rec_inv = inv_repo.get(
            str(
                svc.db.query_one(
                    "SELECT id FROM investigations WHERE workspace_id = ? AND dedupe_key = ?",
                    (ws_id, f"reconcile:{review_inv_id}"),
                )["id"]
            )
        )
        assert rec_inv is not None
        old_gen = rec_inv.generation
        old_job_row = svc.db.query_one(
            "SELECT id FROM jobs WHERE investigation_id = ? ORDER BY created_at DESC LIMIT 1",
            (rec_inv.id,),
        )
        assert old_job_row is not None
        old_job_id = str(old_job_row["id"])
        assert jobs.get(old_job_id).generation == old_gen  # type: ignore[union-attr]

        # Bump generation between review completion and reconciliation execution.
        new_gen = jobs.bump_generation(ws_id, "fhir_import", "imp_between_review_and_reconcile")
        assert new_gen == old_gen + 1
        assert ws_repo.generation(ws_id) == new_gen

        old_job = jobs.get(old_job_id)
        assert old_job is not None
        assert old_job.status == JobStatus.CANCELLED
        assert old_job.error == "stale_generation"

        # Replacement reconciliation job is queued at current generation; no stale publish yet.
        assert len(knowledge.claim_history(claim_id)) == 1
        new_job_row = svc.db.query_one(
            "SELECT id FROM jobs WHERE investigation_id = ? AND status = 'queued' ORDER BY created_at DESC LIMIT 1",
            (rec_inv.id,),
        )
        assert new_job_row is not None
        new_job_id = str(new_job_row["id"])
        assert new_job_id != old_job_id
        new_job = jobs.get(new_job_id)
        assert new_job is not None and new_job.generation == new_gen
        refreshed_rec_inv = inv_repo.get(rec_inv.id)
        assert refreshed_rec_inv is not None and refreshed_rec_inv.generation == new_gen

        # Attempting to publish at the stale generation is rejected with STALE_INPUT.
        stale_cit = svc.extras["citations"].handles_for_investigation(review_inv_id)[0]
        stale_claim = knowledge.get_claim(claim_id)
        stale_cs = KnowledgeChangeset(
            operation_id=new_id("op"),
            investigation_id=rec_inv.id,
            workspace_id=ws_id,
            expected_patient_generation=old_gen,
            payload=KnowledgeChangesetPayload(
                rationale="Attempt stale generation publish",
                revise_claims=[
                    ClaimRevisionProposal(
                        claim_id=claim_id,
                        expected_current_version_id=stale_claim.current.id,
                        reason="Stale test",
                        new=ClaimVersionInput(
                            statement="Stale publish attempt",
                            kind=stale_claim.kind,
                            subject=stale_claim.current.subject,
                            scope=stale_claim.scope,
                            polarity=stale_claim.current.polarity,
                            experiencer=stale_claim.current.experiencer,
                            temporal_status=stale_claim.current.temporal_status,
                            assessment=Assessment.PROVISIONALLY_SUPPORTED,
                            assessment_reason="Should fail stale generation check",
                            evidence_citations=[stale_cit],
                        ),
                    )
                ],
            ),
        )
        stale_res = svc.extras["publication"].publish(stale_cs, author="stale_check")
        assert stale_res.status == ChangesetStatus.STALE_INPUT
        assert len(knowledge.claim_history(claim_id)) == 1

        # Running the restarted reconciliation job at current generation succeeds and publishes v2.
        runner = ResearchRunner(svc, model_alias=svc.settings.model_name)
        pool = WorkerPool(jobs, {"research.run": runner.handle}, size=1, poll_s=0.01)
        await pool.start()
        try:
            assert await _wait_for_job(jobs, new_job_id) == JobStatus.SUCCEEDED
        finally:
            await pool.stop(grace_s=1.0)

        assert len(knowledge.claim_history(claim_id)) == 2


@pytest.mark.parametrize(
    ("mode", "context_policy"),
    [
        ("directed", "informed"),
        ("directed", "targeted_challenge"),
        ("discovery", "informed"),
        ("consolidation", "informed"),
        ("synthesis", "informed"),
        ("extraction", "informed"),
    ],
)
async def test_non_review_investigations_do_not_enqueue_reconciliation(
    svc: Services,
    mode: str,
    context_policy: str,
) -> None:
    async with asyncio.timeout(10):
        ws = WorkspaceRepo(svc.db).create("Testy McFixture", "synthetic")
        inv_repo = InvestigationRepo(svc.db)
        jobs = JobQueue(svc.db)
        gen = WorkspaceRepo(svc.db).generation(ws.id)

        inv = inv_repo.create(
            ws.id,
            ResearchObjective(
                question=f"Non-review {mode} investigation for Testy McFixture",
                motivation="Verify non-review modes do not enqueue reconciliation",
                expected_contribution="Direct outcome only",
                mode=mode,  # type: ignore[arg-type]
                context_policy=context_policy,  # type: ignore[arg-type]
            ),
            origin="user",
            priority=PriorityClass.NORMAL,
            generation=gen,
        )
        job_id = jobs.enqueue(
            "research.run",
            ws.id,
            {"investigation_id": inv.id, "patient_scoped": True},
            investigation_id=inv.id,
            generation=gen,
        )
        await _run_single_job_and_stop(svc, job_id)

        completed = inv_repo.get(inv.id)
        assert completed is not None
        assert completed.status == InvestigationStatus.COMPLETED
        assert completed.outcome is not None

        reconciliations = svc.db.query(
            "SELECT id FROM investigations WHERE workspace_id = ? AND dedupe_key LIKE 'reconcile:%'",
            (ws.id,),
        )
        assert reconciliations == []

        # Direct ReviewPolicy call also enqueues nothing for non-review modes.
        ReviewPolicy(svc).record_outcome(
            completed,
            ResearchResult(
                summary="Non-review outcome",
                outcome="inconclusive",
                termination_reason="Done",
            ),
        )
        assert (
            svc.db.query(
                "SELECT id FROM investigations WHERE workspace_id = ? AND dedupe_key LIKE 'reconcile:%'",
                (ws.id,),
            )
            == []
        )


async def test_paused_auto_discovery_policy_does_not_pause_review_reconciliation(
    svc: Services,
) -> None:
    """Verify auto_discovery=False does not pause evidence-change review reconciliation.

    In ``discovery.py``, ``settings.auto_discovery`` gates only speculative initial discovery
    (``enqueue_initial_discovery``). Evidence-change reviews in ``triggers.py`` and their
    follow-on reconciliation in ``review.py`` stay ``queued`` so corrections propagate even
    when ``auto_discovery`` is disabled (e.g. ``demo.py`` and default settings).
    """
    async with asyncio.timeout(10):
        assert svc.settings.auto_discovery is False
        ws_id, _, _, review_inv_id, review_job_id = _seed_claim_and_correction(svc)
        await _run_single_job_and_stop(svc, review_job_id)

        inv_repo = InvestigationRepo(svc.db)
        jobs = JobQueue(svc.db)
        rec_invs = [
            i for i in inv_repo.list(ws_id, limit=50).items if i.dedupe_key == f"reconcile:{review_inv_id}"
        ]
        assert len(rec_invs) == 1
        rec_inv = rec_invs[0]
        assert rec_inv.status == InvestigationStatus.QUEUED

        rec_job_row = svc.db.query_one(
            "SELECT id FROM jobs WHERE investigation_id = ? ORDER BY created_at DESC LIMIT 1",
            (rec_inv.id,),
        )
        assert rec_job_row is not None
        rec_job = jobs.get(str(rec_job_row["id"]))
        assert rec_job is not None
        assert rec_job.status == JobStatus.QUEUED
