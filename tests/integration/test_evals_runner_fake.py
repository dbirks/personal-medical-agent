from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def test_fake_runner_writes_reports(tmp_path: Path) -> None:
    output = tmp_path / "report.json"
    env = {key: value for key, value in os.environ.items() if not key.startswith("MODEL_")}
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "health_research.evals",
            "run",
            "--allow-fake",
            "--scenario",
            "onset-before-rx",
            "--out",
            str(output),
            "--timeout-s",
            "10",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=19,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(output.read_text())
    assert set(report) == {"generated_at", "model", "scenarios", "overall_score", "passed_scenarios"}
    assert set(report["model"]) == {"mode", "name", "reasoning_effort"}
    row = report["scenarios"][0]
    assert row["id"] == "onset-before-rx"
    assert set(row) == {
        "id",
        "status",
        "score",
        "checks",
        "duration_s",
        "model_calls",
        "summary",
        "termination_reason",
        "error",
    }
    assert all(set(check) == {"name", "passed", "detail"} for check in row["checks"])
    assert "| onset-before-rx |" in output.with_suffix(".md").read_text()


def test_live_configuration_required(tmp_path: Path) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("MODEL_")}
    result = subprocess.run(
        [sys.executable, "-m", "health_research.evals", "run", "--out", str(tmp_path / "report.json")],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 2
    assert "MODEL_MODE=live" in result.stderr
