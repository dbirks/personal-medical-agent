from __future__ import annotations

import asyncio
import json
import tempfile
import time
from pathlib import Path
from typing import Any

from health_research.api.routes_investigations import _care_notice, _enqueue_research_job
from health_research.config import Settings
from health_research.demo import CHRONOLOGY_DIR, FIXTURES_DIR, _setup_workspace, _start_pool
from health_research.domain.research import PriorityClass, ResearchObjective
from health_research.evals.scenarios import load_scenarios
from health_research.evals.scoring import score_scenario
from health_research.ids import utcnow_iso
from health_research.operational.investigations import InvestigationRepo
from health_research.operational.jobs import JobQueue
from health_research.operational.workspaces import WorkspaceRepo
from health_research.services import build_services


def _last_error(db, investigation_id: str) -> str | None:
    """Most recent failed execution error for a scenario's investigation (diagnostics only)."""
    row = db.query_one(
        "SELECT name, error FROM executions WHERE investigation_id = ? AND status = 'failed' "
        "ORDER BY started_at DESC LIMIT 1",
        (investigation_id,),
    )
    return f"{row['name']}: {(row['error'] or '')[:500]}" if row else None


def markdown(report: dict[str, Any]) -> str:
    lines = [
        "| Scenario | Status | Score | Model calls | Duration (s) |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for row in report["scenarios"]:
        lines.append(
            f"| {row['id']} | {row['status']} | {row['score']:.1%} | {row['model_calls']} | {row['duration_s']:.2f} |"
        )
    return "\n".join(lines) + "\n"


async def run(settings: Settings, ids: list[str], out: Path, timeout_s: float) -> dict[str, Any]:
    scenarios = load_scenarios(ids)
    if timeout_s <= 0:
        raise ValueError("timeout must be positive")
    with tempfile.TemporaryDirectory(prefix="health-eval-") as directory:
        settings = settings.model_copy(
            update={"data_dir": Path(directory), "external_literature_enabled": False}
        )
        services = build_services(settings)
        pool = None
        try:
            ws, _ = _setup_workspace(services, reset=True)
            importer = services.extras["importer"]
            importer.import_path(ws.id, FIXTURES_DIR / "fhir" / "base", namespace="demo-base")
            importer.import_path(ws.id, CHRONOLOGY_DIR, namespace="demo-chronology")
            importer.import_path(ws.id, CHRONOLOGY_DIR / "corrected", namespace="demo-chronology")
            jobs, repo = JobQueue(services.db), InvestigationRepo(services.db)
            rows = []
            for scenario in scenarios:
                pool = _start_pool(services, settings.model_name)
                await pool.start()
                generation = WorkspaceRepo(services.db).generation(ws.id)
                objective = ResearchObjective(
                    question=scenario["question"],
                    motivation="",
                    expected_contribution="",
                    mode=scenario["mode"],
                    context_policy="informed",
                )
                inv = repo.create(
                    ws.id,
                    objective,
                    origin="user",
                    priority=PriorityClass.USER_DIRECTED,
                    generation=generation,
                )
                _enqueue_research_job(jobs, inv)
                started = time.monotonic()
                deadline = started + timeout_s
                while time.monotonic() < deadline:
                    inv = repo.get(inv.id)
                    if inv is None:
                        raise RuntimeError("Investigation disappeared")
                    if inv.status.value in {"completed", "failed", "cancelled"}:
                        break
                    await asyncio.sleep(min(0.05, max(0, deadline - time.monotonic())))
                duration = time.monotonic() - started
                status = inv.status.value
                if status not in {"completed", "failed", "cancelled"}:
                    status = "timeout"
                    repo.cancel_tree(inv.id, reason="Evaluation timeout")
                await pool.stop(grace_s=2.0)
                pool = None
                outcome = inv.outcome.model_dump(mode="json") if inv.outcome else None
                result = {
                    "status": status,
                    "outcome": outcome,
                    "care_notice": _care_notice(scenario["question"]),
                }
                score, checks = score_scenario(scenario["expect"], result)
                count = services.db.query_one(
                    "SELECT COUNT(*) AS n FROM inference_requests WHERE job_id IN (SELECT id FROM jobs WHERE investigation_id = ?)",
                    (inv.id,),
                )
                rows.append(
                    {
                        "id": scenario["id"],
                        "status": status,
                        "score": score,
                        "checks": checks,
                        "duration_s": round(duration, 3),
                        "model_calls": count["n"],
                        "summary": (outcome or {}).get("summary", ""),
                        "termination_reason": getattr(inv, "termination_reason", None),
                        "error": _last_error(services.db, inv.id) if status != "completed" else None,
                    }
                )
            report = {
                "generated_at": utcnow_iso(),
                "model": {
                    "mode": settings.model_mode,
                    "name": settings.model_name,
                    "reasoning_effort": settings.model_reasoning_effort,
                },
                "scenarios": rows,
                "overall_score": sum(r["score"] for r in rows) / len(rows),
                "passed_scenarios": sum(r["score"] == 1 for r in rows),
            }
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, indent=2) + "\n")
            out.with_suffix(".md").write_text(markdown(report))
            return report
        finally:
            if pool is not None:
                await pool.stop(grace_s=2.0)
            services.close()
