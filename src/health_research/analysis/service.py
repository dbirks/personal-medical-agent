from __future__ import annotations

import asyncio
import mimetypes
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from health_research.analysis.runner import AnalysisRequest, AnalysisRunner
from health_research.domain.common import Strict
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.ids import sha256_bytes
from health_research.operational.db import Database
from health_research.operational.executions import ExecutionLog

Classification = Literal["descriptive", "exploratory", "verification", "sensitivity", "confirmatory"]


class AnalysisOutcome(Strict):
    execution_id: str
    status: Literal["succeeded", "failed", "timeout", "rejected"]
    result: dict[str, Any] | None = None
    output_version_id: str | None = None
    error: str | None = None
    stderr_tail: str = ""
    artifacts: list[dict[str, str]] = Field(default_factory=list)


class AnalysisService:
    def __init__(
        self, runner: AnalysisRunner, db: Database, vault: Vault, catalog: Catalog, executions: ExecutionLog
    ) -> None:
        self.runner, self.db, self.vault, self.catalog, self.executions = (
            runner,
            db,
            vault,
            catalog,
            executions,
        )

    async def run(
        self,
        *,
        workspace_id: str,
        investigation_id: str,
        run_id: str,
        objective: str,
        script: str,
        input_version_ids: list[str],
        classification: Classification,
    ) -> AnalysisOutcome:
        manifest: list[dict[str, str]] = []
        inputs: dict[str, bytes] = {}
        execution_id = self.executions.start(
            "analysis",
            "run_python",
            workspace_id=workspace_id,
            investigation_id=investigation_id,
            run_id=run_id,
            input_refs={
                "script_sha256": sha256_bytes(script.encode()),
                "input_version_ids": input_version_ids,
                "classification": classification,
            },
        )
        try:
            state = await asyncio.to_thread(self.runner.status)
            if not state.enabled:
                outcome = AnalysisOutcome(execution_id=execution_id, status="rejected", error=state.reason)
            else:
                for index, version_id in enumerate(input_version_ids):
                    version = self.catalog.get_version(version_id, workspace_id)
                    extension = mimetypes.guess_extension(version.media_type) or ".bin"
                    filename = f"input_{index}{extension}"
                    inputs[filename] = self.vault.get(version.raw_blob_sha256)
                    manifest.append(
                        {
                            "name": filename,
                            "filename": filename,
                            "source_version_id": version_id,
                            "sha256": version.raw_blob_sha256,
                            "media_type": version.media_type,
                        }
                    )
                request = AnalysisRequest(
                    execution_id=execution_id,
                    workspace_id=workspace_id,
                    objective=objective,
                    script=script,
                    inputs=inputs,
                    input_manifest=manifest,
                )
                result = await asyncio.to_thread(self.runner.run, request)
                outcome = AnalysisOutcome(
                    execution_id=execution_id,
                    status=result.status,
                    result=result.result,
                    error=result.error,
                    stderr_tail=result.stderr_tail,
                )
                if result.status == "succeeded":
                    for row in result.output_manifest:
                        name = row["name"]
                        data = (Path(result.directory) / "outputs" / name).read_bytes()
                        media_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
                        digest = self.vault.put(data, media_type)
                        outcome.artifacts.append(
                            {"filename": name, "sha256": digest, "media_type": media_type}
                        )
                    result_artifact = next(a for a in outcome.artifacts if a["filename"] == "result.json")
                    source_id = self.catalog.upsert_source(
                        workspace_id, "analysis_result", "analysis", execution_id
                    )
                    outcome.output_version_id, _ = self.catalog.add_version(
                        workspace_id=workspace_id,
                        source_id=source_id,
                        kind="analysis_result",
                        raw_blob_sha256=result_artifact["sha256"],
                        media_type="application/json",
                        parent_source_version_ids=input_version_ids,
                        acquisition_execution_id=execution_id,
                    )
        except KeyError as exc:
            outcome = AnalysisOutcome(execution_id=execution_id, status="rejected", error=str(exc))
        except Exception as exc:  # noqa: BLE001 - persist unexpected execution failures
            outcome = AnalysisOutcome(execution_id=execution_id, status="failed", error=str(exc))
        self.executions.finish(
            execution_id,
            "succeeded" if outcome.status == "succeeded" else "failed",
            output_refs=outcome.model_dump(mode="json"),
            error=outcome.error,
            metadata={"analysis_status": outcome.status, "input_manifest": manifest},
        )
        return outcome
