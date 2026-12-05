"""A27 acceptance: open the demo result after a process restart via HTTP (spec §19.3 A27).

run_demo performs the full synthetic scenario and closes its services; the fresh
create_app/TestClient below rebuilds services from the same data dir (restart) and
every assertion goes through the HTTP API only.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from health_research.app import create_app
from health_research.config import Settings
from health_research.demo import DemoReport, run_demo

_TERMINAL_EXECUTION_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> tuple[Settings, DemoReport]:
    settings = Settings(
        data_dir=tmp_path_factory.mktemp("a27") / "data",
        model_mode="fake",
        run_workers=False,
        allowed_hosts=["testserver"],
    )
    report = run_demo(settings, reset=True, out=lambda _line: None)
    return settings, report


@pytest.fixture(scope="module")
def client(demo: tuple[Settings, DemoReport]) -> Iterator[TestClient]:
    settings, _ = demo
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def _get(client: TestClient, url: str, **params: Any) -> dict[str, Any]:
    response = client.get(url, params=params or None)
    assert response.status_code == 200, f"GET {url} -> {response.status_code}: {response.text}"
    return response.json()


def _all_executions(client: TestClient, investigation_id: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(10):  # bounded: the demo trace is far below one 200-page
        params: dict[str, Any] = {"limit": 200}
        if cursor is not None:
            params["cursor"] = cursor
        page = _get(client, f"/api/v1/investigations/{investigation_id}/executions", **params)
        items.extend(page["items"])
        cursor = page["next_cursor"]
        if cursor is None:
            break
    return items


def test_a27_step2_investigation_completed_partially_answered_with_end_reason(
    client: TestClient,
    demo: tuple[Settings, DemoReport],
) -> None:
    _, report = demo
    detail = _get(client, f"/api/v1/investigations/{report.investigation_id}")
    assert detail["status"] == "completed"
    assert report.investigation_outcome == "partially_answered"
    assert detail["outcome"] is not None
    assert detail["outcome"]["outcome"] == "partially_answered"
    assert detail["outcome"]["published_claim_version_ids"]
    assert detail["termination_reason"] and detail["termination_reason"].strip()
    assert detail["outcome"]["termination_reason"].strip()


def test_a27_trace_tree_agent_run_with_child_tool_calls_statuses_persisted(
    client: TestClient,
    demo: tuple[Settings, DemoReport],
) -> None:
    _, report = demo
    items = _all_executions(client, report.investigation_id)
    assert len(items) >= 2
    assert all(item["investigation_id"] == report.investigation_id for item in items)
    ids = {item["id"] for item in items}
    agent_runs = [item for item in items if item["type"] == "agent_run"]
    assert agent_runs, "no agent_run execution persisted in the trace"
    tool_calls = [item for item in items if item["type"] == "tool_call"]
    assert tool_calls, "no tool_call executions persisted in the trace"
    # Parent ids link the child tool calls to the agent run.
    assert all(call["parent_execution_id"] in ids for call in tool_calls)
    run_ids = {run["id"] for run in agent_runs}
    children_of_run = [call for call in tool_calls if call["parent_execution_id"] in run_ids]
    assert children_of_run, "agent_run has no child tool calls linked by parent id"
    # Statuses are persisted in terminal state after the restart (nothing left running).
    assert all(item["status"] in _TERMINAL_EXECUTION_STATUSES for item in items)
    assert any(run["status"] == "succeeded" for run in agent_runs)


def test_a27_published_claim_versions_resolve_with_revision_history(
    client: TestClient,
    demo: tuple[Settings, DemoReport],
) -> None:
    _, report = demo
    ws = report.workspace_id
    investigation = _get(client, f"/api/v1/investigations/{report.investigation_id}")
    reconciliation = _get(client, f"/api/v1/investigations/{report.reconciliation_investigation_id}")
    published = (
        investigation["outcome"]["published_claim_version_ids"]
        + reconciliation["outcome"]["published_claim_version_ids"]
    )
    assert published

    knowledge = _get(client, f"/api/v1/knowledge/{report.claim_id}", workspace_id=ws)
    versions = knowledge["versions"]
    version_ids = {version["id"] for version in versions}
    assert knowledge["claim"]["version_count"] >= 2
    assert len(versions) >= 2
    assert len(versions) == knowledge["claim"]["version_count"]
    # Every version the investigations published resolves in the claim's revision history.
    assert set(published) <= version_ids
    assert report.initial_claim_version_id in version_ids
    assert report.revised_claim_version_id in version_ids
    assert report.claim_revision_count == len(versions)
    by_id = {version["id"]: version for version in versions}
    assert [version["revision"] for version in versions] == sorted(
        version["revision"] for version in versions
    )
    assert by_id[report.initial_claim_version_id]["revision"] == 1
    assert by_id[report.initial_claim_version_id]["prior_version_id"] is None
    assert by_id[report.revised_claim_version_id]["prior_version_id"] == report.initial_claim_version_id


def test_a27_provenance_sources_resolve_and_passage_endpoint_returns_text(
    client: TestClient,
    demo: tuple[Settings, DemoReport],
) -> None:
    _, report = demo
    ws = report.workspace_id
    knowledge = _get(client, f"/api/v1/knowledge/{report.claim_id}", workspace_id=ws)
    locators = {
        citation["source_version_id"]: citation["locator"] for citation in knowledge["citation_details"]
    }
    provenance = _get(client, f"/api/v1/knowledge/{report.claim_id}/provenance", workspace_id=ws)
    roots = [root["evidence_version_id"] for root in provenance["roots"]]
    assert roots, "claim has no provenance roots after restart"
    # The claim's direct citations are among its provenance roots.
    assert set(locators) <= set(roots)

    for version_id in roots:
        evidence = _get(client, f"/api/v1/evidence/{version_id}", workspace_id=ws)
        assert evidence["version_id"] == version_id
        assert evidence["status"]
        locator = locators.get(version_id) or {}
        if (
            locator.get("format") == "text_span"
            and locator.get("start") is not None
            and locator.get("end") is not None
        ):
            passage = _get(
                client,
                f"/api/v1/evidence/{version_id}/passage",
                workspace_id=ws,
                start=locator["start"],
                end=locator["end"],
            )
            assert passage["spans"]
        else:
            passage = _get(
                client, f"/api/v1/evidence/{version_id}/passage", workspace_id=ws, q="resourceType"
            )
        assert isinstance(passage["text"], str) and passage["text"], "passage endpoint returned no text"


def test_a27_argument_links_resolve_and_invalidated_argument_marked(
    client: TestClient,
    demo: tuple[Settings, DemoReport],
) -> None:
    _, report = demo
    ws = report.workspace_id
    knowledge = _get(client, f"/api/v1/knowledge/{report.claim_id}", workspace_id=ws)
    current_version = knowledge["claim"]["current"]
    version_ids = {version["id"] for version in knowledge["versions"]}

    argument_detail = _get(client, f"/api/v1/knowledge/{report.argument_id}", workspace_id=ws)
    assert argument_detail["type"] == "argument"
    argument = argument_detail["argument"]
    assert argument["lifecycle"] == "active"
    # The argument's conclusion link resolves to a live claim version.
    assert argument["current"]["conclusion_ref"] in version_ids
    assert argument["current"]["conclusion_ref"] == current_version["id"]
    # The argument's backing citations resolve via the evidence API.
    for citation in argument["current"]["backing_citations"]:
        evidence = _get(client, f"/api/v1/evidence/{citation['source_version_id']}", workspace_id=ws)
        assert evidence["version_id"] == citation["source_version_id"]
    # The invalidation is persisted: the demo observed the argument go stale, the
    # invalidated version was superseded by a revision, and the superseded claim
    # version that carried it is marked stale in the revision history.
    assert report.argument_invalidated is True
    assert argument["version_count"] >= 2
    by_id = {version["id"]: version for version in knowledge["versions"]}
    assert by_id[report.initial_claim_version_id]["staleness"] == "stale"
    assert knowledge["claim"]["staleness"] == "current"


def test_a27_review_and_reconciliation_completed_and_linked(
    client: TestClient,
    demo: tuple[Settings, DemoReport],
) -> None:
    _, report = demo
    assert report.review_investigation_ids, "demo did not queue a review investigation"
    review_id = report.review_investigation_ids[0]
    review = _get(client, f"/api/v1/investigations/{review_id}")
    assert review["status"] == "completed"
    assert review["outcome"] is not None and review["outcome"]["outcome"]
    assert review["termination_reason"]
    assert report.reconciliation_investigation_id
    reconciliation = _get(client, f"/api/v1/investigations/{report.reconciliation_investigation_id}")
    assert reconciliation["status"] == "completed"
    assert reconciliation["outcome"] is not None and reconciliation["outcome"]["outcome"]
    assert reconciliation["termination_reason"]
    # Parent ids link the review -> reconciliation tree after the restart.
    assert reconciliation["parent_id"] == review_id
    assert review["parent_id"] is None
    child_ids = [child["id"] for child in review["children"]]
    assert report.reconciliation_investigation_id in child_ids
