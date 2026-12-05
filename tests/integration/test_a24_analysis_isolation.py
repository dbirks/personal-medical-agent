from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from health_research.analysis.runner import AnalysisRunner
from health_research.analysis.service import AnalysisService
from health_research.evidence.catalog import Catalog
from health_research.evidence.vault import Vault
from health_research.operational.executions import ExecutionLog

pytestmark = pytest.mark.skipif(not Path("/usr/bin/bwrap").exists(), reason="bubblewrap missing")


@pytest.fixture
def setup_analysis(db, tmp_path):
    with db.tx() as conn:
        conn.executemany(
            "INSERT INTO workspaces (id, name, kind) VALUES (?, ?, 'synthetic')",
            [("w1", "Testy"), ("w2", "Fixture")],
        )
    vault, catalog = Vault(tmp_path / "vault", db), Catalog(db)
    source = catalog.upsert_source("w1", "manual_import", "test", "csv")
    digest = vault.put(b"value\n1\n3\n", "text/csv")
    version, _ = catalog.add_version(
        workspace_id="w1",
        source_id=source,
        kind="manual_import",
        raw_blob_sha256=digest,
        media_type="text/csv",
    )
    runner = AnalysisRunner(tmp_path / "workspaces", enabled=True)
    status = runner.status()
    if not status.enabled:
        # CI sets REQUIRE_SANDBOX=1 so an unusable sandbox fails loudly instead of skipping.
        if os.environ.get("REQUIRE_SANDBOX") == "1":
            pytest.fail(f"sandbox required but unusable: {status.reason}")
        pytest.skip(f"bubblewrap sandbox unusable: {status.reason}")
    service = AnalysisService(runner, db, vault, catalog, ExecutionLog(db))
    return service, version


async def run(service, script, ids=None, workspace="w1"):
    async with asyncio.timeout(10):
        return await service.run(
            workspace_id=workspace,
            investigation_id=None,
            run_id="run_test",
            objective="Fictional analysis",
            script=script,
            input_version_ids=ids or [],
            classification="descriptive",
        )


async def test_benign_calculation(setup_analysis):
    service, version = setup_analysis
    result = await run(
        service,
        """import csv, json
from pathlib import Path
rows = list(csv.DictReader(Path('/inputs/input_0.csv').open()))
Path('/outputs/result.json').write_text(json.dumps({'mean': sum(int(r['value']) for r in rows)/len(rows)}))
""",
        [version],
    )
    assert result.status == "succeeded", result.error
    assert result.result == {"mean": 2}
    output = service.catalog.get_version(result.output_version_id, "w1")
    assert output.kind == "analysis_result" and output.parent_source_version_ids == [version]
    assert service.vault.get(output.raw_blob_sha256)


async def test_host_file_denied(setup_analysis):
    service, _ = setup_analysis
    result = await run(service, "open('/etc/shadow').read()")
    assert result.status == "failed" and result.output_version_id is None
    assert service.executions.get(result.execution_id).error


async def test_network_denied(setup_analysis):
    service, _ = setup_analysis
    result = await run(service, "import socket\nsocket.create_connection(('1.1.1.1', 80), timeout=2)")
    assert result.status == "failed" and result.output_version_id is None


async def test_secrets_not_visible(setup_analysis, monkeypatch):
    service, _ = setup_analysis
    monkeypatch.setenv("MODEL_API_KEY", "fictional-secret")
    result = await run(
        service,
        """import json, os
from pathlib import Path
Path('/outputs/result.json').write_text(json.dumps({'visible': 'MODEL_API_KEY' in os.environ}))
""",
    )
    assert result.status == "succeeded" and result.result == {"visible": False}


async def test_timeout_persisted(setup_analysis, monkeypatch):
    service, _ = setup_analysis
    original = service.runner.run

    def short_timeout(request):
        return original(request.model_copy(update={"timeout_s": 2}))

    monkeypatch.setattr(service.runner, "run", short_timeout)
    result = await run(service, "import time\ntime.sleep(5)")
    assert result.status == "timeout" and result.output_version_id is None
    assert service.executions.get(result.execution_id).metadata["analysis_status"] == "timeout"


async def test_disabled_rejected(setup_analysis, monkeypatch):
    service, _ = setup_analysis
    service.runner = AnalysisRunner(service.runner.workspaces_dir, enabled=False)
    monkeypatch.setattr(service.runner, "run", lambda _: pytest.fail("must not run"))
    result = await run(service, "raise RuntimeError()")
    assert result.status == "rejected" and result.error == "disabled by configuration"
    assert service.executions.get(result.execution_id).error


async def test_other_workspace_rejected(setup_analysis):
    service, version = setup_analysis
    result = await run(service, "pass", [version], workspace="w2")
    assert result.status == "rejected" and result.output_version_id is None
    assert service.executions.get(result.execution_id).error
