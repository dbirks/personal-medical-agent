"""One-command Playwright CLI end-to-end flow against the built app with the fake model.

Run with:
    uv run python tests/e2e/run_e2e.py
"""

from __future__ import annotations

import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"

PORT_MIN = 9100
PORT_MAX = 9999
SERVER_READY_TIMEOUT_S = 30.0
RUN_TIMEOUT_S = 230.0
SNAPSHOT_POLL_TIMEOUT_S = 15.0

DEMO_CLAIM = "symptom onset predates"
DEMO_QUESTION = "Does the documented symptom onset predate the prescription?"
SYNTHETIC_QUESTION = "Does fictional patient Testy McFixture have elevated glucose trends?"
KNOWN_INVESTIGATION_STATUSES = (
    "Queued",
    "Running",
    "Waiting",
    "Paused",
    "Completed",
    "Failed",
    "Cancelled",
)


@dataclass
class E2EContext:
    """Mutable state shared across sequential e2e steps."""

    tmp_dir: Path
    artifacts_dir: Path
    session: str
    deadline: float
    port: int | None = None
    base_url: str = ""
    server_proc: subprocess.Popen[str] | None = None
    browser_opened: bool = False
    workspace_id: str | None = None
    investigation_id: str | None = None
    investigation_status: str | None = None
    last_snapshot: str = ""
    source_ref: str = ""
    screenshots: list[Path] = field(default_factory=list)


@dataclass(frozen=True)
class Step:
    name: str
    fn: Callable[[E2EContext], str]


def _remaining(ctx: E2EContext) -> float:
    left = ctx.deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError(f"E2E run exceeded overall {RUN_TIMEOUT_S:.0f}s budget")
    return left


def _pick_free_port() -> int:
    candidates = list(range(PORT_MIN, PORT_MAX + 1))
    random.shuffle(candidates)
    for port in candidates[:50]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"No free port found in {PORT_MIN}-{PORT_MAX}")


def _run_playwright(ctx: E2EContext, *args: str, timeout_s: float = 30.0) -> str:
    pnpm = shutil.which("pnpx")
    cmd = [pnpm or "pnpx", "@playwright/cli", f"-s={ctx.session}", *args]
    res = subprocess.run(
        cmd,
        cwd=ctx.tmp_dir,
        check=False,
        capture_output=True,
        text=True,
        timeout=min(timeout_s, _remaining(ctx)),
    )
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        raise RuntimeError(f"playwright-cli {' '.join(args)} failed (exit {res.returncode}): {detail}")
    return res.stdout


def _take_snapshot(ctx: E2EContext, name: str) -> str:
    snap_path = ctx.tmp_dir / f"{name}.yml"
    _run_playwright(ctx, "snapshot", f"--filename={snap_path}")
    if not snap_path.exists():
        raise RuntimeError(f"Snapshot file was not created: {snap_path}")
    text = snap_path.read_text(encoding="utf-8")
    ctx.last_snapshot = text
    return text


def _wait_for_snapshot(
    ctx: E2EContext,
    name: str,
    predicate: Callable[[str], bool],
    *,
    desc: str,
    timeout_s: float = SNAPSHOT_POLL_TIMEOUT_S,
) -> str:
    end = min(time.monotonic() + timeout_s, ctx.deadline)
    last = ""
    while True:
        last = _take_snapshot(ctx, name)
        if predicate(last):
            return last
        if time.monotonic() >= end:
            raise AssertionError(f"Timed out waiting for {desc}. Last snapshot:\n{last[:1500]}")
        time.sleep(0.35)


def _assert_no_error_banner(snapshot_text: str, page_name: str) -> None:
    if re.search(r"^\s*-\s+alert\b", snapshot_text, re.MULTILINE):
        raise AssertionError(f"{page_name} rendered an error/alert banner:\n{snapshot_text[:1500]}")
    if "API unreachable" in snapshot_text:
        raise AssertionError(f"{page_name} reported API unreachable:\n{snapshot_text[:1500]}")


def _find_ref(snapshot_text: str, pattern: str) -> str:
    """Find the first element ref `[ref=eN]` on a line matching regex `pattern`."""
    regex = re.compile(pattern)
    for line in snapshot_text.splitlines():
        if regex.search(line):
            match = re.search(r"\[ref=([^\]]+)\]", line)
            if match:
                return match.group(1)
    raise AssertionError(f"Could not find element matching {pattern!r} in snapshot:\n{snapshot_text[:1500]}")


def _click_nav(ctx: E2EContext, label: str) -> None:
    snap = ctx.last_snapshot or _take_snapshot(ctx, f"pre_nav_{label.lower()}")
    ref = _find_ref(snap, rf'-\s+link\s+"{re.escape(label)}"')
    _run_playwright(ctx, "click", ref)


def _take_screenshot(ctx: E2EContext, filename: str) -> Path:
    dest = ctx.artifacts_dir / filename
    _run_playwright(ctx, "screenshot", f"--filename={dest}")
    if not dest.exists() or dest.stat().st_size == 0:
        raise AssertionError(f"Screenshot missing or empty: {dest}")
    ctx.screenshots.append(dest)
    return dest


# --- Steps (append new steps here as features like demo/import land) ---------


def step_ensure_frontend_dist(ctx: E2EContext) -> str:
    dist_index = FRONTEND_DIR / "dist" / "index.html"
    if dist_index.exists():
        return f"existing build at {dist_index.relative_to(REPO_ROOT)}"
    pnpm = shutil.which("pnpm")
    if not pnpm:
        raise RuntimeError("pnpm not found on PATH; cannot build frontend")
    res = subprocess.run(
        [pnpm, "--dir", str(FRONTEND_DIR), "build"],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=min(120.0, _remaining(ctx)),
    )
    if res.returncode != 0 or not dist_index.exists():
        raise RuntimeError(f"frontend build failed:\n{res.stderr or res.stdout}")
    return f"built {dist_index.relative_to(REPO_ROOT)}"


def step_run_demo(ctx: E2EContext) -> str:
    env = os.environ.copy()
    env.update(DATA_DIR=str(ctx.tmp_dir / "data"), MODEL_MODE="fake")
    result = subprocess.run(
        ["uv", "run", "health-research", "demo"],
        check=False,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=min(120.0, _remaining(ctx)),
    )
    if result.returncode:
        raise RuntimeError(f"demo exited {result.returncode}: {(result.stderr or result.stdout)[-1500:]}")
    return "demo completed before server startup using fresh DATA_DIR"


def step_start_server(ctx: E2EContext) -> str:
    port = _pick_free_port()
    ctx.port = port
    ctx.base_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env["DATA_DIR"] = str(ctx.tmp_dir / "data")
    env["MODEL_MODE"] = "fake"

    log_path = ctx.tmp_dir / "server.log"
    log_file = log_path.open("w", encoding="utf-8")
    ctx.server_proc = subprocess.Popen(
        ["uv", "run", "health-research", "serve", "--port", str(port)],
        cwd=REPO_ROOT,
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )
    log_file.close()

    deadline = min(time.monotonic() + SERVER_READY_TIMEOUT_S, ctx.deadline)
    health_url = f"{ctx.base_url}/api/v1/health"
    while time.monotonic() < deadline:
        if ctx.server_proc.poll() is not None:
            logs = log_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(
                f"Server exited prematurely (code {ctx.server_proc.returncode}):\n{logs[-1500:]}"
            )
        try:
            resp = httpx.get(health_url, timeout=1.0)
            if resp.status_code == 200 and resp.json().get("status") == "ok":
                return f"listening on {ctx.base_url} (DATA_DIR={env['DATA_DIR']}, MODEL_MODE=fake)"
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    logs = log_path.read_text(encoding="utf-8", errors="replace")
    raise TimeoutError(f"Server did not become healthy within {SERVER_READY_TIMEOUT_S:.0f}s:\n{logs[-1500:]}")


def step_seed_via_api(ctx: E2EContext) -> str:
    with httpx.Client(base_url=f"{ctx.base_url}/api/v1", timeout=10.0) as client:
        ws_resp = client.post(
            "/workspaces",
            json={"name": "Synthetic E2E Workspace", "kind": "synthetic"},
        )
        if ws_resp.status_code != 201:
            raise AssertionError(f"POST /workspaces failed ({ws_resp.status_code}): {ws_resp.text}")
        workspaces = client.get("/workspaces")
        workspaces.raise_for_status()
        ctx.workspace_id = next(
            ws["id"] for ws in workspaces.json()["items"] if ws["name"] == "Demo (synthetic)"
        )

        inv_resp = client.post(
            f"/workspaces/{ctx.workspace_id}/investigations",
            json={
                "question": SYNTHETIC_QUESTION,
                "motivation": "Automated Playwright CLI end-to-end verification",
                "mode": "directed",
                "priority": "user_directed",
            },
        )
        if inv_resp.status_code != 202:
            raise AssertionError(
                f"POST /workspaces/{ctx.workspace_id}/investigations failed "
                f"({inv_resp.status_code}): {inv_resp.text}"
            )
        inv = inv_resp.json()["investigation"]
        ctx.investigation_id = inv["id"]

        # Give the background worker a brief bounded window to run the fake transport so
        # broker stats and investigation status settle before opening the UI.
        status = inv["status"]
        settle_deadline = min(time.monotonic() + 10.0, ctx.deadline)
        while status in ("queued", "running") and time.monotonic() < settle_deadline:
            time.sleep(0.3)
            poll = client.get(f"/investigations/{ctx.investigation_id}")
            if poll.status_code == 200:
                status = poll.json()["status"]
        ctx.investigation_status = status

    return (
        f"workspace={ctx.workspace_id} investigation={ctx.investigation_id} status={ctx.investigation_status}"
    )


def step_home_banner(ctx: E2EContext) -> str:
    _run_playwright(ctx, "open", "--browser=chromium", f"{ctx.base_url}/")
    ctx.browser_opened = True

    snap = _wait_for_snapshot(
        ctx,
        "home",
        lambda s: (
            "SYNTHETIC WORKSPACE" in s
            and 'heading "Home"' in s
            and "Loading…" not in s
            and "Model: checking…" not in s
        ),
        desc="Home page with SYNTHETIC WORKSPACE banner",
    )
    _assert_no_error_banner(snap, "Home")
    shot = _take_screenshot(ctx, "01-home.png")
    return f"SYNTHETIC WORKSPACE banner visible; screenshot={shot.name}"


def step_investigations_list_and_detail(ctx: E2EContext) -> str:
    _click_nav(ctx, "Investigations")
    list_snap = _wait_for_snapshot(
        ctx,
        "investigations_list",
        lambda s: (
            'heading "Investigations"' in s and SYNTHETIC_QUESTION in s and "Loading investigations…" not in s
        ),
        desc="Investigations list with seeded investigation",
    )
    _assert_no_error_banner(list_snap, "Investigations")
    list_shot = _take_screenshot(ctx, "02-investigations.png")

    inv_ref = _find_ref(list_snap, rf'-\s+link\s+"{re.escape(SYNTHETIC_QUESTION)}"')
    _run_playwright(ctx, "click", inv_ref)

    detail_snap = _wait_for_snapshot(
        ctx,
        "investigation_detail",
        lambda s: (
            SYNTHETIC_QUESTION in s
            and "Loading investigation…" not in s
            and any(label in s for label in KNOWN_INVESTIGATION_STATUSES)
        ),
        desc="Investigation detail page with status",
    )
    _assert_no_error_banner(detail_snap, "InvestigationDetail")
    status_found = next(label for label in KNOWN_INVESTIGATION_STATUSES if label in detail_snap)
    detail_shot = _take_screenshot(ctx, "03-investigation-detail.png")
    return (
        f"opened {ctx.investigation_id} (status={status_found}); "
        f"screenshots={list_shot.name},{detail_shot.name}"
    )


def step_operations_broker_stats(ctx: E2EContext) -> str:
    _click_nav(ctx, "Operations")
    snap = _wait_for_snapshot(
        ctx,
        "operations",
        lambda s: (
            'heading "Operations"' in s
            and 'heading "Jobs"' in s
            and 'heading "Inference"' in s
            and "In flight" in s
            and "Pending" in s
            and "p50 latency" in s
        ),
        desc="Operations page with broker stats",
    )
    _assert_no_error_banner(snap, "Operations")
    if "Inference broker not running" in snap:
        raise AssertionError("Operations page reported inference broker not running")
    shot = _take_screenshot(ctx, "04-operations.png")
    return f"broker stats rendered; screenshot={shot.name}"


def step_evidence_page(ctx: E2EContext) -> str:
    _click_nav(ctx, "Evidence")
    snap = _wait_for_snapshot(
        ctx,
        "evidence",
        lambda s: 'heading "Evidence"' in s and "Loading…" not in s,
        desc="Evidence page heading",
    )
    _assert_no_error_banner(snap, "Evidence")
    shot = _take_screenshot(ctx, "05-evidence.png")
    return f"heading rendered cleanly; screenshot={shot.name}"


def step_knowledge_page(ctx: E2EContext) -> str:
    _click_nav(ctx, "Knowledge")
    snap = _wait_for_snapshot(
        ctx,
        "knowledge",
        lambda s: 'heading "Knowledge"' in s and "Loading workspace…" not in s,
        desc="Knowledge page heading",
    )
    _assert_no_error_banner(snap, "Knowledge")
    shot = _take_screenshot(ctx, "06-knowledge.png")
    return f"heading rendered cleanly; screenshot={shot.name}"


def step_questions_page(ctx: E2EContext) -> str:
    _click_nav(ctx, "Questions")
    snap = _wait_for_snapshot(
        ctx,
        "questions",
        lambda s: 'heading "Questions"' in s and ("No open questions" in s or "Open" in s),
        desc="Questions page heading",
    )
    _assert_no_error_banner(snap, "Questions")
    shot = _take_screenshot(ctx, "07-questions.png")
    return f"heading rendered cleanly; screenshot={shot.name}"


def step_settings_fake_readiness(ctx: E2EContext) -> str:
    _click_nav(ctx, "Settings")
    snap = _wait_for_snapshot(
        ctx,
        "settings",
        lambda s: 'heading "Settings"' in s and "Model: fake (scripted)" in s and "Mode: fake" in s,
        desc="Settings page with fake model readiness",
    )
    _assert_no_error_banner(snap, "Settings")
    shot = _take_screenshot(ctx, "08-settings.png")
    return f"fake model readiness visible; screenshot={shot.name}"


def _goto(ctx: E2EContext, path: str, name: str, predicate: Callable[[str], bool]) -> str:
    _run_playwright(ctx, "goto", ctx.base_url + path)
    snap = _wait_for_snapshot(ctx, name, predicate, desc=name, timeout_s=6.0)
    _assert_no_error_banner(snap, name)
    return snap


def step_demo_home(ctx: E2EContext) -> str:
    snap = _goto(ctx, "/", "demo_home", lambda s: "Records coverage" in s)
    if DEMO_CLAIM not in snap:
        raise AssertionError(
            "Home: expected Documented cough symptom onset claim; actual current claim has different text"
        )
    if not re.search(r"\b[1-9]\d* complete\b", snap):
        raise AssertionError("Home: expected non-zero complete records coverage; snapshot: " + snap[:2000])
    _take_screenshot(ctx, "09-demo-home.png")
    return "demo claim and non-zero complete coverage visible"


def step_demo_timeline(ctx: E2EContext) -> str:
    snap = _goto(ctx, "/timeline", "demo_timeline", lambda s: "demo-base" in s and "demo-chronology" in s)
    if not re.search(r"\b\d+(?:\.\d+)?\s+(?:mg/dL|mmol/L|kg|cm|mm\[Hg\])", snap):
        raise AssertionError("Timeline Observations: expected values with units; snapshot: " + snap[:2500])
    _take_screenshot(ctx, "10-demo-timeline.png")
    _run_playwright(ctx, "click", _find_ref(snap, r'tab "Events'))
    snap = _take_snapshot(ctx, "demo_events")
    if re.search(r"- generic \[ref=[^]]+\]: Corrected$", snap, re.MULTILINE):
        raise AssertionError("Timeline: corrected row already visible before toggle")
    _run_playwright(ctx, "click", _find_ref(snap, r'checkbox "Show corrected/superseded"'))
    snap = _wait_for_snapshot(
        ctx,
        "demo_corrected",
        lambda s: bool(re.search(r"- generic \[ref=[^]]+\]: Corrected$", s, re.MULTILINE)),
        desc="Timeline: corrected/superseded event row",
        timeout_s=6.0,
    )
    _take_screenshot(ctx, "11-demo-corrected.png")
    return "coverage namespaces, observation units and corrected row visible"


def _tab_selected(snapshot_text: str, label: str) -> bool:
    """True when the aria snapshot marks the named tab role as [selected]."""
    return re.search(rf'tab "{label}[^"]*"[^\n]*\[selected\]', snapshot_text) is not None


def step_keyboard_tabs(ctx: E2EContext) -> str:
    snap = _goto(ctx, "/timeline", "keyboard_tabs", lambda s: 'tablist "Record kinds"' in s)
    _run_playwright(ctx, "click", _find_ref(snap, r'tab "Observations'))
    _run_playwright(ctx, "press", "ArrowRight")
    snap = _wait_for_snapshot(
        ctx,
        "keyboard_events",
        lambda s: _tab_selected(s, "Events") and "tabpanel" in s,
        desc="Timeline: Events tab selected by ArrowRight",
        timeout_s=6.0,
    )
    arrow_shot = _take_screenshot(ctx, "10b-keyboard-events.png")
    _run_playwright(ctx, "press", "Home")
    _wait_for_snapshot(
        ctx,
        "keyboard_observations",
        lambda s: _tab_selected(s, "Observations") and "tabpanel" in s,
        desc="Timeline: Observations tab selected by Home",
        timeout_s=6.0,
    )
    home_shot = _take_screenshot(ctx, "10c-keyboard-observations.png")
    return (
        "ArrowRight moved selection to Events and Home moved it back to Observations; "
        f"screenshots={arrow_shot.name},{home_shot.name}"
    )


def step_demo_knowledge(ctx: E2EContext) -> str:
    snap = _goto(
        ctx, "/knowledge", "demo_knowledge", lambda s: 'heading "Knowledge"' in s and "Loading" not in s
    )
    if DEMO_CLAIM not in snap:
        raise AssertionError(
            "Knowledge list: expected Documented cough symptom onset claim; actual current claim has different text"
        )
    claim_line = next(i for i, line in enumerate(snap.splitlines()) if DEMO_CLAIM in line)
    if "2 versions" not in "\n".join(snap.splitlines()[claim_line : claim_line + 10]):
        raise AssertionError("Knowledge list: demo claim expected 2 versions; snapshot: " + snap[:2500])
    _take_screenshot(ctx, "12-demo-knowledge.png")
    _run_playwright(ctx, "click", _find_ref(snap, r'link ".*symptom onset predates'))
    snap = _wait_for_snapshot(ctx, "demo_claim", lambda s: 'tab "History"' in s, desc="claim detail")
    _run_playwright(ctx, "click", _find_ref(snap, r'tab "History"'))
    snap = _wait_for_snapshot(ctx, "demo_history", lambda s: "Version history" in s, desc="version history")
    if "Revision 1:" not in snap or "Revision 2:" not in snap:
        raise AssertionError("Knowledge History: expected revisions 1 and 2; snapshot: " + snap[:2500])
    _take_screenshot(ctx, "13-demo-history.png")
    return "claim shows two versions and preserved revision history"


def step_demo_provenance(ctx: E2EContext) -> str:
    snap = _goto(
        ctx, "/knowledge", "source_claim_list", lambda s: 'heading "Knowledge"' in s and "Loading" not in s
    )
    _run_playwright(ctx, "click", _find_ref(snap, r'link ".*symptom onset predates'))
    snap = _wait_for_snapshot(ctx, "source_claim", lambda s: 'tab "Provenance"' in s, desc="claim detail")
    _run_playwright(ctx, "click", _find_ref(snap, r'tab "Provenance"'))
    snap = _wait_for_snapshot(ctx, "demo_provenance", lambda s: "Root evidence paths" in s, desc="provenance")
    _take_screenshot(ctx, "14-demo-provenance.png")
    ctx.source_ref = _find_ref(snap, r'link "DocumentReference')
    if not re.search(r"(?:locator|offset|span|page|paragraph)\s*[:#]\s*\w", snap, re.IGNORECASE):
        raise AssertionError(
            "Knowledge Provenance: expected a source locator; actual view lists evidence IDs only"
        )
    if "blockquote" not in snap:
        raise AssertionError("Knowledge Provenance: expected quoted excerpt")
    return "provenance source locator and excerpt visible"


def step_demo_source(ctx: E2EContext) -> str:
    if not ctx.source_ref:
        raise AssertionError("Evidence: no source link found in claim provenance")
    _run_playwright(ctx, "click", ctx.source_ref)
    source = _wait_for_snapshot(
        ctx,
        "demo_source",
        lambda s: "Source content" in s and "resourceType" in s,
        desc="source viewer",
        timeout_s=6.0,
    )
    _take_screenshot(ctx, "15-demo-source.png")
    if not re.search(
        r"generic \[ref=[^]]+\]: .*resourceType", source.split('heading "Source content"', 1)[-1]
    ):
        raise AssertionError(
            "Evidence: expected source text rendered in safe viewer; snapshot: " + source[:2500]
        )
    return "source text visible in safe viewer"


def step_demo_investigation(ctx: E2EContext) -> str:
    snap = _goto(ctx, "/investigations", "demo_investigations", lambda s: DEMO_QUESTION in s)
    _run_playwright(ctx, "click", _find_ref(snap, rf'link "{re.escape(DEMO_QUESTION)}"'))
    snap = _wait_for_snapshot(
        ctx, "demo_investigation", lambda s: "Partially answered" in s, desc="persisted demo outcome"
    )
    if not re.search(r"Ended[\s\S]{0,150}\w", snap):
        raise AssertionError("Investigation summary: expected termination reason; snapshot: " + snap[:2500])
    _take_screenshot(ctx, "16-demo-investigation.png")
    _run_playwright(ctx, "click", _find_ref(snap, r'tab "Executions|button "Executions'))
    trace = _wait_for_snapshot(
        ctx, "demo_executions", lambda s: "Loading executions" not in s, desc="executions"
    )
    # The trace tree loads children lazily: open every <details> node (twice, for one nested level).
    for _ in range(2):
        _run_playwright(
            ctx, "eval", "() => document.querySelectorAll('details').forEach(d => { d.open = true })"
        )
        time.sleep(0.5)
    trace = _wait_for_snapshot(
        ctx,
        "demo_executions_expanded",
        lambda s: re.search(r"tool.call|tool call", s, re.IGNORECASE) is not None,
        desc="expanded research tree",
    )
    _take_screenshot(ctx, "17-demo-executions.png")
    if not re.search(r"tool.call|tool call|search_clinical|read_document", trace, re.IGNORECASE):
        raise AssertionError(
            "Investigation detail: expected research trace/tree with a tool call; snapshot: " + trace[:2500]
        )
    if not re.search(r'\b(?:tree|heading "Research trace)\b', trace, re.IGNORECASE):
        raise AssertionError(
            "Investigation detail: expected research trace/tree; actual Executions view is a flat table of tool calls"
        )
    return "persisted outcome, termination reason and research trace visible"


STEPS: list[Step] = [
    Step("ensure_frontend_dist", step_ensure_frontend_dist),
    Step("run_demo", step_run_demo),
    Step("start_server", step_start_server),
    Step("home_banner", step_home_banner),
    Step("demo_home", step_demo_home),
    Step("demo_timeline", step_demo_timeline),
    Step("keyboard_tabs", step_keyboard_tabs),
    Step("demo_knowledge", step_demo_knowledge),
    Step("demo_provenance", step_demo_provenance),
    Step("demo_source", step_demo_source),
    Step("demo_investigation", step_demo_investigation),
    Step("seed_via_api", step_seed_via_api),
    Step("investigations_list_and_detail", step_investigations_list_and_detail),
    Step("operations_broker_stats", step_operations_broker_stats),
    Step("evidence_page", step_evidence_page),
    Step("knowledge_page", step_knowledge_page),
    Step("questions_page", step_questions_page),
    Step("settings_fake_readiness", step_settings_fake_readiness),
]


def _cleanup(ctx: E2EContext) -> None:
    if ctx.browser_opened:
        try:
            subprocess.run(
                [shutil.which("pnpx") or "pnpx", "@playwright/cli", f"-s={ctx.session}", "close"],
                cwd=ctx.tmp_dir,
                check=False,
                capture_output=True,
                timeout=15,
            )
        except (subprocess.SubprocessError, OSError) as exc:
            print(f"WARN cleanup browser close failed: {exc}", file=sys.stderr)
    if ctx.server_proc is not None and ctx.server_proc.poll() is None:
        ctx.server_proc.terminate()
        try:
            ctx.server_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            ctx.server_proc.kill()
            ctx.server_proc.wait(timeout=5)
    shutil.rmtree(ctx.tmp_dir, ignore_errors=True)


def main() -> int:
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="health-e2e-"))
    ctx = E2EContext(
        tmp_dir=tmp_dir,
        artifacts_dir=ARTIFACTS_DIR,
        session=f"e2e-{os.getpid()}",
        deadline=time.monotonic() + RUN_TIMEOUT_S,
    )

    failed = False
    try:
        for step in STEPS:
            try:
                step.fn(ctx)
                print(f"PASS {step.name}", flush=True)
            except (
                AssertionError,
                KeyError,
                OSError,
                RuntimeError,
                TimeoutError,
                ValueError,
                httpx.HTTPError,
                subprocess.SubprocessError,
            ) as exc:
                print(f"FAIL {step.name}: {str(exc).splitlines()[0]}", flush=True)
                failed = True
                if step.name in {"ensure_frontend_dist", "run_demo", "start_server", "home_banner"}:
                    break
    finally:
        _cleanup(ctx)

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
