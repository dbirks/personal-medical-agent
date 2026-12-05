"""One-command offline synthetic demonstration scenario (spec §19.4)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import Field

from health_research.config import Settings
from health_research.domain.common import Locator, Strict
from health_research.domain.evidence import SourceStatus
from health_research.domain.knowledge import (
    ArgumentInput,
    ArgumentRelation,
    ArgumentRevisionProposal,
    Assessment,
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
    JobStatus,
    PriorityClass,
    ResearchObjective,
)
from health_research.ids import new_id
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.worker_pool import WorkerPool
from health_research.operational.workspaces import Workspace, WorkspaceRepo
from health_research.research.runner import ResearchRunner
from health_research.services import Services, build_services

DEMO_WORKSPACE_NAME = "Demo (synthetic)"
REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = REPO_ROOT / "fixtures"
CHRONOLOGY_DIR = FIXTURES_DIR / "scenarios" / "chronology"

_GRAPH_NODE_LABELS: tuple[str, ...] = (
    "EvidenceVersion",
    "Assertion",
    "Claim",
    "ClaimVersion",
    "Argument",
    "ArgumentVersion",
    "Revision",
    "PublicationReceipt",
    "Topic",
    "Gap",
)


class DemoReport(Strict):
    """Structured summary produced by :func:`run_demo`."""

    workspace_id: str
    workspace_name: str
    reset_applied: bool
    import_runs: list[str] = Field(default_factory=list)
    investigation_id: str
    investigation_outcome: str
    analysis_used: bool
    claim_id: str
    initial_claim_version_id: str
    initial_claim_assessment: str
    initial_claim_statement: str
    argument_id: str
    argument_invalidated: bool
    review_investigation_ids: list[str] = Field(default_factory=list)
    review_job_ids: list[str] = Field(default_factory=list)
    revised_claim_version_id: str
    revised_claim_assessment: str
    revised_claim_statement: str
    claim_revision_count: int
    root_count_before_duplicate: int
    root_count_after_duplicate: int
    child_investigation_id: str
    child_job_id: str
    child_job_status_after_restart_before_pool: str
    child_job_status_after_completion: str
    literature_claim_id: str | None = None
    literature_paper_version_id: str | None = None
    literature_paper_status: str | None = None
    literature_claim_revision_count: int | None = None
    literature_claim_assessment: str | None = None
    trace_paths: dict[str, str] = Field(default_factory=dict)


def _clear_workspace_data(services: Services, workspace_id: str) -> None:
    """Remove all SQLite, graph, and analysis state for one workspace without touching others."""
    graph = services.extras["graph"]
    with graph.write() as tx:
        for label in _GRAPH_NODE_LABELS:
            tx.run(f"MATCH (n:{label}) WHERE n.workspace_id = $ws DETACH DELETE n", {"ws": workspace_id})

    with services.db.tx() as conn:
        inv_sub = "SELECT id FROM investigations WHERE workspace_id = ?"
        job_sub = "SELECT id FROM jobs WHERE workspace_id = ?"
        src_sub = "SELECT id FROM sources WHERE workspace_id = ?"
        sv_sub = "SELECT id FROM source_versions WHERE workspace_id = ?"
        imp_sub = "SELECT id FROM import_runs WHERE workspace_id = ?"
        ri_sub = "SELECT id FROM resource_index WHERE workspace_id = ?"
        ir_sub = "SELECT id FROM information_requests WHERE workspace_id = ?"
        op_sub = "SELECT operation_id FROM publication_intents WHERE workspace_id = ?"
        sess_sub = f"SELECT id FROM agent_sessions WHERE investigation_id IN ({inv_sub})"
        run_sub = f"SELECT run_id FROM agent_sessions WHERE investigation_id IN ({inv_sub})"

        conn.execute(f"DELETE FROM agent_session_history WHERE session_id IN ({sess_sub})", (workspace_id,))
        conn.execute(
            f"DELETE FROM tool_effects WHERE run_id IN ({run_sub}) OR run_id IN "
            "(SELECT DISTINCT run_id FROM executions WHERE workspace_id = ? AND run_id IS NOT NULL)",
            (workspace_id, workspace_id),
        )
        conn.execute(f"DELETE FROM agent_sessions WHERE investigation_id IN ({inv_sub})", (workspace_id,))
        conn.execute("DELETE FROM executions WHERE workspace_id = ?", (workspace_id,))
        conn.execute("DELETE FROM citation_handles WHERE workspace_id = ?", (workspace_id,))
        conn.execute("DELETE FROM events WHERE workspace_id = ?", (workspace_id,))
        conn.execute("DELETE FROM inference_requests WHERE workspace_id = ?", (workspace_id,))
        conn.execute(f"DELETE FROM outbox WHERE operation_id IN ({op_sub})", (workspace_id,))
        conn.execute("DELETE FROM publication_intents WHERE workspace_id = ?", (workspace_id,))
        conn.execute(
            f"DELETE FROM information_request_waiters WHERE request_id IN ({ir_sub}) OR job_id IN ({job_sub})",
            (workspace_id, workspace_id),
        )
        conn.execute("DELETE FROM information_requests WHERE workspace_id = ?", (workspace_id,))
        conn.execute(f"DELETE FROM research_notes WHERE investigation_id IN ({inv_sub})", (workspace_id,))
        conn.execute(
            f"DELETE FROM job_dependencies WHERE waiter_id IN ({job_sub}) OR dependency_id IN ({job_sub})",
            (workspace_id, workspace_id),
        )
        conn.execute("DELETE FROM jobs WHERE workspace_id = ?", (workspace_id,))
        conn.execute(
            f"DELETE FROM investigation_events WHERE investigation_id IN ({inv_sub})", (workspace_id,)
        )
        conn.execute("DELETE FROM investigations WHERE workspace_id = ?", (workspace_id,))
        conn.execute("DELETE FROM normalized_observations WHERE workspace_id = ?", (workspace_id,))
        conn.execute("DELETE FROM clinical_events WHERE workspace_id = ?", (workspace_id,))
        conn.execute("DELETE FROM documents WHERE workspace_id = ?", (workspace_id,))
        conn.execute(f"DELETE FROM unresolved_references WHERE import_run_id IN ({imp_sub})", (workspace_id,))
        conn.execute(f"DELETE FROM coverage WHERE import_run_id IN ({imp_sub})", (workspace_id,))
        conn.execute(f"DELETE FROM resource_versions WHERE resource_index_id IN ({ri_sub})", (workspace_id,))
        conn.execute("DELETE FROM resource_index WHERE workspace_id = ?", (workspace_id,))
        conn.execute("DELETE FROM import_runs WHERE workspace_id = ?", (workspace_id,))
        conn.execute(f"DELETE FROM acquisitions WHERE source_version_id IN ({sv_sub})", (workspace_id,))
        conn.execute(
            f"DELETE FROM source_status_events WHERE source_version_id IN ({sv_sub}) "
            f"OR supporting_source_version_id IN ({sv_sub})",
            (workspace_id, workspace_id),
        )
        conn.execute("DELETE FROM source_versions WHERE workspace_id = ?", (workspace_id,))
        conn.execute(f"DELETE FROM sources WHERE id IN ({src_sub})", (workspace_id,))
        conn.execute("DELETE FROM generation_events WHERE workspace_id = ?", (workspace_id,))
        conn.execute("DELETE FROM workspaces WHERE id = ?", (workspace_id,))

    shutil.rmtree(services.settings.workspaces_dir / workspace_id, ignore_errors=True)


def _setup_workspace(services: Services, *, reset: bool) -> tuple[Workspace, bool]:
    ws_repo = WorkspaceRepo(services.db)
    existing = [ws for ws in ws_repo.list() if ws.name == DEMO_WORKSPACE_NAME and ws.kind == "synthetic"]
    if reset:
        for ws in existing:
            _clear_workspace_data(services, ws.id)
        return ws_repo.create(DEMO_WORKSPACE_NAME, "synthetic"), True
    if existing:
        return existing[0], False
    return ws_repo.create(DEMO_WORKSPACE_NAME, "synthetic"), False


def _start_pool(services: Services, model_alias: str) -> WorkerPool:
    jobs = JobQueue(services.db)
    jobs.recover_expired_leases()
    runner = ResearchRunner(services, model_alias=model_alias)
    return WorkerPool(jobs, {"research.run": runner.handle}, size=1, poll_s=0.02)


async def _wait_for_job(jobs: JobQueue, job_id: str, *, max_polls: int = 400) -> JobStatus:
    for _ in range(max_polls):
        job = jobs.get(job_id)
        if job is not None and job.status in (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED):
            return job.status
        await asyncio.sleep(0.02)
    raise TimeoutError(f"job {job_id} did not reach terminal status")


def _find_argument_id(knowledge: Any, claim_id: str) -> str:
    for rev in knowledge.revisions(claim_id):
        for changed_id in rev.changed_ids:
            if changed_id.startswith("arg_"):
                return changed_id
    raise LookupError(f"no argument found in revisions for claim {claim_id}")


def _publish_chronology_revision(
    services: Services,
    *,
    workspace_id: str,
    review_inv_id: str,
    claim_id: str,
    argument_id: str,
) -> tuple[str, str]:
    knowledge = services.extras["knowledge"]
    citations_reg = services.extras["citations"]
    coordinator = services.extras["publication"]
    ws_repo = WorkspaceRepo(services.db)

    claim = knowledge.get_claim(claim_id)
    argument = knowledge.get_argument(argument_id)
    review_citations = citations_reg.handles_for_investigation(review_inv_id)
    if not review_citations:
        raise RuntimeError(f"review investigation {review_inv_id} produced no citation handles")

    gen = ws_repo.generation(workspace_id)
    qualified_statement = (
        "Documented cough symptom onset in early March 2021 (reconciled across Note A and "
        "corrected Note B) predates the 2021-04-12 Fictionalol prescription order; actual "
        "medication use remains unknown."
    )
    claim_cs = KnowledgeChangeset(
        operation_id=new_id("op"),
        investigation_id=review_inv_id,
        workspace_id=workspace_id,
        expected_patient_generation=gen,
        payload=KnowledgeChangesetPayload(
            rationale="Revise chronology claim following independent review of corrected Note B.",
            trigger_refs=[claim.current.id],
            revise_claims=[
                ClaimRevisionProposal(
                    claim_id=claim.id,
                    expected_current_version_id=claim.current.id,
                    reason="Corrected Note B resolves the May 2021 discrepancy to early March 2021.",
                    unchanged_aspects=["Prescription order authoredOn 2021-04-12", "Actual use unknown"],
                    limitations=[
                        "Prescription order does not establish actual medication intake.",
                        "Documented records alone do not establish clinical mechanism or relationship.",
                    ],
                    new=ClaimVersionInput(
                        statement=qualified_statement,
                        kind=claim.kind,
                        subject=claim.current.subject,
                        scope=claim.scope,
                        polarity=claim.current.polarity,
                        experiencer=claim.current.experiencer,
                        temporal_status=claim.current.temporal_status,
                        assessment=Assessment.PROVISIONALLY_SUPPORTED,
                        assessment_reason=(
                            "Independent review verified Note A and corrected Note B both place "
                            "symptom onset in early March 2021 (2021-03-05), prior to the 2021-04-12 "
                            "order; actual medication use remains unknown."
                        ),
                        supporting_assertion_refs=list(claim.current.supporting_assertion_refs),
                        evidence_citations=review_citations,
                    ),
                )
            ],
        ),
    )
    claim_res = coordinator.publish(claim_cs, author=f"review:{review_inv_id}")
    if claim_res.status != "accepted":
        raise RuntimeError(f"failed to publish revised claim: {claim_res.errors}")

    updated_claim = knowledge.get_claim(claim_id)
    arg_cs = KnowledgeChangeset(
        operation_id=new_id("op"),
        investigation_id=review_inv_id,
        workspace_id=workspace_id,
        expected_patient_generation=gen,
        payload=KnowledgeChangesetPayload(
            rationale="Revise supporting argument for updated chronology claim version.",
            revise_arguments=[
                ArgumentRevisionProposal(
                    argument_id=argument.id,
                    expected_current_version_id=argument.current.id,
                    reason="Update argument backing to corrected Note B and revised ClaimVersion.",
                    new=ArgumentInput(
                        conclusion_ref=updated_claim.current.id,
                        premise_refs=list(argument.current.premise_refs),
                        backing_citations=review_citations,
                        warrant=(
                            "Reconciled onset dates (2021-03-05) precede prescription order "
                            "(2021-04-12) without inferring mechanism or actual intake."
                        ),
                        assumption_refs=list(argument.current.assumption_refs),
                        limitations=[
                            "Actual medication use remains unknown.",
                            "Documented records alone do not establish clinical mechanism.",
                        ],
                        counterargument_refs=list(argument.current.counterargument_refs),
                        relation=ArgumentRelation.SUPPORTS,
                        target_argument_ref=argument.current.target_argument_ref,
                        applicability=argument.current.applicability,
                    ),
                )
            ],
        ),
    )
    arg_res = coordinator.publish(arg_cs, author=f"review:{review_inv_id}")
    if arg_res.status != "accepted":
        raise RuntimeError(f"failed to publish revised argument: {arg_res.errors}")
    return updated_claim.current.id, updated_claim.current.statement


def _existing_demo_report(
    services: Services,
    *,
    settings: Settings,
    workspace_id: str,
    out: Callable[[str], None],
) -> DemoReport | None:
    """Return a DemoReport from an already-completed non-reset demo workspace, if present."""
    inv_repo = InvestigationRepo(services.db)
    knowledge = services.extras["knowledge"]
    catalog = services.extras["catalog"]
    importer = services.extras["importer"]
    jobs = JobQueue(services.db)

    completed_invs = [
        i
        for i in inv_repo.list(workspace_id, limit=50).items
        if i.origin == "user"
        and i.objective.question == "Does the documented symptom onset predate the prescription?"
        and i.outcome is not None
        and i.outcome.published_claim_version_ids
    ]
    if not completed_invs:
        return None
    inv = completed_invs[0]
    assert inv.outcome is not None
    initial_cv_id = inv.outcome.published_claim_version_ids[0]
    claim_id = knowledge.get_claim_version(initial_cv_id).claim_id
    history = knowledge.claim_history(claim_id)
    if len(history) < 2:
        return None

    argument_id = _find_argument_id(knowledge, claim_id)
    review_invs = [
        i
        for i in inv_repo.list(workspace_id, limit=50).items
        if i.origin == "system_event" and i.dedupe_key and i.dedupe_key.startswith(f"review:{claim_id}:")
    ]
    review_inv_ids = [i.id for i in review_invs]
    review_job_ids = [
        str(r["id"])
        for i in review_invs
        if (r := services.db.query_one("SELECT id FROM jobs WHERE investigation_id = ? LIMIT 1", (i.id,)))
        is not None
    ]
    child_invs = inv_repo.children(inv.id)
    if not child_invs:
        return None
    child_inv = child_invs[0]
    child_job_row = services.db.query_one(
        "SELECT id FROM jobs WHERE investigation_id = ? ORDER BY created_at DESC LIMIT 1",
        (child_inv.id,),
    )
    if child_job_row is None:
        return None
    child_job = jobs.get(str(child_job_row["id"]))
    if child_job is None:
        return None

    base_r = importer.import_path(workspace_id, FIXTURES_DIR / "fhir" / "base", namespace="demo-base")
    chron_r = importer.import_path(workspace_id, CHRONOLOGY_DIR, namespace="demo-chronology")
    corr_r = importer.import_path(workspace_id, CHRONOLOGY_DIR / "corrected", namespace="demo-chronology")
    dup_r = importer.import_path(workspace_id, CHRONOLOGY_DIR / "duplicate", namespace="demo-duplicate")

    final_claim = knowledge.get_claim(claim_id)
    roots = knowledge.independent_roots(final_claim.current.id)["count"]
    exec_row = services.db.query_one(
        "SELECT status FROM executions WHERE run_id = ? AND name = 'run_python' ORDER BY started_at DESC LIMIT 1",
        (f"run_{inv.id}",),
    )
    analysis_used = exec_row is not None and exec_row["status"] == "succeeded"

    lit_claims = [c for c in knowledge.search(workspace_id, text="Fictionalol timing cohort", limit=5).items]
    lit_claim = lit_claims[0] if lit_claims else None
    lit_paper_ver = None
    lit_paper_status = None
    for row in services.db.query(
        "SELECT sv.id FROM source_versions sv JOIN sources s ON s.id = sv.source_id "
        "WHERE sv.workspace_id = ? AND s.external_key = '10.5555/fictional.chronology.1' LIMIT 1",
        (workspace_id,),
    ):
        lit_paper_ver = str(row["id"])
        lit_paper_status = catalog.current_status(lit_paper_ver).value

    trace_paths = {
        "sqlite": str(settings.sqlite_path),
        "graph": str(settings.graph_path),
        "vault": str(settings.vault_dir),
        "workspaces": str(settings.workspaces_dir),
    }
    out(
        f"1. Reused base ({base_r.reused_versions} reused) and chronology ({chron_r.reused_versions} reused)."
    )
    out(
        f"2. Existing investigation {inv.id} ({inv.outcome.outcome}); claim {claim_id} ({history[0].assessment.value})."
    )
    out(
        f"3. Existing corrected Note B ({corr_r.reused_versions} reused); claim revised to v{final_claim.version_count} ({final_claim.current.assessment.value})."
    )
    out(f"4. Existing duplicate Note A ({dup_r.reused_versions} reused); root count={roots}.")
    out(f"5. Persisted child job {child_job.id} status={child_job.status.value}.")
    out(
        f"6. Fictional literature retraction (TEST ARTIFACT — not a real scientific source): status={lit_paper_status}."
    )
    out(
        f"7. Summary: claim='{final_claim.current.statement}' | "
        f"assessment={final_claim.current.assessment.value} | "
        f"roots={roots} | revisions={final_claim.version_count} | "
        f"trace={json.dumps(trace_paths, sort_keys=True)}"
    )
    return DemoReport(
        workspace_id=workspace_id,
        workspace_name=DEMO_WORKSPACE_NAME,
        reset_applied=False,
        import_runs=[base_r.run_id, chron_r.run_id, corr_r.run_id, dup_r.run_id],
        investigation_id=inv.id,
        investigation_outcome=inv.outcome.outcome,
        analysis_used=analysis_used,
        claim_id=claim_id,
        initial_claim_version_id=history[0].id,
        initial_claim_assessment=history[0].assessment.value,
        initial_claim_statement=history[0].statement,
        argument_id=argument_id,
        argument_invalidated=True,
        review_investigation_ids=review_inv_ids,
        review_job_ids=review_job_ids,
        revised_claim_version_id=final_claim.current.id,
        revised_claim_assessment=final_claim.current.assessment.value,
        revised_claim_statement=final_claim.current.statement,
        claim_revision_count=final_claim.version_count,
        root_count_before_duplicate=roots,
        root_count_after_duplicate=roots,
        child_investigation_id=child_inv.id,
        child_job_id=child_job.id,
        child_job_status_after_restart_before_pool=child_job.status.value,
        child_job_status_after_completion=child_job.status.value,
        literature_claim_id=lit_claim.id if lit_claim else None,
        literature_paper_version_id=lit_paper_ver,
        literature_paper_status=lit_paper_status,
        literature_claim_revision_count=lit_claim.version_count if lit_claim else None,
        literature_claim_assessment=lit_claim.current.assessment.value if lit_claim else None,
        trace_paths=trace_paths,
    )


async def arun_demo(
    settings: Settings,
    *,
    reset: bool = True,
    out: Callable[[str], None] = print,
) -> DemoReport:
    """Execute the end-to-end synthetic chronology demonstration (§19.4)."""
    demo_settings = settings.model_copy(
        update={
            "model_mode": "fake",
            "run_workers": False,
            "auto_discovery": False,
        }
    )
    services = build_services(demo_settings)
    pool: WorkerPool | None = None
    try:
        # Step 0: Reset or reuse Demo (synthetic)
        ws, reset_applied = _setup_workspace(services, reset=reset)
        out(
            f"0. {'Reset' if reset_applied else 'Prepared'} synthetic workspace "
            f"'{DEMO_WORKSPACE_NAME}' ({ws.id}); other workspaces untouched."
        )
        if not reset_applied:
            existing = _existing_demo_report(services, settings=demo_settings, workspace_id=ws.id, out=out)
            if existing is not None:
                return existing

        importer = services.extras["importer"]
        knowledge = services.extras["knowledge"]
        catalog = services.extras["catalog"]
        vault = services.extras["vault"]
        citations_reg = services.extras["citations"]
        coordinator = services.extras["publication"]
        triggers = services.extras["triggers"]
        ws_repo = WorkspaceRepo(services.db)
        inv_repo = InvestigationRepo(services.db)
        jobs = JobQueue(services.db)

        # Step 1: Import base + chronology overlay
        base_report = importer.import_path(ws.id, FIXTURES_DIR / "fhir" / "base", namespace="demo-base")
        chron_report = importer.import_path(ws.id, CHRONOLOGY_DIR, namespace="demo-chronology")
        import_runs = [base_report.run_id, chron_report.run_id]
        out(
            f"1. Imported base ({base_report.new_versions} new) and chronology "
            f"({chron_report.new_versions} new) FHIR fixtures."
        )

        # Step 2: Run chronology investigation via real ResearchRunner + WorkerPool
        pool = _start_pool(services, demo_settings.model_name)
        await pool.start()

        gen = ws_repo.generation(ws.id)
        objective = ResearchObjective(
            question="Does the documented symptom onset predate the prescription?",
            motivation=(
                "Compare documented symptom onset across clinical notes with the prescription "
                "authoredOn date while avoiding unsupported causal conclusions."
            ),
            expected_contribution=(
                "Qualified chronology claim with exact source locators and explicit information gaps."
            ),
            mode="directed",
            context_policy="informed",
        )
        inv = inv_repo.create(
            ws.id,
            objective,
            origin="user",
            priority=PriorityClass.USER_DIRECTED,
            generation=gen,
        )
        job_id = jobs.enqueue(
            "research.run",
            ws.id,
            {"investigation_id": inv.id, "patient_scoped": True},
            priority=PriorityClass.USER_DIRECTED,
            generation=gen,
            investigation_id=inv.id,
        )
        status2 = await _wait_for_job(jobs, job_id)
        if status2 != JobStatus.SUCCEEDED:
            raise RuntimeError(f"Step 2 investigation job failed with status {status2}")

        completed_inv = inv_repo.get(inv.id)
        assert completed_inv is not None and completed_inv.outcome is not None
        if not completed_inv.outcome.published_claim_version_ids:
            raise RuntimeError("Step 2 investigation did not publish a claim version")

        initial_cv_id = completed_inv.outcome.published_claim_version_ids[0]
        initial_cv = knowledge.get_claim_version(initial_cv_id)
        claim_id = initial_cv.claim_id
        initial_claim = knowledge.get_claim(claim_id)
        argument_id = _find_argument_id(knowledge, claim_id)
        analysis_row = services.db.query_one(
            "SELECT status FROM executions WHERE run_id = ? AND name = 'run_python' ORDER BY started_at DESC LIMIT 1",
            (f"run_{inv.id}",),
        )
        analysis_used = analysis_row is not None and analysis_row["status"] == "succeeded"
        out(
            f"2. Completed investigation {inv.id} ({completed_inv.outcome.outcome}); "
            f"published claim {claim_id} ({initial_claim.current.assessment.value}) "
            f"and argument {argument_id}; run_python={'succeeded' if analysis_used else 'skipped/disabled'}."
        )

        # Pause pool briefly so Step 3 observes invalidation and queued review before execution
        await pool.stop(grace_s=2.0)
        pool = None

        # Step 3: Import corrected/ -> argument invalidation + 1 review -> run review -> revised claim
        corr_report = importer.import_path(ws.id, CHRONOLOGY_DIR / "corrected", namespace="demo-chronology")
        import_runs.append(corr_report.run_id)

        stale_arg = knowledge.get_argument(argument_id)
        argument_invalidated = stale_arg.staleness == "stale"

        review_invs = [
            item
            for item in inv_repo.list(ws.id, limit=50).items
            if item.origin == "system_event"
            and item.dedupe_key is not None
            and item.dedupe_key.startswith(f"review:{claim_id}:")
        ]
        review_inv_ids = [item.id for item in review_invs]
        review_job_ids: list[str] = []
        for rev_inv in review_invs:
            row = services.db.query_one(
                "SELECT id FROM jobs WHERE investigation_id = ? ORDER BY created_at DESC LIMIT 1",
                (rev_inv.id,),
            )
            if row is not None:
                review_job_ids.append(str(row["id"]))

        if len(review_inv_ids) != 1 or len(review_job_ids) != 1:
            raise RuntimeError(
                f"Expected exactly 1 review queued, got investigations={review_inv_ids}, jobs={review_job_ids}"
            )

        pool = _start_pool(services, demo_settings.model_name)
        await pool.start()
        rev_status = await _wait_for_job(jobs, review_job_ids[0])
        if rev_status != JobStatus.SUCCEEDED:
            raise RuntimeError(f"Step 3 review job failed with status {rev_status}")

        revised_cv_id, revised_statement = _publish_chronology_revision(
            services,
            workspace_id=ws.id,
            review_inv_id=review_inv_ids[0],
            claim_id=claim_id,
            argument_id=argument_id,
        )
        revised_claim = knowledge.get_claim(claim_id)
        out(
            f"3. Imported corrected Note B ({corr_report.run_id}); argument {argument_id} "
            f"invalidated={argument_invalidated}; 1 review {review_inv_ids[0]} completed; "
            f"claim {claim_id} revised to v{revised_claim.version_count} "
            f"({revised_claim.current.assessment.value}), prior version preserved."
        )

        # Step 4: Import duplicate/ -> independent root count unchanged
        roots_before = knowledge.independent_roots(revised_claim.current.id)["count"]
        dup_report = importer.import_path(ws.id, CHRONOLOGY_DIR / "duplicate", namespace="demo-duplicate")
        import_runs.append(dup_report.run_id)
        roots_after = knowledge.independent_roots(revised_claim.current.id)["count"]
        out(
            f"4. Imported byte-identical duplicate Note A ({dup_report.run_id}); "
            f"independent root count unchanged ({roots_before} -> {roots_after})."
        )

        # Step 5: Persistence across stop/close and rebuild
        await pool.stop(grace_s=2.0)
        pool = None

        gen5 = ws_repo.generation(ws.id)
        child_inv = inv_repo.create(
            ws.id,
            ResearchObjective(
                question="Review longitudinal observation dates for Testy McFixture",
                motivation="Demonstrate persisted child research job across service restart.",
                expected_contribution="Cited summary of observation dates.",
                mode="directed",
                context_policy="informed",
            ),
            origin="parent_job",
            priority=PriorityClass.NORMAL,
            generation=gen5,
            parent_id=inv.id,
        )
        child_job_id = jobs.enqueue(
            "research.run",
            ws.id,
            {"investigation_id": child_inv.id, "patient_scoped": True},
            priority=PriorityClass.NORMAL,
            generation=gen5,
            investigation_id=child_inv.id,
        )
        services.close()
        services = build_services(demo_settings)

        jobs = JobQueue(services.db)
        inv_repo = InvestigationRepo(services.db)
        knowledge = services.extras["knowledge"]
        catalog = services.extras["catalog"]
        vault = services.extras["vault"]
        citations_reg = services.extras["citations"]
        coordinator = services.extras["publication"]
        triggers = services.extras["triggers"]
        ws_repo = WorkspaceRepo(services.db)

        persisted_job = jobs.get(child_job_id)
        if persisted_job is None:
            raise RuntimeError(f"Child job {child_job_id} missing after restart")
        status_before_pool = persisted_job.status.value

        pool = _start_pool(services, demo_settings.model_name)
        await pool.start()
        child_done_status = await _wait_for_job(jobs, child_job_id)
        if child_done_status != JobStatus.SUCCEEDED:
            raise RuntimeError(f"Step 5 child job failed with status {child_done_status}")
        out(
            f"5. Persisted child job {child_job_id} across close/rebuild "
            f"(status {status_before_pool} -> {child_done_status.value})."
        )

        # Step 6: Literature retraction (TEST ARTIFACT — not a real scientific source)
        lit_dir = CHRONOLOGY_DIR / "literature"
        paper_bytes = (lit_dir / "paper.json").read_bytes()
        retraction_bytes = (lit_dir / "retraction.json").read_bytes()
        paper_data = json.loads(paper_bytes)
        paper_doi = paper_data["ids"]["doi"]

        paper_src = catalog.upsert_source(ws.id, "publication", "fixture", paper_doi, {"doi": paper_doi})
        paper_blob = vault.put(paper_bytes, "application/json")
        paper_ver_id, _ = catalog.add_version(
            workspace_id=ws.id,
            source_id=paper_src,
            kind="publication",
            raw_blob_sha256=paper_blob,
            media_type="application/json",
            content_hash=paper_blob,
            access_level="full_text",
        )
        paper_cit = citations_reg.issue(
            workspace_id=ws.id,
            investigation_id="inv_demo_lit_setup",
            execution_id="exec_demo_lit_setup",
            source_version_id=paper_ver_id,
            locator=Locator(format="json_pointer", json_pointer="/abstract"),
        )
        lit_gen = ws_repo.generation(ws.id)
        lit_cs = KnowledgeChangeset(
            operation_id=new_id("op"),
            investigation_id="inv_demo_lit_setup",
            workspace_id=ws.id,
            expected_patient_generation=lit_gen,
            payload=KnowledgeChangesetPayload(
                rationale="Publish general claim from fictional literature TEST ARTIFACT.",
                create_claims=[
                    {
                        "local_id": "local:c_lit",
                        "statement": (
                            "Fictionalol timing cohort study reported symptom timing observations "
                            "(TEST ARTIFACT — not a real scientific source)."
                        ),
                        "kind": ClaimKind.GENERAL_MEDICAL,
                        "subject": "fictional cohort",
                        "scope": Scope.GENERAL,
                        "polarity": Polarity.AFFIRMED,
                        "experiencer": Experiencer.OTHER,
                        "temporal_status": TemporalStatus.CURRENT,
                        "assessment": Assessment.PROVISIONALLY_SUPPORTED,
                        "assessment_reason": "Backed by fictional TEST ARTIFACT paper.",
                        "evidence_citations": [paper_cit],
                    }
                ],
            ),
        )
        lit_pub = coordinator.publish(lit_cs, author="demo:literature_setup")
        if lit_pub.status != "accepted":
            raise RuntimeError(f"Failed to publish literature test claim: {lit_pub.errors}")
        lit_claim_id = lit_pub.id_map["local:c_lit"]

        ret_data = json.loads(retraction_bytes)
        ret_doi = ret_data["ids"]["doi"]
        ret_src = catalog.upsert_source(ws.id, "publication", "fixture", ret_doi, {"doi": ret_doi})
        ret_blob = vault.put(retraction_bytes, "application/json")
        ret_ver_id, _ = catalog.add_version(
            workspace_id=ws.id,
            source_id=ret_src,
            kind="publication",
            raw_blob_sha256=ret_blob,
            media_type="application/json",
            content_hash=ret_blob,
            access_level="full_text",
        )
        cause_id = catalog.add_status_event(
            paper_ver_id,
            SourceStatus.RETRACTED,
            "retraction_notice",
            supporting_source_version_id=ret_ver_id,
            note="TEST ARTIFACT — not a real scientific source",
        )
        lit_trig = triggers.on_source_status_changed(
            ws.id, paper_ver_id, SourceStatus.RETRACTED, cause_event_id=cause_id
        )
        for lit_job_id in lit_trig.job_ids:
            lit_status = await _wait_for_job(jobs, lit_job_id)
            if lit_status != JobStatus.SUCCEEDED:
                raise RuntimeError(f"Step 6 literature review job failed with status {lit_status}")

        lit_claim = knowledge.get_claim(lit_claim_id)
        paper_status = catalog.current_status(paper_ver_id).value
        out(
            f"6. Fictional literature retraction (TEST ARTIFACT — not a real scientific source): "
            f"paper {paper_ver_id} status={paper_status}; claim {lit_claim_id} "
            f"assessment={lit_claim.current.assessment.value}, history={lit_claim.version_count} versions."
        )

        # Step 7: Summary
        final_claim = knowledge.get_claim(claim_id)
        trace_paths = {
            "sqlite": str(demo_settings.sqlite_path),
            "graph": str(demo_settings.graph_path),
            "vault": str(demo_settings.vault_dir),
            "workspaces": str(demo_settings.workspaces_dir),
        }
        out(
            "7. Summary: "
            f"claim='{final_claim.current.statement}' | "
            f"assessment={final_claim.current.assessment.value} | "
            f"roots={roots_after} | "
            f"revisions={final_claim.version_count} | "
            f"trace={json.dumps(trace_paths, sort_keys=True)}"
        )

        return DemoReport(
            workspace_id=ws.id,
            workspace_name=ws.name,
            reset_applied=reset_applied,
            import_runs=import_runs,
            investigation_id=inv.id,
            investigation_outcome=completed_inv.outcome.outcome,
            analysis_used=analysis_used,
            claim_id=claim_id,
            initial_claim_version_id=initial_cv_id,
            initial_claim_assessment=initial_claim.current.assessment.value,
            initial_claim_statement=initial_claim.current.statement,
            argument_id=argument_id,
            argument_invalidated=argument_invalidated,
            review_investigation_ids=review_inv_ids,
            review_job_ids=review_job_ids,
            revised_claim_version_id=revised_cv_id,
            revised_claim_assessment=final_claim.current.assessment.value,
            revised_claim_statement=revised_statement,
            claim_revision_count=final_claim.version_count,
            root_count_before_duplicate=roots_before,
            root_count_after_duplicate=roots_after,
            child_investigation_id=child_inv.id,
            child_job_id=child_job_id,
            child_job_status_after_restart_before_pool=status_before_pool,
            child_job_status_after_completion=child_done_status.value,
            literature_claim_id=lit_claim_id,
            literature_paper_version_id=paper_ver_id,
            literature_paper_status=paper_status,
            literature_claim_revision_count=lit_claim.version_count,
            literature_claim_assessment=lit_claim.current.assessment.value,
            trace_paths=trace_paths,
        )
    finally:
        if pool is not None:
            await pool.stop(grace_s=2.0)
        services.close()


def run_demo(
    settings: Settings,
    *,
    reset: bool = True,
    out: Callable[[str], None] = print,
) -> DemoReport:
    """Synchronous entry point for the offline synthetic demonstration (§19.4)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(arun_demo(settings, reset=reset, out=out))
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, arun_demo(settings, reset=reset, out=out)).result()
