"""One-command Playwright CLI end-to-end flow against the built app with the fake model.

Run with:
    uv run python tests/e2e/run_e2e.py
"""

from __future__ import annotations

import json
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

from health_research.ids import new_id, utcnow_iso
from health_research.operational.db import Database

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
E2E_QUESTION_TEXT = "Which fictional glucose trend should Testy McFixture watch?"
# The Aide For you state sentences (StatusLine h1, docs/design/aide-brief.md §5.1).
FY_STATE_SENTENCES = (
    "Yes, I need you for one thing.",
    "Yes, I need you for",  # "Yes, I need you for N things."
    "Nothing pressing.",
    "Nothing needed from you.",
    "Nothing needed. I'm not researching anything right now.",
)
# Branch focus state words (BranchFocus STATE_WORDS).
BRANCH_STATE_WORDS = (
    "Running",
    "Waiting",
    "Paused",
    "Queued",
    "Stopped with an error",
    "Cancelled",
)
RECORDS_DRAWERS = ("MyChart", "Uploads", "Papers", "Your answers", "Analyses")
ANSWER_TEXT = "Elevated on the fictional trend the clinician flagged."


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
    for_you_question: dict | None = None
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
            failure_path = ctx.artifacts_dir / f"fail-{name}.yml"
            failure_path.write_text(last, encoding="utf-8")
            raise AssertionError(
                f"Timed out waiting for {desc}. Last snapshot (full copy: {failure_path}):\n{last[:1500]}"
            )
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
    """Click a top-bar nav link (the aide TopBar nav aria-label "Primary")."""
    snap = ctx.last_snapshot or _take_snapshot(ctx, f"pre_nav_{label.lower()}")
    ref = _find_ref(snap, rf'-\s+link\s+"{re.escape(label)}"')
    _run_playwright(ctx, "click", ref)


def _goto(ctx: E2EContext, path: str, name: str, predicate: Callable[[str], bool]) -> str:
    _run_playwright(ctx, "goto", ctx.base_url + path)
    snap = _wait_for_snapshot(ctx, name, predicate, desc=name, timeout_s=6.0)
    _assert_no_error_banner(snap, name)
    return snap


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
    env.update(
        DATA_DIR=str(ctx.tmp_dir / "data"),
        MODEL_MODE="fake",
        # A known model name so Settings shows "Model: <name> (fake)" deterministically.
        MODEL_NAME="fake-e2e/scripted-model",
    )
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
    env["MODEL_NAME"] = "fake-e2e/scripted-model"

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

        # Ask a question in the demo workspace so the For you "needed" state and the
        # answer-with-undo step have real data. No API creates questions, so insert one
        # directly in the data store (opened read-write, closed before the UI checks).
        store = Database(ctx.tmp_dir / "data" / "operational.sqlite")
        try:
            request_id = new_id("ireq")
            with store.tx() as conn:
                conn.execute(
                    "INSERT INTO information_requests"
                    " (id, workspace_id, question, motivation, gap_refs_json, suggested_answers_json, status, created_at)"
                    " VALUES (?, ?, ?, ?, '[]', ?, 'open', ?)",
                    (
                        request_id,
                        ctx.workspace_id,
                        E2E_QUESTION_TEXT,
                        "Automated Playwright CLI end-to-end verification",
                        json.dumps(["Yes it did", "No it did not"]),
                        utcnow_iso(),
                    ),
                )
        finally:
            store.close()
        ctx.for_you_question = {"id": request_id, "text": E2E_QUESTION_TEXT}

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

    question = ctx.for_you_question or {}
    return (
        f"workspace={ctx.workspace_id} investigation={ctx.investigation_id} "
        f"status={ctx.investigation_status} open_question={question.get('id', 'none')}"
    )


def step_home_banner(ctx: E2EContext) -> str:
    # Pick the seeded workspace explicitly: the SPA starts on the first workspace in the list.
    _run_playwright(ctx, "open", "--browser=chromium", f"{ctx.base_url}/")
    ctx.browser_opened = True
    _run_playwright(
        ctx,
        "eval",
        f"() => localStorage.setItem('hr.workspaceId', {json.dumps(ctx.workspace_id)})",
    )
    _run_playwright(ctx, "goto", f"{ctx.base_url}/")

    snap = _wait_for_snapshot(
        ctx,
        "for_you",
        lambda s: (
            "status [ref=" in s
            and "Synthetic data" in s
            and any(sentence in s for sentence in FY_STATE_SENTENCES)
            and "Loading…" not in s
        ),
        desc="For you with the Synthetic data status tag and a state sentence",
    )
    _assert_no_error_banner(snap, "For you")
    shot = _take_screenshot(ctx, "01-for-you.png")
    return "'Synthetic data' tag and For you state sentence visible; screenshot=" + shot.name


def step_research_list_and_detail(ctx: E2EContext) -> str:
    _click_nav(ctx, "Research")
    list_snap = _wait_for_snapshot(
        ctx,
        "research_list",
        lambda s: 'navigation "Research threads"' in s and "Loading threads…" not in s,
        desc="Research thread outline",
    )
    # A completed/failed seeded investigation lives under the collapsed "Settled · N" group.
    if SYNTHETIC_QUESTION not in list_snap:
        _run_playwright(ctx, "click", _find_ref(list_snap, r'button "Settled · \d+"'))
        list_snap = _wait_for_snapshot(
            ctx,
            "research_settled",
            lambda s: SYNTHETIC_QUESTION in s,
            desc="seeded investigation under the Settled group",
            timeout_s=6.0,
        )
    _assert_no_error_banner(list_snap, "Research")
    list_shot = _take_screenshot(ctx, "02-research.png")

    inv_ref = _find_ref(list_snap, rf'link "{re.escape(SYNTHETIC_QUESTION)}"')
    _run_playwright(ctx, "click", inv_ref)

    # A settled branch shows no state word; the kind chip (Finding · … / hypothesis) stands in.
    detail_snap = _wait_for_snapshot(
        ctx,
        "branch_focus",
        lambda s: (
            'navigation "Breadcrumb"' in s
            and SYNTHETIC_QUESTION in s
            and "Loading branch…" not in s
            and (any(word in s for word in BRANCH_STATE_WORDS) or "Finding · " in s or "Not a finding." in s)
        ),
        desc="Branch focus with the seeded question title and a state word or kind chip",
    )
    _assert_no_error_banner(detail_snap, "BranchFocus")
    detail_shot = _take_screenshot(ctx, "03-branch-focus.png")
    return (
        f"opened {ctx.investigation_id} with title and state; screenshots={list_shot.name},{detail_shot.name}"
    )


def step_operations_broker_stats(ctx: E2EContext) -> str:
    # The old /operations route redirects to /settings#engine (routes.tsx).
    _goto(ctx, "/operations", "operations", lambda s: 'heading "Research engine"' in s)
    snap = _wait_for_snapshot(
        ctx,
        "engine",
        lambda s: (
            'heading "Research engine"' in s
            and re.search(r"Running \d+ · Waiting \d+ · Queued \d+", s) is not None
            and "Workers:" in s
            and "in flight" in s
            and "p50 latency" in s
        ),
        desc="Settings > Research engine queue stats",
        timeout_s=20.0,
    )
    _assert_no_error_banner(snap, "Operations->Research engine")
    if "Inference broker not running" in snap:
        raise AssertionError("Research engine reported inference broker not running")
    shot = _take_screenshot(ctx, "04-engine.png")
    return f"queue counts and workers line rendered; screenshot={shot.name}"


def step_evidence_page(ctx: E2EContext) -> str:
    _click_nav(ctx, "Records")
    snap = _wait_for_snapshot(
        ctx,
        "records",
        lambda s: (
            'heading "Records"' in s
            and all(drawer in s for drawer in RECORDS_DRAWERS)
            and 'heading "Sources"' in s
            and "Loading…" not in s
        ),
        desc="Records cabinet with drawers and the Sources card",
    )
    _assert_no_error_banner(snap, "Records")
    shot = _take_screenshot(ctx, "05-records.png")
    return f"drawers ({', '.join(RECORDS_DRAWERS)}) and Sources card rendered; screenshot={shot.name}"


def step_knowledge_page(ctx: E2EContext) -> str:
    _click_nav(ctx, "Knowledge")
    snap = _wait_for_snapshot(
        ctx,
        "knowledge",
        lambda s: 'heading "Knowledge"' in s and 'heading "About you"' in s and "Loading" not in s,
        desc="Knowledge Read view with About you",
    )
    _assert_no_error_banner(snap, "Knowledge")
    shot = _take_screenshot(ctx, "06-knowledge.png")
    return f"heading 'Knowledge' and 'About you' rendered; screenshot={shot.name}"


def step_questions_page(ctx: E2EContext) -> str:
    # Questions now live on For you; assert a question row/hero card or a no-question state.
    _click_nav(ctx, "For you")
    snap = _wait_for_snapshot(
        ctx,
        "questions",
        lambda s: (
            'heading "Questions"' not in s
            and (
                "Type an answer" in s  # hero card or question row answer form
                or "Nothing pressing." in s
                or "Nothing needed from you." in s
                or "I'm not researching anything right now." in s
            )
        ),
        desc="For you question row/hero or a no-question state sentence",
        timeout_s=20.0,
    )
    _assert_no_error_banner(snap, "Questions")
    shot = _take_screenshot(ctx, "07-questions.png")
    return f"question row/hero card or no-question state visible; screenshot={shot.name}"


def step_settings_fake_readiness(ctx: E2EContext) -> str:
    _click_nav(ctx, "Settings")
    snap = _wait_for_snapshot(
        ctx,
        "settings",
        lambda s: (
            'heading "Settings"' in s
            and 'heading "Research engine"' in s
            and "Model: fake-e2e/scripted-model (fake)" in s
        ),
        desc="Settings with the fake model readiness line",
    )
    _assert_no_error_banner(snap, "Settings")
    if "Not ready" not in snap and "fake" not in snap:
        raise AssertionError(
            "Settings: expected 'Not ready' or fake-model blockers; snapshot: " + snap[:2500]
        )
    shot = _take_screenshot(ctx, "08-settings.png")
    return f"fake model readiness visible; screenshot={shot.name}"


def _answer_undo(
    ctx: E2EContext,
    question: dict,
    screenshot: str,
) -> None:
    """Answer the question (hero card or row), verify the Undo toast, undo, verify the row returns."""
    question_text = question["text"]
    heading_sub = f'- heading "{question_text}"'
    heading = rf'- heading "{re.escape(question_text)}"'
    _find_ref(ctx.last_snapshot, heading)  # the question must be rendered as a heading
    question_line = next(
        i for i, line in enumerate(ctx.last_snapshot.splitlines()) if re.search(heading, line)
    )
    block = ctx.last_snapshot.splitlines()[question_line : question_line + 40]
    input_ref = next(
        (re.search(r"\[ref=([^\]]+)\]", line).group(1) for line in block if 'textbox "Your answer"' in line),
        None,
    )
    if input_ref is None:
        raise AssertionError(f"No answer input under the question {question['id']}: " + "\n".join(block))
    _run_playwright(ctx, "fill", input_ref, ANSWER_TEXT)
    _run_playwright(ctx, "press", "Enter")
    snap = _wait_for_snapshot(
        ctx,
        "undo_toast",
        lambda s: "Saved as your observation." in s and "Undo" in s and heading_sub not in s,
        desc="answer saved: toast with Undo, question hidden",
        timeout_s=8.0,
    )
    _run_playwright(ctx, "click", _find_ref(snap, r'- button "Undo"'))
    snap = _wait_for_snapshot(
        ctx,
        "undo_restored",
        lambda s: heading_sub in s and "Saved as your observation." not in s and "Undo" not in s,
        desc="undo brought the question back",
        timeout_s=8.0,
    )
    _assert_no_error_banner(snap, "For you undo")
    _take_screenshot(ctx, screenshot)


def step_for_you_answer_undo(ctx: E2EContext) -> str:
    """Answer the seeded demo question via its row/hero card, then undo (5 s window, not committed)."""
    question = ctx.for_you_question
    if not question:
        return "skipped: no open question"
    _goto(ctx, "/", "answer_for_you", lambda s: question["text"] in s and "Loading…" not in s)
    _answer_undo(ctx, question, "18-answer-undo.png")
    return "answer hid the question, Undo restored it; screenshot=18-answer-undo.png"


def step_demo_home(ctx: E2EContext) -> str:
    snap = _goto(
        ctx,
        "/",
        "demo_home",
        lambda s: (
            'heading "Records sections"' not in s
            and "Loading…" not in s
            and any(sentence in s for sentence in FY_STATE_SENTENCES)
        ),
    )
    if "Ask about your health" not in snap:
        raise AssertionError(
            "For you: expected the ask box labeled 'Ask about your health'; snapshot: " + snap[:2500]
        )
    _take_screenshot(ctx, "09-demo-for-you.png")
    return "For you state sentence and ask box visible"


def step_demo_timeline(ctx: E2EContext) -> str:
    snap = _goto(
        ctx,
        "/timeline",
        "demo_timeline",
        lambda s: "Records" in s and "demo-base" in s and "demo-chronology" in s,
    )
    # The old /timeline route redirects to /records/timeline (routes.tsx).
    if "/records/timeline" not in _run_playwright(ctx, "eval", "() => location.pathname"):
        raise AssertionError("/timeline did not redirect to /records/timeline")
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
            "Knowledge Read view: expected the demo claim statement; snapshot: " + snap[:2500]
        )
    _take_screenshot(ctx, "12-demo-knowledge.png")
    _run_playwright(ctx, "click", _find_ref(snap, r'link "[^"]*symptom onset predates[^"]*"'))
    snap = _wait_for_snapshot(ctx, "demo_claim", lambda s: 'tab "History"' in s, desc="claim detail")
    _run_playwright(ctx, "click", _find_ref(snap, r'tab "History"'))
    snap = _wait_for_snapshot(
        ctx,
        "demo_history",
        lambda s: len(re.findall(r'heading "Assessment: ', s)) >= 2,
        desc="version history cards",
        timeout_s=10.0,
    )
    versions = re.findall(r'heading "Assessment: ([^"]+)"', snap)
    if len(versions) < 2:
        raise AssertionError(
            f"Knowledge History: expected >=2 version cards; found {versions}; snapshot: " + snap[:2500]
        )
    _take_screenshot(ctx, "13-demo-history.png")
    return "claim shows preserved version history (cards: " + ", ".join(versions) + ")"


def step_demo_provenance(ctx: E2EContext) -> str:
    snap = _goto(
        ctx, "/knowledge", "source_claim_list", lambda s: 'heading "Knowledge"' in s and "Loading" not in s
    )
    _run_playwright(ctx, "click", _find_ref(snap, r'link "[^"]*symptom onset predates[^"]*"'))
    snap = _wait_for_snapshot(ctx, "source_claim", lambda s: 'tab "Provenance"' in s, desc="claim detail")
    _run_playwright(ctx, "click", _find_ref(snap, r'tab "Provenance"'))
    snap = _wait_for_snapshot(ctx, "demo_provenance", lambda s: "Root evidence paths" in s, desc="provenance")
    _take_screenshot(ctx, "14-demo-provenance.png")
    if not re.search(r"(?:locator|offset|span|page|paragraph)\s*[:#]\s*\w", snap, re.IGNORECASE):
        raise AssertionError(
            "Knowledge Provenance: expected a source locator; actual view lists evidence IDs only"
        )
    if "blockquote" not in snap:
        raise AssertionError("Knowledge Provenance: expected quoted excerpt")
    return "provenance source locator and excerpt visible"


def step_demo_source(ctx: E2EContext) -> str:
    # Open the source from the claim's Overview citation (SourceBox links to /records/source/<id>?q=…).
    snap = _goto(
        ctx,
        "/knowledge",
        "source_claim_overview",
        lambda s: 'heading "Knowledge"' in s and "Loading" not in s,
    )
    _run_playwright(ctx, "click", _find_ref(snap, r'link "[^"]*symptom onset predates[^"]*"'))
    snap = _wait_for_snapshot(
        ctx, "source_claim_box", lambda s: 'heading "Citations"' in s, desc="claim citations"
    )
    # The citation SourceBox links open the passage viewer with the cited passage (?q=…).
    citations_line = next(i for i, line in enumerate(snap.splitlines()) if 'heading "Citations"' in line)
    citation_ref = next(
        (
            re.search(r"\[ref=([^\]]+)\]", line).group(1)
            for line in snap.splitlines()[citations_line + 1 : citations_line + 30]
            if "link" in line and "DocumentReference" in line
        ),
        None,
    )
    if citation_ref is None:
        raise AssertionError("Claim Overview: no DocumentReference citation link under Citations")
    _run_playwright(ctx, "click", citation_ref)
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
            "Records: expected source text rendered in safe viewer; snapshot: " + source[:2500]
        )
    if not re.search(r"mark \[ref|Highlighted: the cited passage|couldn't find that exact passage", source):
        raise AssertionError(
            "Records source: expected a highlighted passage, the highlight note or the no-match note; "
            "snapshot: " + source[:2500]
        )
    return "source text and cited-passage highlight note visible"


def step_demo_investigation(ctx: E2EContext) -> str:
    snap = _goto(
        ctx, "/investigations", "demo_investigations", lambda s: 'navigation "Research threads"' in s
    )
    # The old /investigations route redirects to /research (routes.tsx).
    if "/research" not in _run_playwright(ctx, "eval", "() => location.pathname"):
        raise AssertionError("/investigations did not redirect to /research")
    # The demo question's thread is settled: expand the "Settled · N" group if needed.
    if DEMO_QUESTION not in snap:
        _run_playwright(ctx, "click", _find_ref(snap, r'button "Settled · \d+"'))
        snap = _wait_for_snapshot(
            ctx, "demo_investigations_open", lambda s: DEMO_QUESTION in s, desc="demo question in outline"
        )
    _run_playwright(ctx, "click", _find_ref(snap, rf'link "{re.escape(DEMO_QUESTION)}"'))
    snap = _wait_for_snapshot(
        ctx, "demo_investigation", lambda s: "Partly answered" in s, desc="persisted demo outcome"
    )
    if not re.search(r"Why it ended[\s\S]{0,200}\w", snap):
        raise AssertionError(
            "Finding card: expected the 'Why it ended' termination reason; snapshot: " + snap[:2500]
        )
    _take_screenshot(ctx, "16-demo-investigation.png")
    # The trace disclosure renders as a <details> summary; open it by its ref.
    _run_playwright(ctx, "click", _find_ref(snap, r'"Full trace"'))
    trace = _wait_for_snapshot(
        ctx,
        "demo_trace",
        lambda s: "Loading executions" not in s and "Research trace" in s,
        desc="full trace",
    )
    # The trace tree loads children lazily: open every <details> node (twice, for one nested level).
    for _ in range(2):
        _run_playwright(
            ctx, "eval", "() => document.querySelectorAll('details').forEach(d => { d.open = true })"
        )
        time.sleep(0.5)
    trace = _wait_for_snapshot(
        ctx,
        "demo_trace_expanded",
        lambda s: re.search(r"tool call|tool_call", s, re.IGNORECASE) is not None,
        desc="expanded research tree",
    )
    _take_screenshot(ctx, "17-demo-trace.png")
    if not re.search(r"tool call|tool_call|search_clinical|read_document", trace, re.IGNORECASE):
        raise AssertionError("Research trace: expected a tool call in the tree; snapshot: " + trace[:2500])
    return "persisted outcome, termination reason and research trace visible"


STEPS: list[Step] = [
    Step("ensure_frontend_dist", step_ensure_frontend_dist),
    Step("run_demo", step_run_demo),
    Step("start_server", step_start_server),
    Step("seed_via_api", step_seed_via_api),
    Step("home_banner", step_home_banner),
    Step("for_you_answer_undo", step_for_you_answer_undo),
    Step("demo_home", step_demo_home),
    Step("demo_timeline", step_demo_timeline),
    Step("keyboard_tabs", step_keyboard_tabs),
    Step("demo_knowledge", step_demo_knowledge),
    Step("demo_provenance", step_demo_provenance),
    Step("demo_source", step_demo_source),
    Step("demo_investigation", step_demo_investigation),
    Step("research_list_and_detail", step_research_list_and_detail),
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
                print(f"FAIL {step.name}: {str(exc).strip()}", flush=True)
                failed = True
                if step.name in {
                    "ensure_frontend_dist",
                    "run_demo",
                    "start_server",
                    "seed_via_api",
                    "home_banner",
                }:
                    break
    finally:
        _cleanup(ctx)

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
