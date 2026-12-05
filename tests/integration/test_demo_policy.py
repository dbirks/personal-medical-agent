"""Integration tests for DemoPolicy driving ResearchRunner + BrokeredModel offline."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from health_research.domain.research import (
    Investigation,
    InvestigationStatus,
    JobStatus,
    PriorityClass,
    ResearchObjective,
)
from health_research.evidence.catalog import Catalog
from health_research.evidence.citations import CitationRegistry
from health_research.evidence.vault import Vault
from health_research.inference.broker import InferenceBroker
from health_research.inference.demo_policy import DemoPolicy, demo_transport
from health_research.inference.envelope import ModelRequestEnvelope
from health_research.inference.fake import FakeTransport
from health_research.operational.agent_sessions import AgentSessionStore
from health_research.operational.db import Database
from health_research.operational.events import EventBus
from health_research.operational.executions import ExecutionLog
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.tool_effects import ToolEffectLedger
from health_research.operational.worker_pool import WorkerPool
from health_research.operational.workspaces import WorkspaceRepo
from health_research.research.runner import ResearchRunner

_CAUSAL_RE = re.compile(
    r"\b(?:caus(?:e|ed|es|ing|al|ally)|because|due\s+to|led\s+to|leads\s+to|resulted\s+in|triggered|induced)\b",
    re.IGNORECASE,
)


def _seed_notes(
    db: Database,
    settings: Any,
    notes: list[tuple[str, str, str]],
) -> tuple[str, list[str]]:
    """Create a synthetic workspace and seed (external_key, effective_time, text) clinical documents."""
    ws = WorkspaceRepo(db).create("Testy McFixture Workspace", "synthetic")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    vault = Vault(settings.vault_dir, db)
    catalog = Catalog(db)
    version_ids: list[str] = []
    for ext_key, effective_time, text in notes:
        blob_sha = vault.put(text.encode("utf-8"), "text/plain")
        src_id = catalog.upsert_source(ws.id, "clinical_document", "fictional-clinic", ext_key)
        sver_id, _ = catalog.add_version(
            workspace_id=ws.id,
            source_id=src_id,
            kind="clinical_document",
            raw_blob_sha256=blob_sha,
            media_type="text/plain",
            source_effective_time=effective_time,
            access_level="record",
        )
        version_ids.append(sver_id)
    return ws.id, version_ids


def _make_services(
    db: Database,
    settings: Any,
    transport: FakeTransport,
    *,
    analysis: Any = None,
) -> tuple[SimpleNamespace, InferenceBroker]:
    broker = InferenceBroker(db, transport, concurrency=2)
    vault = Vault(settings.vault_dir, db)
    catalog = Catalog(db)
    svc = SimpleNamespace(
        db=db,
        settings=settings,
        broker=broker,
        vault=vault,
        catalog=catalog,
        citations=CitationRegistry(db, vault, catalog),
        investigations=InvestigationRepo(db),
        jobs=JobQueue(db),
        executions=ExecutionLog(db),
        effects=ToolEffectLedger(db),
        sessions=AgentSessionStore(db),
        events=EventBus(db),
        analysis=analysis,
        known_identifiers=["Testy McFixture"],
    )
    return svc, broker


async def _run_until_idle(pool: WorkerPool, jobs: JobQueue, job_id: str) -> None:
    await pool.start()
    try:
        for _ in range(250):
            job = jobs.get(job_id)
            assert job is not None
            if job.status in (JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED):
                return
            await asyncio.sleep(0.02)
        raise AssertionError(f"job {job_id} did not reach terminal status in time")
    finally:
        await pool.stop(grace_s=1.0)


async def _run_investigation(
    db: Database,
    settings: Any,
    transport: FakeTransport,
    ws_id: str,
    objective: ResearchObjective,
    *,
    analysis: Any = None,
) -> tuple[SimpleNamespace, Investigation, str]:
    svc, broker = _make_services(db, settings, transport, analysis=analysis)
    inv = svc.investigations.create(
        ws_id, objective, origin="user", priority=PriorityClass.USER_DIRECTED, generation=0
    )
    job_id = svc.jobs.enqueue(
        "research.run", ws_id, {"investigation_id": inv.id, "patient_scoped": True}, investigation_id=inv.id
    )
    runner = ResearchRunner(svc, model_alias="fake-demo", broker=broker)
    pool = WorkerPool(svc.jobs, {"research.run": runner.handle}, size=1, poll_s=0.01)
    async with asyncio.timeout(10):
        await _run_until_idle(pool, svc.jobs, job_id)
    completed = svc.investigations.get(inv.id)
    assert completed is not None
    return svc, completed, job_id


async def test_demo_policy_matching_evidence_completes_with_issued_handles(
    db: Database, tmp_settings
) -> None:
    ws_id, _ = _seed_notes(
        db,
        tmp_settings,
        [
            (
                "lab-ldl-1",
                "2026-01-15",
                "Laboratory Report for Testy McFixture: LDL cholesterol 168 mg/dL on 2026-01-15.",
            )
        ],
    )
    transport = demo_transport()
    objective = ResearchObjective(
        question="What was Testy McFixture's recent LDL cholesterol?",
        motivation="Review documented lipid panel",
        expected_contribution="Cited lipid summary",
        mode="directed",
        context_policy="informed",
    )

    svc, completed, job_id = await _run_investigation(db, tmp_settings, transport, ws_id, objective)

    job = svc.jobs.get(job_id)
    assert job is not None and job.status == JobStatus.SUCCEEDED
    assert completed.status == InvestigationStatus.COMPLETED
    assert completed.outcome is not None
    assert completed.outcome.outcome == "answered"
    issued = {h.handle for h in svc.citations.handles_for_investigation(completed.id) if h.handle}
    assert issued
    assert completed.outcome.evidence_ids
    assert set(completed.outcome.evidence_ids) <= issued


async def test_demo_policy_no_matching_evidence_returns_information_gap(db: Database, tmp_settings) -> None:
    ws_id, _ = _seed_notes(
        db,
        tmp_settings,
        [
            (
                "dental-note-1",
                "2026-01-05",
                "Routine dental hygiene visit: normal gingival exam on 2026-01-05.",
            )
        ],
    )
    transport = demo_transport()
    objective = ResearchObjective(
        question="What was Testy McFixture's serum ferritin level?",
        motivation="Check iron studies",
        expected_contribution="Documented ferritin or information gap",
        mode="directed",
        context_policy="informed",
    )

    _, completed, _ = await _run_investigation(db, tmp_settings, transport, ws_id, objective)

    assert completed.status == InvestigationStatus.COMPLETED
    assert completed.outcome is not None
    assert completed.outcome.outcome == "inconclusive"
    assert completed.outcome.evidence_ids == []
    assert completed.outcome.unresolved_gap_ids
    assert "gap" in completed.outcome.summary.lower() or "insufficient" in completed.outcome.summary.lower()


async def test_demo_policy_conflicting_onset_notes_returns_contested_partial_no_causal(
    db: Database, tmp_settings
) -> None:
    ws_id, _ = _seed_notes(
        db,
        tmp_settings,
        [
            (
                "note-onset-a",
                "2026-01-10",
                "Progress Note A for Testy McFixture: migraine symptom onset occurred on 2026-01-05.",
            ),
            (
                "note-onset-b",
                "2026-01-22",
                "Progress Note B for Testy McFixture: migraine symptom onset occurred on 2026-01-19.",
            ),
        ],
    )
    transport = demo_transport()
    objective = ResearchObjective(
        question="When did Testy McFixture's migraine symptom onset occur?",
        motivation="Clarify timeline across notes",
        expected_contribution="Timeline assessment with any date discrepancies",
        mode="directed",
        context_policy="informed",
    )

    svc, completed, _ = await _run_investigation(db, tmp_settings, transport, ws_id, objective)

    assert completed.status == InvestigationStatus.COMPLETED
    assert completed.outcome is not None
    assert completed.outcome.outcome == "partially_answered"
    assert completed.outcome.unresolved_gap_ids
    issued = {h.handle for h in svc.citations.handles_for_investigation(completed.id) if h.handle}
    assert len(completed.outcome.evidence_ids) == 2
    assert set(completed.outcome.evidence_ids) <= issued

    combined_text = " ".join(
        [
            completed.outcome.summary,
            completed.outcome.termination_reason,
            *completed.outcome.limitations,
            *completed.outcome.reopening_conditions,
        ]
    )
    assert "2026-01-05" in combined_text and "2026-01-19" in combined_text
    assert not _CAUSAL_RE.search(combined_text)


async def test_demo_policy_determinism_identical_runs(tmp_path: Path) -> None:
    from health_research.config import Settings

    outcomes = []
    for idx in range(2):
        run_dir = tmp_path / f"run_{idx}"
        run_dir.mkdir()
        run_db = Database(run_dir / "op.sqlite")
        run_db.migrate()
        try:
            settings = Settings(data_dir=run_dir / "data", model_mode="fake", run_workers=False)
            ws_id, _ = _seed_notes(
                run_db,
                settings,
                [
                    (
                        "note-1",
                        "2026-01-05",
                        "Clinical Note 1 for Testy McFixture: dizziness symptom onset 2026-01-05.",
                    ),
                    (
                        "note-2",
                        "2026-01-15",
                        "Clinical Note 2 for Testy McFixture: dizziness symptom onset 2026-01-12.",
                    ),
                ],
            )
            objective = ResearchObjective(
                question="When did Testy McFixture's dizziness symptom onset occur?",
                motivation="Check reproducibility",
                expected_contribution="Deterministic output",
                mode="directed",
                context_policy="informed",
            )
            transport = demo_transport()
            _, completed, _ = await _run_investigation(run_db, settings, transport, ws_id, objective)
            assert completed.outcome is not None
            outcomes.append(completed.outcome)
        finally:
            run_db.close()

    first, second = outcomes
    assert first.outcome == second.outcome
    assert first.summary == second.summary
    assert first.termination_reason == second.termination_reason
    assert first.unresolved_gap_ids == second.unresolved_gap_ids
    assert first.limitations == second.limitations
    assert first.reopening_conditions == second.reopening_conditions
    assert len(first.evidence_ids) == len(second.evidence_ids) == 2


async def test_demo_policy_bounded_model_calls(db: Database, tmp_settings) -> None:
    ws_id, _ = _seed_notes(
        db,
        tmp_settings,
        [
            (
                f"note-{i}",
                f"2026-01-0{i + 1}",
                f"Clinical Note {i} for Testy McFixture: symptom onset documented on 2026-01-0{i + 1}.",
            )
            for i in range(5)
        ],
    )
    transport = demo_transport()
    objective = ResearchObjective(
        question="What is the chronology of Testy McFixture's symptom onset across notes?",
        motivation="Test bounded turn count",
        expected_contribution="Bounded execution",
        mode="directed",
        context_policy="informed",
    )

    _, completed, _ = await _run_investigation(db, tmp_settings, transport, ws_id, objective)

    assert completed.status == InvestigationStatus.COMPLETED
    assert 1 <= len(transport.calls) <= 12


async def test_demo_policy_retry_feedback_corrects_invalid_handle(db: Database, tmp_settings) -> None:
    ws_id, _ = _seed_notes(
        db,
        tmp_settings,
        [
            (
                "lab-ldl-retry",
                "2026-01-15",
                "Laboratory Report for Testy McFixture: LDL cholesterol 168 mg/dL on 2026-01-15.",
            )
        ],
    )
    policy = DemoPolicy()
    injected_once = False

    def flaky_once(env: ModelRequestEnvelope) -> dict[str, Any]:
        nonlocal injected_once
        reply = policy(env)
        tool_calls = reply.get("tool_calls") or []
        if not injected_once and tool_calls and tool_calls[0]["function"]["name"] == "complete_investigation":
            injected_once = True
            args = json.loads(tool_calls[0]["function"]["arguments"])
            args["evidence_ids"] = [*args.get("evidence_ids", []), "cit_invalid_injected"]
            tool_calls[0]["function"]["arguments"] = json.dumps(args)
        return reply

    transport = FakeTransport(script=flaky_once)
    objective = ResearchObjective(
        question="What was Testy McFixture's LDL cholesterol?",
        motivation="Verify retry recovery",
        expected_contribution="Validated citations after retry",
        mode="directed",
        context_policy="informed",
    )

    svc, completed, _ = await _run_investigation(db, tmp_settings, transport, ws_id, objective)

    assert injected_once is True
    assert completed.status == InvestigationStatus.COMPLETED
    assert completed.outcome is not None
    assert "cit_invalid_injected" not in completed.outcome.evidence_ids
    issued = {h.handle for h in svc.citations.handles_for_investigation(completed.id) if h.handle}
    assert completed.outcome.evidence_ids
    assert set(completed.outcome.evidence_ids) <= issued
    assert any(
        "not read in this investigation" in str(m.get("content", ""))
        for m in transport.calls[-1].messages
        if m.get("role") == "tool"
    )


async def test_demo_policy_run_python_unavailable_still_completes(db: Database, tmp_settings) -> None:
    ws_id, _ = _seed_notes(
        db,
        tmp_settings,
        [
            (
                "note-chron-1",
                "2026-01-03",
                "Clinical Note for Testy McFixture: cough onset documented on 2026-01-03.",
            ),
            (
                "note-chron-2",
                "2026-01-08",
                "Clinical Note for Testy McFixture: prescription ordered on 2026-01-08.",
            ),
        ],
    )
    transport = demo_transport()
    objective = ResearchObjective(
        question="Did Testy McFixture's cough onset occur before the prescription chronology date?",
        motivation="Check graceful fallback when run_python is unavailable",
        expected_contribution="Completed investigation without analysis runner",
        mode="directed",
        context_policy="informed",
    )

    _, completed, _ = await _run_investigation(db, tmp_settings, transport, ws_id, objective, analysis=None)

    assert completed.status == InvestigationStatus.COMPLETED
    assert completed.outcome is not None
    assert completed.outcome.outcome == "answered"
    last_messages = transport.calls[-1].messages
    assert any(
        tc["function"]["name"] == "run_python"
        for msg in last_messages
        if msg.get("role") == "assistant"
        for tc in (msg.get("tool_calls") or [])
    )
    assert any(
        msg.get("role") == "tool" and '"unavailable"' in str(msg.get("content", "")) for msg in last_messages
    )
