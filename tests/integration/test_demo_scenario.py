"""Integration tests for the §19.4 offline synthetic demonstration scenario."""

from __future__ import annotations

import asyncio
import json
import re

from health_research.config import Settings
from health_research.demo import (
    CHRONOLOGY_DIR,
    DEMO_WORKSPACE_NAME,
    FIXTURES_DIR,
    DemoReport,
    _find_argument_id,
    _start_pool,
    _wait_for_job,
    arun_demo,
    run_demo,
)
from health_research.domain.common import Locator
from health_research.domain.evidence import SourceStatus
from health_research.domain.knowledge import (
    Assessment,
    ClaimKind,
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
)
from health_research.ids import new_id
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.workspaces import WorkspaceRepo
from health_research.services import build_services

_CAUSAL_RE = re.compile(
    r"\b(?:caus(?:e|ed|es|ing|al|ally)|because|due\s+to|led\s+to|leads\s+to|resulted\s+in|triggered|induced)\b",
    re.IGNORECASE,
)


def _demo_settings(tmp_settings: Settings, *, analysis: bool = False) -> Settings:
    return tmp_settings.model_copy(
        update={
            "model_mode": "fake",
            "run_workers": False,
            "auto_discovery": False,
            "analysis_execution_enabled": analysis,
        }
    )


def test_demo_step_0_reset_only_clears_demo_workspace(tmp_settings: Settings) -> None:
    settings = _demo_settings(tmp_settings)
    svc = build_services(settings)
    try:
        ws_repo = WorkspaceRepo(svc.db)
        other_ws = ws_repo.create("Other Personal Workspace", "personal")
        vault = svc.extras["vault"]
        catalog = svc.extras["catalog"]
        blob = vault.put(b"Other workspace preserved note.", "text/plain")
        src = catalog.upsert_source(other_ws.id, "clinical_document", "other-clinic", "other-note-1")
        other_ver, _ = catalog.add_version(
            workspace_id=other_ws.id,
            source_id=src,
            kind="clinical_document",
            raw_blob_sha256=blob,
            media_type="text/plain",
        )
        other_inv = InvestigationRepo(svc.db).create(
            other_ws.id,
            ResearchObjective(
                question="Preserve other workspace?",
                motivation="Isolation check",
                expected_contribution="Untouched record",
                mode="directed",
                context_policy="informed",
            ),
            origin="user",
            priority=PriorityClass.NORMAL,
            generation=0,
        )
    finally:
        svc.close()

    first = run_demo(settings, reset=True, out=lambda _line: None)
    second = run_demo(settings, reset=True, out=lambda _line: None)
    assert first.workspace_id != second.workspace_id
    assert second.reset_applied is True

    check_svc = build_services(settings)
    try:
        ws_list = WorkspaceRepo(check_svc.db).list()
        demo_wss = [w for w in ws_list if w.name == DEMO_WORKSPACE_NAME]
        assert len(demo_wss) == 1
        assert demo_wss[0].id == second.workspace_id
        assert any(w.id == other_ws.id for w in ws_list)
        assert check_svc.extras["catalog"].get_version(other_ver, other_ws.id).id == other_ver
        assert InvestigationRepo(check_svc.db).get(other_inv.id) is not None
    finally:
        check_svc.close()


def test_demo_step_1_imports_base_and_chronology_fixtures(tmp_settings: Settings) -> None:
    settings = _demo_settings(tmp_settings)
    svc = build_services(settings)
    try:
        ws = WorkspaceRepo(svc.db).create(DEMO_WORKSPACE_NAME, "synthetic")
        importer = svc.extras["importer"]
        base_report = importer.import_path(ws.id, FIXTURES_DIR / "fhir" / "base", namespace="demo-base")
        chron_report = importer.import_path(ws.id, CHRONOLOGY_DIR, namespace="demo-chronology")

        assert base_report.status == "completed"
        assert base_report.counts["DocumentReference"] == 2
        assert chron_report.status == "completed"
        assert chron_report.counts["DocumentReference"] == 2
        assert chron_report.counts["MedicationRequest"] == 1
        assert chron_report.counts["Observation"] == 3

        med_row = svc.db.query_one(
            "SELECT documented_at FROM clinical_events "
            "WHERE workspace_id = ? AND kind = 'medication_request' AND documented_at = '2021-04-12'",
            (ws.id,),
        )
        assert med_row is not None
    finally:
        svc.close()


async def test_demo_step_2_initial_investigation_contested_no_causal(tmp_settings: Settings) -> None:
    settings = _demo_settings(tmp_settings, analysis=True)
    svc = build_services(settings)
    pool = None
    try:
        ws = WorkspaceRepo(svc.db).create(DEMO_WORKSPACE_NAME, "synthetic")
        importer = svc.extras["importer"]
        importer.import_path(ws.id, FIXTURES_DIR / "fhir" / "base", namespace="demo-base")
        importer.import_path(ws.id, CHRONOLOGY_DIR, namespace="demo-chronology")

        pool = _start_pool(svc, settings.model_name)
        await pool.start()

        inv_repo = InvestigationRepo(svc.db)
        jobs = JobQueue(svc.db)
        gen = WorkspaceRepo(svc.db).generation(ws.id)
        inv = inv_repo.create(
            ws.id,
            ResearchObjective(
                question="Does the documented symptom onset predate the prescription?",
                motivation="Chronology assessment",
                expected_contribution="Contested claim with exact source locators and gap",
                mode="directed",
                context_policy="informed",
            ),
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
        async with asyncio.timeout(15):
            status = await _wait_for_job(jobs, job_id)
        assert status == JobStatus.SUCCEEDED

        completed = inv_repo.get(inv.id)
        assert completed is not None and completed.status == InvestigationStatus.COMPLETED
        assert completed.outcome is not None
        assert completed.outcome.outcome == "partially_answered"
        assert completed.outcome.unresolved_gap_ids
        assert completed.outcome.published_claim_version_ids

        issued = {h.handle for h in svc.extras["citations"].handles_for_investigation(inv.id) if h.handle}
        assert len(completed.outcome.evidence_ids) >= 2
        assert set(completed.outcome.evidence_ids) <= issued

        knowledge = svc.extras["knowledge"]
        cv = knowledge.get_claim_version(completed.outcome.published_claim_version_ids[0])
        claim = knowledge.get_claim(cv.claim_id)
        assert claim.current.assessment == Assessment.CONTESTED
        assert cv.evidence_citations

        combined = " ".join(
            [
                completed.outcome.summary,
                completed.outcome.termination_reason,
                *completed.outcome.limitations,
                claim.current.statement,
                claim.current.assessment_reason,
            ]
        )
        assert not _CAUSAL_RE.search(combined)
        assert "2021-03-05" in combined and "2021-05-15" in combined

        exec_row = svc.db.query_one(
            "SELECT status FROM executions WHERE run_id = ? AND name = 'run_python'",
            (f"run_{inv.id}",),
        )
        assert exec_row is not None and exec_row["status"] == "succeeded"
    finally:
        if pool is not None:
            await pool.stop(grace_s=1.0)
        svc.close()


async def test_demo_step_3_correction_invalidates_argument_and_revises_claim(
    tmp_settings: Settings,
) -> None:
    settings = _demo_settings(tmp_settings)
    svc = build_services(settings)
    pool = None
    try:
        ws = WorkspaceRepo(svc.db).create(DEMO_WORKSPACE_NAME, "synthetic")
        importer = svc.extras["importer"]
        importer.import_path(ws.id, FIXTURES_DIR / "fhir" / "base", namespace="demo-base")
        importer.import_path(ws.id, CHRONOLOGY_DIR, namespace="demo-chronology")

        pool = _start_pool(svc, settings.model_name)
        await pool.start()

        inv_repo = InvestigationRepo(svc.db)
        jobs = JobQueue(svc.db)
        gen = WorkspaceRepo(svc.db).generation(ws.id)
        inv = inv_repo.create(
            ws.id,
            ResearchObjective(
                question="Does the documented symptom onset predate the prescription?",
                motivation="Chronology assessment",
                expected_contribution="Contested claim",
                mode="directed",
                context_policy="informed",
            ),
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
        async with asyncio.timeout(10):
            assert await _wait_for_job(jobs, job_id) == JobStatus.SUCCEEDED
        await pool.stop(grace_s=1.0)
        pool = None

        completed = inv_repo.get(inv.id)
        assert completed is not None and completed.outcome is not None
        knowledge = svc.extras["knowledge"]
        initial_cv_id = completed.outcome.published_claim_version_ids[0]
        claim_id = knowledge.get_claim_version(initial_cv_id).claim_id
        arg_id = _find_argument_id(knowledge, claim_id)

        importer.import_path(ws.id, CHRONOLOGY_DIR / "corrected", namespace="demo-chronology")

        assert knowledge.get_argument(arg_id).staleness == "stale"
        assert knowledge.get_claim(claim_id).staleness == "stale"

        reviews = [
            i
            for i in inv_repo.list(ws.id, limit=50).items
            if i.origin == "system_event" and i.dedupe_key and i.dedupe_key.startswith(f"review:{claim_id}:")
        ]
        assert len(reviews) == 1
        review_inv = reviews[0]
        review_job_row = svc.db.query_one(
            "SELECT id FROM jobs WHERE investigation_id = ? LIMIT 1", (review_inv.id,)
        )
        assert review_job_row is not None

        pool = _start_pool(svc, settings.model_name)
        await pool.start()
        async with asyncio.timeout(10):
            assert await _wait_for_job(jobs, str(review_job_row["id"])) == JobStatus.SUCCEEDED

            reconciliations = [
                i
                for i in inv_repo.list(ws.id, limit=50).items
                if i.origin == "system_event" and i.dedupe_key == f"reconcile:{review_inv.id}"
            ]
            assert len(reconciliations) == 1
            rec_inv = reconciliations[0]
            rec_job_row = svc.db.query_one(
                "SELECT id FROM jobs WHERE investigation_id = ? ORDER BY created_at DESC LIMIT 1",
                (rec_inv.id,),
            )
            assert rec_job_row is not None
            assert await _wait_for_job(jobs, str(rec_job_row["id"])) == JobStatus.SUCCEEDED

        completed_rec = inv_repo.get(rec_inv.id)
        assert completed_rec is not None and completed_rec.outcome is not None
        assert completed_rec.outcome.published_claim_version_ids
        new_cv_id = completed_rec.outcome.published_claim_version_ids[0]

        revised = knowledge.get_claim(claim_id)
        assert revised.staleness == "current"
        assert revised.current.id == new_cv_id
        assert revised.current.assessment == Assessment.PROVISIONALLY_SUPPORTED
        assert revised.version_count == 2
        assert not _CAUSAL_RE.search(revised.current.statement)
        assert not _CAUSAL_RE.search(revised.current.assessment_reason)
        history = knowledge.claim_history(claim_id)
        assert [v.id for v in history] == [initial_cv_id, new_cv_id]
        assert history[0].assessment == Assessment.CONTESTED
        assert knowledge.get_argument(arg_id).staleness == "current"
    finally:
        if pool is not None:
            await pool.stop(grace_s=1.0)
        svc.close()


def test_demo_step_4_duplicate_note_keeps_root_count_unchanged(tmp_settings: Settings) -> None:
    settings = _demo_settings(tmp_settings)
    report = run_demo(settings, reset=True, out=lambda _line: None)
    assert report.root_count_before_duplicate >= 1
    assert report.root_count_after_duplicate == report.root_count_before_duplicate


async def test_demo_step_5_persistence_child_job_survives_restart(tmp_settings: Settings) -> None:
    settings = _demo_settings(tmp_settings)
    svc = build_services(settings)
    try:
        ws = WorkspaceRepo(svc.db).create(DEMO_WORKSPACE_NAME, "synthetic")
        svc.extras["importer"].import_path(ws.id, CHRONOLOGY_DIR, namespace="demo-chronology")
        inv_repo = InvestigationRepo(svc.db)
        jobs = JobQueue(svc.db)
        gen = WorkspaceRepo(svc.db).generation(ws.id)
        parent = inv_repo.create(
            ws.id,
            ResearchObjective(
                question="Parent chronology investigation",
                motivation="Parent for persistence test",
                expected_contribution="Parent",
                mode="directed",
                context_policy="informed",
            ),
            origin="user",
            priority=PriorityClass.NORMAL,
            generation=gen,
        )
        child = inv_repo.create(
            ws.id,
            ResearchObjective(
                question="Review longitudinal observation dates for Testy McFixture",
                motivation="Persistence verification",
                expected_contribution="Observation summary",
                mode="directed",
                context_policy="informed",
            ),
            origin="parent_job",
            priority=PriorityClass.NORMAL,
            generation=gen,
            parent_id=parent.id,
        )
        child_job_id = jobs.enqueue(
            "research.run",
            ws.id,
            {"investigation_id": child.id, "patient_scoped": True},
            priority=PriorityClass.NORMAL,
            generation=gen,
            investigation_id=child.id,
        )
        assert jobs.get(child_job_id).status == JobStatus.QUEUED
    finally:
        svc.close()

    rebuilt = build_services(settings)
    pool = None
    try:
        rebuilt_jobs = JobQueue(rebuilt.db)
        persisted = rebuilt_jobs.get(child_job_id)
        assert persisted is not None
        assert persisted.status == JobStatus.QUEUED

        pool = _start_pool(rebuilt, settings.model_name)
        await pool.start()
        async with asyncio.timeout(10):
            assert await _wait_for_job(rebuilt_jobs, child_job_id) == JobStatus.SUCCEEDED

        done_child = InvestigationRepo(rebuilt.db).get(child.id)
        assert done_child is not None
        assert done_child.status == InvestigationStatus.COMPLETED
    finally:
        if pool is not None:
            await pool.stop(grace_s=1.0)
        rebuilt.close()


async def test_demo_step_6_literature_retraction_withdraws_support(tmp_settings: Settings) -> None:
    settings = _demo_settings(tmp_settings)
    svc = build_services(settings)
    pool = None
    try:
        ws = WorkspaceRepo(svc.db).create(DEMO_WORKSPACE_NAME, "synthetic")
        catalog = svc.extras["catalog"]
        vault = svc.extras["vault"]
        citations_reg = svc.extras["citations"]
        coordinator = svc.extras["publication"]
        triggers = svc.extras["triggers"]
        knowledge = svc.extras["knowledge"]
        jobs = JobQueue(svc.db)

        lit_dir = CHRONOLOGY_DIR / "literature"
        paper_bytes = (lit_dir / "paper.json").read_bytes()
        retraction_bytes = (lit_dir / "retraction.json").read_bytes()
        assert b"TEST ARTIFACT" in paper_bytes
        assert b"TEST ARTIFACT" in retraction_bytes

        paper_src = catalog.upsert_source(ws.id, "publication", "fixture", "10.5555/fictional.chronology.1")
        paper_blob = vault.put(paper_bytes, "application/json")
        paper_ver, _ = catalog.add_version(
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
            investigation_id="inv_lit_test",
            execution_id="exec_lit_test",
            source_version_id=paper_ver,
            locator=Locator(format="json_pointer", json_pointer="/abstract"),
        )
        pub_res = coordinator.publish(
            KnowledgeChangeset(
                operation_id=new_id("op"),
                investigation_id="inv_lit_test",
                workspace_id=ws.id,
                expected_patient_generation=0,
                payload=KnowledgeChangesetPayload(
                    rationale="Test artifact claim",
                    create_claims=[
                        {
                            "local_id": "local:c_lit",
                            "statement": "TEST ARTIFACT — not a real scientific source: Fictionalol study",
                            "kind": ClaimKind.GENERAL_MEDICAL,
                            "subject": "fictional cohort",
                            "scope": Scope.GENERAL,
                            "polarity": Polarity.AFFIRMED,
                            "experiencer": Experiencer.OTHER,
                            "temporal_status": TemporalStatus.CURRENT,
                            "assessment": Assessment.PROVISIONALLY_SUPPORTED,
                            "assessment_reason": "Backed by fictional test artifact",
                            "evidence_citations": [paper_cit],
                        }
                    ],
                ),
            ),
            author="test",
        )
        assert pub_res.status == "accepted"
        claim_id = pub_res.id_map["local:c_lit"]

        ret_src = catalog.upsert_source(
            ws.id, "publication", "fixture", "10.5555/fictional.chronology.1.retraction"
        )
        ret_blob = vault.put(retraction_bytes, "application/json")
        ret_ver, _ = catalog.add_version(
            workspace_id=ws.id,
            source_id=ret_src,
            kind="publication",
            raw_blob_sha256=ret_blob,
            media_type="application/json",
            content_hash=ret_blob,
            access_level="full_text",
        )
        cause_id = catalog.add_status_event(
            paper_ver,
            SourceStatus.RETRACTED,
            "retraction_notice",
            supporting_source_version_id=ret_ver,
            note="TEST ARTIFACT — not a real scientific source",
        )
        trig = triggers.on_source_status_changed(
            ws.id, paper_ver, SourceStatus.RETRACTED, cause_event_id=cause_id
        )
        assert len(trig.job_ids) == 1

        pool = _start_pool(svc, settings.model_name)
        await pool.start()
        async with asyncio.timeout(10):
            assert await _wait_for_job(jobs, trig.job_ids[0]) == JobStatus.SUCCEEDED

        claim = knowledge.get_claim(claim_id)
        assert claim.current.assessment == Assessment.INCONCLUSIVE
        assert claim.version_count == 2
        history = knowledge.claim_history(claim_id)
        assert history[0].assessment == Assessment.PROVISIONALLY_SUPPORTED
        assert history[1].assessment == Assessment.INCONCLUSIVE
        assert catalog.current_status(paper_ver) == SourceStatus.RETRACTED
        assert json.loads(vault.get(paper_blob))["ids"]["doi"] == "10.5555/fictional.chronology.1"
    finally:
        if pool is not None:
            await pool.stop(grace_s=1.0)
        svc.close()


def test_demo_step_7_full_run_summary_and_arun_demo(tmp_settings: Settings) -> None:
    settings = _demo_settings(tmp_settings)
    lines: list[str] = []
    report = run_demo(settings, reset=True, out=lines.append)

    assert isinstance(report, DemoReport)
    assert report.workspace_name == DEMO_WORKSPACE_NAME
    assert report.investigation_outcome == "partially_answered"
    assert report.initial_claim_assessment == "contested"
    assert report.argument_invalidated is True
    assert len(report.review_investigation_ids) == 1
    assert report.reconciliation_investigation_id is not None
    assert report.reconciliation_job_id is not None
    assert report.revised_claim_assessment == "provisionally_supported"
    assert report.claim_revision_count == 2
    assert report.root_count_before_duplicate == report.root_count_after_duplicate
    assert report.child_job_status_after_restart_before_pool == "queued"
    assert report.child_job_status_after_completion == "succeeded"
    assert report.literature_paper_status == "retracted"
    assert report.literature_claim_revision_count == 2
    assert report.literature_claim_assessment == "inconclusive"
    assert set(report.trace_paths) == {"sqlite", "graph", "vault", "workspaces"}

    assert len(lines) == 8
    for idx in range(8):
        assert lines[idx].startswith(f"{idx}.")
    assert "reconciliation" in lines[3].lower()
    summary = lines[-1]
    assert report.revised_claim_statement in summary
    assert report.revised_claim_assessment in summary
    assert str(report.root_count_after_duplicate) in summary
    assert str(report.claim_revision_count) in summary
    assert str(settings.sqlite_path) in summary

    # Verify non-reset re-run and async entrypoint also work cleanly
    async def _check_async() -> DemoReport:
        return await arun_demo(settings, reset=False, out=lambda _line: None)

    report2 = asyncio.run(_check_async())
    assert report2.workspace_id == report.workspace_id
    assert report2.reset_applied is False
