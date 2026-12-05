from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from health_research.analysis.service import AnalysisOutcome
from health_research.research.tools import build_toolset


class FakeAnalysis:
    async def run(self, **kwargs):
        return AnalysisOutcome(execution_id="exe_test", status="succeeded", result={"data": "x" * 10000})


async def call(analysis, script="pass", inputs=None):
    ctx = SimpleNamespace(
        deps=SimpleNamespace(analysis=analysis, workspace_id="w", investigation_id="i", run_id="r")
    )
    function = build_toolset("informed").tools["run_python"].function
    async with asyncio.timeout(10):
        return await function(ctx, "test", script, inputs or [])


async def test_unavailable():
    assert await call(None) == {"status": "unavailable", "error": "analysis runner not configured"}


async def test_oversize_script():
    assert (await call(FakeAnalysis(), "x" * 65537))["status"] == "rejected"


async def test_too_many_inputs():
    assert (await call(FakeAnalysis(), inputs=["x"] * 21))["status"] == "rejected"


async def test_result_truncated():
    result = await call(FakeAnalysis())
    assert result["result"]["truncated"] is True
    assert len(json.dumps(result["result"])) < 4100


@pytest.mark.parametrize("policy", ["informed", "fresh_evidence", "targeted_challenge"])
def test_tool_registered(policy):
    assert "run_python" in build_toolset(policy).tools
