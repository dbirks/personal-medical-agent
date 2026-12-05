from __future__ import annotations

import pytest

from health_research.domain.research import (
    InvestigationStatus,
    JobStatus,
    PriorityClass,
    ResearchObjective,
    ResearchResult,
)
from health_research.ids import new_id
from health_research.operational.investigations import InvalidTransitionError, InvestigationRepo
from health_research.operational.jobs import JobQueue


@pytest.fixture
def workspace_id(db) -> str:
    ws_id = new_id("ws")
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO workspaces (id, name, kind) VALUES (?, ?, ?)",
            (ws_id, "Testy McFixture", "synthetic"),
        )
    return ws_id


def _objective(question: str = "Why is ferritin elevated?") -> ResearchObjective:
    return ResearchObjective(
        question=question,
        motivation="Check iron panel trend",
        expected_contribution="Distinguish inflammation vs overload",
        mode="directed",
        context_policy="informed",
    )


def test_create_idempotent_and_list_pagination(db, workspace_id: str):
    repo = InvestigationRepo(db)
    inv1 = repo.create(
        workspace_id=workspace_id,
        objective=_objective("Q1"),
        origin="user",
        priority=PriorityClass.USER_DIRECTED,
        generation=0,
        dedupe_key="k1",
    )
    inv1_dup = repo.create(
        workspace_id=workspace_id,
        objective=_objective("Q1"),
        origin="user",
        priority=PriorityClass.USER_DIRECTED,
        generation=0,
        dedupe_key="k1",
    )
    assert inv1.id == inv1_dup.id
    assert inv1.status == InvestigationStatus.QUEUED

    inv2 = repo.create(
        workspace_id=workspace_id,
        objective=_objective("Q2"),
        origin="system_event",
        priority=PriorityClass.NORMAL,
        generation=0,
    )
    inv3 = repo.create(
        workspace_id=workspace_id,
        objective=_objective("Q3"),
        origin="parent_job",
        priority=PriorityClass.BACKGROUND,
        generation=0,
        parent_id=inv1.id,
    )

    page1 = repo.list(workspace_id, limit=2)
    assert len(page1.items) == 2
    assert page1.next_cursor is not None

    page2 = repo.list(workspace_id, cursor=page1.next_cursor, limit=2)
    assert len(page2.items) == 1
    assert page2.next_cursor is None
    assert {i.id for i in page1.items + page2.items} == {inv1.id, inv2.id, inv3.id}

    child_page = repo.list(workspace_id, parent_id=inv1.id)
    assert [i.id for i in child_page.items] == [inv3.id]


def test_transition_validation_and_reopen(db, workspace_id: str):
    repo = InvestigationRepo(db)
    inv = repo.create(
        workspace_id=workspace_id,
        objective=_objective(),
        origin="user",
        priority=PriorityClass.NORMAL,
        generation=0,
    )

    with pytest.raises(InvalidTransitionError):
        repo.transition(inv.id, InvestigationStatus.COMPLETED, "skipped running")

    inv = repo.transition(inv.id, InvestigationStatus.RUNNING, "claimed")
    inv = repo.transition(inv.id, InvestigationStatus.WAITING, "awaiting child")
    inv = repo.transition(inv.id, InvestigationStatus.RUNNING, "resumed")
    result = ResearchResult(
        summary="Elevated ferritin consistent with acute-phase response.",
        outcome="answered",
        evidence_ids=["src_1"],
        termination_reason="complete",
    )
    inv = repo.set_outcome(inv.id, result)
    inv = repo.transition(inv.id, InvestigationStatus.COMPLETED, "complete")
    assert inv.status == InvestigationStatus.COMPLETED
    assert inv.outcome == result

    with pytest.raises(InvalidTransitionError):
        repo.transition(inv.id, InvestigationStatus.RUNNING, "cannot resume completed")

    reopened = repo.reopen(inv.id, reason="new lab result arrived")
    assert reopened.id != inv.id
    assert reopened.reopened_from_id == inv.id
    assert reopened.status == InvestigationStatus.QUEUED
    assert reopened.objective == inv.objective

    cancelled = repo.transition(reopened.id, InvestigationStatus.CANCELLED, "no longer needed")
    with pytest.raises(InvalidTransitionError):
        repo.transition(cancelled.id, InvestigationStatus.QUEUED, "cannot uncancel")

    events = repo.events(inv.id)
    assert [e["to_status"] for e in events] == ["queued", "running", "waiting", "running", "completed"]


def test_notes_monotonic_and_ancestor_duplicate_detection(db, workspace_id: str):
    repo = InvestigationRepo(db)
    root = repo.create(
        workspace_id=workspace_id,
        objective=_objective("Does Testy McFixture have iron overload?"),
        origin="user",
        priority=PriorityClass.NORMAL,
        generation=0,
    )
    v1 = repo.add_note(root.id, "agent", {"finding": "initial"}, ["src_1"])
    v2 = repo.add_note(root.id, "agent", {"finding": "followup"}, ["src_2"])
    v3 = repo.add_note(root.id, "reviewer", "checked", [])
    assert (v1, v2, v3) == (1, 2, 3)

    child = repo.create(
        workspace_id=workspace_id,
        objective=_objective("What is transferrin saturation trend?"),
        origin="parent_job",
        priority=PriorityClass.NORMAL,
        generation=0,
        parent_id=root.id,
    )
    grandchild = repo.create(
        workspace_id=workspace_id,
        objective=_objective("Check CRP correlation"),
        origin="parent_job",
        priority=PriorityClass.NORMAL,
        generation=0,
        parent_id=child.id,
    )

    assert [c.id for c in repo.children(root.id)] == [child.id]
    assert [d.id for d in repo.descendants(root.id)] == [child.id, grandchild.id]
    assert [a.id for a in repo.ancestor_chain(grandchild.id)] == [grandchild.id, child.id, root.id]

    assert repo.would_duplicate_ancestor(
        grandchild.id, _objective("  does   testy mcfixture HAVE iron overload? ")
    )
    assert repo.would_duplicate_ancestor(grandchild.id, _objective("what is transferrin saturation trend?"))
    assert not repo.would_duplicate_ancestor(grandchild.id, _objective("Check HFE variant"))
    assert not repo.would_duplicate_ancestor(None, _objective("Does Testy McFixture have iron overload?"))


def test_a21_cancel_tree(db, workspace_id: str):
    repo = InvestigationRepo(db)
    queue = JobQueue(db)

    parent = repo.create(workspace_id, _objective("Parent"), "user", PriorityClass.NORMAL, 0)
    child = repo.create(
        workspace_id, _objective("Child"), "parent_job", PriorityClass.NORMAL, 0, parent_id=parent.id
    )
    grandchild = repo.create(
        workspace_id, _objective("Grandchild"), "parent_job", PriorityClass.NORMAL, 0, parent_id=child.id
    )
    shared_child = repo.create(
        workspace_id, _objective("Shared Child"), "parent_job", PriorityClass.NORMAL, 0, parent_id=parent.id
    )
    unrelated = repo.create(workspace_id, _objective("Unrelated Live"), "user", PriorityClass.NORMAL, 0)

    p_job_id = queue.enqueue(
        "parent_job", workspace_id, {}, PriorityClass.NORMAL, 0, investigation_id=parent.id
    )
    c_job_id = queue.enqueue(
        "child_job", workspace_id, {}, PriorityClass.NORMAL, 0, investigation_id=child.id
    )
    g_job_id = queue.enqueue(
        "grandchild_job", workspace_id, {}, PriorityClass.NORMAL, 0, investigation_id=grandchild.id
    )
    sc_job_id = queue.enqueue(
        "shared_job", workspace_id, {}, PriorityClass.NORMAL, 0, investigation_id=shared_child.id
    )
    u_job_id = queue.enqueue(
        "unrelated_job", workspace_id, {}, PriorityClass.NORMAL, 0, investigation_id=unrelated.id
    )

    # Parent is running (claims p_job); unrelated waits on shared_child's job; child waits on grandchild's job.
    p_claimed = queue.claim("w1", kinds=["parent_job"])
    assert p_claimed is not None and p_claimed.id == p_job_id

    c_claimed = queue.claim("w2", kinds=["child_job"])
    assert c_claimed is not None and c_claimed.id == c_job_id
    assert queue.wait_for(c_job_id, c_claimed.lease_token or "", [g_job_id], "await grandchild")

    u_claimed = queue.claim("w3", kinds=["unrelated_job"])
    assert u_claimed is not None and u_claimed.id == u_job_id
    assert queue.wait_for(u_job_id, u_claimed.lease_token or "", [sc_job_id], "await shared child")

    cancelled_ids = repo.cancel_tree(parent.id, reason="user cancelled parent")

    assert set(cancelled_ids) == {parent.id, child.id, grandchild.id}
    assert repo.get(parent.id).status == InvestigationStatus.CANCELLED  # type: ignore[union-attr]
    assert repo.get(child.id).status == InvestigationStatus.CANCELLED  # type: ignore[union-attr]
    assert repo.get(grandchild.id).status == InvestigationStatus.CANCELLED  # type: ignore[union-attr]

    # Shared child and unrelated live investigation survive.
    assert repo.get(shared_child.id).status == InvestigationStatus.QUEUED  # type: ignore[union-attr]
    assert repo.get(unrelated.id).status == InvestigationStatus.QUEUED  # type: ignore[union-attr]

    # Running parent job gets cancel_requested=True; owned descendant jobs are cancelled; shared job survives.
    p_job = queue.get(p_job_id)
    assert p_job is not None and p_job.cancel_requested is True
    assert queue.get(c_job_id).status == JobStatus.CANCELLED  # type: ignore[union-attr]
    assert queue.get(g_job_id).status == JobStatus.CANCELLED  # type: ignore[union-attr]
    assert queue.get(sc_job_id).status == JobStatus.QUEUED  # type: ignore[union-attr]
    assert queue.get(u_job_id).status == JobStatus.WAITING  # type: ignore[union-attr]
