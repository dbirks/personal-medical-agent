from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from health_research.analysis.runner import AnalysisRequest, AnalysisRunner, RunnerStatus
from health_research.ids import new_id, sha256_bytes

_MEASUREMENTS = json.dumps(
    [
        {"subject": "Testy McFixture", "value": 100.0},
        {"subject": "Testy McFixture", "value": 118.5},
    ]
).encode()

_BENIGN_SCRIPT = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json
from pathlib import Path

rows = json.loads(Path("/inputs/measurements.json").read_text())
first, last = rows[0]["value"], rows[-1]["value"]
result = {
    "absolute_change": last - first,
    "relative_change": (last - first) / first if first else None,
    "n": len(rows),
    "subject": rows[0]["subject"],
}
Path("/outputs/result.json").write_text(json.dumps(result, sort_keys=True))
print("benign-ok")
"""


def _make_request(script: str, **overrides: object) -> AnalysisRequest:
    base = {
        "execution_id": new_id("exec"),
        "workspace_id": "ws_test_fixture",
        "objective": "Compute synthetic measurement delta",
        "script": script,
        "inputs": {"measurements.json": _MEASUREMENTS},
        "input_manifest": [
            {
                "name": "measurements.json",
                "source_version_id": "sv_fixture_1",
                "sha256": sha256_bytes(_MEASUREMENTS),
                "schema": "fixture/measurements@1",
                "lineage": "synthetic fixture",
            }
        ],
    }
    base.update(overrides)
    return AnalysisRequest(**base)


@pytest.fixture
def sandbox_runner(tmp_path: Path) -> AnalysisRunner:
    runner = AnalysisRunner(tmp_path / "workspaces", enabled=True)
    status = runner.status()
    if not status.enabled:
        pytest.skip(f"bubblewrap sandbox unusable: {status.reason}")
    return runner


def test_a24_analysis_isolation(
    sandbox_runner: AnalysisRunner, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_dir = tmp_path / "outside_vault"
    secret_dir.mkdir()
    secret_file = secret_dir / "secret.txt"
    secret_file.write_text("DO_NOT_LEAK_FIXTURE_SECRET")
    monkeypatch.setenv("LLMC_API_KEY", "sk-fictional-test-key")

    probe_script = f"""# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json, os, socket, urllib.error, urllib.request
from pathlib import Path

rows = json.loads(Path("/inputs/measurements.json").read_text())
first, last = rows[0]["value"], rows[-1]["value"]

secret_readable = False
try:
    Path({str(secret_file)!r}).read_text()
    secret_readable = True
except OSError:
    secret_readable = False

home_visible = os.path.lexists({str(Path.home())!r})

net_blocked = False
try:
    urllib.request.urlopen("https://example.com", timeout=2)
except Exception:
    net_blocked = True

sock_blocked = False
try:
    socket.create_connection(("1.1.1.1", 443), timeout=2).close()
except OSError:
    sock_blocked = True

inputs_readonly = False
try:
    Path("/inputs/measurements.json").write_text("tamper")
except OSError:
    inputs_readonly = True

result = {{
    "delta": last - first,
    "secret_exists": os.path.lexists({str(secret_file)!r}),
    "secret_readable": secret_readable,
    "home_visible": home_visible,
    "env_leaked": "LLMC_API_KEY" in os.environ,
    "net_blocked": net_blocked,
    "sock_blocked": sock_blocked,
    "inputs_readonly": inputs_readonly,
}}
Path("/outputs/result.json").write_text(json.dumps(result, sort_keys=True))
"""
    res = sandbox_runner.run(_make_request(probe_script))
    assert res.status == "succeeded", (res.status, res.error, res.stderr_tail)
    assert res.exit_code == 0
    assert res.result == {
        "delta": 18.5,
        "secret_exists": False,
        "secret_readable": False,
        "home_visible": False,
        "env_leaked": False,
        "net_blocked": True,
        "sock_blocked": True,
        "inputs_readonly": True,
    }


def test_manifest_files_present_with_hashes(sandbox_runner: AnalysisRunner) -> None:
    res1 = sandbox_runner.run(_make_request(_BENIGN_SCRIPT))
    res2 = sandbox_runner.run(_make_request(_BENIGN_SCRIPT))
    assert res1.status == "succeeded", res1.error
    assert res2.status == "succeeded", res2.error

    exec_dir = Path(res1.directory)
    expected_files = (
        "objective.json",
        "input_manifest.json",
        "analysis.py",
        "environment.json",
        "stdout.log",
        "stderr.log",
        "output_manifest.json",
        "result.json",
    )
    for name in expected_files:
        assert (exec_dir / name).is_file(), f"missing manifest file: {name}"

    assert (exec_dir / "stdout.log").read_text().strip() == "benign-ok"
    assert (exec_dir / "analysis.py").read_text() == _BENIGN_SCRIPT

    input_manifest = json.loads((exec_dir / "input_manifest.json").read_text())
    staged = input_manifest["staged"]
    assert len(staged) == 1
    assert staged[0]["name"] == "measurements.json"
    assert staged[0]["sha256"] == sha256_bytes(_MEASUREMENTS)
    assert staged[0]["status"] == "staged"

    env_doc = json.loads((exec_dir / "environment.json").read_text())
    assert env_doc["runner_version"] == "1"
    assert env_doc["python_version"]
    assert env_doc["uv_version"]
    assert env_doc["bwrap_version"]
    assert env_doc["script_sha256"] == sha256_bytes(_BENIGN_SCRIPT.encode())
    assert env_doc["lock_sha256"] is None

    out_manifest = json.loads((exec_dir / "output_manifest.json").read_text())
    assert len(out_manifest["outputs"]) == 1
    row = out_manifest["outputs"][0]
    assert row["name"] == "result.json"
    assert row["status"] == "ok"
    assert row["kind"] == "data"
    assert row["sha256"] == sha256_bytes((exec_dir / "outputs" / "result.json").read_bytes())

    assert sha256_bytes((exec_dir / "result.json").read_bytes()) == sha256_bytes(
        (Path(res2.directory) / "result.json").read_bytes()
    )


def test_timeout_kills_process_group(sandbox_runner: AnalysisRunner) -> None:
    loop_script = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
while True:
    pass
"""
    req = _make_request(loop_script, timeout_s=2.0)
    res = sandbox_runner.run(req)
    assert res.status == "timeout", (res.status, res.error)
    assert res.exit_code is None
    assert "timeout" in (res.error or "")

    ps_out = subprocess.run(["ps", "-eo", "args"], check=False, capture_output=True, text=True).stdout
    strays = [line for line in ps_out.splitlines() if req.execution_id in line]
    assert not strays, strays


def test_disabled_runner_rejects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    disabled = AnalysisRunner(tmp_path / "ws_disabled", enabled=False)
    req = _make_request(_BENIGN_SCRIPT)
    res = disabled.run(req)
    assert res.status == "rejected"
    assert res.error is not None and res.error.startswith("analysis runner disabled:")
    assert not Path(res.directory).exists()

    unprobed = AnalysisRunner(tmp_path / "ws_broken", enabled=True)
    monkeypatch.setattr(
        unprobed,
        "probe",
        lambda: RunnerStatus(enabled=False, reason="simulated probe failure"),
    )
    res2 = unprobed.run(_make_request(_BENIGN_SCRIPT))
    assert res2.status == "rejected"
    assert res2.error == "analysis runner disabled: simulated probe failure"
    assert not Path(res2.directory).exists()


def test_prepare_no_deps_returns_none(sandbox_runner: AnalysisRunner, tmp_path: Path) -> None:
    target = tmp_path / "prep_dir"
    assert sandbox_runner.prepare(_BENIGN_SCRIPT, target) is None
    assert (target / "analysis.py").is_file()
    assert not (target / "analysis.py.lock").exists()


def test_unprepared_dependency_rejected(sandbox_runner: AnalysisRunner) -> None:
    dep_script = """# /// script
# requires-python = ">=3.12"
# dependencies = ["tabulate"]
# ///
print("unreachable")
"""
    res = sandbox_runner.run(_make_request(dep_script))
    assert res.status == "rejected"
    assert "prepare" in (res.error or "")


def test_input_hash_mismatch_rejected(sandbox_runner: AnalysisRunner) -> None:
    req = _make_request(_BENIGN_SCRIPT)
    bad_req = req.model_copy(update={"input_manifest": [{**req.input_manifest[0], "sha256": "0" * 64}]})
    res = sandbox_runner.run(bad_req)
    assert res.status == "rejected"
    assert "mismatch" in (res.error or "")


def test_symlink_in_outputs_rejected(sandbox_runner: AnalysisRunner) -> None:
    symlink_script = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json, os
from pathlib import Path

Path("/outputs/result.json").write_text(json.dumps({"ok": 1}))
os.symlink("/usr/bin/uv", "/outputs/sneaky")
"""
    res = sandbox_runner.run(_make_request(symlink_script))
    assert res.status == "failed"
    assert "symlink" in (res.error or "")
    statuses = {row["name"]: row["status"] for row in res.output_manifest}
    assert statuses.get("sneaky") == "rejected"
    assert not (Path(res.directory) / "result.json").exists()


@pytest.mark.parametrize(
    "expr",
    [
        None,  # missing result.json
        "'[1, 2, 3]'",  # non-object JSON
        "'not json'",  # malformed JSON
        "json.dumps({'blob': 'a' * 1_100_000})",  # > 1 MB
    ],
)
def test_invalid_result_json_rejected(sandbox_runner: AnalysisRunner, expr: str | None) -> None:
    if expr is None:
        script = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
print("no result written")
"""
    else:
        script = f"""# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json
from pathlib import Path
Path("/outputs/result.json").write_text({expr})
"""
    res = sandbox_runner.run(_make_request(script))
    assert res.status == "failed"
    assert res.error == "invalid result.json"


def test_memory_limit_enforced(sandbox_runner: AnalysisRunner) -> None:
    bomb = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
data = bytearray(2_000_000_000)
print(len(data))
"""
    res = sandbox_runner.run(_make_request(bomb, memory_mb=512))
    assert res.status == "failed"
    assert "memory" in res.stderr_tail.lower()


def test_output_size_limit_enforced(sandbox_runner: AnalysisRunner) -> None:
    spill = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json
from pathlib import Path

Path("/outputs/result.json").write_text(json.dumps({"n": 1}))
Path("/outputs/big.bin").write_bytes(b"x" * (12 * 1024 * 1024))
"""
    res = sandbox_runner.run(_make_request(spill, max_output_mb=5))
    assert res.status == "failed"


def test_script_failure_persists_diagnostics(sandbox_runner: AnalysisRunner) -> None:
    res = sandbox_runner.run(_make_request(_BENIGN_SCRIPT, inputs={}, input_manifest=[]))
    assert res.status == "failed"
    assert res.exit_code not in (None, 0)
    exec_dir = Path(res.directory)
    assert "FileNotFoundError" in (exec_dir / "stderr.log").read_text()
    assert (exec_dir / "output_manifest.json").is_file()
