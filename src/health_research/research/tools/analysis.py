from __future__ import annotations

import json
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset

from health_research.analysis.service import Classification
from health_research.research.deps import ResearchDeps


def register_analysis_tools(toolset: FunctionToolset[ResearchDeps]) -> None:
    @toolset.tool
    async def run_python(
        ctx: RunContext[ResearchDeps],
        objective: str,
        script: str,
        input_version_ids: list[str] = [],  # noqa: B006 - tool schema uses an empty-list default
        classification: Classification = "exploratory",
    ) -> dict[str, Any]:
        """Run an isolated research analysis against selected source versions."""
        if ctx.deps.analysis is None:
            return {"status": "unavailable", "error": "analysis runner not configured"}
        if len(script.encode()) > 64 * 1024:
            return {"status": "rejected", "error": "script exceeds 64 KB"}
        if len(input_version_ids) > 20:
            return {"status": "rejected", "error": "at most 20 inputs are allowed"}
        outcome = await ctx.deps.analysis.run(
            workspace_id=ctx.deps.workspace_id,
            investigation_id=ctx.deps.investigation_id,
            run_id=ctx.deps.run_id,
            objective=objective,
            script=script,
            input_version_ids=input_version_ids,
            classification=classification,
        )
        result = outcome.result
        if result is not None:
            encoded = json.dumps(result, ensure_ascii=True)
            if len(encoded.encode()) > 4096:
                result = {"truncated": True, "preview": encoded[:4000]}
        return {
            "execution_id": outcome.execution_id,
            "status": outcome.status,
            "result": result,
            "output_version_id": outcome.output_version_id,
            "error": outcome.error,
            "stderr_tail": outcome.stderr_tail,
        }
