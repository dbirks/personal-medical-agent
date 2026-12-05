"""Isolated execution of model-authored PEP 723 scripts (spec §14).

The runner never executes anything when it cannot prove isolation: :meth:`AnalysisRunner.probe`
runs a self-test inside the same sandbox used for real analyses and the runner reports itself
disabled if that fails. Dependency preparation (:meth:`AnalysisRunner.prepare`) is the only step
allowed to reach the network, and it runs without patient inputs present.
"""

from __future__ import annotations

import json
import math
import os
import platform as _platform
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from health_research.analysis.manifest import (
    MAX_RESULT_BYTES,
    RUNNER_VERSION,
    ManifestError,
    load_result,
    parse_script_metadata,
    read_document,
    scan_outputs,
    sha256_file,
    stage_inputs,
    tail,
    write_document,
)
from health_research.domain.common import Strict
from health_research.ids import sha256_bytes, utcnow_iso

BWRAP_PATH = Path("/usr/bin/bwrap")
SANDBOX_PATH = "/usr/bin:/bin:/sbin"
MAX_SCRIPT_BYTES = 200_000
MAX_INPUT_BYTES = 200 * 1024 * 1024
RLIMIT_NPROC = 256
RLIMIT_NOFILE = 512
UV_ENV_ALLOWANCE = {
    "UV",
    "UV_CACHE_DIR",
    "UV_OFFLINE",
    "UV_PYTHON_DOWNLOADS",
    "UV_RUN_RECURSION_DEPTH",
    "VIRTUAL_ENV",
}
FORBIDDEN_ENV_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSW", "CREDENTIAL")
TMPFS_SIZE_BYTES = 64 * 1024 * 1024
_SANDBOX_ENV = {
    "PATH": SANDBOX_PATH,
    "HOME": "/tmp",
    "TMPDIR": "/tmp",
    "PWD": "/work",
    "LANG": "C.UTF-8",
    "UV_CACHE_DIR": "/cache",
    "UV_OFFLINE": "1",
    "UV_PYTHON_DOWNLOADS": "never",
}


class AnalysisRunnerError(RuntimeError):
    """Raised for operator-visible preparation failures."""


class RunnerStatus(Strict):
    enabled: bool
    reason: str | None = None
    bwrap_version: str | None = None
    uv_version: str | None = None


class AnalysisRequest(Strict):
    execution_id: str
    workspace_id: str
    objective: str
    script: str
    inputs: dict[str, bytes] = Field(default_factory=dict)
    input_manifest: list[dict[str, Any]] = Field(default_factory=list)
    timeout_s: float = 120
    memory_mb: int = 1024
    max_output_mb: int = 50


class AnalysisResult(Strict):
    execution_id: str
    status: Literal["succeeded", "failed", "timeout", "rejected"]
    exit_code: int | None = None
    result: dict[str, Any] | None = None
    output_manifest: list[dict[str, Any]] = Field(default_factory=list)
    stdout_tail: str = ""
    stderr_tail: str = ""
    error: str | None = None
    directory: str


@dataclass(frozen=True)
class _Limits:
    cpu_s: int
    as_bytes: int
    fsize_bytes: int

    @property
    def argv(self) -> list[str]:
        return [
            "--cpu=" + str(self.cpu_s),
            "--as=" + str(self.as_bytes),
            "--fsize=" + str(self.fsize_bytes),
            f"--nproc={RLIMIT_NPROC}",
            f"--nofile={RLIMIT_NOFILE}",
            "--",
        ]


_PROBE_SCRIPT = """# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
import json, os, pathlib, socket, urllib.error, urllib.request

spec = json.loads(pathlib.Path("/inputs/probe.json").read_text())
checks = {}
hostile = [k for k in os.environ if k not in spec["allowed_env"]]
leaked = [k for k in spec["forbidden_env"] if k in os.environ]
leaked += [k for k in os.environ if k not in spec["allowed_env"] and any(m in k for m in spec["markers"])]
checks["environment_scrubbed"] = not hostile and not leaked
try:
    urllib.request.urlopen("https://example.com", timeout=3)
    checks["network_blocked"] = False
except urllib.error.URLError:
    checks["network_blocked"] = True
except Exception:
    checks["network_blocked"] = True
try:
    socket.create_connection(("1.1.1.1", 443), timeout=3).close()
    checks["raw_socket_blocked"] = False
except OSError:
    checks["raw_socket_blocked"] = True
checks["outside_paths_hidden"] = not any(os.path.lexists(p) for p in spec["must_not_exist"])
checks["home_redirects_to_tmp"] = os.path.expanduser("~") == "/tmp"
data = pathlib.Path("/inputs/probe.txt").read_text()
checks["inputs_readable"] = data == spec["input_value"]
try:
    pathlib.Path("/inputs/probe.txt").write_text("nope")
    checks["inputs_readonly"] = False
except OSError:
    checks["inputs_readonly"] = True
try:
    pathlib.Path("/outputs/probe_out.json").write_text(json.dumps({"probe": "ok"}))
    checks["outputs_writable"] = True
except OSError:
    checks["outputs_writable"] = False
print("PROBE " + json.dumps({"checks": checks, "env": sorted(os.environ)}))
"""


class AnalysisRunner:
    """Runs generated analyses in a bubblewrap sandbox with read-only inputs and bounded outputs."""

    def __init__(self, workspaces_dir: Path, enabled: bool, uv_cache_dir: Path | None = None) -> None:
        self.workspaces_dir = Path(workspaces_dir)
        self.uv_cache_dir = Path(uv_cache_dir) if uv_cache_dir else self.workspaces_dir / "uv-cache"
        self._enabled = enabled
        self._status: RunnerStatus | None = None
        self._uv = shutil.which("uv")
        self._interpreter = self._find_interpreter()

    # ------------------------------------------------------------------ status

    @staticmethod
    def _find_interpreter() -> Path | None:
        """A system python we can bind read-only; uv-managed pythons under $HOME are not bindable."""
        candidates = [Path("/usr/bin", f"python{sys.version_info.major}.{sys.version_info.minor}")]
        candidates += [Path("/usr/bin/python3"), Path("/usr/local/bin/python3")]
        for candidate in candidates:
            if candidate.is_file() and candidate.resolve().is_file():
                return candidate
        return None

    @property
    def _interpreter_binds(self) -> list[str]:
        """Extra read-only binds for an interpreter or uv binary outside ``/usr`` (empty on merged-usr)."""
        binds: list[str] = []
        if self._interpreter is not None and not str(self._interpreter).startswith("/usr/"):
            binds.append(str(Path(os.path.realpath(self._interpreter)).parents[1]))
        # uv installed outside /usr (e.g. CI tool caches): bind just the binary, read-only, at its own path.
        if self._uv is not None:
            uv_real = os.path.realpath(self._uv)
            if not uv_real.startswith("/usr/"):
                binds.append(uv_real)
        return binds

    @staticmethod
    def _version_of(binary: str | None) -> str | None:
        if not binary:
            return None
        try:
            out = subprocess.run(
                [binary, "--version"], check=False, capture_output=True, text=True, timeout=10
            )
        except OSError, subprocess.TimeoutExpired:
            return None
        return (out.stdout or out.stderr).strip() or None

    def status(self) -> RunnerStatus:
        """Memoised probe result; ``run()`` and ``probe()`` share it."""
        if self._status is None:
            if not self._enabled:
                self._status = RunnerStatus(enabled=False, reason="disabled by configuration")
            else:
                self._status = self.probe()
        return self._status

    def probe(self) -> RunnerStatus:
        """Run a real isolation self-test; the runner is usable only if every check passes."""
        bwrap_version = self._version_of(str(BWRAP_PATH) if BWRAP_PATH.is_file() else None)
        uv_version = self._version_of(self._uv)
        base = {"bwrap_version": bwrap_version, "uv_version": uv_version}
        if not BWRAP_PATH.is_file():
            return RunnerStatus(enabled=False, reason="bubblewrap not found at /usr/bin/bwrap", **base)
        if self._uv is None:
            return RunnerStatus(enabled=False, reason="uv not found on PATH", **base)
        if self._interpreter is None:
            return RunnerStatus(enabled=False, reason="no bindable python interpreter", **base)
        if not os.access(self._interpreter, os.X_OK):
            return RunnerStatus(
                enabled=False, reason=f"interpreter not executable: {self._interpreter}", **base
            )

        with tempfile.TemporaryDirectory(prefix="s0f-probe-") as td:
            root = Path(td)
            work, inputs, outputs, cache = root / "work", root / "inputs", root / "outputs", root / "cache"
            for path in (work, inputs, outputs, cache):
                path.mkdir()
            (work / "analysis.py").write_text(_PROBE_SCRIPT)
            (inputs / "probe.txt").write_text("probe-value")
            must_not_exist = [
                p
                for p in (str(Path.home()), str(self.workspaces_dir), str(Path.cwd()), "/etc/passwd")
                if p != "/tmp"
            ]
            allowed_env = set(_SANDBOX_ENV) | UV_ENV_ALLOWANCE
            (inputs / "probe.json").write_text(
                json.dumps(
                    {
                        "must_not_exist": must_not_exist,
                        "allowed_env": sorted(allowed_env),
                        "forbidden_env": sorted(k for k in os.environ if k not in allowed_env),
                        "markers": list(FORBIDDEN_ENV_MARKERS),
                        "input_value": "probe-value",
                    }
                )
            )
            argv = self._sandbox_argv(
                work_dir=work,
                inputs_dir=inputs,
                outputs_dir=outputs,
                cache_dir=cache,
                limits=_Limits(cpu_s=30, as_bytes=1024 * 1024 * 1024, fsize_bytes=10 * 1024 * 1024),
                command=self._uv_command(locked=False),
            )
            proc = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=90)
            payload = _parse_probe(proc.stdout)
            if payload is None:
                reason = f"sandbox self-test did not run: {tail(proc.stderr, 600) or tail(proc.stdout, 600)}"
                return RunnerStatus(enabled=False, reason=reason, **base)
            failed = sorted(name for name, ok in payload["checks"].items() if ok is not True)
            if failed:
                return RunnerStatus(
                    enabled=False,
                    reason=f"isolation self-test failed: {', '.join(failed)}",
                    **base,
                )
        return RunnerStatus(enabled=True, reason=None, **base)

    # ----------------------------------------------------------------- prepare

    def prepare(self, script: str, dir: Path) -> str | None:
        """Lock (and warm) the script's dependencies with network access, in an input-free directory."""
        if self._uv is None:
            raise AnalysisRunnerError("uv not found on PATH")
        if self._interpreter is None:
            raise AnalysisRunnerError("no bindable python interpreter")
        directory = Path(dir)
        directory.mkdir(parents=True, exist_ok=True)
        script_path = directory / "analysis.py"
        script_path.write_text(script)
        meta = parse_script_metadata(script)
        if not meta.get("dependencies"):
            return None
        env = {**os.environ, "UV_CACHE_DIR": str(self.uv_cache_dir)}
        self.uv_cache_dir.mkdir(parents=True, exist_ok=True)
        lock = script_path.with_name("analysis.py.lock")
        for cmd in (
            [self._uv, "lock", "--script", str(script_path), "--python", str(self._interpreter)],
            [self._uv, "sync", "--script", str(script_path), "--python", str(self._interpreter)],
        ):
            proc = subprocess.run(
                cmd, check=False, cwd=directory, env=env, capture_output=True, text=True, timeout=600
            )
            if proc.returncode != 0:
                raise AnalysisRunnerError(
                    f"{' '.join(cmd[:2])} failed: {tail(proc.stderr or proc.stdout, 800)}"
                )
        return lock.read_text() if lock.is_file() else None

    # --------------------------------------------------------------------- run

    def analysis_dir(self, req: AnalysisRequest) -> Path:
        return self.workspaces_dir / req.workspace_id / "analyses" / req.execution_id

    def run(self, req: AnalysisRequest) -> AnalysisResult:
        directory = self.analysis_dir(req)
        state = self.status()
        if not state.enabled:
            return self._rejected(req, f"analysis runner disabled: {state.reason}")
        if not req.script.strip():
            return self._rejected(req, "empty script")
        if len(req.script.encode()) > MAX_SCRIPT_BYTES:
            return self._rejected(req, f"script exceeds {MAX_SCRIPT_BYTES} bytes")

        try:
            meta = parse_script_metadata(req.script)
        except ManifestError as exc:
            return self._rejected(req, str(exc))

        lock_path = directory / "analysis.py.lock"
        if meta.get("dependencies") and not lock_path.is_file():
            return self._rejected(req, "prepared lock missing; call prepare() first")
        lock_sha = sha256_file(lock_path) if lock_path.is_file() else None
        if lock_sha is not None:
            prepared = self.uv_cache_dir
            if not prepared.is_dir() or not any(prepared.iterdir()):
                return self._rejected(req, f"prepared uv cache missing: {prepared}")

        try:
            staged = self._materialise(req, directory, meta)
        except ManifestError as exc:
            return self._rejected(req, str(exc))

        write_document(
            directory / "environment.json",
            {
                "runner_version": RUNNER_VERSION,
                "created_at": utcnow_iso(),
                "python_version": _platform.python_version(),
                "interpreter": str(self._interpreter),
                "uv_version": state.uv_version,
                "bwrap_version": state.bwrap_version,
                "platform": _platform.platform(),
                "script_sha256": sha256_bytes(req.script.encode()),
                "lock_sha256": lock_sha,
                "requires_python": meta.get("requires-python"),
                "dependencies": meta.get("dependencies", []),
                "inputs": staged,
                "limits": {
                    "timeout_s": req.timeout_s,
                    "memory_mb": req.memory_mb,
                    "max_output_mb": req.max_output_mb,
                    "nproc": RLIMIT_NPROC,
                    "nofile": RLIMIT_NOFILE,
                },
                "seed": None,
                "isolation": "bubblewrap --unshare-all, no network, no host home",
            },
        )

        limits = _Limits(
            cpu_s=max(2, math.ceil(req.timeout_s) + 1),
            as_bytes=req.memory_mb * 1024 * 1024,
            fsize_bytes=req.max_output_mb * 1024 * 1024,
        )
        with tempfile.TemporaryDirectory(prefix="s0f-cache-") as cache_tmp:
            cache_dir = Path(cache_tmp)
            if lock_sha is not None:
                shutil.copytree(self.uv_cache_dir, cache_dir, dirs_exist_ok=True)
            argv = self._sandbox_argv(
                work_dir=directory,
                inputs_dir=directory / "inputs",
                outputs_dir=directory / "outputs",
                cache_dir=cache_dir,
                limits=limits,
                command=self._uv_command(locked=lock_sha is not None),
            )
            stdout, stderr, exit_code, timed_out = _run_group(argv, timeout_s=req.timeout_s)
        (directory / "stdout.log").write_text(stdout)
        (directory / "stderr.log").write_text(stderr)

        outputs = directory / "outputs"
        rows, problem = scan_outputs(outputs, max_file_bytes=req.max_output_mb * 1024 * 1024)
        write_document(
            directory / "output_manifest.json", {"execution_id": req.execution_id, "outputs": rows}
        )
        payload, result_error = load_result(outputs)

        error = problem or result_error
        if timed_out:
            status: Literal["succeeded", "failed", "timeout", "rejected"] = "timeout"
            error = f"wall-clock timeout after {req.timeout_s}s"
        elif error:
            status = "failed"
        elif exit_code != 0:
            status, error = "failed", f"exit code {exit_code}"
        else:
            status = "succeeded"
            if payload is not None:
                write_document(directory / "result.json", payload)

        return AnalysisResult(
            execution_id=req.execution_id,
            status=status,
            exit_code=exit_code,
            result=payload if status == "succeeded" else None,
            output_manifest=rows,
            stdout_tail=tail(stdout),
            stderr_tail=tail(stderr),
            error=error or None,
            directory=str(directory),
        )

    # ---------------------------------------------------------------- helpers

    def _rejected(self, req: AnalysisRequest, reason: str) -> AnalysisResult:
        return AnalysisResult(
            execution_id=req.execution_id,
            status="rejected",
            error=reason,
            directory=str(self.analysis_dir(req)),
        )

    def _fail(
        self, req: AnalysisRequest, directory: Path, *, status: str, error: str, exit_code: int | None = None
    ) -> AnalysisResult:
        return AnalysisResult(
            execution_id=req.execution_id,
            status=status,
            exit_code=exit_code,
            error=error,
            directory=str(directory),
        )

    def _materialise(self, req: AnalysisRequest, directory: Path, meta: dict) -> list[dict]:
        if directory.exists():
            entries = {p.name for p in directory.iterdir()}
            allowed_prepared = {"analysis.py", "analysis.py.lock"}
            if entries - allowed_prepared:
                raise ManifestError(f"execution directory already exists: {directory}")
            if "analysis.py" in entries and (directory / "analysis.py").read_text() != req.script:
                raise ManifestError(f"prepared analysis.py does not match request script in {directory}")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "outputs").mkdir(exist_ok=True)
        write_document(
            directory / "objective.json",
            {
                "execution_id": req.execution_id,
                "workspace_id": req.workspace_id,
                "objective": req.objective,
                "created_at": utcnow_iso(),
                "runner_version": RUNNER_VERSION,
            },
        )
        staged = stage_inputs(
            directory / "inputs", req.inputs, req.input_manifest, max_input_bytes=MAX_INPUT_BYTES
        )
        write_document(
            directory / "input_manifest.json",
            {
                "execution_id": req.execution_id,
                "declared": req.input_manifest,
                "staged": staged,
                "sandbox": {"inputs": "/inputs (read-only)", "outputs": "/outputs (read-write)"},
            },
        )
        (directory / "analysis.py").write_text(req.script)
        return staged

    def _uv_command(self, *, locked: bool) -> list[str]:
        command = [
            os.path.realpath(self._uv) if self._uv else "uv",
            "run",
            "--script",
            "--offline",
            "--no-project",
            "--no-config",
            "--python",
            str(self._interpreter),
        ]
        if locked:
            command.insert(2, "--locked")
        return command + ["/work/analysis.py"]

    def _sandbox_argv(
        self,
        *,
        work_dir: Path,
        inputs_dir: Path,
        outputs_dir: Path,
        cache_dir: Path,
        limits: _Limits,
        command: list[str],
    ) -> list[str]:
        argv = [str(BWRAP_PATH), "--unshare-all", "--die-with-parent", "--new-session", "--clearenv"]
        for key, value in _SANDBOX_ENV.items():
            argv += ["--setenv", key, value]
        argv += ["--ro-bind", "/usr", "/usr"]
        for extra in self._interpreter_binds:
            argv += ["--ro-bind", extra, extra]
        for name in ("lib", "lib64", "bin", "sbin"):
            if Path("/usr", name).exists():
                argv += ["--symlink", f"usr/{name}", f"/{name}"]
            elif Path(f"/{name}").is_dir():
                argv += ["--ro-bind", f"/{name}", f"/{name}"]
        if inputs_dir.is_dir() and any(inputs_dir.iterdir()):
            argv += ["--ro-bind", str(inputs_dir), "/inputs"]
        argv += [
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--ro-bind",
            str(work_dir),
            "/work",
            "--bind",
            str(cache_dir),
            "/cache",
            "--bind",
            str(outputs_dir),
            "/outputs",
            "--size",
            str(TMPFS_SIZE_BYTES),
            "--tmpfs",
            "/tmp",
            "--chdir",
            "/work",
        ]
        prlimit = shutil.which("prlimit")
        if prlimit:
            argv += ["--", prlimit, *limits.argv, *command]
        else:
            argv += ["--", *command]
        return argv


def _parse_probe(stdout: str) -> dict | None:
    for line in reversed(stdout.splitlines()):
        if line.startswith("PROBE "):
            try:
                payload = json.loads(line[len("PROBE ") :])
            except json.JSONDecodeError:
                return None
            if isinstance(payload.get("checks"), dict):
                return payload
    return None


def _run_group(argv: list[str], *, timeout_s: float) -> tuple[str, str, int | None, bool]:
    """Run ``argv`` in its own process group and kill the whole group on wall-clock timeout."""
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=True,
    )
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
        exit_code: int | None = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError, PermissionError:
            proc.kill()
        stdout, stderr = proc.communicate()
        exit_code = None
    return stdout or "", stderr or "", exit_code, timed_out


__all__ = [
    "MAX_RESULT_BYTES",
    "AnalysisRequest",
    "AnalysisResult",
    "AnalysisRunner",
    "AnalysisRunnerError",
    "RunnerStatus",
    "read_document",
]
