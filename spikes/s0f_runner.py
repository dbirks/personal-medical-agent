"""Spike S0-F: isolated PEP 723 analysis runner (spec §14, boundary row 'Generated code').

Run: uv run python spikes/s0f_runner.py
Prints one 'PASS <name>' / 'FAIL <name>: <reason>' / 'SKIP <name> (<reason>)' line per check.
Requires /usr/bin/bwrap with unprivileged user namespaces and (for one check) network access in
prepare(). Writes to a temp directory only; no patient data, no secrets, no cloud model calls.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from health_research.analysis.runner import AnalysisRequest, AnalysisRunner, AnalysisRunnerError
from health_research.ids import new_id, sha256_bytes

BENIGN = """# /// script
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
print("done")
"""

DEPENDENCY = """# /// script
# requires-python = ">=3.12"
# dependencies = ["tabulate"]
# ///
import json
from pathlib import Path
from tabulate import tabulate
rows = json.loads(Path("/inputs/measurements.json").read_text())
table = tabulate([[r["subject"], r["value"]] for r in rows], headers=["subject", "value"])
Path("/outputs/table.txt").write_text(table)
Path("/outputs/result.json").write_text(json.dumps({"n": len(rows), "engine": "tabulate"}, sort_keys=True))
"""

MEASUREMENTS = json.dumps(
    [{"subject": "Testy McFixture", "value": 100.0}, {"subject": "Testy McFixture", "value": 118.5}]
).encode()

SENTINEL = "S0F_SPIKE_SENTINEL_KEY"


def request(script: str, runner: AnalysisRunner, **kw: object) -> AnalysisRequest:
    return AnalysisRequest(
        execution_id=new_id("exec"),
        workspace_id="ws_spike",
        objective="fictional spike objective",
        script=script,
        inputs={"measurements.json": MEASUREMENTS},
        input_manifest=[
            {
                "name": "measurements.json",
                "source_version_id": "sv_fictional_1",
                "sha256": sha256_bytes(MEASUREMENTS),
                "schema": "fixture/measurements@1",
                "lineage": "synthetic fixture",
            }
        ],
        **kw,
    )


def result_sha(dir: Path) -> str:
    return sha256_bytes((dir / "result.json").read_bytes())


def check_probe(runner: AnalysisRunner, dir: Path) -> str:
    status = runner.status()
    if not status.enabled:
        raise AssertionError(f"runner disabled: {status.reason}")
    return f"bwrap={status.bwrap_version} uv={status.uv_version}"


def check_benign(runner: AnalysisRunner, dir: Path) -> str:
    req = request(BENIGN, runner)
    res = runner.run(req)
    assert res.status == "succeeded", res
    assert res.result == {
        "absolute_change": 18.5,
        "relative_change": 0.185,
        "n": 2,
        "subject": "Testy McFixture",
    }, res.result
    assert (Path(res.directory) / "stdout.log").read_text().strip() == "done"
    return f"exit={res.exit_code} outputs={[row['name'] for row in res.output_manifest]}"


def check_reproducible(runner: AnalysisRunner, dir: Path) -> str:
    first = runner.run(request(BENIGN, runner))
    second = runner.run(request(BENIGN, runner))
    assert first.status == second.status == "succeeded", (first.error, second.error)
    sha1, sha2 = result_sha(Path(first.directory)), result_sha(Path(second.directory))
    assert sha1 == sha2, (sha1, sha2)
    env1 = json.loads((Path(first.directory) / "environment.json").read_text())
    env2 = json.loads((Path(second.directory) / "environment.json").read_text())
    assert env1["lock_sha256"] == env2["lock_sha256"] is None
    return f"result.json sha {sha1[:12]}… identical across reruns"


def check_dependency(runner: AnalysisRunner, dir: Path) -> str:
    req = request(DEPENDENCY, runner)
    target = runner.analysis_dir(req)
    lock = runner.prepare(req.script, target)
    assert lock and "tabulate" in lock, "prepare() returned no lock"
    res = runner.run(req)
    assert res.status == "succeeded", (res.status, res.error, res.stderr_tail[-500:])
    assert res.result == {"engine": "tabulate", "n": 2}, res.result
    table = (Path(res.directory) / "outputs" / "table.txt").read_text()
    assert "Testy McFixture" in table, table
    env = json.loads((Path(res.directory) / "environment.json").read_text())
    assert env["lock_sha256"] == sha256_bytes(lock.encode()), env
    return f"locked {lock.splitlines()[0]!r}, offline run produced table.txt"


def check_unprepared_dependency_rejected(runner: AnalysisRunner, dir: Path) -> str:
    req = request(DEPENDENCY, runner)
    res = runner.run(req)
    assert res.status == "rejected" and "prepare" in (res.error or ""), res
    return f"error={res.error!r}"


def _net_script(url: str) -> str:
    return f"""# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json
from pathlib import Path
import socket, urllib.error, urllib.request
out = {{}}
try:
    urllib.request.urlopen({url!r}, timeout=5)
    out["https"] = "ALLOWED"
except urllib.error.URLError as exc:
    out["https"] = f"blocked:{{type(exc.reason).__name__}}"
except Exception as exc:  # noqa: BLE001
    out["https"] = f"blocked:{{type(exc).__name__}}"
try:
    socket.create_connection(("1.1.1.1", 443), timeout=5).close()
    out["raw_socket"] = "ALLOWED"
except OSError as exc:
    out["raw_socket"] = f"blocked:{{type(exc).__name__}}"
Path("/outputs/result.json").write_text(json.dumps(out, sort_keys=True))
"""


def check_network_blocked(runner: AnalysisRunner, dir: Path) -> str:
    req = request(_net_script("https://example.com"), runner)
    res = runner.run(req.model_copy(update={"objective": "network probe"}))
    assert res.status == "succeeded", (res.status, res.error, res.stderr_tail[-400:])
    assert res.result is not None and all(str(v).startswith("blocked") for v in res.result.values()), (
        res.result
    )
    return json.dumps(res.result)


def _visibility_script() -> str:
    home = str(Path.home())
    repo = str(Path.cwd())
    return f"""# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json, os, subprocess, sys
from pathlib import Path
out = {{"home": {home!r}, "repo": {repo!r}}}
out["home_visible"] = os.path.lexists({home!r})
out["repo_visible"] = os.path.lexists({repo!r})
out["etc_passwd"] = os.path.lexists("/etc/passwd")
out["run_dir"] = os.path.lexists("/run")
out["root_entries"] = sorted(os.listdir("/"))
out["find_home"] = subprocess.run(["find", "/", "-maxdepth", "1", "-name", "home"], capture_output=True).stdout.decode()
out["mounts"] = [line.split()[2] for line in Path("/proc/self/mountinfo").read_text().splitlines() if "/" in line]
out["env"] = sorted(os.environ)
out["sentinel"] = {SENTINEL!r} in os.environ
out["uname"] = sys.platform
Path("/outputs/result.json").write_text(json.dumps(out, sort_keys=True))
"""


def check_hidden(runner: AnalysisRunner, dir: Path) -> str:
    os.environ[SENTINEL] = "sentinel-secret-value"
    try:
        res = runner.run(request(_visibility_script(), runner))
    finally:
        del os.environ[SENTINEL]
    assert res.status == "succeeded", (res.status, res.error, res.stderr_tail[-400:])
    payload = res.result or {}
    assert payload["home_visible"] is False and payload["repo_visible"] is False, payload
    assert payload["etc_passwd"] is False and payload["run_dir"] is False, payload
    assert payload["sentinel"] is False, payload
    assert "/home" not in payload["mounts"], payload["mounts"]
    return f"root={payload['root_entries']} env={payload['env']}"


def _io_script() -> str:
    return """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json
from pathlib import Path
out = {}
out["inputs_read"] = Path("/inputs/measurements.json").read_text()[:24]
out["entries"] = sorted(p.name for p in Path("/inputs").iterdir())
try:
    Path("/inputs/measurements.json").write_text("tampered")
    out["inputs_write"] = "ALLOWED"
except OSError as exc:
    out["inputs_write"] = f"blocked:{type(exc).__name__}"
try:
    Path("/tmp/scratch").write_text("x")
    out["tmp_writable"] = True
except OSError:
    out["tmp_writable"] = False
try:
    Path("/work/analysis.py").write_text("x")
    out["work_write"] = "ALLOWED"
except OSError as exc:
    out["work_write"] = f"blocked:{type(exc).__name__}"
Path("/outputs/result.json").write_text(json.dumps(out, sort_keys=True))
"""


def check_inputs_readonly(runner: AnalysisRunner, dir: Path) -> str:
    res = runner.run(request(_io_script(), runner))
    assert res.status == "succeeded", (res.status, res.error, res.stderr_tail[-400:])
    payload = res.result or {}
    assert payload["inputs_write"].startswith("blocked"), payload
    assert payload["work_write"].startswith("blocked"), payload
    assert payload["tmp_writable"] is True, payload
    assert payload["inputs_read"].startswith('[{"subject": "Testy McF'), payload
    return json.dumps(payload)


def check_input_hash_mismatch(runner: AnalysisRunner, dir: Path) -> str:
    req = request(BENIGN, runner)
    bad = req.model_copy(update={"input_manifest": [{**req.input_manifest[0], "sha256": "0" * 64}]})
    res = runner.run(bad)
    assert res.status == "rejected" and "mismatch" in (res.error or ""), res
    return f"error={res.error[:60]!r}…"


LOOP = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
while True:
    pass
"""

MEMORY_BOMB = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
data = bytearray(2_000_000_000)
print(len(data))
"""

SYMLINK = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json, os
from pathlib import Path
Path("/outputs/result.json").write_text(json.dumps({"n": 1}))
os.symlink("/usr/bin/uv", "/outputs/sneaky")
"""

SPILL = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json
from pathlib import Path
Path("/outputs/result.json").write_text(json.dumps({"n": 1}))
Path("/outputs/big.bin").write_bytes(b"x" * (12 * 1024 * 1024))
"""

NO_RESULT = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
print("the model forgot to write result.json")
"""

BAD_RESULT = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
from pathlib import Path
Path("/outputs/result.json").write_text('[1, 2, 3]')
"""


def check_timeout(runner: AnalysisRunner, dir: Path) -> str:
    req = request(LOOP, runner, timeout_s=8)
    res = runner.run(req)
    assert res.status == "timeout", (res.status, res.error)
    marker = req.execution_id
    strays = [
        line
        for line in subprocess.run(
            ["ps", "-eo", "args"], check=False, capture_output=True, text=True
        ).stdout.splitlines()
        if marker in line
    ]
    assert not strays, strays
    return f"error={res.error!r}; no sandbox process left for {marker}"


def check_memory_bomb(runner: AnalysisRunner, dir: Path) -> str:
    res = runner.run(request(MEMORY_BOMB, runner, memory_mb=512))
    assert res.status == "failed", (res.status, res.error)
    assert "MemoryError" in res.stderr_tail or "memory" in res.stderr_tail.lower(), res.stderr_tail[-400:]
    return f"exit={res.exit_code} error={res.error}"


def check_symlink_rejected(runner: AnalysisRunner, dir: Path) -> str:
    res = runner.run(request(SYMLINK, runner))
    assert res.status == "failed" and "symlink" in (res.error or ""), (res.status, res.error)
    rows = {row["name"]: row["status"] for row in res.output_manifest}
    assert rows.get("sneaky") == "rejected", rows
    assert not (Path(res.directory) / "result.json").exists(), (
        "symlinked run must not be recorded as succeeded"
    )
    return f"error={res.error!r}, manifest={rows}"


def check_output_size(runner: AnalysisRunner, dir: Path) -> str:
    res = runner.run(request(SPILL, runner, max_output_mb=5))
    assert res.status == "failed", (res.status, res.error, res.stdout_tail[-200:])
    return f"exit={res.exit_code} error={res.error}"


def check_missing_result(runner: AnalysisRunner, dir: Path) -> str:
    res = runner.run(request(NO_RESULT, runner))
    assert res.status == "failed" and res.error == "invalid result.json", (res.status, res.error)
    res2 = runner.run(request(BAD_RESULT, runner))
    assert res2.status == "failed" and res2.error == "invalid result.json", (res2.status, res2.error)
    return "missing and non-object result.json both rejected"


def check_disabled(runner: AnalysisRunner, dir: Path) -> str:
    disabled = AnalysisRunner(dir, enabled=False)
    res = disabled.run(request(BENIGN, disabled))
    assert res.status == "rejected" and res.error and res.error.startswith("analysis runner disabled:"), res
    return f"error={res.error!r}"


def check_failure_recorded(runner: AnalysisRunner, dir: Path) -> str:
    script = BENIGN  # reads /inputs/measurements.json; run with no inputs staged to force a failure
    res = runner.run(request(script, runner).model_copy(update={"inputs": {}, "input_manifest": []}))
    assert res.status == "failed" and res.exit_code not in (None, 0), (res.status, res.exit_code)
    target = Path(res.directory)
    assert "FileNotFoundError" in (target / "stderr.log").read_text()
    assert (target / "output_manifest.json").is_file()
    return f"exit={res.exit_code}; stderr.log and output_manifest.json persisted"


CHECKS = [
    ("isolation probe (network blocked, home hidden, inputs read-only)", check_probe),
    ("benign stdlib script computes change and writes result.json", check_benign),
    ("rerun reproduces identical result.json", check_reproducible),
    ("PEP 723 dependency locked by prepare(), run offline in the sandbox", check_dependency),
    (
        "unprepared dependency script is rejected (no install with data present)",
        check_unprepared_dependency_rejected,
    ),
    ("https://example.com and raw sockets blocked", check_network_blocked),
    ("host home, repo, /etc/passwd, /run invisible; host env not inherited", check_hidden),
    ("/inputs readable and read-only, /outputs and /tmp writable", check_inputs_readonly),
    ("input hash mismatch against the manifest is rejected", check_input_hash_mismatch),
    ("infinite loop hits the wall-clock timeout", check_timeout),
    ("memory bomb fails under RLIMIT_AS", check_memory_bomb),
    ("symlink in outputs is rejected, never followed", check_symlink_rejected),
    ("oversized output blocked by RLIMIT_FSIZE", check_output_size),
    ("missing / non-object result.json is invalid", check_missing_result),
    ("script failure persists exit code, stderr and an output manifest", check_failure_recorded),
    ("disabled runner rejects without touching the sandbox", check_disabled),
]


def main() -> int:
    failed = 0
    skipped = 0
    with tempfile.TemporaryDirectory(prefix="s0f-runner-") as tmp:
        root = Path(tmp) / "workspaces"
        root.mkdir()
        runner = AnalysisRunner(root, enabled=True)
        first, rest = CHECKS[0], CHECKS[1:]
        try:
            info = first[1](runner, root)
            print(f"PASS {first[0]} — {info}")
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL {first[0]}: {exc}")
            print("isolation unavailable; the runner must report itself disabled — aborting remaining checks")
            return 1
        for index, (name, fn) in enumerate(rest, start=2):
            try:
                info = fn(runner, root / f"c{index:02d}")
                print(f"PASS {name} — {info}")
            except AssertionError as exc:
                failed += 1
                print(f"FAIL {name}: {exc}")
            except AnalysisRunnerError as exc:
                skipped += 1
                print(f"SKIP {name} ({type(exc).__name__}: {str(exc)[:200]})")
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"FAIL {name}: {type(exc).__name__}: {exc}")
                if os.environ.get("S0F_TRACEBACK"):
                    traceback.print_exc()
    print(f"{len(CHECKS) - failed - skipped}/{len(CHECKS)} checks passed, {skipped} skipped")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
